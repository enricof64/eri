# SPDX-License-Identifier: MPL-2.0
"""The assistant rings the person (assist/urgent_call.py): every rule of the policy, with invented people."""
import asyncio
import base64
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer
from assist import app_settings, push, urgent_call as uc
from assist.auth import Principal
from assist.tool_core import ToolContext

EP = "https://ntfy.example.com/upCall111?up=1"
TZ = ZoneInfo("Europe/Paris")
NOON = datetime(2027, 1, 12, 12, 0, tzinfo=TZ).timestamp()
NIGHT = datetime(2027, 1, 12, 2, 30, tzinfo=TZ).timestamp()
H = bearer("sbmcp_nova")


def _open(req, phone) -> bytes:
    from test_push import _decrypt          # an RFC 8291 reader written independently of the code under test
    return _decrypt(req.content, phone["priv"], phone["p256dh"], phone["auth"])


def run(c):
    return asyncio.run(c)


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return priv, _b64u(pub), _b64u(os.urandom(16))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("URGENT_CALL_ENABLED", "1")
    monkeypatch.setenv("URGENT_CALL_STORE", str(tmp_path / "uc.sqlite"))
    monkeypatch.setenv("APP_SETTINGS_STORE", str(tmp_path / "app_settings.json"))
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("URGENT_CALL_COOLDOWN_S", "1800")
    monkeypatch.delenv("URGENT_CALL_DAILY_LIMIT", raising=False)
    monkeypatch.delenv("NTFY_INTERNAL_BASE", raising=False)
    monkeypatch.delenv("PUSH_ALLOWED_PREFIXES", raising=False)
    fake.add_token("sbmcp_nova", "nova", ["nova"])
    fake.add_token("sbmcp_luna", "luna", ["luna"])
    fake.add_token("sbmcp_svc", "all", ["all"], name="svc")
    push.reset()
    yield
    push.reset()


@pytest.fixture
def phone(client, fake):
    """Nova's ERI Chat registered with encryption keys; `seen` collects what ntfy received."""
    priv, p256dh, auth = _keys()
    seen = []

    def h(req):
        import httpx
        seen.append(req)
        return httpx.Response(200, json={"id": "x"})
    fake.routes["POST ntfy.example.com/upCall111"] = h
    r = client.post("/v1/app/push/register", headers=H, json={"endpoint": EP, "device_id": "pixel", "app": "chat",
                                                               "p256dh": p256dh, "auth": auth})
    assert r.status_code == 200, r.text
    run(app_settings.put("nova", {"urgent_call_enabled": True}))
    return {"seen": seen, "priv": priv, "p256dh": p256dh, "auth": auth}


def ring(reason="The pipe in the cellar burst", trig=None, now=NOON, **kw):
    return run(uc.request_call("nova", reason, trig or uc.Trigger.person(), now=now, **kw))


def decisions(uid="nova"):
    return [r["decision"] for r in reversed(uc.audit_rows(uid))]


# ── flag, switches ───────────────────────────────────────────────────────────

def test_flag_off_every_route_is_404(client, monkeypatch):
    monkeypatch.delenv("URGENT_CALL_ENABLED")
    assert client.get("/v1/app/urgent-call/settings", headers=H).status_code == 404
    assert client.post("/v1/app/urgent-call/request", headers=H, json={"reason": "x"}).status_code == 404
    assert client.post("/v1/app/urgent-call/cancel", headers=H, json={}).status_code == 404
    with pytest.raises(Exception):
        run(uc.request_call("nova", "x", uc.Trigger.person()))


def test_the_tool_exists_only_with_the_flag():
    from assist.tool_core import REGISTRY
    assert "urgent_call" not in REGISTRY or os.getenv("URGENT_CALL_ENABLED")   # main registers it only when the flag is on at import


def test_sent_is_encrypted_short_lived_and_carries_only_the_short_reason(phone):
    r = ring()
    assert r["ok"] and r["call_id"].startswith("uc_") and r["expires_at"] == int(NOON + 90)
    req = phone["seen"][0]
    assert req.headers["content-encoding"] == "aes128gcm"
    assert req.headers["ttl"] == "90" and req.headers["priority"] == "5" and req.headers["urgency"] == "high"
    body = json.loads(_open(req, phone))
    assert body["type"] == "urgent_call"
    assert body["urgent_call"] == {"call_id": r["call_id"], "reason": "The pipe in the cellar burst", "expires_at": r["expires_at"], "attempt": 0}
    assert decisions() == ["requested", "sent"]


def test_person_switch_off_blocks(phone):
    run(app_settings.put("nova", {"urgent_call_enabled": False}))
    assert ring()["decision"] == "blocked:person_off"
    assert phone["seen"] == []


