# SPDX-License-Identifier: MPL-2.0
"""Mailbox connect: wizard test-before-save, isolation matrix, rate limit,
secrets never in a response or a log. Fake IMAP/SMTP servers, no network."""
import json
import logging

import pytest

from brain_core import _mailfake as mf, mail_check
from conftest import CALLERS
from test_user_connectors import World  # noqa: F401  (same registry double)
from conftest import FAKE_DB, srv

BOB, ALICE, ADMIN = CALLERS["oidc-bob"], CALLERS["oidc-alice"], CALLERS["oidc-alice"]
CHECK = "/v1/users/{u}/services/email/check"
INST = "/v1/users/{u}/services/email/instances/{i}"
SECRET = mf.PASSWORD


@pytest.fixture
def world():
    from test_user_connectors import World as W
    w = W()
    FAKE_DB.handler = w.handler
    from brain_api import services
    services._test_log.clear()
    yield w
    FAKE_DB.handler = None


@pytest.fixture
def fakes(monkeypatch):
    i = mf.FakeIMAP("ok", True)
    s = mf.FakeSMTP("ok", True, cert=i.cert)
    monkeypatch.setenv("MAIL_EXTRA_IMAP_PORTS", str(i.port))
    monkeypatch.setenv("MAIL_EXTRA_SMTP_PORTS", str(s.port))
    orig = mail_check.run
    monkeypatch.setattr(mail_check, "run", lambda r: orig(
        r, resolver=lambda h, p: ["127.0.0.1"], policy=lambda ip: True,
        ssl_context=i.client_ctx(), timeout=3))
    yield i, s
    i.close(); s.close()


def cfg(i, s, **kw):
    c = {"address": mf.USER, "password": SECRET, "provider": "generic", "auth": "app_password",
         "imap_host": mf.HOST, "imap_port": i.port, "smtp_host": mf.HOST, "smtp_port": s.port}
    c.update(kw)
    return c


def test_providers_catalog_needs_a_login_and_has_it_en(client):
    assert client.get("/v1/mail/providers").status_code in (401, 403)
    r = client.get("/v1/mail/providers", headers=BOB)
    assert r.status_code == 200
    ids = {p["id"]: p for p in r.json()["providers"]}
    assert ids["gmail"]["steps"]["it"] and ids["gmail"]["steps"]["en"]
    assert ids["microsoft"]["available"] is False


def test_check_before_save_stores_nothing_and_returns_outcome_only(client, world, fakes):
    i, s = fakes
    r = client.post(CHECK.format(u="bob"), headers=BOB, json={"config": cfg(i, s)})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and set(r.json()) <= {"ok", "reason", "imap", "smtp", "hint"}
    assert world.services == {}
    assert SECRET not in r.text
    assert not ({"SELECT", "LIST", "FETCH"} & set(i.commands))


def test_check_wrong_password_gives_a_code_not_server_text(client, world, fakes):
    i, s = fakes
    r = client.post(CHECK.format(u="bob"), headers=BOB, json={"config": cfg(i, s, password="nope-nope-nope")})
    assert r.status_code == 200 and r.json()["hint"] == "rejected" and r.json()["ok"] is False
    assert "Invalid credentials" not in r.text and "nope-nope-nope" not in r.text


def test_isolation_matrix(client, world, fakes):
    i, s = fakes
    world.services[("alice", "email:work")] = cfg(i, s)
    srv.registry(force=True)
    # bob (a member) cannot see, use, test or draft-check alice's mailbox
    assert client.get(INST.format(u="alice", i="work").rsplit("/", 1)[0], headers=BOB).status_code == 403
    assert client.post(INST.format(u="alice", i="work") + "/test", headers=BOB).status_code == 403
    assert client.post(CHECK.format(u="alice"), headers=BOB, json={"config": cfg(i, s)}).status_code == 403
    assert client.delete(INST.format(u="alice", i="work"), headers=BOB).status_code == 403
    assert i.commands == []                                  # nothing ever connected


