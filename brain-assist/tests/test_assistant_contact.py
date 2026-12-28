# SPDX-License-Identifier: MPL-2.0
"""The assistant's card in the people's contacts (assist/assistant_contact.py): what is asked of eri-pim, when, and what is never said."""
import asyncio
import base64
import logging

import pytest

from conftest import bearer
from assist import app_settings, assistant_contact as ct, brain

NUMBER = "+15550142"            # invented
H = bearer("sbmcp_nova")


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("APP_SETTINGS_STORE", str(tmp_path / "app_settings.json"))
    monkeypatch.setenv("ASSISTANT_PHONE_E164", NUMBER)
    monkeypatch.delenv("ASSISTANT_CONTACT_SYNC", raising=False)
    monkeypatch.delenv("ASSISTANT_VOIP_URI", raising=False)
    fake.add_token("sbmcp_nova", "nova", ["nova"])


@pytest.fixture
def pim(monkeypatch):
    """eri-pim as a recorder: the calls it gets."""
    calls = []

    async def req(method, url, **kw):
        calls.append((method, url, kw.get("json")))
        return {"action": "created", "contact_id": 7, "kept": []}
    monkeypatch.setattr(brain, "_req", req)
    return calls


def test_the_picture_is_the_orb_and_small():
    raw = base64.b64decode(ct.photo_b64())
    assert raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) < 65536
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(raw)).size == (256, 256)


def test_number_sources(monkeypatch):
    assert ct.number_from_env() == NUMBER
    monkeypatch.setenv("ASSISTANT_PHONE_E164", "+1 (555) 0142")
    assert ct.number_from_env() == NUMBER
    monkeypatch.setenv("ASSISTANT_PHONE_E164", "0612345678")
    assert ct.number_from_env() is None
    assert ct.number_from_jid("15550142:12@s.whatsapp.net") == NUMBER
    assert ct.number_from_jid("99999999999999@lid") is None and ct.number_from_jid(None) is None
    assert NUMBER not in ct.mask(NUMBER) and ct.mask(NUMBER).endswith("42") and ct.mask(None) == "unset"


def test_the_number_comes_from_the_bridge_when_the_env_is_empty(monkeypatch):
    monkeypatch.delenv("ASSISTANT_PHONE_E164")
    from assist.channels import whatsapp

    class B:
        async def status(self):
            return {"state": "connected", "self_jid": "15550142:3@s.whatsapp.net", "self_lid": "123@lid"}

    class Ch:
        bridge = B()
    monkeypatch.setattr(whatsapp, "CHANNEL", Ch())
    assert run(ct.resolve_number()) == NUMBER
    monkeypatch.setattr(whatsapp, "CHANNEL", None)
    assert run(ct.resolve_number()) is None


def test_body_has_name_number_photo_and_call_endpoint(pim):
    run(app_settings.put("nova", {"assistant_contact_enabled": True}))
    out = run(ct.sync("nova"))
    assert out == {"ok": True, "action": "created", "kept": []}
    method, url, body = pim[0]
    assert method == "POST" and url.endswith("/v1/pim/people/assistant-card")
    assert body["enabled"] is True and body["name"] == "ERI" and body["phone"] == NUMBER
    assert body["voip"] == "sip:assistant@eri.invalid" and body["photo_b64"] == ct.photo_b64()


def test_the_card_follows_the_assistants_name(pim, monkeypatch):
    run(app_settings.put("nova", {"assistant_contact_enabled": True}))
    from assist import speaker
    monkeypatch.setattr(speaker, "speaker_name", lambda uid=None: "Vesper")
    run(ct.sync("nova"))
    assert pim[0][2]["name"] == "Vesper"


def test_without_a_number_the_card_still_goes_but_without_one(pim, monkeypatch):
    monkeypatch.delenv("ASSISTANT_PHONE_E164")
    run(app_settings.put("nova", {"assistant_contact_enabled": True}))
    run(ct.sync("nova"))
    assert "phone" not in pim[0][2]


def test_off_asks_only_to_unflag(pim):
    run(ct.sync("nova", on=False))
    assert pim[0][2] == {"user_id": "nova", "enabled": False, "name": "ERI"}


def test_opt_in_is_per_person_and_default_off(pim):
    assert ct.person_enabled("nova") is False and ct.opted_in() == []
    run(app_settings.put("nova", {"assistant_contact_enabled": True}))
    assert ct.opted_in() == ["nova"]
    res = run(ct.reconcile())
    assert res == {"synced": 1, "failed": 0} and len(pim) == 1 and pim[0][2]["user_id"] == "nova"


def test_the_instance_switch_and_a_down_service_never_raise(monkeypatch):
    monkeypatch.setenv("ASSISTANT_CONTACT_SYNC", "0")
    assert run(ct.sync("nova", on=True)) == {"ok": False, "status": "off"}
    monkeypatch.delenv("ASSISTANT_CONTACT_SYNC")

    async def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(brain, "_req", boom)
    assert run(ct.sync("nova", on=True)) == {"ok": False, "status": "unavailable"}


def test_the_number_never_reaches_a_log(pim, caplog):
    caplog.set_level(logging.DEBUG)
    run(ct.sync("nova", on=True))
    assert NUMBER not in caplog.text and NUMBER[1:] not in caplog.text


def test_the_settings_switch_triggers_a_sync(client, pim):
    import time

    def cards():
        return [c[2] for c in pim if c[1].endswith("/assistant-card")]

    def wait(n):
        for _ in range(100):
            if len(cards()) >= n:
                return
            time.sleep(0.02)
    r = client.put("/v1/app/settings", headers=H, json={"assistant_contact_enabled": True})
    assert r.status_code == 200 and r.json()["settings"]["assistant_contact_enabled"] is True
    wait(1)
    assert cards()[0]["enabled"] is True
    client.put("/v1/app/settings", headers=H, json={"assistant_contact_enabled": False})
    wait(2)
    assert cards()[-1]["enabled"] is False
