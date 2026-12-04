# SPDX-License-Identifier: AGPL-3.0-only
"""OpenRouter privacy / routing preferences of the paid models (SPEC §374): `provider.data_collection=deny` by default,
`zdr` only when switched on, whitelisted keys only, the other providers and the local models untouched, the 404 of
the data policy as a stable code and the «not available with ZDR» memory. Fictional models, route stubs, no spend."""
import asyncio
import json

import httpx
import pytest

from assist import http, llm, paid_models
from assist.errors import ApiError
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import WEB, _add_model, _add_provider, paid_env  # noqa: F401 (fixture)

KEY_OR = "sk-or-FAKE-000000000000000000000"
MSGS = [{"role": "user", "content": "hi"}]
POLICY_404 = ('{"error":{"message":"No endpoints found matching your data policy (Zero data retention). '
              'Configure: https://openrouter.ai/settings/privacy","code":404}}')


@pytest.fixture(autouse=True)
def _a_persons_cloud_turn(monkeypatch):
    """These tests call the provider the way a person's own cloud turn does: the privacy gate (audit P-10) is
    about background jobs, and has its own tests in test_privacy_gate.py."""
    monkeypatch.setenv("PRIVATE_DATA_MODELS", "allow_cloud")


def _setup(client):
    opid = _add_provider(client, kind="openrouter", key=KEY_OR).json()["id"]
    assert _add_model(client, opid, "vendor/model-a", uses=("chat",)).status_code == 200
    apid = _add_provider(client).json()["id"]
    assert _add_model(client, apid, "claude-test-1", uses=("chat",)).status_code == 200
    return opid, f"{opid}/vendor/model-a", f"{apid}/claude-test-1"


def _sent(mid):
    return llm._payload([dict(m) for m in MSGS], None, mid, 50)


def test_deny_by_default_zdr_only_when_on(client, code_env, paid_env, monkeypatch):  # noqa: F811
    opid, mid, _ = _setup(client)
    assert _sent(mid)["provider"] == {"data_collection": "deny"}
    r = client.patch(f"/v1/models/paid/providers/{opid}/privacy", headers=WEB, json={"zdr": True})
    assert r.status_code == 200 and r.json()["privacy"] == {"deny": True, "zdr": True}
    assert _sent(mid)["provider"] == {"data_collection": "deny", "zdr": True}
    client.patch(f"/v1/models/paid/providers/{opid}/privacy", headers=WEB, json={"zdr": False, "deny": False})
    assert "provider" not in _sent(mid)                       # allow = OpenRouter's own default: nothing sent
    assert client.patch(f"/v1/models/paid/providers/{opid}/privacy", headers=APP, json={"zdr": True}).status_code == 403


def test_env_defaults_and_per_key_override(client, code_env, paid_env, monkeypatch):  # noqa: F811
    opid, mid, _ = _setup(client)
    monkeypatch.setenv("PAID_OPENROUTER_ZDR", "on")
    assert _sent(mid)["provider"] == {"data_collection": "deny", "zdr": True}
    client.patch(f"/v1/models/paid/providers/{opid}/privacy", headers=WEB, json={"zdr": False})
    assert _sent(mid)["provider"] == {"data_collection": "deny"}             # the key's choice wins over the env
    monkeypatch.setenv("PAID_OPENROUTER_DATA_COLLECTION", "allow")
    client.patch(f"/v1/models/paid/providers/{opid}/privacy", headers=WEB, json={"deny": True})
    assert _sent(mid)["provider"] == {"data_collection": "deny"}


def test_only_whitelisted_valid_keys_survive():
    got = paid_models.clean_provider_prefs({
        "data_collection": "deny", "zdr": True, "only": ["Alibaba"], "order": ["a", "b"], "allow_fallbacks": False,
        "ignore": ["bad slug!"], "sort": "price", "max_price": {"prompt": 1}, "zdr_x": True})
    assert got == {"data_collection": "deny", "zdr": True, "only": ["Alibaba"], "order": ["a", "b"],
                   "allow_fallbacks": False}
    assert paid_models.clean_provider_prefs({"data_collection": "maybe", "zdr": "yes", "only": []}) == {}
    assert paid_models.clean_provider_prefs("not json") == {}
    assert paid_models.clean_provider_prefs('{"zdr": true, "x": 1}') == {"zdr": True}


