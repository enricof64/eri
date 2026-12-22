# SPDX-License-Identifier: MPL-2.0
"""«Configura come»: the administrator's recorded session on a profile (SPEC 321).

Authorisation matrix, forged/expired/replayed sessions, isolation while
impersonating, audit rows at start/end/actions, the hard limits, and the LAN
port that has nobody behind it."""
import time

import pytest

from brain_core.auth import deps as auth_deps
from brain_core.auth import impersonation as imp
from brain_core.auth.actor import ActorResolver, AuthConfig
from conftest import REGISTRY, ADMIN_TOKEN, ALICE_MAIL, BOB_MAIL, CALLERS, FAKE_DB, _verify, srv
from test_admin_audit import AuditWorld
from brain_api import impersonation as impmod

ALICE, BOB = CALLERS["oidc-alice"], CALLERS["oidc-bob"]


class ImpWorld(AuditWorld):
    def __init__(self):
        super().__init__()
        self.sess = {}          # id -> dict
        self.down = False       # the session store raises (the table is unreachable)

    def handler(self, sql, params):
        s = " ".join(sql.split())
        if self.down and "brain_impersonation" in s:
            raise RuntimeError("session store down")
        if "FROM brain_impersonation WHERE token_hash=%s" in s:
            for r in self.sess.values():
                if r["token_hash"] == params[0]:
                    return [(r["id"], r["admin"], r["target"], r["last_seen"], r["hard"], r["ended"], r["started"])]
            return []
        if s.startswith("UPDATE brain_impersonation SET ended_at=%s, end_reason=%s"):
            now, reason, sid = params
            r = self.sess[sid]
            if r["ended"] is None:
                r["ended"], r["reason"] = now, reason
                return [(sid,)]
            return []
        if s.startswith("UPDATE brain_impersonation SET last_seen"):
            self.sess[params[1]]["last_seen"] = params[0]
            return []
        if s.startswith("SELECT id, target FROM brain_impersonation WHERE admin"):
            return [(r["id"], r["target"]) for r in self.sess.values()
                    if r["admin"] == params[0] and r["ended"] is None]
        if s.startswith("UPDATE brain_impersonation SET ended_at=%s, end_reason='replaced'"):
            self.sess[params[1]]["ended"] = params[0]
            return []
        if s.startswith("INSERT INTO brain_impersonation"):
            sid, h, adm, tgt, st, ls, hard = params
            self.sess[sid] = dict(id=sid, token_hash=h, admin=adm, target=tgt, started=st,
                                  last_seen=ls, hard=hard, ended=None, reason="")
            return []
        if s.startswith("SELECT started_at, last_seen, hard_expires_at FROM brain_impersonation"):
            r = self.sess.get(params[0])
            return [(r["started"], r["last_seen"], r["hard"])] if r else []
        if s.startswith("UPDATE brain_impersonation SET ended_at=%s, end_reason='exit'"):
            r = self.sess[params[1]]
            if r["ended"] is None:
                r["ended"], r["reason"] = params[0], "exit"
                return [(r["started"],)]
            return []
        return super().handler(sql, params)


@pytest.fixture
def w(monkeypatch):
    world = ImpWorld()
    FAKE_DB.handler = world.handler
    from conftest import set_server
    set_server("_audit_ready", True)
    impmod._ready = True
    srv._audit_views.clear()
    imp._touched.clear()
    getattr(impmod, "_pending_end", {}).clear()
    if hasattr(impmod, "_schedule_flush"):
        monkeypatch.setattr(impmod, "_schedule_flush", lambda: None)      # no real timers in tests
    auth_deps.set_resolver(ActorResolver(
        srv.registry, AuthConfig(admin_token=ADMIN_TOKEN, rest_token="", trust_identity_header=True),
        mcp_verifier=_verify, imp_verifier=impmod.verify))
    yield world
    FAKE_DB.handler = None


def enter(client, headers=ALICE, user="bob", confirm=False):
    r = client.post("/v1/impersonation/start", headers=headers, json={"user_id": user, "confirm": confirm})
    return r


def as_bob(client):
    """Headers of the administrator's request carrying the session (the cookie, as nginx maps it)."""
    r = enter(client)
    assert r.status_code == 200, r.text
    cookie = r.headers["set-cookie"]
    tok = cookie.split(";")[0].split("=", 1)[1]
    return {**ALICE, "X-Brain-Impersonation": tok}, tok, r


