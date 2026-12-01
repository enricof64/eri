# SPDX-License-Identifier: AGPL-3.0-only
"""One list of local models for ERI Chat, ERI Code and QuERI, and their per-surface sampling (local_models)."""
import asyncio
import json

import httpx
import pytest

from assist import config, llm, local_models, model_registry
from assist.code import local_llm, model_choice

from conftest import bearer

OWNER = bearer("sbmcp_owner")
OTHER = bearer("sbmcp_other")
CLI = bearer("sbmcp_cli")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("MODEL_REGISTRY_FILE", raising=False)
    monkeypatch.setenv("LOCAL_MODELS_STORE", str(tmp_path / "local_models.json"))
    monkeypatch.delenv("ASSIST_CODE_MODELS", raising=False)
    monkeypatch.setenv("ASSIST_CHAT_MODELS", json.dumps([{"id": "local-uncensored", "label": "Heretic (local)"}]))
    config.reset()
    local_models._CACHE.clear()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    local_models._CACHE.clear()
    model_registry.reset()


def ids(use, surface=None, person="someone"):
    return {r["id"] for r in model_registry.visible(person, use, surface=surface)}


def test_a_seed_model_is_on_all_three_surfaces_by_default():
    assert "local-uncensored" in ids("chat") and "local-uncensored" in ids("code") and "local-uncensored" in ids("code", "queri")


def test_same_id_in_both_env_lists_is_one_model_not_an_error(_env):
    _env.setenv("ASSIST_CODE_MODELS", json.dumps([{"id": "local-uncensored", "label": "H", "code_roles": ["planner"]}]))
    model_registry.reset()
    reg = model_registry.load()
    m = reg.models["local-uncensored"]
    assert set(m.uses) == {"chat", "code"} and set(m.code_roles) == {"executor", "planner"}


def test_surface_switches_hide_a_model_per_surface():
    asyncio.run(local_models.patch_model("owner", "local-uncensored", {"code": False, "queri": True}))
    assert "local-uncensored" in ids("chat")
    assert "local-uncensored" not in ids("code")             # ERI Code: off
    assert "local-uncensored" in ids("code", "queri")        # QuERI: on, through the code list
    with pytest.raises(model_registry.RegistryError):
        model_registry.resolve_code("someone", "local-uncensored", None)
    asyncio.run(local_models.patch_model("owner", "local-uncensored", {"chat": False}))
    assert "local-uncensored" not in ids("chat") and not model_registry.chat_model_ok("someone", "local-uncensored")


def test_discovered_model_enters_the_registry_when_switched_on():
    assert "local-keyboard" not in ids("chat")
    asyncio.run(local_models.patch_model("owner", "local-keyboard", {"chat": True, "code": True, "queri": True}))
    assert all("local-keyboard" in ids(u, s) for u, s in (("chat", None), ("code", None), ("code", "queri")))


def test_people_limit_and_household_default():
    assert "local-uncensored" in ids("chat", person="anyone")                    # everybody by default
    asyncio.run(local_models.patch_model("owner", "local-uncensored", {"users": ["Enrico"]}))
    assert "local-uncensored" in ids("chat", person="enrico") and "local-uncensored" not in ids("chat", person="chiara")
    asyncio.run(local_models.patch_model("owner", "local-uncensored", {"users": []}))
    assert "local-uncensored" in ids("chat", person="chiara")


def test_default_model_per_surface():
    asyncio.run(local_models.put_defaults("owner", {"code": "local-uncensored"}))
    assert model_registry.load().defaults["code_executor"] == "local-uncensored"
    asyncio.run(local_models.put_defaults("owner", {"code": ""}))
    assert model_registry.load().defaults["code_executor"] != "local-uncensored"


def test_defaults_chat_thinking_is_08_and_code_is_lower():
    assert local_models.sampling_for("chat", "m", True)["temperature"] == 1.0
    assert local_models.sampling_for("chat", "m", False) == {"temperature": 0.6, "top_p": 0.95, "top_k": 20}
    assert local_models.sampling_for("code", "m", False)["temperature"] == 0.3
    assert local_models.sampling_for("queri", "m", True)["temperature"] == 0.6


