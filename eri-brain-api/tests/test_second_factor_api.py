# SPDX-License-Identifier: MPL-2.0
"""The ERI-held second factor over HTTP: enrolment, step-up, policy, enforcement at token creation, the sign-in gate."""
import time

import pytest

from brain_api import second_factor as S
from brain_core import connector_crypto as cc
from brain_core.auth import admin_gate
from brain_core.auth import second_factor as core
from conftest import CALLERS, FAKE_DB

BOB = CALLERS["oidc-bob"]
ALICE = CALLERS["oidc-alice"]      # the administrator of the test registry


class MemStore:
    def __init__(self):
        self.rows, self.pol = {}, {}

    def get(self, u):
        return dict(self.rows.get(u, {}))

    def put(self, u, st):
        self.rows[u] = dict(st)

    def drop(self, u):
        self.rows.pop(u, None)

    def get_policy(self):
        return dict(self.pol)

    def put_policy(self, p):
        self.pol = dict(p)


@pytest.fixture(autouse=True)
def mem(monkeypatch):
    m = MemStore()
    S.set_store(m)
    monkeypatch.setenv("CONNECTOR_KEY", cc.new_key_line("t1"))
    for k in ("ERI_REQUIRE_2FA", "ERI_2FA_ENFORCE", "ERI_TOKEN_REAUTH"):
        monkeypatch.delenv(k, raising=False)
    yield m
    S.set_store(S.PgStore())


def _enrol(client, who):
    r = client.post("/v1/auth/2fa/enrol/start", headers=who)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    secret = core.base64.b32decode(r.json()["secret"] + "=" * (-len(r.json()["secret"]) % 8))
    assert r.json()["otpauth_uri"].startswith("otpauth://totp/")
    return secret


def _confirm(client, who, secret, now=None):
    r = client.post("/v1/auth/2fa/enrol/confirm", headers=who, json={"code": core.totp(secret, time.time() if now is None else now)})
    assert r.status_code == 200, r.text
    return r.json()["recovery_codes"]


def test_default_is_off_and_nothing_is_required(client):
    assert client.get("/v1/auth/2fa", headers=BOB).json()["required"] is False
    assert client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "plain-off"}).status_code == 200


def test_enrolment_roundtrip_and_secret_is_sealed_at_rest(client, mem):
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)
    assert len(codes) == 10
    st = mem.rows["bob"]
    assert st["confirmed"] and st["totp_secret_sealed"].startswith(cc.PREFIX)
    assert core.b32(secret) not in str(st) and not any(c.replace("-", "") in str(st) for c in codes)
    assert client.get("/v1/auth/2fa", headers=BOB).json()["recovery_left"] == 10
    assert client.post("/v1/auth/2fa/enrol/start", headers=BOB).status_code == 409


