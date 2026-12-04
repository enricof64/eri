# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §842: the model's sampling record, the Style stops, the explicit temperature on a chat request, the
storage of the stop on the conversation and the project, and the settings routes."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from assist import config, llm, local_models, model_registry, model_sampling
from conftest import bearer

A = bearer("sbmcp_alice")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("MODEL_REGISTRY_FILE", raising=False)
    monkeypatch.setenv("LOCAL_MODELS_STORE", str(tmp_path / "local_models.json"))
    monkeypatch.delenv("ASSIST_CODE_MODELS", raising=False)
    monkeypatch.setenv("ASSIST_CHAT_MODELS", json.dumps([{"id": "qwen4-35b", "label": "Qwen4"},
                                                         {"id": "other-model", "label": "Other"}]))
    config.reset()
    local_models._CACHE.clear()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    local_models._CACHE.clear()
    model_registry.reset()


def test_local_record_is_ours_with_the_vendor_next_to_it():
    r = model_sampling.record("qwen4-35b")
    assert (r["default_thinking"], r["default_nothink"], r["min"], r["max"]) == (0.8, 0.6, 0.2, 1.2)
    assert r["adjustable"] and r["adjustable_thinking"] and r["stored"] is False
    assert r["vendor_recommended"] == {"thinking": 1.0, "nothink": 0.7}
    assert model_sampling.record("other-model")["vendor_recommended"] is None
    assert model_sampling.record("an-alias-the-registry-lacks")["default_thinking"] == 0.8


def test_stops_map_to_temperatures_and_clamp():
    t = lambda th, s: model_sampling.temperature("other-model", th, s)      # noqa: E731
    assert [t(True, s) for s in (-2, -1, 0, 1, 2)] == [0.4, 0.6, 0.8, 1.0, 1.2]
    assert [t(False, s) for s in (-2, -1, 0, 1, 2)] == [0.2, 0.4, 0.6, 0.8, 1.0]
    assert t(True, None) == 0.8
    # junk is stop 0, an out-of-range stop is 0 too (never an error)
    assert [t(True, s) for s in ("x", 9, True, "+1", "-1", 1.5)] == [0.8, 0.8, 0.8, 1.0, 0.6, 0.8]
    assert model_sampling.stop(None) == 0 and model_sampling.stop("-2") == -2
    asyncio.run(local_models.patch_model("o", "other-model", {"sampling_model": {"max": 0.9, "min": 0.5}}))
    assert model_sampling.temperature("other-model", True, -2) == 0.5       # clamped to the owner's range
    assert model_sampling.temperature("other-model", True, 2) == 0.9


def test_a_fixed_local_model_ignores_the_stop():
    asyncio.run(local_models.patch_model("o", "other-model", {"sampling_model": {"adjustable": False}}))
    assert model_sampling.temperature("other-model", True, 2) == 0.8
    assert model_sampling.wire("other-model")["style_options"] == []


def test_owner_edit_and_reset_to_vendor():
    asyncio.run(local_models.patch_model("o", "qwen4-35b", {"sampling_model": {"default_thinking": 0.9}}))
    r = model_sampling.record("qwen4-35b")
    assert r["default_thinking"] == 0.9 and r["default_nothink"] == 0.6 and r["stored"]
    asyncio.run(local_models.patch_model("o", "qwen4-35b", {"sampling_reset": "vendor"}))
    r = model_sampling.record("qwen4-35b")
    assert (r["default_thinking"], r["default_nothink"]) == (1.0, 0.7)
    asyncio.run(local_models.patch_model("o", "qwen4-35b", {"sampling_reset": "default"}))
    assert model_sampling.record("qwen4-35b")["default_thinking"] == 0.8
    with pytest.raises(local_models.LocalModelsError):                      # no vendor figure for this one
        asyncio.run(local_models.patch_model("o", "other-model", {"sampling_reset": "vendor"}))
    with pytest.raises(local_models.LocalModelsError):
        asyncio.run(local_models.patch_model("o", "other-model", {"sampling_model": {"min": 1.1, "max": 0.3}}))
    with pytest.raises(local_models.LocalModelsError):
        asyncio.run(local_models.patch_model("o", "other-model", {"sampling_model": {"nope": 1}}))