def test_admin_sees_redacted_address_owner_sees_it(client, world, fakes):
    i, s = fakes
    world.services[("bob", "email:work")] = cfg(i, s)
    srv.registry(force=True)
    own = client.get("/v1/users/bob/services", headers=BOB).json()["services"]["email"]["instances"]["work"]["config"]
    assert own["address"] == mf.USER and own["password"] == "…"
    adm = client.get("/v1/users/bob/services", headers=ADMIN)
    c = adm.json()["services"]["email"]["instances"]["work"]["config"]
    assert c["address"] == "u…@…" and "login" not in c
    assert mf.USER not in adm.text and SECRET not in adm.text
    # admin cannot run a login with bob's credentials, not even through the draft route
    assert client.post(INST.format(u="bob", i="work") + "/test", headers=ADMIN).status_code == 403
    assert client.post(CHECK.format(u="bob"), headers=ADMIN, json={"config": cfg(i, s)}).status_code == 403
    assert i.commands == []


def test_saved_test_records_status_and_patch_cannot_forge_it(client, world, fakes):
    i, s = fakes
    assert client.patch(INST.format(u="bob", i="work"), headers=BOB, json={"config": cfg(i, s)}).status_code == 200
    r = client.post(INST.format(u="bob", i="work") + "/test", headers=BOB)
    assert r.json()["ok"] is True
    row = world.services[("bob", "email:work")]
    assert row["last_test_ok"] == "true" and row["last_test_reason"] == "ok"
    v = client.get("/v1/users/bob/services", headers=BOB).json()["services"]["email"]["instances"]["work"]["config"]
    assert v["last_test_ok"] == "true"
    assert client.patch(INST.format(u="bob", i="work"), headers=BOB,
                        json={"config": {"last_test_ok": "true"}}).status_code == 422


def test_rate_limit_on_both_test_routes(client, world, fakes):
    i, s = fakes
    client.patch(INST.format(u="bob", i="work"), headers=BOB, json={"config": cfg(i, s)})
    codes = []
    for n in range(10):
        route = (CHECK.format(u="bob"), {"config": cfg(i, s)}) if n % 2 else (INST.format(u="bob", i="work") + "/test", {})
        codes.append(client.post(route[0], headers=BOB, json=route[1]).status_code)
    assert codes[:8] == [200] * 8 and codes[8:] == [429, 429]
    r = client.post(CHECK.format(u="bob"), headers=BOB, json={"config": cfg(i, s)})
    assert r.headers["x-error-code"] == "mail.rate_limited" and "retry-after" in r.headers
    # another person is not throttled by bob's attempts
    assert client.post(CHECK.format(u="alice"), headers=ALICE, json={"config": cfg(i, s)}).status_code == 200


def test_validation_error_never_echoes_the_secret(client, world):
    for body in ({"config": SECRET}, {"config": {"password": SECRET, "bogus": 1}},
                 {"config": {"password": SECRET, "imap_port": 22}}, [SECRET]):
        r = client.post(CHECK.format(u="bob"), headers=BOB, json=body)
        assert r.status_code == 422 and SECRET not in r.text, body
    r = client.post(CHECK.format(u="bob"), headers={**BOB, "content-type": "application/json"},
                    content="{" + SECRET)
    assert r.status_code == 422 and SECRET not in r.text
    # the instance PATCH path: pydantic would echo the input; the stored row must not leak either
    r = client.patch(INST.format(u="bob", i="x"), headers=BOB, json={"config": {"address": "nope", "password": SECRET}})
    assert r.status_code == 422 and SECRET not in r.text


def test_ssrf_through_the_api(client, world, monkeypatch):
    """Production resolver and policy (no test double): local and private targets are refused when the mailbox is
    SAVED or tested (one text for every refusal), and no connection is made."""
    i, s = mf.FakeIMAP("ok", True), mf.FakeSMTP("ok", True)
    monkeypatch.setenv("MAIL_EXTRA_IMAP_PORTS", str(i.port))
    monkeypatch.setenv("MAIL_EXTRA_SMTP_PORTS", str(s.port))
    for host in ("localhost", "127.0.0.1", "10.1.2.3", "169.254.169.254"):
        r = client.post(CHECK.format(u="bob"), headers=BOB,
                        json={"config": cfg(i, s, imap_host=host, smtp_host=host)})
        assert r.status_code == 422 and r.text.count("nome host non ammesso") >= 1, host
        r = client.patch(INST.format(u="bob", i="work"), headers=BOB,
                         json={"config": cfg(i, s, imap_host=host, smtp_host=host)})
        assert r.status_code == 422 and "nome host non ammesso" in r.text, host           # saving is refused too
    assert i.commands == [] and s.commands == []
    i.close(); s.close()