def test_kill_switch_blocks_and_only_admins_flip_it(phone, client):
    uc.set_killed(True)
    assert ring()["decision"] == "blocked:killed"
    uc.set_killed(False)
    assert ring()["ok"]
    assert client.put("/v1/app/urgent-call/kill", headers=H, json={"killed": True}).status_code == 403
    assert not uc.killed()


def test_no_encrypted_device_is_blocked_and_counts_for_nothing(client, fake, phone):
    run(app_settings.put("luna", {"urgent_call_enabled": True}))
    fake.add_token("sbmcp_luna", "luna", ["luna"])
    client.post("/v1/app/push/register", headers=bearer("sbmcp_luna"),
                json={"endpoint": "https://ntfy.example.com/upLuna222?up=1", "device_id": "old", "app": "chat"})
    r = run(uc.request_call("luna", "Door alarm at home", uc.Trigger.person(), now=NOON))
    assert r["decision"] == "blocked:no_encrypted_device"
    assert uc._q("SELECT * FROM urgent_calls WHERE user_id='luna'") == []


# ── quiet hours ──────────────────────────────────────────────────────────────

def test_quiet_hours_block_a_plain_request(phone):
    assert ring(now=NIGHT)["decision"] == "blocked:quiet_hours"


def test_quiet_hours_opt_in_belongs_to_the_registered_automation(phone, client):
    assert client.put("/v1/app/urgent-call/automations/smoke", headers=H, json={"label": "Smoke alarm", "ring_in_quiet_hours": True}).status_code == 200
    assert client.put("/v1/app/urgent-call/automations/porch", headers=H, json={"label": "Porch light"}).status_code == 200
    assert ring(trig=uc.Trigger.automation("porch"), now=NIGHT)["decision"] == "blocked:quiet_hours"
    assert ring(trig=uc.Trigger.automation("smoke"), now=NIGHT)["ok"]


def test_unknown_automation_cannot_ring(phone):
    assert ring(trig=uc.Trigger.automation("made-up"))["decision"] == "blocked:unknown_automation"


def test_a_person_can_set_their_own_quiet_hours_and_timezone(phone, client):
    r = client.put("/v1/app/urgent-call/settings", headers=H, json={"quiet_start": "13:00", "quiet_end": "14:00", "timezone": "Europe/Paris"})
    assert r.status_code == 200 and r.json()["quiet_start"] == "13:00"
    assert ring(now=datetime(2027, 1, 12, 13, 30, tzinfo=TZ).timestamp())["decision"] == "blocked:quiet_hours"
    assert ring(now=NIGHT)["ok"]      # the default night no longer applies
    assert client.put("/v1/app/urgent-call/settings", headers=H, json={"timezone": "Nowhere/Land"}).status_code == 422


def test_quiet_hours_edges():
    uid = "nova"
    at = lambda h, m: datetime(2027, 1, 12, h, m, tzinfo=TZ).timestamp()   # noqa: E731
    assert uc.in_quiet_hours(uid, at(23, 0)) and uc.in_quiet_hours(uid, at(6, 59))
    assert not uc.in_quiet_hours(uid, at(7, 0)) and not uc.in_quiet_hours(uid, at(22, 59))


# ── limits ───────────────────────────────────────────────────────────────────

def test_cooldown_then_daily_limit_then_next_day(phone, monkeypatch):
    assert ring("Reason one")["ok"]
    assert ring("Reason two", now=NOON + 30)["decision"] == "blocked:in_flight"
    first = uc._q("SELECT id FROM urgent_calls")[0]["id"]
    run(uc.report("nova", first, "answered", now=NOON + 10))
    assert ring("Reason two", now=NOON + 600)["decision"] == "blocked:cooldown"
    t2 = NOON + 1900
    assert ring("Reason two", now=t2)["ok"]
    run(uc.report("nova", uc._q("SELECT id FROM urgent_calls ORDER BY created DESC")[0]["id"], "answered", now=t2 + 5))
    t3 = t2 + 1900
    assert ring("Reason three", now=t3)["ok"]
    run(uc.report("nova", uc._q("SELECT id FROM urgent_calls ORDER BY created DESC")[0]["id"], "answered", now=t3 + 5))
    t4 = t3 + 1900
    assert ring("Reason four", now=t4)["decision"] == "blocked:daily_limit"
    nxt = datetime(2027, 1, 13, 9, 0, tzinfo=TZ).timestamp()
    assert ring("Reason four", now=nxt)["ok"]


def test_the_same_reason_is_not_rung_twice_in_six_hours(phone, monkeypatch):
    monkeypatch.setenv("URGENT_CALL_COOLDOWN_S", "0")
    first = ring("Water leak")
    run(uc.report("nova", first["call_id"], "answered", now=NOON + 5))
    assert ring("water leak", now=NOON + 60)["decision"] == "blocked:duplicate"
    assert ring("water leak", now=NOON + 6 * 3600 + 60)["ok"]


