# SPDX-License-Identifier: MPL-2.0
"""The assistant phones the person (assist/assistant_call.py): the policy, the push, the answer, the miss. Invented people."""
import asyncio
import base64
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer
from assist import app_settings, push, assistant_call as ac, urgent_call as uc
from assist.errors import ApiError

EP = "https://ntfy.example.com/upPhone111?up=1"
TZ = ZoneInfo("Europe/Paris")
NOON = datetime(2027, 1, 12, 12, 0, tzinfo=TZ).timestamp()
NIGHT = datetime(2027, 1, 12, 2, 30, tzinfo=TZ).timestamp()
H = bearer("sbmcp_nova")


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
    monkeypatch.setenv("ASSISTANT_OUTBOUND_CALLS", "1")
    monkeypatch.setenv("ASSISTANT_CALL_STORE", str(tmp_path / "ac.sqlite"))
    monkeypatch.setenv("URGENT_CALL_STORE", str(tmp_path / "uc.sqlite"))
    monkeypatch.setenv("APP_SETTINGS_STORE", str(tmp_path / "app_settings.json"))
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    for k in ("ASSISTANT_CALL_DAILY_LIMIT", "ASSISTANT_CALL_PUSH_APPS", "NTFY_INTERNAL_BASE", "PUSH_ALLOWED_PREFIXES"):
        monkeypatch.delenv(k, raising=False)
    fake.add_token("sbmcp_nova", "nova", ["nova"])
    fake.add_token("sbmcp_svc", "all", ["all"], name="svc")
    push.reset()
    yield
    push.reset()


@pytest.fixture
def phone(client, fake):
    """Nova's ERI Telefono registered (app `phone`) with encryption keys; `seen` collects what ntfy received."""
    priv, p256dh, auth = _keys()
    seen = []

    def h(req):
        import httpx
        seen.append(req)
        return httpx.Response(200, json={"id": "x"})
    fake.routes["POST ntfy.example.com/upPhone111"] = h
    r = client.post("/v1/app/push/register", headers=H, json={"endpoint": EP, "device_id": "pixel", "app": "phone",
                                                               "p256dh": p256dh, "auth": auth})
    assert r.status_code == 200, r.text
    run(app_settings.put("nova", {"assistant_calls_enabled": True}))
    return {"seen": seen, "priv": priv, "p256dh": p256dh, "auth": auth}


def call(reason="Your morning brief is ready", trig=None, now=NOON, **kw):
    return run(ac.request_call("nova", reason, trig or ac.Trigger.person(), now=now, **kw))


def decisions():
    return [r["decision"] for r in reversed(ac.audit_rows("nova"))]


def test_flag_off_everything_is_404(client, monkeypatch):
    monkeypatch.delenv("ASSISTANT_OUTBOUND_CALLS")
    assert client.get("/v1/app/assistant-call/settings", headers=H).status_code == 404
    assert client.post("/v1/app/assistant-call/request", headers=H, json={}).status_code == 404
    with pytest.raises(ApiError):
        run(ac.request_call("nova", None, ac.Trigger.person()))


def test_the_push_is_encrypted_short_lived_and_named_as_agreed(phone):
    from test_push import _decrypt
    r = call()
    assert r["ok"] and r["call_id"].startswith("ac_") and r["expires_s"] == 45
    req = phone["seen"][0]
    assert req.headers["content-encoding"] == "aes128gcm" and req.headers["ttl"] == "45"
    assert req.headers["priority"] == "5" and req.headers["urgency"] == "high"
    body = json.loads(_decrypt(req.content, phone["priv"], phone["p256dh"], phone["auth"]))
    assert body["type"] == "incoming_assistant_call"
    assert body["incoming_assistant_call"] == {"call_id": r["call_id"], "expires_s": 45, "reason": "Your morning brief is ready"}
    assert decisions() == ["requested", "sent"]


def test_reason_is_optional(phone):
    from test_push import _decrypt
    r = call(None)
    body = json.loads(_decrypt(phone["seen"][0].content, phone["priv"], phone["p256dh"], phone["auth"]))
    assert r["ok"] and body["incoming_assistant_call"] == {"call_id": r["call_id"], "expires_s": 45}


def test_the_person_switch_is_off_by_default(phone):
    run(app_settings.put("nova", {"assistant_calls_enabled": False}))
    assert call()["decision"] == "blocked:person_off" and phone["seen"] == []


def test_a_bad_reason_and_a_tainted_turn_and_an_unknown_job_are_refused(phone):
    assert call("see https://example.org/x")["decision"] == "blocked:bad_reason"
    assert call(tainted="tainted")["decision"] == "blocked:tainted"
    assert call(trig=ac.Trigger.of_job("sell_stuff"))["decision"] == "blocked:trigger_not_allowed"
    assert call(delay_s=-5)["decision"] == "blocked:bad_delay" and call(delay_s=10 ** 6)["decision"] == "blocked:bad_delay"
    assert phone["seen"] == []


def test_quiet_hours_stop_jobs_but_not_the_person(phone):
    assert call(trig=ac.Trigger.of_job("morning_brief"), now=NIGHT)["decision"] == "blocked:quiet_hours"
    assert call(now=NIGHT)["ok"]