def test_the_test_button_still_blocks_a_host_that_turned_private_after_the_save(monkeypatch):
    """The second line of defence: `mail_check.run` pins and re-checks at connect time, whatever was saved."""
    from brain_core import mail_check
    r = {"address": "a@example.com", "login": "a@example.com", "password": "x", "auth": "app_password",
         "imap_host": "mail.example", "imap_port": 993, "imap_security": "tls",
         "smtp_host": "mail.example", "smtp_port": 465, "smtp_security": "tls"}
    out = mail_check.run(r, resolver=lambda h, p: ["10.1.2.3"])
    assert out["ok"] is False and out["reason"] == "blocked"


def test_nothing_secret_in_logs(client, world, fakes, caplog):
    i, s = fakes
    caplog.set_level(logging.DEBUG)
    client.post(CHECK.format(u="bob"), headers=BOB, json={"config": cfg(i, s)})
    client.post(CHECK.format(u="bob"), headers=BOB, json={"config": cfg(i, s, password="other-pass-0000")})
    client.patch(INST.format(u="bob", i="work"), headers=BOB, json={"config": cfg(i, s)})
    assert SECRET not in caplog.text and "other-pass-0000" not in caplog.text
    assert all(SECRET not in json.dumps(r["detail"]) for r in getattr(world, "audit", []))


# ── SPEC 311.1: nobody but the owner creates, edits, replaces the secret of or tests a mailbox ──────

@pytest.fixture
def audit(monkeypatch):
    from brain_api import services
    rows = []
    monkeypatch.setattr(services, "_audit", lambda act, target, action, **d: rows.append(
        (act.user_id, target, action)) if act.user_id != target else None)
    return rows


def _writes(i, s, u):
    """Every route that would create, edit, replace the secret of or test u's mailbox."""
    c = {"config": cfg(i, s)}
    return [
        ("patch", INST.format(u=u, i="work"), c),
        ("patch", INST.format(u=u, i="work"), {"config": {"label": "renamed"}}),
        ("patch", INST.format(u=u, i="work"), {"config": {"password": "another-app-password"}}),
        ("post", INST.format(u=u, i="work") + "/test", {}),
        ("post", CHECK.format(u=u), c),
        ("put", "/v1/users/%s/services/email" % u, c),
        ("patch", "/v1/users/%s/services/email" % u, c),
        ("put", "/v1/users/%s/services/email:work" % u, c),
        ("patch", "/v1/users/%s/services/email:work" % u, c),
        ("put", "/v1/users/%s/services/email:work" % u, {"config": {}}),
        ("post", "/v1/users/%s/services/email/test" % u, {}),
        ("post", "/v1/users/%s/services/email:work/test" % u, {}),
    ]


@pytest.mark.parametrize("who", ["oidc-alice", "admin-token", "service-all", "bob-token", "personal-all"])
@pytest.mark.parametrize("target", ["bob", "alice"])
def test_no_role_but_the_owner_writes_or_tests_a_mailbox(client, world, fakes, audit, who, target):
    """Admin on another person, service/admin token on a person who is not the primary, an MCP token on
    anybody: all refused, the stored rows unchanged, nothing audited as an update, nothing ever connected.
    The owner's own session is the next test."""
    i, s = fakes
    srv.registry(force=True)
    primary = srv.registry()["primary"]
    who_is = {"oidc-alice": "alice", "admin-token": primary, "service-all": primary, "bob-token": "bob",
              "personal-all": primary}[who]
    mcp = who in ("bob-token", "personal-all")
    if who_is == target and not mcp:
        pytest.skip("this is the owner")
    world.services[("bob", "email:work")] = cfg(i, s)
    world.services[("alice", "email:work")] = cfg(i, s)
    srv.registry(force=True)
    before = repr(sorted(world.services.items()))
    for method, url, body in _writes(i, s, target):
        r = getattr(client, method)(url, headers=CALLERS[who], json=body)
        assert r.status_code == 403, (who, target, method, url, r.status_code)
        if who in ("oidc-alice", "admin-token") or (mcp and who_is == target):
            assert r.headers.get("x-error-code") == "mail.owner_only", (who, target, url)
            assert "ask them to open Settings" in r.json()["detail"]
        assert SECRET not in r.text
    assert repr(sorted(world.services.items())) == before
    assert i.commands == []
    assert [a for a in audit if a[2] in ("instance.update", "service.update", "service.replace")] == []