# ── who may start ─────────────────────────────────────────────────────────────
def test_start_sets_a_hardened_cookie_and_audits(client, w):
    h, tok, r = as_bob(client)
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=strict" in c and "secure" in c and "path=/" in c
    assert tok not in r.text                                   # the token never travels in the body
    assert [x["action"] for x in w.audit] == ["impersonation.start"]
    assert w.audit[0]["actor"] == "alice" and w.audit[0]["target"] == "bob"
    # the database holds only a hash
    assert all(tok not in str(v) for v in w.sess.values())


@pytest.mark.parametrize("who", ["oidc-bob", "service-all", "alice-token", "bob-token", "admin-token", "no-token"])
def test_only_a_signed_in_administrator_can_start(client, w, who):
    r = enter(client, CALLERS[who], user="bob" if who != "oidc-bob" else "alice")
    assert r.status_code in (401, 403) and not w.sess


def test_targets_must_be_another_active_person(client, w):
    for u in ("family", "helper", "alice", "ghost"):
        assert enter(client, user=u).status_code == 422, u
    assert not w.sess


def test_entering_another_administrator_needs_confirmation(client, w, monkeypatch):
    monkeypatch.setitem(REGISTRY["users"], "bob", {**REGISTRY["users"]["bob"], "is_admin": True})
    r = enter(client)
    assert r.status_code == 409 and r.headers["x-error-code"] == "impersonation.confirm_admin"
    assert enter(client, confirm=True).status_code == 200


# ── while impersonating ──────────────────────────────────────────────────────
def test_the_session_acts_as_the_person_and_never_as_an_administrator(client, w):
    h, _, _ = as_bob(client)
    st = client.get("/v1/impersonation/status", headers=h).json()
    assert st["active"] and st["target"] == "bob" and st["admin"] == "alice"
    assert client.get("/v1/users/bob/services", headers=h).status_code == 200
    # cross-person isolation: she is Bob, not Alice
    assert client.get("/v1/users/alice/services", headers=h).status_code == 403
    assert client.get("/v1/admin/audit", headers=h).status_code == 403
    assert client.get("/v1/users/alice/audit", headers=h).status_code == 403
    # administrator-only routes are closed too
    assert client.patch("/v1/users/bob", headers=h, json={"display_name": "x"}).status_code == 403


def test_an_allowed_change_is_audited_under_the_administrator(client, w):
    h, _, _ = as_bob(client)
    assert client.patch("/v1/users/bob/services/mealie", headers=h,
                        json={"config": {"token": "SECRET-1"}}).status_code == 200
    acts = [(r["actor"], r["target"], r["action"]) for r in w.audit]
    assert ("alice", "bob", "service.update") in acts
    assert ("alice", "bob", "impersonation.action") in acts
    assert "SECRET-1" not in str(w.audit)
    # and she sees it in her own activity log
    ev = client.get("/v1/users/bob/audit", headers=BOB).json()["events"]
    assert any(e["actor"] == "alice" and e["action"] == "impersonation.start" for e in ev)
    assert any(e["actor"] == "alice" and e["action"] == "service.update" for e in ev)


HARD = [
    ("PATCH", "/v1/users/bob/services/email/instances/personale", {"config": {"password": "x"}}, "mail"),
    ("PUT", "/v1/users/bob/services/email", {"config": {}}, "mail"),
    ("POST", "/v1/users/bob/services/email/instances/personale/test", {}, "mail"),
    ("PATCH", "/v1/users/bob/services/google", {"config": {"x": "y"}}, "oauth"),
    ("PATCH", "/v1/users/bob/services/github", {"config": {"x": "y"}}, "oauth"),
    ("GET", "/v1/mcp-tokens/", None, "secrets"),
    ("POST", "/v1/mcp-tokens/", {"name": "x"}, "secrets"),
    ("GET", "/v1/mcp-tokens/owned/bob", None, "secrets"),
    ("POST", "/v1/app-pairing/", {}, "secrets"),
    ("POST", "/v1/app-pairing/redeem", {}, "secrets"),
]
READ_ONLY = [
    ("POST", "/v1/memories/", {"text": "x", "user_id": "bob"}),
    ("DELETE", "/v1/memories/m1", None),
    ("DELETE", "/v1/users/bob/services/mealie", None),
    ("DELETE", "/v1/users/bob", None),
    ("PATCH", "/v1/users/bob", {"display_name": "x"}),
    ("POST", "/v1/impersonation/start", {"user_id": "alice"}),
    ("POST", "/v1/journal/", {"text": "x"}),
]


@pytest.mark.parametrize("method,path,body,kind", HARD)
def test_hard_limits_are_refused_and_audited(client, w, method, path, body, kind):
    h, _, _ = as_bob(client)
    r = client.request(method, path, headers=h, json=body)
    assert r.status_code == 403, (path, r.text)
    assert r.headers["x-error-code"].startswith("impersonation.")
    assert "her own session" in r.json()["detail"]
    assert any(e["action"] == "impersonation.denied" and e["actor"] == "alice" for e in w.audit)
    assert ("bob", "email:personale") not in w.services