def test_the_older_per_model_temperature_is_read_as_the_default():
    asyncio.run(local_models.patch_model("o", "other-model", {"sampling": {"think": {"temperature": 0.5}}}))
    assert model_sampling.record("other-model")["default_thinking"] == 0.5


def test_wire_carries_stops_with_wording_and_no_temperature():
    w = model_sampling.wire("other-model")
    assert w["style_adjustable"] and w["style_adjustable_thinking"]
    assert [o["id"] for o in w["style_options"]] == [-2, -1, 0, 1, 2]
    assert [o["id"] for o in w["style_options"] if o["default"]] == [0]
    assert w["style_options"][0]["label"]["en"] == "Precise" and w["style_options"][4]["label"]["it"] == "Molto creativo"
    assert "0.8" not in json.dumps(w)
    rows = {r["id"]: r for r in model_registry.visible("someone", "chat")}
    assert rows["qwen4-35b"]["style_adjustable"] is True and len(rows["qwen4-35b"]["style_options"]) == 5
    assert model_registry.default_row(model_registry.load())["style_options"]


def _cloud(kind, always=False, extra=None):
    th = {"always_on": True} if always else {}
    return SimpleNamespace(vendor=kind, thinking=th, sampling=extra or {}, paid=True)


@pytest.mark.parametrize("kind,always,think_ok,adj,adj_think,hi", [
    ("openai", False, False, True, False, 2.0),      # gpt-4.x style: adjustable; ignored once it reasons
    ("openai", True, False, False, False, 2.0),      # o-series / gpt-5: always reasons, ignores it
    ("anthropic", False, False, True, False, 1.0),   # max 1.0, fixed 1.0 with extended thinking
    ("gemini", False, True, True, True, 2.0),
    ("unknownvendor", False, False, False, False, 1.0),
])
def test_cloud_rules(kind, always, think_ok, adj, adj_think, hi):
    rec = model_sampling._clean_record(model_sampling._cloud_record(_cloud(kind, always), None))
    assert (rec["adjustable"], rec["adjustable_thinking"], rec["max"]) == (adj, adj_think, hi)


def test_an_api_model_of_an_unknown_vendor_keeps_its_temperature():
    """The registry file's API models (no `vendor`) and OpenRouter rows always sent 0.4: the slider hides, the field stays."""
    reg = SimpleNamespace(models={"x": _cloud(""), "or": _cloud("openrouter")})
    for m in ("x", "or"):
        assert model_sampling.temperature(m, False, 2, reg=reg) == 0.4
        assert model_sampling.temperature(m, True, -2, reg=reg) == 0.4
        assert model_sampling.wire(m, reg)["style_options"] == []


def test_cloud_temperature_is_none_when_the_provider_fixes_it(monkeypatch):
    reg = SimpleNamespace(models={"an": _cloud("anthropic"), "o1": _cloud("openai", True), "g": _cloud("gemini")})
    t = lambda m, th, s=0: model_sampling.temperature(m, th, s, reg=reg)      # noqa: E731
    assert t("an", False, 2) == 0.8 and t("an", False, -2) == 0.0 and t("an", True) is None
    assert t("o1", False) is None and t("o1", True) is None
    assert t("g", True, 2) == 0.8
    # an owner's edit is clamped to the provider's range, and a provider cannot be made adjustable by the owner
    rec = model_sampling._cloud_record(_cloud("anthropic", extra={"default_nothink": 5, "adjustable": False}), {"default_nothink": 5})
    assert model_sampling._clean_record(rec)["default_nothink"] == 1.0
    assert not model_sampling._cloud_record(_cloud("openai", True), {"adjustable": True})["adjustable"]


# ── the request ─────────────────────────────────────────────────────────────

def test_chat_request_carries_the_models_temperature_and_the_stop(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: False)
    tok = llm.SURFACE.set("chat")
    try:
        think = {"reasoning_effort": "high"}
        assert llm._payload([], None, "other-model", 10, template_kwargs=think)["temperature"] == 0.8
        assert llm._payload([], None, "other-model", 10, template_kwargs={"enable_thinking": False})["temperature"] == 0.6
        st = llm.STYLE.set(-2)
        try:
            assert llm._payload([], None, "other-model", 10, template_kwargs=think)["temperature"] == 0.4
            assert llm._payload([], None, "other-model", 10, template_kwargs=think, temperature=0.1)["temperature"] == 0.1
        finally:
            llm.STYLE.reset(st)
    finally:
        llm.SURFACE.reset(tok)
    # outside a chat turn nothing moves
    assert llm._payload([], None, "other-model", 10)["temperature"] == 0.4