def test_resolution_order_default_then_model_then_surface():
    asyncio.run(local_models.patch_model("owner", "m", {"sampling": {"think": {"temperature": 0.5, "min_p": 0.05}}}))
    got = local_models.sampling_for("chat", "m", True)
    assert got["temperature"] == 0.5 and got["min_p"] == 0.05            # the model's own beats the global default
    asyncio.run(local_models.put_sampling("owner", "chat", {"think": {"temperature": 0.9}}))
    got = local_models.sampling_for("chat", "m", True)
    assert got["temperature"] == 0.9 and got["min_p"] == 0.05            # the surface setting beats the model's
    assert local_models.sampling_for("code", "m", True)["temperature"] == 0.5     # other surfaces untouched
    assert local_models.sampling_for("chat", "other", True)["temperature"] == 0.9


def test_values_are_clamped_and_bad_ones_refused():
    asyncio.run(local_models.put_sampling("owner", "code", {"plain": {"temperature": 9, "top_k": 9999, "top_p": -1}}))
    got = local_models.sampling_for("code", None, False)
    assert got["temperature"] == 2.0 and got["top_k"] == 200 and got["top_p"] == 0.0
    with pytest.raises(local_models.LocalModelsError):
        asyncio.run(local_models.put_sampling("owner", "code", {"plain": {"temperature": "hot"}}))
    with pytest.raises(local_models.LocalModelsError):
        asyncio.run(local_models.put_sampling("owner", "code", {"plain": {"mirostat": 1}}))
    with pytest.raises(local_models.LocalModelsError):
        asyncio.run(local_models.put_sampling("owner", "web", {}))


def test_a_change_is_audited_and_live_without_restart(caplog):
    caplog.set_level("INFO", logger="brain-assist.local_models")
    asyncio.run(local_models.put_sampling("owner", "chat", {"think": {"temperature": 1.0}}))
    assert any("AUDIT local_models actor=owner sampling" in r.message for r in caplog.records)
    assert local_models.sampling_for("chat", None, True)["temperature"] == 1.0
    # a write by another worker (the file changes): seen through the store's stamp, nothing is reset by hand
    p = local_models._path()
    doc = json.load(open(p))
    doc["sampling"]["chat"]["think"]["temperature"] = 0.7
    json.dump(doc, open(p, "w"), indent=3)
    assert local_models.sampling_for("chat", None, True)["temperature"] == 0.7


def test_chat_payload_thinking_uses_the_surface_setting(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: m == "paid")
    monkeypatch.setattr(llm, "_alias_thinks", lambda m: m == "eri-high")
    tok = llm.SURFACE.set("chat")
    try:
        assert llm._payload([], None, "eri-high", 10)["temperature"] == 1.0
        assert llm._payload([], None, "eri-nothink", 10)["temperature"] == 0.6
        assert "top_k" not in llm._payload([], None, "paid", 10)                  # an API model keeps its own
        # a structured call keeps its fixed temperature and drops the sampling extras
        s = llm._payload([], None, "eri-high", 10, temperature=0.1)
        assert s["temperature"] == 0.1 and "top_k" not in s and "min_p" not in s
        # a person's own style profile is an explicit request: it wins over the owner's setting
        t2 = llm.SAMPLING.set("preciso")
        try:
            assert llm._payload([], None, "eri-high", 10)["temperature"] == 0.6
        finally:
            llm.SAMPLING.reset(t2)
    finally:
        llm.SURFACE.reset(tok)
    assert llm._payload([], None, "eri-nothink", 10)["temperature"] == 0.4      # outside a chat turn: unchanged


def test_code_entry_reads_the_code_surface(monkeypatch):
    from assist import chat_prefs
    monkeypatch.setattr(chat_prefs, "get", lambda u: {"sampling_code": None})
    local = model_registry.load().models["local-uncensored"]
    row = model_choice.with_sampling({"id": "x"}, local, "on", "enrico")
    assert row["sampling"]["temperature"] == 0.6 and row["sampling"]["min_p"] == 0.0
    assert model_choice.with_sampling({"id": "x"}, local, "off", "enrico")["sampling"]["temperature"] == 0.3