@pytest.mark.parametrize("method,path,body", READ_ONLY)
def test_everything_else_that_changes_data_is_read_only(client, w, method, path, body):
    h, _, _ = as_bob(client)
    r = client.request(method, path, headers=h, json=body)
    assert r.status_code == 403 and r.headers["x-error-code"].startswith("impersonation.")


def test_refusals_exist_in_italian_and_english():
    for code, (en, it) in imp.MESSAGES.items():
        assert en and it and en != it
    for code in ("impersonation.hard_limit.mail", "impersonation.hard_limit.oauth",
                 "impersonation.hard_limit.secrets", "impersonation.read_only"):
        assert "own session" in imp.refusal(code, "en") and "sua sessione" in imp.refusal(code, "it")


def test_policy_is_default_deny_for_mutations():
    assert imp.check("GET", "/v1/anything", "bob") is None
    assert imp.check("POST", "/v1/new-feature/send", "bob") == "impersonation.read_only"
    assert imp.check("POST", "/v1/ask", "bob") is None
    assert imp.check("PATCH", "/v1/users/alice/services/mealie", "bob") == "impersonation.read_only"
    assert imp.check("PATCH", "/v1/users/bob/services/email:work", "bob") == "impersonation.hard_limit.mail"


# ── forged / expired / replayed ──────────────────────────────────────────────
def test_forged_token_is_refused(client, w):
    as_bob(client)
    r = client.get("/v1/users/bob/services", headers={**ALICE, "X-Brain-Impersonation": "imp_forged"})
    assert r.status_code == 403 and r.headers["x-error-code"] == "impersonation.expired"


def test_token_is_bound_to_the_administrator_who_started_it(client, w, monkeypatch):
    _, tok, _ = as_bob(client)
    monkeypatch.setitem(REGISTRY["users"], "bob", {**REGISTRY["users"]["bob"], "is_admin": True})
    srv._REG_CACHE["users"]["bob"] = REGISTRY["users"]["bob"]
    r = client.get("/v1/users/bob/services", headers={**BOB, "X-Brain-Impersonation": tok})
    assert r.status_code == 403
    # and the token alone, without any admin identity, does nothing
    r = client.get("/v1/users/bob/services", headers={**CALLERS["service-all"], "X-Brain-Impersonation": tok})
    assert r.status_code == 403      # a session header on anything but the administrator's own sign-in: refused


def test_exit_ends_the_session_and_a_replayed_token_fails(client, w):
    h, tok, _ = as_bob(client)
    r = client.post("/v1/impersonation/end", headers=h)
    assert r.status_code == 200 and r.json() == {"active": False}
    assert "eri_imp" in r.headers["set-cookie"] and ("max-age=0" in r.headers["set-cookie"].lower()
                                                     or "1970" in r.headers["set-cookie"])
    ends = [x for x in w.audit if x["action"] == "impersonation.end"]
    assert len(ends) == 1 and ends[0]["detail"]["reason"] == "exit"
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403   # replay
    # status/end still answer to the administrator (to clear the stale cookie)
    assert client.get("/v1/impersonation/status", headers=h).json() == {"active": False}
    assert client.post("/v1/impersonation/end", headers=h).status_code == 200


def test_idle_session_expires_and_writes_its_end_row(client, w):
    h, _, _ = as_bob(client)
    for r in w.sess.values():
        r["last_seen"] -= imp.IDLE_TTL_S + 5
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403
    ends = [x for x in w.audit if x["action"] == "impersonation.end"]
    assert len(ends) == 1 and ends[0]["detail"]["reason"] == "idle"
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403
    assert len([x for x in w.audit if x["action"] == "impersonation.end"]) == 1      # written once


def test_hard_cap_expires_even_an_active_session(client, w):
    h, _, _ = as_bob(client)
    assert client.get("/v1/users/bob/services", headers=h).status_code == 200      # keeps it alive
    for r in w.sess.values():
        r["hard"] = time.time() - 1
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403
    assert [x["detail"]["reason"] for x in w.audit if x["action"] == "impersonation.end"] == ["hard_cap"]


def test_a_new_session_closes_the_previous_one(client, w, monkeypatch):
    h1, _, _ = as_bob(client)
    monkeypatch.setitem(REGISTRY["users"], "carol", {**REGISTRY["users"]["bob"], "user_id": "carol",
                                                     "emails": ["c@example.test"]})
    assert enter(client, user="carol").status_code == 200
    assert client.get("/v1/users/bob/services", headers=h1).status_code == 403
    assert [x["detail"]["reason"] for x in w.audit if x["action"] == "impersonation.end"] == ["replaced"]