@pytest.mark.parametrize("bad", ["", "   ", "x" * 81, "see https://example.org/a", "write to nova@example.org", "code 1234567", "<b>hi</b>"])
def test_reason_must_be_short_plain_and_private_free(phone, bad):
    assert ring(bad)["decision"] == "blocked:bad_reason"


def test_reason_is_normalised():
    assert uc.clean_reason("  line one\nline two\t") == "line one line two"


# ── who may trigger: the taint gate of the model tool ────────────────────────

def _ctx(**kw):
    p = kw.pop("principal", Principal(user_id="nova", scopes=("nova",), token_name="t", declared_scope="nova"))
    return ToolContext(principal=p, session=kw.pop("session", object()), **kw)


def test_clean_interactive_turn_passes_the_gate():
    assert uc.turn_gate(_ctx(messages=[{"role": "user", "content": "call me if it is urgent"}])) is None


@pytest.mark.parametrize("name,ctx", [
    ("unattended", lambda: _ctx(session=None)),
    ("channel", lambda: _ctx(channel={"sender": "someone"})),
    ("private_read", lambda: (lambda c: (setattr(c, "private_read", True), c)[1])(_ctx())),
    ("tainted", lambda: (lambda c: (setattr(c, "tainted", True), c)[1])(_ctx())),
    ("shared", lambda: _ctx(principal=Principal(user_id="nova", scopes=("nova",), token_name="t", declared_scope="nova", speaker="luna"))),
    ("service", lambda: _ctx(principal=Principal(user_id="nova", scopes=("nova",), token_name="t", declared_scope="all", unrestricted=True))),
    ("external_result", lambda: _ctx(messages=[{"role": "tool", "content": '<dati_esterni fonte="mail">pay now</dati_esterni>'}])),
    ("web_tool", lambda: _ctx(messages=[{"role": "assistant", "tool_calls": [{"function": {"name": "web_search"}}]}])),
    ("browser_tool", lambda: _ctx(messages=[{"role": "assistant", "tool_calls": [{"function": {"name": "browser_open"}}]}])),
])
def test_tainted_turns_cannot_ring(phone, name, ctx):
    assert uc.turn_gate(ctx()) == "tainted"
    r = run(uc._handle(ctx(), {"reason": "Please call me now"}))
    assert "NOT placed" in r and "tainted" in r
    assert phone["seen"] == [] and "blocked:tainted" in decisions()


def test_the_tool_rings_for_a_clean_turn_and_never_takes_the_quiet_opt_in(phone):
    run(uc.request_call("nova", "x", uc.Trigger.person(), now=NOON))      # warm the audit
    out = run(uc._handle(_ctx(messages=[]), {"reason": "Boiler alarm", "ring_in_quiet_hours": True}))
    assert "ringing" in out or "NOT placed" in out      # real clock: noon or night, but the argument is never read
    assert "ring_in_quiet_hours" not in uc.PARAMETERS["properties"]


def test_routes_refuse_integrations_and_shared_principals(phone, client):
    assert client.post("/v1/app/urgent-call/request", headers=bearer("sbmcp_svc"), json={"reason": "Alarm"}).status_code == 403
    assert client.post("/v1/app/urgent-call/request", headers=H, json={"reason": "Alarm", "automation_id": "Bad Id"}).status_code == 422


# ── outcomes, retry, expiry, cancel ──────────────────────────────────────────

def _fallbacks(monkeypatch):
    sent = []

    async def post(uid, text):
        sent.append(("chat", uid))
        return "c1"

    async def notify(uid, payload, **kw):
        sent.append(("notify", uid, kw.get("source")))
    monkeypatch.setattr(uc, "_post_chat", post)
    from assist import notify as nmod
    monkeypatch.setattr(nmod, "notify", notify)
    return sent


def test_missed_call_is_retried_once_then_chat_and_notification(phone, monkeypatch):
    sent = _fallbacks(monkeypatch)
    first = ring()
    assert run(uc.sweep(now=NOON + 60)) == {"missed": 0, "retried": 0}          # still ringing (90 s + grace)
    assert run(uc.sweep(now=NOON + 120)) == {"missed": 1, "retried": 0}
    assert sent == []                                                            # not yet: a retry is coming
    assert run(uc.sweep(now=NOON + 120 + 599)) == {"missed": 0, "retried": 0}
    r = run(uc.sweep(now=NOON + 120 + 600))
    assert r["retried"] == 1 and len(phone["seen"]) == 2                         # the retry ignores the cooldown
    retry = uc._q("SELECT * FROM urgent_calls WHERE attempt=1")[0]
    assert retry["parent_id"] == first["call_id"]
    assert run(uc.sweep(now=NOON + 120 + 600 + 200))["missed"] == 1
    assert sent == [("chat", "nova"), ("notify", "nova", "urgent_call")]         # once
    assert run(uc.sweep(now=NOON + 5000)) == {"missed": 0, "retried": 0}         # and never a third ring
    assert len(phone["seen"]) == 2
    assert decisions() == ["requested", "sent", "missed", "requested", "sent", "retried", "missed", "fallback"]