# ── the owner's endpoints, and QuERI ────────────────────────────────────────

@pytest.fixture
def api(fake, tmp_path, monkeypatch):
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "erin",
                 "LOCAL_MODEL_OWNERS": "owner", "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
                 "CODE_LOCAL_LLM": "1", "CODE_EGRESS_URL": "http://code-egress:8080/v1"}.items():
        monkeypatch.setenv(k, v)
    model_registry.reset()
    local_llm.reset()
    fake.add_token("sbmcp_owner", "owner+family", ["owner", "family"], name="web:owner")
    fake.add_token("sbmcp_other", "other+family", ["other", "family"], name="web:other")
    fake.add_token("sbmcp_cli", "erin+family", ["erin", "family"], name="eri-cli-erin-mac")
    st = {"relayed": []}
    fake.routes["POST runner/egress-tokens"] = lambda req: httpx.Response(
        200, json={"token": "ecs1.tok.sig", "expires_in": 600})

    def egress(req):
        st["relayed"].append(json.loads(req.content))
        return httpx.Response(200, content=b"data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
    fake.routes["POST code-egress/v1/chat/completions"] = egress
    fake.routes["GET llm/model/info"] = lambda req: httpx.Response(200, json={"data": [
        {"model_name": "local-keyboard", "litellm_params": {
            "model": "openai/qwen38-27b-thinkingcap", "api_base": "http://llama-swap:8080/v1",
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
         "model_info": {"supports_vision": True, "id": "dep-1"}},
        {"model_name": "jarvis-embed", "litellm_params": {"model": "openai/bge-m3"}, "model_info": {"mode": "embedding"}}]})
    monkeypatch.setenv("LITELLM_ADMIN_KEY", "adm")
    st["patched"] = []
    fake.routes["GET llama-swap/v1/models"] = lambda req: httpx.Response(200, json={"data": [
        {"id": "qwen38-27b"}, {"id": "qwen38-heretic"}]})
    fake.routes["PATCH llm/model/dep-1/update"] = lambda req: (st["patched"].append(json.loads(req.content)),
                                                              httpx.Response(200, json={}))[1]
    fake.routes["POST llm/model/new"] = lambda req: (st["patched"].append(json.loads(req.content)),
                                                     httpx.Response(200, json={}))[1]
    yield st
    model_registry.reset()
    local_llm.reset()


def test_nickname_convention():
    assert local_models.check_nickname("local") == [] and local_models.check_nickname("local-nothink") == []
    assert local_models.check_nickname("local-qwen-fast")             # a warning, not an error
    for bad in ("eri-nothink", "eri", "qwen38", "Local", "local_x", "locale-1-high"):
        with pytest.raises(local_models.LocalModelsError):
            local_models.check_nickname(bad)


def test_a_nickname_shows_its_model_and_thinking_defaults(client, api):
    d = client.get("/v1/models/local", headers=OWNER).json()
    row = {r["id"]: r for r in d["models"]}["local-keyboard"]
    assert row["model"] == "qwen38-27b-thinkingcap" and row["thinking"] == {"enable_thinking": False}
    assert row["nickname"] == "local-keyboard" and row["model_label"]
    assert d["swap_models"] == ["qwen38-27b", "qwen38-heretic"]


def test_pointing_a_nickname_at_another_model_goes_through_litellm(client, api):
    r = client.put("/v1/models/local/nicknames/local-keyboard", json={"model": "qwen38-heretic"}, headers=OWNER)
    assert r.status_code == 200, r.text
    assert api["patched"][-1] == {"litellm_params": {"model": "openai/qwen38-heretic"}}
    assert client.put("/v1/models/local/nicknames/local-keyboard", json={"model": "nope"}, headers=OWNER).status_code == 422
    assert client.put("/v1/models/local/nicknames/eri-x", json={"model": "qwen38-27b", "create": True}, headers=OWNER).status_code == 422
    assert client.put("/v1/models/local/nicknames/local-keyboard", json={"model": "qwen38-27b"}, headers=OTHER).status_code == 403
    r = client.put("/v1/models/local/nicknames/local-image", json={"model": "qwen38-27b", "create": True}, headers=OWNER)
    assert r.status_code == 200 and api["patched"][-1]["model_name"] == "local-image"
    assert api["patched"][-1]["litellm_params"]["api_base"] == "http://llama-swap:8080/v1"


def test_only_an_owner_edits(client, api):
    assert client.get("/v1/models/local", headers=OTHER).status_code == 403
    assert client.put("/v1/models/local/sampling/chat", json={"think": {"temperature": 0.7}}, headers=OTHER).status_code == 403
    assert client.patch("/v1/models/local/models/local-uncensored", json={"chat": False}, headers=OTHER).status_code == 403
    assert "local-uncensored" in ids("chat")


def test_the_settings_document_and_a_live_edit(client, api):
    d = client.get("/v1/models/local", headers=OWNER).json()
    rows = {r["id"]: r for r in d["models"]}
    assert "local-keyboard" in rows and "jarvis-embed" not in rows          # discovered, embeddings left out
    assert rows["local-keyboard"]["vision"] is True and rows["local-keyboard"]["size"] == "27B"
    assert rows["local-uncensored"]["surfaces"] == {"chat": True, "code": True, "queri": True}
    assert d["sampling"]["chat"]["think"]["effective"]["temperature"] == 1.0
    r = client.put("/v1/models/local/sampling/chat", json={"think": {"temperature": 7}}, headers=OWNER)
    assert r.status_code == 200 and r.json()["sampling"]["chat"]["think"]["effective"]["temperature"] == 2.0
    assert client.put("/v1/models/local/sampling/chat", json={"think": {"temperature": "x"}}, headers=OWNER).status_code == 422
    r = client.patch("/v1/models/local/models/local-keyboard", json={"chat": True, "code": True, "queri": True}, headers=OWNER)
    assert {x["id"]: x for x in r.json()["models"]}["local-keyboard"]["surfaces"]["queri"] is True
    assert "local-keyboard" in ids("chat") and "local-keyboard" in ids("code", "queri")


def test_queri_lists_the_same_models_with_the_owners_default_first(client, api):
    client.patch("/v1/models/local/models/local-uncensored", json={"queri": False}, headers=OWNER)
    got = [m["id"] for m in client.get("/v1/code/llm/v1/models", headers=CLI).json()["data"]]
    assert "local-uncensored" not in got and "eri-nothink" in got
    client.patch("/v1/models/local/models/local-uncensored", json={"queri": True}, headers=OWNER)
    client.put("/v1/models/local/defaults", json={"queri": "local-uncensored"}, headers=OWNER)
    data = client.get("/v1/code/llm/v1/models", headers=CLI).json()["data"]
    assert data[0]["id"] == "local-uncensored" and data[0]["default"] is True


def test_queri_sampling_fills_only_what_the_client_left_out(client, api):
    body = {"model": "local-uncensored", "stream": True, "messages": [{"role": "user", "content": "x"}]}
    client.post("/v1/code/llm/v1/chat/completions", json=body, headers=CLI)
    assert api["relayed"][-1]["temperature"] == 0.3 and api["relayed"][-1]["top_k"] == 20
    client.post("/v1/code/llm/v1/chat/completions", json={**body, "temperature": 0.05}, headers=CLI)
    assert api["relayed"][-1]["temperature"] == 0.05 and api["relayed"][-1]["top_p"] == 0.95
    client.put("/v1/models/local/sampling/queri", json={"plain": {"temperature": 0.2, "repeat_penalty": 1.1}}, headers=OWNER)
    client.post("/v1/code/llm/v1/chat/completions", json=body, headers=CLI)
    assert api["relayed"][-1]["temperature"] == 0.2 and api["relayed"][-1]["repeat_penalty"] == 1.1