def test_no_nested_session_and_no_session_without_start(client, w):
    h, _, _ = as_bob(client)
    r = client.post("/v1/impersonation/start", headers=h, json={"user_id": "alice"})
    assert r.status_code == 403 and r.headers["x-error-code"] == "impersonation.nested"
    assert client.get("/v1/impersonation/status", headers=ALICE).json() == {"active": False}


def test_opening_the_dashboard_does_not_audit_anything(client, w):
    """The regression that started this: reading your own services, or the
    registry, writes no row about anybody else."""
    assert client.get("/v1/users/alice/services", headers=ALICE).status_code == 200
    assert client.get("/v1/users/?active=true", headers=ALICE).status_code == 200
    assert w.audit == []


# ── the LAN port has nobody behind it ─────────────────────────────────────────
LAN = {"X-Brain-Origin": "lan"}


def test_lan_port_is_the_primary_person_only_and_not_an_administrator(client, w):
    lan = {**CALLERS["admin-token"], **LAN}
    assert client.get("/v1/users/bob/services", headers=lan).status_code == 403
    assert client.get("/v1/users/alice/services", headers=lan).status_code == 200
    assert client.get("/v1/admin/audit", headers=lan).status_code == 403
    assert client.patch("/v1/users/bob", headers=lan, json={"display_name": "x"}).status_code == 403
    svc = {**CALLERS["service-all"], **LAN}
    assert client.get("/v1/users/bob/services", headers=svc).status_code == 403


def test_lan_marker_only_narrows(client, w):
    # a spoofed marker on an OIDC request changes nothing (the signed-in person keeps her rights)
    assert client.get("/v1/users/bob/services", headers={**ALICE, **LAN}).status_code == 200
    assert client.get("/v1/users/bob/services", headers=ALICE).status_code == 200
    # without the marker the admin token still works (internal callers)
    assert client.get("/v1/users/bob/services", headers=CALLERS["admin-token"]).status_code == 200


def test_lan_narrowing_can_be_switched_off(client, w):
    auth_deps.set_resolver(ActorResolver(
        srv.registry, AuthConfig(admin_token=ADMIN_TOKEN, rest_token="", trust_identity_header=True, lan_narrow=False),
        mcp_verifier=_verify, imp_verifier=impmod.verify))
    assert client.get("/v1/users/bob/services", headers={**CALLERS["admin-token"], **LAN}).status_code == 200


def test_stale_cookie_clears_itself_and_does_not_lock_the_administrator_out(client, w):
    h, _, _ = as_bob(client)
    for r in w.sess.values():
        r["last_seen"] -= imp.IDLE_TTL_S + 5
    r = client.get("/v1/users/bob/services", headers=h)
    assert r.status_code == 403 and "Max-Age=0" in r.headers["set-cookie"]
    # the browser now drops the cookie; a stale header on /start does not block a new session either
    assert enter(client).status_code == 200 or client.post(
        "/v1/impersonation/start", headers=h, json={"user_id": "bob"}).status_code == 200
    h2 = {**ALICE}
    assert client.get("/v1/users/alice/services", headers=h2).status_code == 200


def test_a_session_ignores_the_administrators_work_space_selector(client, w):
    from conftest import set_server
    h, _, _ = as_bob(client)
    auth_deps.set_resolver(ActorResolver(
        srv.registry, AuthConfig(admin_token=ADMIN_TOKEN, rest_token="", trust_identity_header=True,
                                 spaces_enabled=True),
        mcp_verifier=_verify, imp_verifier=impmod.verify))
    assert client.get("/v1/users/alice/services", headers={**ALICE, "X-Brain-Space": "ws_NOPE"}).status_code >= 400
    assert client.get("/v1/users/bob/services", headers={**h, "X-Brain-Space": "ws_NOPE"}).status_code == 200


def test_the_mail_view_under_a_session_is_the_redacted_admin_view(client, w):
    h, _, _ = as_bob(client)
    w.services[("bob", "email:personale")] = {"label": "personale", "address": "bob@gmail.com",
                                              "password": "abcd efgh ijkl mnop"}
    plain = client.get("/v1/users/bob/services", headers=ALICE).json()["services"]["email"]
    sess = client.get("/v1/users/bob/services", headers=h).json()["services"]["email"]
    assert sess == plain
    assert "bob@gmail.com" not in str(sess) and "abcd" not in str(sess)