def test_wrong_confirmation_code_is_refused(client):
    _enrol(client, BOB)
    r = client.post("/v1/auth/2fa/enrol/confirm", headers=BOB, json={"code": "000000"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "2fa.bad_code"


def test_enrolment_needs_a_key(client, monkeypatch):
    monkeypatch.delenv("CONNECTOR_KEY", raising=False)
    monkeypatch.delenv("CONNECTOR_KEY_FILE", raising=False)
    r = client.post("/v1/auth/2fa/enrol/start", headers=BOB)
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "2fa.no_key"


def test_verify_replay_recovery_and_lockout(client, mem, monkeypatch):
    # A fixed clock, in the middle of a 30 s step: with the wall clock, a step boundary between the confirmation and the "replay"
    # made the second code a NEW counter (accepted, 200 instead of 403) - a flake of about one run in a few hundred.
    now = float(1_790_000_000 - 1_790_000_000 % core.STEP + core.STEP // 2)
    monkeypatch.setattr(S, "_now", lambda: now)
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret, now)
    # the confirming code was used: the same code again is a replay
    r = client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": core.totp(secret, now)})
    assert r.status_code == 403
    r = client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": codes[0]})
    assert r.status_code == 200 and r.json()["valid_for_s"] == 300
    assert client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": codes[0]}).status_code == 403   # single use
    last = None
    for _ in range(8):
        last = client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": "111111"})
    assert last.status_code == 429 and last.headers["X-Error-Code"] == "2fa.locked" and "Retry-After" in last.headers
    assert client.get("/v1/auth/2fa", headers=BOB).json()["locked"] is True


def _policy_on(client, mode="all", grace=0):
    # alice (admin) enrols and verifies first: the policy cannot lock the acting administrator out
    sec = _enrol(client, ALICE)
    codes = _confirm(client, ALICE, sec)
    r = client.put("/v1/admin/auth/2fa-policy", headers=ALICE, json={"mode": mode, "grace_days": grace})
    assert r.status_code == 200, r.text
    return sec, codes


def test_policy_refused_if_admin_does_not_satisfy_it(client):
    r = client.put("/v1/admin/auth/2fa-policy", headers=ALICE, json={"mode": "all"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "2fa.admin_must_satisfy"
    assert client.put("/v1/admin/auth/2fa-policy", headers=BOB, json={"mode": "all"}).status_code == 403


def test_enforcement_blocks_token_creation_until_enrolled_and_verified(client):
    _policy_on(client)
    r = client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "t-bob-1"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "2fa.enrol_required"
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)                    # confirmation counts as a fresh verification
    assert client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "t-bob-2"}).status_code == 200
    S._store.rows["bob"]["last_verified_at"] = time.time() - 4000
    r = client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "t-bob-3"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "2fa.code_required"
    assert client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": codes[1]}).status_code == 200
    assert client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "t-bob-4"}).status_code == 200


def test_admins_mode_does_not_touch_members(client):
    _policy_on(client, mode="admins")
    assert client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "member-free"}).status_code == 200


def test_grace_period_allows_but_does_not_lock(client):
    _policy_on(client, mode="all", grace=7)
    assert client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "in-grace"}).status_code == 200


def test_idp_strong_amr_header_satisfies_without_asking(client, monkeypatch):
    monkeypatch.setenv("ERI_TRUST_AUTH_TIME_HEADER", "1")
    _policy_on(client)
    h = {**BOB, "X-Forwarded-Amr": "pwd,hwk", "X-Forwarded-Auth-Time": str(int(time.time()))}
    assert client.post("/v1/mcp-tokens/", headers=h, json={"name": "idp-ok"}).status_code == 200
    weak = {**BOB, "X-Forwarded-Amr": "pwd"}
    assert client.post("/v1/mcp-tokens/", headers=weak, json={"name": "idp-weak"}).status_code == 403
    stale = {**BOB, "X-Forwarded-Amr": "hwk", "X-Forwarded-Auth-Time": str(int(time.time()) - 100000)}
    assert client.post("/v1/mcp-tokens/", headers=stale, json={"name": "idp-stale"}).status_code == 403


def test_break_glass_env_forces_off(client, monkeypatch):
    _policy_on(client)
    monkeypatch.setenv("ERI_2FA_ENFORCE", "0")
    assert S.policy()["mode"] == "off"
    assert client.post("/v1/mcp-tokens/", headers=BOB, json={"name": "bg-ok"}).status_code == 200


def test_admin_secret_is_not_fresh_while_policy_is_on(client):
    _policy_on(client)
    assert admin_gate.counts_as_fresh() is False
    # wide token with the admin secret: refused as not fresh under enforcement
    monkeypatch_env = {"ERI_TOKEN_REAUTH": "enforce"}
    import os
    os.environ.update(monkeypatch_env)
    try:
        r = client.post("/v1/mcp-tokens/", headers=CALLERS["admin-token"], json={"name": "wide-admin", "user_scope": "all"})
        assert r.status_code == 403
    finally:
        os.environ.pop("ERI_TOKEN_REAUTH")