def test_the_other_surfaces_keep_their_values(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: False)
    tok = llm.SURFACE.set("code")
    try:
        assert llm._payload([], None, "other-model", 10, template_kwargs={"enable_thinking": False})["temperature"] == 0.3
    finally:
        llm.SURFACE.reset(tok)


# ── storage: per conversation, per project ──────────────────────────────────

@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def test_style_is_stored_per_conversation_with_a_project_default(client, users):
    pr = client.post("/v1/history/projects", json={"name": "P"}, headers=A).json()
    assert pr["default_style"] is None
    pr = client.patch(f"/v1/history/projects/{pr['id']}", json={"default_style": 1}, headers=A).json()
    assert pr["default_style"] == 1
    conv = client.post("/v1/history/conversations", json={"project_id": pr["id"]}, headers=A).json()
    assert conv["style"] is None                                           # inherits the project's
    got = client.patch(f"/v1/history/conversations/{conv['id']}", json={"style": -2}, headers=A).json()
    assert got["style"] == -2
    assert client.patch(f"/v1/history/conversations/{conv['id']}", json={"style": 99}, headers=A).json()["style"] == 0
    assert client.patch(f"/v1/history/conversations/{conv['id']}", json={"style": None}, headers=A).json()["style"] is None
    assert client.patch(f"/v1/history/projects/{pr['id']}", json={"default_style": None}, headers=A).json()["default_style"] is None


def test_a_new_chat_can_start_with_a_stop_and_reports_the_effective_one(client, users):
    pr = client.post("/v1/history/projects", json={"name": "P"}, headers=A).json()
    client.patch(f"/v1/history/projects/{pr['id']}", json={"default_style": -1}, headers=A)
    inherit = client.post("/v1/history/conversations", json={"project_id": pr["id"]}, headers=A).json()
    assert inherit["style"] is None and inherit["style_effective"] == -1
    own = client.post("/v1/history/conversations", json={"project_id": pr["id"], "style": 2}, headers=A).json()
    assert own["style"] == 2 and own["style_effective"] == 2
    plain = client.post("/v1/history/conversations", json={}, headers=A).json()
    assert plain["style"] is None and plain["style_effective"] is None


def test_turn_resolution_request_then_chat_then_project(client, users):
    from assist.orchestration import turn
    from assist.history import service as history
    pr = client.post("/v1/history/projects", json={"name": "P"}, headers=A).json()
    client.patch(f"/v1/history/projects/{pr['id']}", json={"default_style": 2}, headers=A)
    conv = client.post("/v1/history/conversations", json={"project_id": pr["id"]}, headers=A).json()
    b = SimpleNamespace(conversation_id=conv["id"], new=False, project_id=pr["id"], meta={})
    assert turn._resolve_style(b, None) == 2                               # the project's
    assert turn._resolve_style(b, -1) == -1                                # the request wins ...
    assert history.store().get_conversation(conv["id"])["meta"]["style"] == -1      # ... and is kept on the chat
    assert turn._resolve_style(b, None) == -1                              # the chat's own
    assert turn._resolve_style(b, "junk") == 0
    assert turn._resolve_style(None, None) is None and turn._resolve_style(None, 1) == 1
    nb = SimpleNamespace(conversation_id="new", new=True, project_id=None, meta={"a": 1})
    assert turn._resolve_style(nb, 1) == 1 and nb.meta == {"a": 1, "style": 1}      # a NEW chat is created with it


def test_a_turn_sends_the_explicit_temperature(client, users, fake, monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: False)
    r = client.post("/v1/assist", json={"text": "hello", "style": 2}, headers=A)
    assert r.status_code == 200
    sent = [q for q in fake.llm_requests if "temperature" in q]
    assert sent and sent[-1]["temperature"] in (0.8 + 0.4, 0.6 + 0.4, 1.2, 1.0)
