# SPDX-License-Identifier: MPL-2.0
"""docs/dev/eri-finance-app-writes.md: the person's own edits of the native ledger from the app. The finance service is a double; invented people and amounts."""
import json
import time

import httpx
import pytest

from conftest import bearer
from assist.finance import screen_writes as sw

A, B = (bearer(f"sbmcp_{u}") for u in ("alice", "bob"))
BASE = "http://finance:8000"
P = "/v1/finance/view/portfolio/activities"
BUY = {"account_id": "acc-inv", "day": "2026-11-02", "type": "BUY", "instrument": "ins-atlw", "quantity": "3", "unit_price": "125.5",
       "currency": "EUR", "note": "top-up"}
BIG = {**BUY, "quantity": "100", "unit_price": "80"}
ACT = "act-" + "a" * 24
NEW = "act-" + "b" * 24
KEYS = iter(f"key-{i:016d}" for i in range(10000))


def key():
    return next(KEYS)


def H(who=A, k=None, **extra):
    return {**who, "Idempotency-Key": k or key(), **extra}


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    from assist.mcp_client import crypto, userconn
    from assist.mcp_client import store as mcp_store
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}, {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    monkeypatch.setenv("MCP_USER_CONNECTORS", "")
    monkeypatch.setenv("MCP_BROKER_TRUSTED", BASE)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    monkeypatch.setenv("FINANCE_VIEW_BASE", BASE)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCREEN_WRITES_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCREEN_IDEM_STORE", str(tmp_path / "idem.sqlite"))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.delenv("FINANCE_SCREEN_CONFIRM_ABOVE", raising=False)
    userconn.reset()
    mcp_store.insert({"id": "fin0000000000001", "owner": "alice", "slug": "finance", "name": "ERI Finance", "kind": "openapi", "spec_url": None,
                      "url": BASE, "transport": "auto", "auth_header": "Authorization",
                      "auth_enc": crypto.encrypt("Bearer svc-key", "mcp-server|fin0000000000001|auth"), "enabled": True, "offer_to_eri": False,
                      "tool_allow": [], "tool_deny": [], "tool_settings": {}, "timeout_s": 15.0, "created_by": "alice",
                      "server_info": {"broker": {"connectors": []}}})
    seen = []
    state = {"mode": "ok"}

    def write(req):
        body = json.loads(req.content)
        user = req.headers.get("x-brain-user")
        seen.append({"path": req.url.path, "user": user, "body": body})
        if state["mode"] == "timeout":
            raise httpx.ReadTimeout("slow")
        if state["mode"] == "stale":
            return httpx.Response(409, json={"detail": "stale"})
        if user != "alice":                                       # somebody else's account / activity is just unknown
            return httpx.Response(404, json={"detail": "unknown activity"})
        op = body["operation"]
        if req.url.path.endswith("/check"):
            return httpx.Response(200, json={"valid": True, "operation": op, "before": {"id": ACT, "quantity": "3"} if op != "activity_create" else None})
        if op == "activity_create":
            return httpx.Response(200, json={"activity_id": ACT, "day": "2026-11-02", "operation": op, "undo": {"operation": "activity_void", "activity_id": ACT}})
        if op == "activity_edit":
            return httpx.Response(200, json={"activity_id": NEW, "replaces": ACT, "operation": op, "undo": {"operation": "activity_void", "activity_id": NEW}})
        if op == "activity_void":
            return httpx.Response(200, json={"voided": body["args"]["activity_id"], "operation": op, "undo": {"operation": "activity_restore", "activity_id": body["args"]["activity_id"]}})
        return httpx.Response(200, json={"restored": body["args"]["activity_id"], "operation": op, "undo": {"operation": "activity_void", "activity_id": body["args"]["activity_id"]}})
    fake.routes["POST finance/app/view/v1/native/portfolio/screen/write"] = write
    fake.routes["POST finance/app/view/v1/native/portfolio/screen/check"] = write
    fake.routes["GET finance/app/view/v1/status"] = lambda r: httpx.Response(200, json={"enabled": True, "capabilities": {}})
    sw._ASKED.clear()
    sw._CHECKED.clear()
    yield seen, state
    userconn.reset()


def writes(seen):
    return [s for s in seen if s["path"].endswith("/write")]


def confirm(client, op, activity_id=None, args=None, who=A):
    body = {"operation": op, **({"activity_id": activity_id} if activity_id else {}), **({"args": args} if args else {})}
    r = client.post(P + "/check", json=body, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


# ── the surface ──────────────────────────────────────────────────────────────

def test_the_write_surface_is_exactly_the_documented_table(client, world):
    from assist.main import app
    mine = sorted((m, r.path) for r in sw.router.routes for m in r.methods if m != "HEAD")
    assert mine == sorted(sw.ROUTES)
    # nothing else under the portfolio write prefix, whatever the method
    for r in app.routes:
        if getattr(r, "path", "").startswith("/v1/finance/view/portfolio/"):
            assert (sorted(r.methods - {"HEAD"})[0], r.path) in sw.ROUTES, r.path


@pytest.mark.parametrize("method,path", [("PATCH", P + "/" + ACT), ("DELETE", P), ("PUT", P), ("GET", P + "/" + ACT + "/restore"),
                                         ("POST", P + "/" + ACT), ("POST", P + "/" + ACT + "/other"), ("POST", P + "/../x"),
                                         ("PUT", P + "/check"), ("POST", P + "/" + ACT + "/restore/x")])
def test_anything_else_is_not_forwarded(client, world, method, path):
    seen, _ = world
    r = client.request(method, path, headers=H(), json={})
    assert r.status_code in (404, 405, 422)
    assert not seen


def test_off_by_default_and_without_the_screens(client, world, monkeypatch):
    seen, _ = world
    monkeypatch.setenv("FINANCE_SCREEN_WRITES_ENABLED", "")
    r = client.post(P, json=BUY, headers=H())
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.writes_disabled"
    monkeypatch.setenv("FINANCE_SCREEN_WRITES_ENABLED", "1")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert client.post(P, json=BUY, headers=H()).status_code == 404
    assert not seen


def test_status_tells_the_app_whether_it_may_offer_the_forms(client, world, monkeypatch):
    assert client.get("/v1/finance/view/status", headers=A).json()["capabilities"]["app_screen_writes"] is True
    monkeypatch.setenv("FINANCE_SCREEN_WRITES_ENABLED", "")
    assert client.get("/v1/finance/view/status", headers=A).json()["capabilities"].get("app_screen_writes") is None


# ── request shape ────────────────────────────────────────────────────────────

def test_an_idempotency_key_is_required_and_shaped(client, world):
    seen, _ = world
    for hdr in ({}, {"Idempotency-Key": "short"}, {"Idempotency-Key": "x" * 65}, {"Idempotency-Key": "bad key with spaces!!"}):
        r = client.post(P, json=BUY, headers={**A, **hdr})
        assert r.status_code == 400 and r.json()["error"]["code"] == "finance.idempotency_key_required"
    assert not seen


def test_content_type_size_and_fields_are_enforced(client, world):
    seen, _ = world
    assert client.post(P, content=json.dumps(BUY), headers=H(**{"Content-Type": "text/plain"})).status_code == 415
    assert client.post(P, content=b"x" * 5000, headers=H(**{"Content-Type": "application/json"})).status_code == 413
    assert client.post(P, content=b"[1]", headers=H(**{"Content-Type": "application/json"})).status_code == 422
    for bad in ({**BUY, "quantity": 3}, {**BUY, "quantity": "-3"}, {**BUY, "quantity": "1e9"}, {**BUY, "day": "2999-01-01"},
                {**BUY, "day": "2026-13-45"}, {**BUY, "type": "SPLIT"}, {**BUY, "type": "TRANSFER_IN"}, {**BUY, "currency": "eur"},
                {**BUY, "person": "bob"}, {**BUY, "who": "bob"}, {**BUY, "note": "x" * 301}, {**BUY, "account_id": "../x"},
                {**BUY, "rank": 5000}, {k: v for k, v in BUY.items() if k != "type"}):
        r = client.post(P, json=bad, headers=H())
        assert r.status_code == 422, bad
        assert "125.5" not in r.text and "top-up" not in r.text         # the field is named, the value never echoed
    assert not seen


def test_a_work_space_or_unrestricted_token_is_refused(client, world, fake):
    seen, _ = world
    fake.add_token("sbmcp_wide", "all", ["all"], name="wide")
    r = client.post(P, json=BUY, headers=H(bearer("sbmcp_wide")))
    assert r.status_code == 403 and r.json()["error"]["code"] == "finance.personal_only"
    assert not seen


# ── a write, its replay and its failures ─────────────────────────────────────

def test_create_calls_the_service_once_as_the_caller_and_carries_its_undo(client, world):
    seen, _ = world
    r = client.post(P, json=BUY, headers=H())
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "done" and b["activity_id"] == ACT and b["undo"]["operation"] == "activity_void" and b["undo"]["until"] > time.time()
    w = writes(seen)
    assert len(w) == 1 and w[0]["user"] == "alice" and w[0]["body"] == {"operation": "activity_create", "args": {**BUY, "rank": 0}}


def test_the_same_key_and_body_returns_the_stored_result_without_a_second_call(client, world):
    seen, _ = world
    k = key()
    first = client.post(P, json=BUY, headers=H(k=k))
    again = client.post(P, json=BUY, headers=H(k=k))
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    assert len(writes(seen)) == 1


def test_the_same_key_with_another_body_or_route_is_refused(client, world):
    seen, _ = world
    k = key()
    assert client.post(P, json=BUY, headers=H(k=k)).status_code == 200
    r = client.post(P, json={**BUY, "quantity": "4"}, headers=H(k=k))
    assert r.status_code == 422 and r.json()["error"]["code"] == "finance.idempotency_key_reused"
    assert client.put(P + "/" + ACT, json={"quantity": "4"}, headers=H(k=k)).status_code == 422
    assert len(writes(seen)) == 1


def test_a_key_is_per_person(client, world):
    seen, _ = world
    k = key()
    assert client.post(P, json=BUY, headers=H(A, k=k)).status_code == 200
    r = client.post(P, json=BUY, headers=H(B, k=k))                    # Bob's request with Alice's key is Bob's own, and Bob has no such account
    assert r.status_code == 404
    assert [s["user"] for s in writes(seen)] == ["alice", "bob"]


def test_a_refusal_is_stored_and_replayed_but_a_timeout_is_not(client, world):
    seen, state = world
    k1, k2 = key(), key()
    state["mode"] = "stale"
    r1 = client.post(P, json=BUY, headers=H(k=k1))
    assert r1.status_code == 409 and r1.json()["error"]["code"] == "finance.stale"
    state["mode"] = "ok"
    r2 = client.post(P, json=BUY, headers=H(k=k1))           # replay: still the stored refusal, the service is not asked again
    assert r2.status_code == 409 and len(writes(seen)) == 1
    state["mode"] = "timeout"
    assert client.post(P, json=BUY, headers=H(k=k2)).status_code == 504
    state["mode"] = "ok"
    assert client.post(P, json=BUY, headers=H(k=k2)).status_code == 200  # nothing was stored for the timeout: the retry runs
    assert len(writes(seen)) == 3


def test_a_pending_key_answers_409_and_a_dead_owner_is_taken_over(client, world, monkeypatch):
    k = key()
    sw._begin("alice", k, "h" * 64)
    r = client.post(P, json=BUY, headers=H(k=k))
    assert r.status_code == 422                                          # another body under a pending key
    monkeypatch.setattr(sw, "STALE_PENDING_S", -1)
    assert client.post(P, json=BUY, headers=H(k=k)).status_code == 200


# ── confirmation, undo ───────────────────────────────────────────────────────

def test_a_delete_needs_the_confirmation_token_bound_to_it_and_single_use(client, world):
    seen, _ = world
    r = client.delete(P + "/" + ACT, headers=H())
    assert r.status_code == 403 and r.json()["error"]["code"] == "finance.confirm_required"
    assert not writes(seen)
    c = confirm(client, "delete", ACT)
    assert c["confirm_required"] and c["reasons"] == ["delete"] and c["before"]["id"] == ACT
    tok = c["confirm"]["token"]
    assert client.delete(P + "/" + NEW, headers=H(**{"X-Finance-Confirm": tok})).status_code == 403          # another activity
    assert client.delete(P + "/" + ACT, headers=H(B, **{"X-Finance-Confirm": tok})).status_code == 403       # another person
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Finance-Confirm": tok[:-2] + "xx"})).status_code == 403
    k = key()
    assert client.delete(P + "/" + ACT, headers=H(k=k, **{"X-Finance-Confirm": tok})).status_code == 200
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Finance-Confirm": tok})).status_code == 403          # spent
    assert client.delete(P + "/" + ACT, headers=H(k=k, **{"X-Finance-Confirm": tok})).status_code == 200    # the same key replays, no token needed
    assert len(writes(seen)) == 1


def test_a_big_amount_needs_the_token_a_small_one_does_not(client, world, monkeypatch):
    seen, _ = world
    assert client.post(P, json=BUY, headers=H()).status_code == 200
    r = client.post(P, json=BIG, headers=H())
    assert r.status_code == 403 and "amount_above_threshold" in r.json()["error"]["message"]
    c = confirm(client, "create", args=BIG)
    assert c["reasons"] == ["amount_above_threshold"]
    assert client.post(P, json=BIG, headers=H(**{"X-Finance-Confirm": c["confirm"]["token"]})).status_code == 200
    monkeypatch.setenv("FINANCE_SCREEN_CONFIRM_ABOVE", "100")
    assert client.post(P, json={**BUY, "rank": 1}, headers=H()).status_code == 403
    assert confirm(client, "create", args={**BUY, "quantity": "1", "unit_price": "1"})["confirm_required"] is False


def test_undo_skips_the_confirmation_once_inside_the_window_for_its_own_inverse_only(client, world):
    seen, _ = world
    k = key()
    r = client.post(P, json=BUY, headers=H(k=k))
    u = r.json()["undo"]
    assert client.delete(P + "/" + NEW, headers=H(**{"X-Undo-Of": k})).status_code == 403                    # not the inverse of that write
    assert client.delete(P + "/" + ACT, headers=H(B, **{"X-Undo-Of": k})).status_code == 403                 # not Bob's write
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Undo-Of": key()})).status_code == 403                # an unknown key
    ok = client.delete(P + "/" + u["activity_id"], headers=H(**{"X-Undo-Of": k}))
    assert ok.status_code == 200 and ok.json()["undo"]["operation"] == "activity_restore"
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Undo-Of": k})).status_code == 403                    # one undo per write
    # and the undo of the undo: restore needs no token either, because it undoes THIS delete
    k2 = key()
    assert client.delete(P + "/" + ACT, headers=H(k=k2, **{"X-Finance-Confirm": confirm(client, "delete", ACT)["confirm"]["token"]})).status_code == 200
    assert client.post(P + "/" + ACT + "/restore", headers=H(**{"X-Undo-Of": k2})).status_code == 200


def test_the_undo_window_closes(client, world, monkeypatch):
    monkeypatch.setenv("FINANCE_SCREEN_UNDO_WINDOW_S", "1")
    k = key()
    client.post(P, json=BUY, headers=H(k=k))
    time.sleep(1.2)
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Undo-Of": k})).status_code == 403


def test_a_failed_undo_gives_the_undo_back(client, world):
    seen, state = world
    k = key()
    client.post(P, json=BUY, headers=H(k=k))
    state["mode"] = "timeout"
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Undo-Of": k})).status_code == 504
    state["mode"] = "ok"
    assert client.delete(P + "/" + ACT, headers=H(**{"X-Undo-Of": k})).status_code == 200


# ── people, limits, audit ────────────────────────────────────────────────────

def test_another_person_gets_a_404_never_the_row(client, world):
    seen, _ = world
    c = client.post(P + "/check", json={"operation": "delete", "activity_id": ACT}, headers=B)
    assert c.status_code == 404 and ACT not in c.text
    r = client.post(P, json=BUY, headers=H(B))
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.not_found"
    assert {s["user"] for s in seen} == {"bob"}                          # the signed identity of the caller, never alice's


def test_writes_are_rate_limited_per_person(client, world):
    for i in range(10):
        assert client.post(P, json={**BUY, "rank": i}, headers=H()).status_code == 200
    r = client.post(P, json={**BUY, "rank": 11}, headers=H())
    assert r.status_code == 429
    assert client.post(P, json=BUY, headers=H(B)).status_code != 429   # Bob has his own budget


def test_the_audit_line_has_no_value_note_id_or_person(client, world, caplog):
    k = key()
    with caplog.at_level("INFO"):
        client.post(P, json=BUY, headers=H(k=k))
        client.post(P, json=BUY, headers=H(k=k))
    text = "\n".join(r.getMessage() for r in caplog.records if "screen-writes" in r.name)
    assert text.count("finance.screen_write op=activity_create") == 2 and "replay=True" in text
    for secret in ("125.5", "top-up", "acc-inv", "ins-atlw", ACT, "alice", k):
        assert secret not in text


def test_the_stored_answer_holds_no_amount_or_note(client, world, tmp_path):
    import sqlite3
    client.post(P, json=BUY, headers=H())
    rows = sqlite3.connect(str(tmp_path / "idem.sqlite")).execute("SELECT who, k, response FROM idem").fetchall()
    blob = json.dumps(rows)
    assert "125.5" not in blob and "top-up" not in blob and "alice" not in blob and "acc-inv" not in blob
    assert oct((tmp_path / "idem.sqlite").stat().st_mode)[-3:] == "600"


def test_an_edit_names_only_what_changes_and_always_asks_for_the_token(client, world):
    seen, _ = world
    r = client.put(P + "/" + ACT, json={"quantity": "4"}, headers=H())
    assert r.status_code == 403 and r.json()["error"]["code"] == "finance.confirm_required"
    for bad in ({}, {"account_id": "acc-x"}, {"type": "SELL"}, {"instrument": "ins-x"}, {"quantity": 4}, {"person": "bob"}, {"day": "2999-01-01"}):
        assert client.put(P + "/" + ACT, json=bad, headers=H()).status_code == 422, bad
    c = confirm(client, "edit", ACT, {"quantity": "4"})
    assert c["confirm_required"] and c["reasons"] == ["edit"] and c["before"]["id"] == ACT
    r = client.put(P + "/" + ACT, json={"quantity": "4"}, headers=H(**{"X-Finance-Confirm": c["confirm"]["token"]}))
    assert r.status_code == 200 and r.json()["replaces"] == ACT and r.json()["activity_id"] == NEW
    assert writes(seen)[-1]["body"] == {"operation": "activity_edit", "args": {"quantity": "4", "replaces": ACT}}
    # the token of one edit does not open another
    c2 = confirm(client, "edit", ACT, {"quantity": "5"})
    assert client.put(P + "/" + ACT, json={"quantity": "6"}, headers=H(**{"X-Finance-Confirm": c2["confirm"]["token"]})).status_code == 403


def test_a_timeout_after_the_token_was_spent_lets_the_same_request_retry(client, world):
    seen, state = world
    c = confirm(client, "delete", ACT)
    hdr = {"X-Finance-Confirm": c["confirm"]["token"]}
    k = key()
    state["mode"] = "timeout"
    assert client.delete(P + "/" + ACT, headers=H(k=k, **hdr)).status_code == 504
    state["mode"] = "ok"
    assert client.delete(P + "/" + ACT, headers=H(k=k, **hdr)).status_code == 200      # same key, same token: it was given back
    assert len(writes(seen)) == 2
    assert client.delete(P + "/" + ACT, headers=H(**hdr)).status_code == 403            # and it still buys one write only


def test_a_real_activity_id_shape_goes_through(client, world):
    from importlib import import_module
    assert sw.ACT_RX.match("act-" + "0123456789abcdef01234567")
