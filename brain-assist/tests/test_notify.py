# SPDX-License-Identifier: AGPL-3.0-only
"""P9: notify() (UnifiedPush + WhatsApp, preferenze per categoria) e API delle preferenze."""
import asyncio
import json

import httpx
import pytest

from conftest import bearer
from assist import notify, push

EP = "https://ntfy.example.com/upErin1?up=1"


class FakeWA:
    def __init__(self, ok=True, available=True):
        self.ok, self.avail, self.sent = ok, available, []

    async def available(self, user_id):
        return self.avail

    async def send_text(self, user_id, text):
        self.sent.append((user_id, text))
        return {"ok": self.ok} if self.ok else {"ok": False, "error": "bridge down"}


@pytest.fixture(autouse=True)
def _p9(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.delenv("NTFY_INTERNAL_BASE", raising=False)
    push.reset()
    notify.reset_stats()
    notify.set_whatsapp_sender(None)
    yield
    notify.set_whatsapp_sender(None)
    push.reset()


def _register(tmp_path, user="erin", endpoint=EP):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": user, "device_id": "pixel9", "instance": "", "endpoint": endpoint,
         "updated": 1, "created": 1, "failures": 0}]}))


def _ntfy(fake, status=200, topic="upErin1"):
    seen = []
    fake.routes[f"POST ntfy.example.com/{topic}"] = lambda req: (seen.append(req), httpx.Response(status))[1]
    return seen


def run(coro):
    return asyncio.run(coro)


def test_push_by_default_with_category_type(fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    res = run(notify.notify("erin", {"title": "Buongiorno", "body": "agenda",
                                       "deep_link": "brain://today"}, category="briefing"))
    assert res.delivered and res.delivered_count == 1 and not res.fallback_used
    body = json.loads(seen[0].content)
    assert body["type"] == "briefing" and body["deep_link"] == "brain://today"
    assert notify.STATS["ok"] == 1 and notify.STATS["failed"] == 0


def test_nothing_delivered_is_an_explicit_counted_error(fake, tmp_path, caplog):
    # nessuna registrazione push, WhatsApp non disponibile
    res = run(notify.notify("erin", {"title": "x", "body": "y"}))
    assert not res.delivered
    assert set(res.channels) == {"push", "whatsapp"} and res.fallback_used
    assert "no push registration" in res.error and "whatsapp not available" in res.error
    assert notify.STATS["failed"] == 1
    assert any("NON CONSEGNATA" in r.message for r in caplog.records)


def test_whatsapp_preference_falls_back_to_push(fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    run(notify.set_user_prefs("erin", {"job": "whatsapp"}))
    wa = FakeWA(ok=False)
    notify.set_whatsapp_sender(wa)
    res = run(notify.notify("erin", {"title": "ERI", "body": "patrimonio"}, category="job"))
    assert res.requested == "whatsapp" and res.fallback_used and res.delivered
    assert res.channels["whatsapp"]["ok"] is False and res.channels["push"]["ok"] is True
    assert wa.sent == [("erin", "patrimonio")] and len(seen) == 1


def test_whatsapp_ok_does_not_also_push(fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    wa = FakeWA()
    notify.set_whatsapp_sender(wa)
    res = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="whatsapp"))
    assert res.delivered and not res.fallback_used and seen == []
    assert wa.sent == [("erin", "*T*\nB")]


def test_both_channels_for_alerts(fake, tmp_path):
    _register(tmp_path)
    _ntfy(fake)
    wa = FakeWA()
    notify.set_whatsapp_sender(wa)
    res = run(notify.notify("erin", {"title": "Allarme", "body": "porta aperta"}, category="alert"))
    assert res.requested == "both" and res.delivered_count == 2


def test_push_rejected_by_ntfy_is_failure(fake, tmp_path):
    _register(tmp_path)
    _ntfy(fake, status=403)
    res = run(notify.notify("erin", {"title": "x", "body": "y"}, channel="push"))
    assert not res.delivered and "credentials" in res.channels["push"]["error"]


def test_long_body_is_truncated_not_rejected(fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    res = run(notify.notify("erin", {"title": "x", "body": "a" * 5000}))
    assert res.delivered and len(json.loads(seen[0].content)["body"]) == 1000


def test_prefs_api(client, fake, tmp_path):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    r = client.get("/v1/app/notify/prefs", headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["categories"] == notify.DEFAULTS and d["available"] == {"push": False, "whatsapp": False}
    r = client.put("/v1/app/notify/prefs", headers=h,
                   json={"categories": {"briefing": "whatsapp"}, "briefing_time": "07:45",
                         "briefing_enabled": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["categories"]["briefing"] == "whatsapp" and d["categories"]["job"] == "push"
    assert d["briefing_time"] == "07:45" and d["briefing_enabled"] is True
    # valori non validi -> 422, niente scritto
    assert client.put("/v1/app/notify/prefs", headers=h,
                      json={"categories": {"briefing": "sms"}}).status_code == 422
    assert client.put("/v1/app/notify/prefs", headers=h,
                      json={"briefing_time": "25:00"}).status_code == 422
    # le preferenze sono per utente: cleo non vede quelle di erin
    fake.add_token("sbmcp_c", "cleo", ["cleo"])
    assert client.get("/v1/app/notify/prefs", headers=bearer("sbmcp_c")).json()["categories"]["briefing"] == "push"


def test_prefs_require_auth(client):
    assert client.get("/v1/app/notify/prefs").status_code == 401


@pytest.mark.parametrize("category,extra,expected", [
    ("alert", {}, "warning"),                              # allarme senza indicazione
    ("job", {"priority_hint": "critical"}, "critical"),
    ("job", {"priority": 5}, "critical"),                  # mittente in stile ntfy
    ("job", {"priority": "high"}, "warning"),
    ("job", {}, None),                                     # lavoro di routine: nessuna
    ("job", {"priority_hint": "boom"}, None),              # valore sconosciuto: ignorato
])
def test_priority_hint_reaches_the_phone(fake, tmp_path, category, extra, expected):
    _register(tmp_path)
    seen = _ntfy(fake)
    res = run(notify.notify("erin", {"title": "Disco", "body": "quasi pieno", **extra},
                            channel="push", category=category))
    assert res.delivered
    assert json.loads(seen[0].content).get("priority_hint") == expected