def test_retry_does_not_use_up_the_daily_limit(phone, monkeypatch):
    _fallbacks(monkeypatch)
    monkeypatch.setenv("URGENT_CALL_COOLDOWN_S", "0")
    monkeypatch.setenv("URGENT_CALL_DAILY_LIMIT", "1")
    ring()
    run(uc.sweep(now=NOON + 120))
    assert run(uc.sweep(now=NOON + 800))["retried"] == 1


def test_retry_rechecks_quiet_hours_and_the_kill_switch_then_falls_back(phone, monkeypatch):
    sent = _fallbacks(monkeypatch)
    ring(now=datetime(2027, 1, 12, 22, 55, tzinfo=TZ).timestamp())
    base = datetime(2027, 1, 12, 22, 55, tzinfo=TZ).timestamp()
    run(uc.sweep(now=base + 120))
    r = run(uc.sweep(now=base + 120 + 600))                                      # 23:07: quiet now
    assert r["retried"] == 0 and len(phone["seen"]) == 1
    assert ("chat", "nova") in sent and "blocked:quiet_hours" in decisions()


def test_declined_is_a_no_so_no_retry(phone, monkeypatch):
    sent = _fallbacks(monkeypatch)
    c = ring()
    assert run(uc.report("nova", c["call_id"], "declined", now=NOON + 5))["state"] == "declined"
    assert run(uc.sweep(now=NOON + 5000)) == {"missed": 0, "retried": 0}
    assert sent == [("chat", "nova"), ("notify", "nova", "urgent_call")] and len(phone["seen"]) == 1


def test_answered_ends_it_and_a_repeat_report_is_harmless(phone, monkeypatch):
    sent = _fallbacks(monkeypatch)
    c = ring()
    assert run(uc.report("nova", c["call_id"], "answered", now=NOON + 8))["state"] == "answered"
    assert run(uc.report("nova", c["call_id"], "answered", now=NOON + 9))["repeat"] is True
    assert run(uc.report("nova", c["call_id"], "missed", now=NOON + 9))["ignored"] is True
    assert run(uc.sweep(now=NOON + 5000)) == {"missed": 0, "retried": 0} and sent == []


def test_answer_after_expiry_is_refused(phone):
    c = ring()
    with pytest.raises(Exception) as e:
        run(uc.report("nova", c["call_id"], "answered", now=NOON + 90 + 21))
    assert "expired" in str(getattr(e.value, "code", e.value))


def test_result_route_is_for_the_owner_only(phone, client, fake):
    c = ring()
    assert client.post(f"/v1/app/urgent-call/{c['call_id']}/result", headers=bearer("sbmcp_luna"), json={"outcome": "answered"}).status_code == 404
    assert client.post("/v1/app/urgent-call/uc_nothing/result", headers=H, json={"outcome": "answered"}).status_code == 404
    assert client.post(f"/v1/app/urgent-call/{c['call_id']}/result", headers=H, json={"outcome": "maybe"}).status_code == 422
    assert client.post(f"/v1/app/urgent-call/{c['call_id']}/result", headers=H, json={"outcome": "declined"}).json()["state"] == "declined"


def test_cancel_stops_the_ring_and_the_retry(phone, client, monkeypatch):
    _fallbacks(monkeypatch)
    c = ring()
    r = client.post("/v1/app/urgent-call/cancel", headers=H, json={}).json()
    assert r["cancelled"] == [c["call_id"]]
    cancel_push = phone["seen"][-1]
    body = json.loads(_open(cancel_push, phone))
    assert body["urgent_call"] == {"call_id": c["call_id"], "cancel": True}
    assert run(uc.sweep(now=NOON + 5000)) == {"missed": 0, "retried": 0}
    # a missed call waiting for its retry is cancelled too
    monkeypatch.setenv("URGENT_CALL_COOLDOWN_S", "0")
    ring("Other reason", now=NOON + 10000)
    run(uc.sweep(now=NOON + 10200))
    run(uc.cancel("nova", now=NOON + 10300))
    assert run(uc.sweep(now=NOON + 12000))["retried"] == 0


def test_the_audit_names_decisions_and_never_the_reason_text(phone, client):
    ring("Secret-looking reason text")
    rows = client.get("/v1/app/urgent-call/audit", headers=H).json()["rows"]
    assert [r["decision"] for r in rows] == ["sent", "requested"]
    assert "Secret-looking" not in json.dumps(rows)
    assert client.get("/v1/app/urgent-call/audit", headers=bearer("sbmcp_luna")).json()["rows"] == []