def test_the_primary_through_the_lan_dashboard_token_still_connects_his_own(client, world, fakes):
    """Port 8769 has no login: the dashboard reaches eri-brain-api as the primary person with the admin token."""
    i, s = fakes
    primary = srv.registry(force=True)["primary"]
    r = client.patch(INST.format(u=primary, i="work"), headers=CALLERS["admin-token"], json={"config": cfg(i, s)})
    assert r.status_code == 200, r.text


def test_admin_on_a_member_always_gets_the_plain_403(client, world, fakes):
    i, s = fakes
    world.services[("bob", "email:work")] = cfg(i, s)
    srv.registry(force=True)
    for method, url, body in _writes(i, s, "bob"):
        r = getattr(client, method)(url, headers=ADMIN, json=body)
        assert r.status_code == 403 and r.headers["x-error-code"] == "mail.owner_only", (method, url)
        assert "ask them to open Settings" in r.json()["detail"]


def test_owner_still_connects_her_own(client, world, fakes):
    """The admin (alice) on HER OWN mailbox, and a member (bob) on his: create, edit, test all work."""
    i, s = fakes
    for h, u in ((ALICE, "alice"), (BOB, "bob")):
        assert client.post(CHECK.format(u=u), headers=h, json={"config": cfg(i, s)}).status_code == 200
        assert client.patch(INST.format(u=u, i="work"), headers=h, json={"config": cfg(i, s)}).status_code == 200
        assert client.patch(INST.format(u=u, i="work"), headers=h, json={"config": {"label": "x"}}).status_code == 200
        assert client.post(INST.format(u=u, i="work") + "/test", headers=h).json()["ok"] is True
        # the one-row routes never write a mailbox, not even for its owner
        r = client.patch("/v1/users/%s/services/email:work" % u, headers=h, json={"config": cfg(i, s)})
        assert r.status_code == 422 and r.headers["x-error-code"] == "connector.use_instances"
    assert ("bob", "email:work") in world.services and ("alice", "email:work") in world.services


def test_admin_overview_is_an_allowlist_without_address_or_servers(client, world, fakes):
    i, s = fakes
    world.services[("bob", "email:work")] = {**cfg(i, s), "label": "Work", "provider": "gmail",
                                             "last_test_ok": "true", "last_test_at": "1", "last_test_reason": "ok",
                                             "display_name": "Bobby", "login": "bob-login", "default": "true",
                                             "sent_folder": "Sent"}
    srv.registry(force=True)
    r = client.get("/v1/users/bob/services", headers=ADMIN)
    c = r.json()["services"]["email"]["instances"]["work"]["config"]
    assert set(c) <= {"label", "provider", "last_test_at", "last_test_ok", "last_test_reason", "address"}
    assert c["label"] == "Work" and c["last_test_ok"] == "true" and c["address"] == "u…@…"
    for leak in (mf.USER, SECRET, "Bobby", "bob-login", mf.HOST):
        assert leak not in r.text
    assert client.get("/v1/users/bob/services/email/instances", headers=ADMIN).status_code == 200


def test_admin_can_remove_a_members_mailbox_with_an_audit_row(client, world, fakes, audit):
    i, s = fakes
    world.services[("bob", "email:work")] = cfg(i, s)
    srv.registry(force=True)
    # a member cannot remove somebody else's; the admin can, and it is audited
    assert client.delete(INST.format(u="alice", i="work"), headers=BOB).status_code == 403
    assert client.delete(INST.format(u="bob", i="work"), headers=ADMIN).status_code == 200
    assert ("bob", "email:work") not in world.services
    assert ("alice", "bob", "instance.delete") in audit