def test_jobs_have_a_daily_cap_the_persons_own_requests_do_not_use(phone):
    job = ac.Trigger.of_job("alarm")
    for i in range(3):
        r = call(f"reminder {i}", trig=job, now=NOON + i * 3600)
        assert r["ok"], r
        run(ac.report("nova", r["call_id"], "declined", now=NOON + i * 3600 + 5))
    assert call("one more", trig=job, now=NOON + 4 * 3600)["decision"] == "blocked:daily_limit"
    assert call("call me", now=NOON + 4 * 3600)["ok"]                       # the person asked: another budget


def test_one_call_at_a_time(phone):
    assert call()["ok"]
    assert call("again", now=NOON + 5)["decision"] == "blocked:in_flight"


def test_no_encrypted_device_counts_for_nothing(client, fake, phone):
    run(app_settings.put("luna", {"assistant_calls_enabled": True}))
    r = run(ac.request_call("luna", None, ac.Trigger.person(), now=NOON))
    assert r["decision"] == "blocked:no_encrypted_device"
    assert ac.counts("luna", NOON).get("ringing") is None


def test_a_call_goes_only_to_the_phone_app(client, fake, phone):
    priv, p256dh, auth = _keys()
    fake.routes["POST ntfy.example.com/upChat222"] = lambda req: __import__("httpx").Response(200, json={})
    client.post("/v1/app/push/register", headers=H, json={"endpoint": "https://ntfy.example.com/upChat222?up=1",
                                                           "device_id": "tab", "app": "chat", "p256dh": p256dh, "auth": auth})
    assert call()["ok"] and len(phone["seen"]) == 1


def test_scheduled_call_rings_when_due_and_rechecks_the_rules(phone):
    r = call("tea time", delay_s=600)
    assert r["decision"] == "scheduled" and phone["seen"] == []
    assert run(ac.sweep(now=NOON + 100)) == {"rung": 0, "missed": 0, "dropped": 0}
    assert run(ac.sweep(now=NOON + 601))["rung"] == 1 and len(phone["seen"]) == 1
    # switched off meanwhile: it does not ring, the person gets the text instead
    r2 = call("later", delay_s=30000, now=NOON + 700)
    run(app_settings.put("nova", {"assistant_calls_enabled": False}))
    assert run(ac.sweep(now=NOON + 700 + 30001))["dropped"] == 1
    assert len(phone["seen"]) == 1 and ac.counts("nova", NOON).get("cancelled") == 1
    assert r2["ok"]


def test_a_job_scheduled_into_quiet_hours_is_refused_up_front(phone):
    assert call(trig=ac.Trigger.of_job("morning_brief"), delay_s=6 * 3600, now=NOON + 8 * 3600)["decision"] == "blocked:quiet_hours"


def test_answered_by_hello_call_id_once(client, fake, phone):
    r = call("Your morning brief is ready")
    assert ac.claim("nova", r["call_id"], now=NOON + 10) == {"reason": "Your morning brief is ready"}
    with pytest.raises(ApiError) as e:
        ac.claim("nova", r["call_id"], now=NOON + 11)
    assert e.value.status_code == 409
    with pytest.raises(ApiError):
        ac.claim("luna", r["call_id"])                                      # somebody else's call
    with pytest.raises(ApiError):
        ac.claim("nova", "ac_" + "0" * 24)


def test_a_late_answer_is_refused_and_a_miss_leaves_a_text(phone, monkeypatch):
    sent = []

    async def fake_notify(uid, payload, **kw):
        sent.append((uid, payload, kw))
        return {}
    from assist import notify
    monkeypatch.setattr(notify, "notify", fake_notify)
    r = call("Your morning brief is ready")
    with pytest.raises(ApiError):
        ac.claim("nova", r["call_id"], now=NOON + 45 + ac.GRACE_S + 1)
    assert run(ac.sweep(now=NOON + 45 + ac.GRACE_S + 1))["missed"] == 1
    assert len(sent) == 1 and sent[0][2]["source"] == "assistant_call" and sent[0][2]["app"] == "brain"
    assert run(ac.sweep(now=NOON + 200))["missed"] == 0                     # once
    assert ac._row(r["call_id"])["reason"] == ""                            # the text is not kept


def test_routes_person_only_and_audit_has_no_text(client, phone):
    r = client.post("/v1/app/assistant-call/request", headers=H, json={"reason": "Your morning brief is ready"})
    assert r.status_code == 200 and r.json()["ok"]
    assert client.post("/v1/app/assistant-call/request", headers=bearer("sbmcp_svc"), json={}).status_code == 403
    a = client.get("/v1/app/assistant-call/audit", headers=H).json()
    assert a["today"] == {"ringing": 1} and "morning" not in json.dumps(a)
    cid = r.json()["call_id"]
    assert client.post(f"/v1/app/assistant-call/{cid}/result", headers=H, json={"outcome": "declined"}).json()["state"] == "declined"
    assert client.post(f"/v1/app/assistant-call/{cid}/result", headers=H, json={"outcome": "boh"}).status_code in (200, 422)


def test_cancel_stops_a_scheduled_call(phone):
    r = call("soon", delay_s=300)
    out = run(ac.cancel("nova", r["call_id"], now=NOON + 1))
    assert out["cancelled"] == [r["call_id"]] and run(ac.sweep(now=NOON + 400))["rung"] == 0


def test_websocket_hello_with_call_id(client, fake, phone):
    from test_ws import _open
    r = call("Your morning brief is ready")
    with _open(client, fake) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": True, "call_id": r["call_id"]}))
        # the test server's `nova` is erin's token: another person's call must be refused
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "error" and msg["code"] == "assistant_call.not_found"