def test_extra_stored_prefs_are_sent_and_junk_is_not(client, code_env, paid_env):  # noqa: F811
    opid, mid, _ = _setup(client)
    paid_models._q("UPDATE paid_providers SET provider_prefs=? WHERE id=?",
                   (json.dumps({"only": ["Alibaba"], "evil": 1}), opid))
    assert _sent(mid)["provider"] == {"data_collection": "deny", "only": ["Alibaba"]}


def test_other_providers_and_local_models_unchanged(client, code_env, paid_env):  # noqa: F811
    _, _, anth = _setup(client)
    assert "provider" not in _sent(anth)
    assert "provider" not in _sent("eri-nothink")
    assert paid_models.provider_prefs_for(None) == {}


def _llm_says(status, text):
    def handler(req):
        return httpx.Response(status, text=text)
    http.reset(httpx.MockTransport(handler))


def test_data_policy_404_is_a_stable_code_and_marks_the_model(client, code_env, paid_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ASSIST_LANG", "en")
    opid, mid, _ = _setup(client)
    client.patch(f"/v1/models/paid/providers/{opid}/privacy", headers=WEB, json={"zdr": True})
    _llm_says(404, POLICY_404)
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat(MSGS, None, mid))
    assert e.value.code == "models.no_private_endpoint"
    assert "zero-retention" in e.value.message and "{" not in e.value.message and "openrouter.ai" not in e.value.message
    assert paid_models.zdr_blocked(mid) is True
    listing = client.get("/v1/models/paid", headers=WEB).json()
    assert [m.get("zdr_blocked") for m in listing["models"] if m["id"] == mid] == [True]

    async def go():
        async for _ in llm.chat_stream(MSGS, None, mid):
            pass
    with pytest.raises(ApiError) as e2:
        asyncio.run(go())
    assert e2.value.code == "models.no_private_endpoint"
    monkeypatch.setenv("ASSIST_LANG", "it")
    with pytest.raises(ApiError) as e3:
        asyncio.run(llm.chat(MSGS, None, mid))
    assert "zero retention" in e3.value.message
    # a success clears it; so does turning the switch off
    paid_models.record("erin", mid, "chat", None, 10, 5)
    assert paid_models.zdr_blocked(mid) is False


def test_policy_refusal_without_zdr_is_not_remembered(client, code_env, paid_env):  # noqa: F811
    _, mid, _ = _setup(client)
    _llm_says(404, POLICY_404)
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat(MSGS, None, mid))
    assert e.value.code == "models.no_private_endpoint" and not paid_models.zdr_blocked(mid)


def test_other_404s_keep_their_code(client, code_env, paid_env):  # noqa: F811
    _, mid, _ = _setup(client)
    _llm_says(404, '{"error":{"message":"model not found"}}')
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat(MSGS, None, mid))
    assert e.value.code == "llm.model_unavailable"


def test_the_serving_provider_is_logged(client, code_env, paid_env, caplog):  # noqa: F811
    _, mid, _ = _setup(client)
    body = {"provider": "Alibaba", "choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {}}
    _llm_says(200, json.dumps(body))
    with caplog.at_level("INFO", logger="brain-assist.paid_models"):
        asyncio.run(llm.chat(MSGS, None, mid))
    assert "served by provider Alibaba" in caplog.text


def test_privacy_endpoint_only_for_openrouter(client, code_env, paid_env):  # noqa: F811
    _, _, _ = _setup(client)
    apid = [p["id"] for p in client.get("/v1/models/paid", headers=WEB).json()["providers"] if p["kind"] == "anthropic"][0]
    r = client.patch(f"/v1/models/paid/providers/{apid}/privacy", headers=WEB, json={"zdr": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "models.privacy_unsupported"
    anth = [p for p in client.get("/v1/models/paid", headers=WEB).json()["providers"] if p["kind"] == "anthropic"][0]
    assert "privacy" not in anth
