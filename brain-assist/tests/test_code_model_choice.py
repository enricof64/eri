# SPDX-License-Identifier: MPL-2.0
"""ERI Code's model as ERI Chat's: model + reasoning, names instead of aliases, and the
change between prompts (SPEC §125). A fictional base model `base-27b` switched by
request parameters, with its LiteLLM aliases (`base-nothink`, `base-low`, …)."""
import json

import pytest

from assist import model_registry, steps
from assist.code import model_choice as mc
from assist.code import service as svc
from test_code import APP, _create, code_env  # noqa: F401 (fixture)

PARAMS = {"model": "base-27b", "off": {"enable_thinking": False},
          "levels": {"low": {"reasoning_effort": "low"}, "medium": {"reasoning_effort": "medium"},
                     "high": {"reasoning_effort": "xhigh"}},
          "default_level": "high"}


@pytest.fixture
def base_env(code_env, monkeypatch, tmp_path):  # noqa: F811
    prefs = tmp_path / "chat_prefs.json"
    prefs.write_text(json.dumps({"users": {"erin": {"reasoning_default": True, "reasoning_level": "high"}}}))
    for k, v in {"ASSIST_MODEL": "base-nothink", "ASSIST_MODEL_DEEP": "base-high", "CODE_MODEL": "base-nothink",
                 "ASSIST_MODEL_LABEL": "Base 27B", "ASSIST_REASONING_PARAMS": json.dumps(PARAMS),
                 "ASSIST_REASONING_LEVELS": "low=base-low,medium=base-medium,high=base-high",
                 "CHAT_PREFS_STORE": str(prefs)}.items():
        monkeypatch.setenv(k, v)
    from assist import config
    config.reset()
    model_registry.reset()
    yield {**code_env, "prefs": prefs}
    config.reset()
    model_registry.reset()


def _runner_create(env):
    return next(b for m, p, b in env["runner"].calls if m == "POST" and p == "/sessions")


class TestDescribe:
    def test_aliases_resolve_to_the_base_name_and_level(self, base_env):
        assert mc.describe("base-nothink") == {"id": "base-nothink", "model": "base-nothink", "label": "Base 27B",
                                               "reasoning": "off", "paid": False, "cloud": False}
        high = mc.describe("base-high")
        assert (high["model"], high["label"], high["reasoning"]) == ("base-nothink", "Base 27B", "high")
        assert mc.describe("base-low")["reasoning"] == "low"
        assert mc.describe("base-nothink@medium")["reasoning"] == "medium"
        assert mc.describe(None) is None

    def test_code_rows_named_with_caps_and_the_persons_start(self, base_env, client):
        d = client.get("/v1/code/models", headers=APP).json()
        rows = {r["id"]: r for r in d["results"]}
        base = rows["base-nothink"]
        assert base["label"] == "Base 27B"
        assert base["reasoning_options"] == ["off", "low", "medium", "high"]
        assert base["start_reasoning"] == "high"             # the chat preference
        deep = rows["base-high"]
        assert (deep["variant_of"], deep["variant_reasoning"], deep["label"]) == ("base-nothink", "high", "Base 27B")
        assert deep["reasoning_options"] == []

    def test_start_without_preference_is_the_model_default(self, base_env, client):
        base_env["prefs"].write_text("{}")
        rows = {r["id"]: r for r in client.get("/v1/code/models", headers=APP).json()["results"]}
        assert rows["base-nothink"]["start_reasoning"] == "off"


# the owner's ERI Code setting (local_models.DEFAULT_SAMPLING): lower than Chat, a person's own style wins
SAMPLING_THINK = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0}
SAMPLING_PLAIN = {"temperature": 0.3, "top_p": 0.95, "top_k": 20}


class TestCreate:
    def test_default_is_the_persons_chat_reasoning_through_the_alias(self, base_env, client):
        r = _create(client)
        assert r.status_code == 200, r.text
        body = _runner_create(base_env)
        # «Automatico» keeps its LiteLLM aliases: what a Code key listing only them can call
        assert body["model"] == "base-high"
        assert body["models"][0] == {"id": "base-high", "context_window": 122880, "max_tokens": 32768,
                                     "vision": False, "sampling": SAMPLING_THINK}
        info = r.json()["model_info"]
        assert (info["label"], info["reasoning"], info["model"]) == ("Base 27B", "high", "base-nothink")
        assert svc.row(r.json()["id"])["model"] == "base-high"

    def test_reasoning_off_is_the_plain_model(self, base_env, client):
        r = _create(client, model="base-nothink", reasoning="off")
        assert r.status_code == 200, r.text
        m = _runner_create(base_env)["models"][0]
        assert m == {"id": "base-nothink", "context_window": 122880, "max_tokens": 16384, "vision": False,
                     "sampling": SAMPLING_PLAIN}
        assert r.json()["model_info"]["reasoning"] == "off"

    def test_without_aliases_the_parameters_go_through_the_egress(self, base_env, client, monkeypatch):
        monkeypatch.delenv("ASSIST_REASONING_LEVELS")
        r = _create(client, reasoning="medium")
        assert r.status_code == 200, r.text
        m = _runner_create(base_env)["models"][0]
        assert m == {"id": "base-nothink@medium", "upstream": "base-27b", "context_window": 122880,
                     "max_tokens": 32768, "vision": False, "chat_template_kwargs": {"reasoning_effort": "medium"},
                     "sampling": SAMPLING_THINK}
        assert svc.row(r.json()["id"])["model"] == "base-nothink@medium"
        assert r.json()["model_info"]["label"] == "Base 27B"

    def test_unknown_option_resolves_to_the_default(self, base_env, client):
        # SPEC §831: an option the model lacks is its default, never an HTTP error
        r = _create(client, reasoning="turbo")
        assert r.status_code == 200, r.text

    def test_an_alias_keeps_its_own_thinking(self, base_env, client):
        r = _create(client, model="base-nothink", reasoning="low", planner_model="base-high")
        assert r.status_code == 200, r.text
        body = _runner_create(base_env)
        assert body["planner_model"] == "base-high"
        assert body["models"][1]["id"] == "base-high" and "upstream" not in body["models"][1]
        assert r.json()["planner_model_info"]["reasoning"] == "high"
        assert r.json()["model_info"]["reasoning"] == "low"