def test_searches_are_not_audited_as_actions(client, w):
    h, _, _ = as_bob(client)
    client.post("/v1/memories/search/", headers=h, json={"query": "x", "user_id": "bob"})
    assert [x for x in w.audit if x["action"] == "impersonation.action"] == []


# ── the session store crashes (point 8 of the authz coherence fix) ─────────────────────────────────────────────
def test_end_during_a_store_outage_revokes_the_session_when_the_store_returns(client, w):
    h, tok, _ = as_bob(client)
    w.down = True
    # the store is down: data routes stay 503 (fail closed), but the administrator can still end the session
    assert client.get("/v1/users/bob/services", headers=h).status_code == 503
    r = client.post("/v1/impersonation/end", headers=h)
    assert r.status_code == 200 and r.json() == {"active": False} and "Max-Age=0" in r.headers["set-cookie"]
    assert list(w.sess.values())[0]["ended"] is None            # the row could not be closed: still open
    w.down = False
    # the same cookie, replayed after the store is back: refused, and the row is now closed with its end audit row
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403
    assert list(w.sess.values())[0]["ended"] is not None
    ends = [x for x in w.audit if x["action"] == "impersonation.end"]
    assert len(ends) == 1 and ends[0]["detail"]["reason"] == "exit"
    assert ends[0]["detail"]["closed_after_store_outage"] is True
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403     # and it stays dead
    assert impmod._pending_end == {}


def test_a_stolen_cookie_ended_during_an_outage_is_dead_even_while_the_store_is_still_down(client, w):
    h, _, _ = as_bob(client)
    w.down = True
    assert client.post("/v1/impersonation/end", headers=h).status_code == 200
    # still down: the verifier does not even consult the store for that token
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403
    w.down = False
    assert client.get("/v1/users/bob/services", headers=h).status_code == 403


def test_end_during_an_outage_is_not_a_way_to_end_somebody_elses_session(client, w):
    # only the administrator who owns the row may close it: another admin naming the token closes nothing
    h, tok, _ = as_bob(client)
    w.down = True
    impmod._pending_end[imp.hash_token(tok)] = "somebody-else"
    w.down = False
    impmod._flush_pending_end()
    assert list(w.sess.values())[0]["ended"] is None
    assert impmod._pending_end == {}                              # nothing to revoke for that pair


def test_start_stays_refused_during_an_outage(client, w):
    h, _, _ = as_bob(client)
    w.down = True
    assert client.post("/v1/impersonation/start", headers=h, json={"user_id": "bob"}).status_code == 503


def test_a_pending_revocation_is_retried_without_any_request_and_the_row_closes(client, w):
    """eri-rag-api verifies the same table: the row must close when the store returns even if nobody presents the cookie
    to eri-brain-api again. The retry is a background timer; here its tick is called by hand."""
    h, _, _ = as_bob(client)
    w.down = True
    assert client.post("/v1/impersonation/end", headers=h).status_code == 200
    impmod._retry_tick()                                         # still down: stays pending
    assert len(impmod._pending_end) == 1 and list(w.sess.values())[0]["ended"] is None
    w.down = False
    impmod._retry_tick()                                         # back: closed, nothing pending
    assert impmod._pending_end == {} and list(w.sess.values())[0]["ended"] is not None
    assert len([x for x in w.audit if x["action"] == "impersonation.end"]) == 1


def test_the_pending_table_is_bounded_and_keeps_the_newest(client, w, monkeypatch):
    monkeypatch.setattr(impmod, "_PENDING_MAX", 3)
    w.down = True
    for i in range(5):
        client.post("/v1/impersonation/end", headers={**ALICE, "X-Brain-Impersonation": f"tok-{i}"})
    assert len(impmod._pending_end) == 3
    assert imp.hash_token("tok-4") in impmod._pending_end and imp.hash_token("tok-0") not in impmod._pending_end


def test_a_person_deactivated_during_a_session_ends_it(client, w):
    h, _, _ = as_bob(client)
    srv._REG_CACHE["users"]["bob"] = {**srv._REG_CACHE["users"]["bob"], "active": False}
    r = client.get("/v1/users/bob/services", headers=h)
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "impersonation.expired"


def test_the_token_of_a_deactivated_person_is_refused_by_the_routes_that_ask_who_is_calling(client, w):
    assert client.get("/v1/users/bob/services", headers=CALLERS["bob-token"]).status_code == 200
    srv._REG_CACHE["users"]["bob"] = {**srv._REG_CACHE["users"]["bob"], "active": False}
    assert client.get("/v1/users/bob/services", headers=CALLERS["bob-token"]).status_code == 403