def test_disable_by_person_and_by_admin(client, mem):
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)
    assert client.post("/v1/auth/2fa/disable", headers=BOB, json={"code": codes[0]}).status_code == 200
    assert "bob" not in mem.rows
    _enrol(client, BOB)
    r = client.post("/v1/admin/auth/2fa/bob/disable", headers=ALICE)
    assert r.status_code == 200 and "bob" not in mem.rows
    assert client.post("/v1/admin/auth/2fa/bob/disable", headers=BOB).status_code == 403


def test_a_required_person_cannot_disable_it(client):
    _policy_on(client)
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)
    r = client.post("/v1/auth/2fa/disable", headers=BOB, json={"code": codes[0]})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "2fa.required"


def test_regenerate_recovery_codes(client):
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)
    r = client.post("/v1/auth/2fa/recovery/regenerate", headers=BOB, json={"code": codes[0]})
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10
    assert client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": codes[1]}).status_code == 403   # old set is gone


def test_internal_gate_for_signin(client):
    svc = CALLERS["service-all"]
    r = client.post("/v1/internal/2fa/gate", headers=svc, json={"user_id": "bob"})
    assert r.json() == {"allowed": True, "reason": "not_required", "enrolled": False}
    _policy_on(client)
    r = client.post("/v1/internal/2fa/gate", headers=svc, json={"user_id": "bob"}).json()
    assert r["allowed"] is False and r["reason"] == "enrol_required"
    assert client.post("/v1/internal/2fa/gate", headers=svc, json={"user_id": "bob", "idp_strong": True}).json()["allowed"] is True
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)
    r = client.post("/v1/internal/2fa/gate", headers=svc, json={"user_id": "bob"}).json()
    assert r["reason"] == "code_required"
    r = client.post("/v1/internal/2fa/gate", headers=svc, json={"user_id": "bob", "code": codes[2]}).json()
    assert r["allowed"] is True and r["reason"] == "code"
    assert client.post("/v1/internal/2fa/gate", headers=CALLERS["no-token"], json={"user_id": "bob"}).status_code in (401, 403)


def test_nothing_secret_in_logs_or_audit(client, caplog, mem):
    caplog.set_level("DEBUG")
    secret = _enrol(client, BOB)
    codes = _confirm(client, BOB, secret)
    client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": "000000"})
    client.post("/v1/auth/2fa/verify", headers=BOB, json={"code": codes[0]})
    blob = caplog.text + " ".join(str(p) for _s, p in FAKE_DB.executed if p and any("brain_admin_audit" in x for x in [_s]))
    assert core.b32(secret) not in blob and codes[0] not in blob and "otpauth" not in blob


def test_host_breakglass_disables_and_audits(client, mem, capsys):
    from brain_api import admin_cli
    secret = _enrol(client, BOB)
    _confirm(client, BOB, secret)
    assert admin_cli._run(["2fa-status", "bob"]) == 0 and "enrolled=True" in capsys.readouterr().out
    assert admin_cli._run(["2fa-disable", "bob"]) == 0 and "bob" not in mem.rows
    assert admin_cli._run(["2fa-disable", "bob"]) == 0                      # idempotent
    assert admin_cli._run(["nope"]) == 2
    assert any("brain_admin_audit" in " ".join(s.split()) for s, _p in FAKE_DB.executed)


def test_idp_headers_are_not_believed_by_default(client, monkeypatch):
    monkeypatch.delenv("ERI_TRUST_AUTH_TIME_HEADER", raising=False)
    _policy_on(client)
    h = {**BOB, "X-Forwarded-Amr": "pwd,hwk", "X-Forwarded-Auth-Time": str(int(time.time()))}
    assert client.post("/v1/mcp-tokens/", headers=h, json={"name": "idp-forged"}).status_code == 403