class TestChangeBetweenPrompts:
    def _session(self, base_env, client):
        r = _create(client)
        sid = r.json()["id"]
        base_env["runner"].route("POST", f"/sessions/{sid}/model")
        return sid

    def test_reasoning_only(self, base_env, client):
        sid = self._session(base_env, client)
        r = client.post(f"/v1/code/sessions/{sid}/model", json={"reasoning": "low"}, headers=APP)
        assert r.status_code == 200, r.text
        call = [b for m, p, b in base_env["runner"].calls if p == f"/sessions/{sid}/model"][-1]
        assert call["model"] == "base-low"
        assert call["models"][0]["max_tokens"] == 32768
        assert call["note"] == {"text": "Base 27B", "mode": "low"}
        assert call["keep_planner"] is True
        assert r.json()["model_info"]["reasoning"] == "low"
        assert svc.row(sid)["model"] == "base-low"

    def test_unchanged_reasoning_is_kept_when_only_the_model_is_named(self, base_env, client):
        sid = self._session(base_env, client)
        client.post(f"/v1/code/sessions/{sid}/model", json={"reasoning": "medium"}, headers=APP)
        r = client.post(f"/v1/code/sessions/{sid}/model", json={"model": "base-nothink"}, headers=APP)
        assert r.json()["model_info"]["reasoning"] == "medium"

    def test_busy_runner_answers_409(self, base_env, client, fake):
        import httpx
        sid = self._session(base_env, client)
        fake.routes[f"POST runner/sessions/{sid}/model"] = lambda req: httpx.Response(
            409, json={"error": {"code": "session.busy", "message": "working"}})
        r = client.post(f"/v1/code/sessions/{sid}/model", json={"reasoning": "off"}, headers=APP)
        assert r.status_code == 409
        assert svc.row(sid)["model"] == "base-high"      # nothing changed

    def test_bad_option_and_other_people(self, base_env, client):
        from conftest import bearer
        sid = self._session(base_env, client)
        assert client.post(f"/v1/code/sessions/{sid}/model", json={"reasoning": "x"}, headers=APP).status_code == 200
        assert client.post(f"/v1/code/sessions/{sid}/model", json={"reasoning": "off"},
                           headers=bearer("sbmcp_cleo")).status_code == 403


def test_alias_form_only_uses_the_aliases(code_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ASSIST_MODEL", "eri-nothink")
    monkeypatch.setenv("CODE_MODEL", "eri-nothink")      # the executor is named, not a built-in fallback
    monkeypatch.setenv("ASSIST_MODEL_DEEP", "eri-high")
    monkeypatch.delenv("ASSIST_REASONING_PARAMS", raising=False)
    monkeypatch.setenv("ASSIST_REASONING_LEVELS", "low=eri-low,high=eri-high")
    from assist import config
    config.reset()
    model_registry.reset()
    m = model_registry.load().models["eri-nothink"]
    assert mc.entry(m, "high")["id"] == "eri-high"
    assert mc.entry(m, "off")["id"] == "eri-nothink"
    assert "chat_template_kwargs" not in mc.entry(m, "low")
    config.reset()


def test_usage_folds_under_the_base_and_paid_strips_the_option():
    u = mc.by_base({"m@high": {"input": 3, "output": 1}, "m@off": {"input": 2, "output": 2}, "x": {"input": 1}})
    assert u == {"m": {"input": 5, "output": 3}, "x": {"input": 1}}
    assert mc.base_id("m@high") == "m" and mc.base_id("m") == "m"


def test_model_step_survives_sanitize():
    out = steps.sanitize([{"id": "model-1", "kind": "model", "name": "m@high", "text": "Base 27B",
                           "mode": "high", "status": "ok"}])
    assert out == [{"id": "model-1", "kind": "model", "name": "m@high", "text": "Base 27B", "mode": "high",
                    "status": "ok"}]
