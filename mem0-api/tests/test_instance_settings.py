# SPDX-License-Identifier: AGPL-3.0-only
"""Sistema → Istanza: /v1/instance (public subset), /v1/admin/instance (admin),
/v1/internal/instance[/seed] (service token). Stored in brain_settings."""
import json

import pytest

from conftest import CALLERS, FAKE_DB


@pytest.fixture
def store(monkeypatch):
    for k in ("ASSISTANT_NAME", "TTS_VOICE", "TTS_MODEL", "STT_MODEL", "STT_PROMPT",
              "ASSIST_TZ", "TZ", "ASSIST_MODEL", "ASSIST_MODEL_DEEP", "STT_HINTS", "STT_VOCABULARY"):
        monkeypatch.delenv(k, raising=False)
    box = {"doc": None}

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT value FROM brain_settings WHERE key=%s") and params == ("instance",):
            return [(box["doc"],)] if box["doc"] is not None else []
        if s.startswith("INSERT INTO brain_settings") and params and params[0] == "instance":
            box["doc"] = json.loads(params[1])
            return []
        return None

    FAKE_DB.handler = handler
    yield box
    FAKE_DB.handler = None


def test_public_subset_for_any_user(client, store, monkeypatch):
    monkeypatch.setenv("TTS_VOICE", "giovanni")
    store["doc"] = {"values": {"assistant_name": "Nova", "stt_model": "secret-alias"}}
    r = client.get("/v1/instance", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    d = r.json()
    assert d["assistant_name"] == "Nova" and d["tts_voice"] == "giovanni"
    assert "stt_model" not in d and "model_default" not in d


def test_public_needs_credentials(client, store):
    assert client.get("/v1/instance", headers=CALLERS["no-token"]).status_code in (401, 403)


@pytest.mark.parametrize("who", ["oidc-bob", "bob-token", "alice-token", "service-all"])
def test_admin_view_is_admin_only(client, store, who):
    assert client.get("/v1/admin/instance", headers=CALLERS[who]).status_code == 403
    assert client.patch("/v1/admin/instance", json={"values": {"assistant_name": "X"}},
                        headers=CALLERS[who]).status_code == 403
    assert store["doc"] is None


def test_admin_view_sources_registry_and_prompt(client, store, monkeypatch):
    monkeypatch.setenv("TTS_VOICE", "giovanni")
    store["doc"] = {"values": {"tts_voice": "nova", "stt_vocabulary": "Nextcloud"}}
    d = client.get("/v1/admin/instance", headers=CALLERS["oidc-alice"]).json()
    f = d["fields"]
    assert f["tts_voice"]["source"] == "env" and f["tts_voice"]["env_var"] == "TTS_VOICE"
    assert f["tts_voice"]["stored"] == "nova"
    assert f["assistant_name"]["source"] == "default"
    assert d["registry"]["owner"] == "alice" and d["registry"]["admins"] == ["alice"]
    assert d["registry"]["household"] == ["Alice", "Bob"]
    assert d["stt_prompt_preview"].endswith("Si parla di Nextcloud.")


def test_patch_saves_validates_and_forgets(client, store):
    h = CALLERS["oidc-alice"]
    r = client.patch("/v1/admin/instance", json={"values": {"assistant_name": "Nova", "timezone": "Europe/Rome"}},
                     headers=h)
    assert r.status_code == 200, r.text
    assert store["doc"]["values"] == {"assistant_name": "Nova", "timezone": "Europe/Rome"}
    assert store["doc"]["updated_by"] == "alice"
    r = client.patch("/v1/admin/instance", json={"values": {"timezone": None}}, headers=h)
    assert store["doc"]["values"] == {"assistant_name": "Nova"}
    r = client.patch("/v1/admin/instance", json={"values": {"timezone": "Mars/Base"}}, headers=h)
    assert r.status_code == 422
    r = client.patch("/v1/admin/instance", json={"values": {"bogus": "1"}}, headers=h)
    assert r.status_code == 422
    assert store["doc"]["values"] == {"assistant_name": "Nova"}


def test_internal_is_service_only(client, store):
    store["doc"] = {"values": {"assistant_name": "Nova"}}
    for who in ("oidc-alice", "admin-token", "alice-token"):
        assert client.get("/v1/internal/instance", headers=CALLERS[who]).status_code == 403
    d = client.get("/v1/internal/instance", headers=CALLERS["service-all"]).json()
    assert d["stored"] == {"assistant_name": "Nova"} and d["owner"] == "alice"
    assert d["household"] == ["Alice", "Bob"]


def test_seed_fills_only_missing_keys(client, store):
    store["doc"] = {"values": {"assistant_name": "Nova"}}
    r = client.post("/v1/internal/instance/seed", headers=CALLERS["service-all"],
                    json={"service": "brain-assist",
                          "values": {"assistant_name": "ERI", "tts_voice": "giovanni"}})
    assert r.status_code == 200 and r.json()["seeded"] == ["tts_voice"]
    assert store["doc"]["values"] == {"assistant_name": "Nova", "tts_voice": "giovanni"}
    assert store["doc"]["seeded"]["tts_voice"].startswith("brain-assist@")
    # idempotent
    r = client.post("/v1/internal/instance/seed", headers=CALLERS["service-all"],
                    json={"service": "brain-assist", "values": {"tts_voice": "other"}})
    assert r.json()["seeded"] == [] and store["doc"]["values"]["tts_voice"] == "giovanni"
    assert client.post("/v1/internal/instance/seed", headers=CALLERS["oidc-alice"],
                       json={"values": {"tts_voice": "x"}}).status_code == 403


def test_startup_seed_uses_own_env(store):
    import conftest
    conftest.srv._instance_router.startup_seed("mem0-api", env={"TZ": "Europe/Paris", "STT_MODEL": "local-stt"})
    assert store["doc"]["values"] == {"timezone": "Europe/Paris", "stt_model": "local-stt"}
    assert conftest.srv.instance_settings.effective(
        conftest.srv._instance_router.load_settings, "stt_model", env={}) == "local-stt"
