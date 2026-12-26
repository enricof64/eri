# SPDX-License-Identifier: MPL-2.0
"""ERI Code's catalog against the runner's router key (19/12).

The real case: the base model's reasoning goes by request parameters (`ASSIST_REASONING_PARAMS` with
`model: local`), so a Code session with reasoning on calls LiteLLM as `local`, not as the catalog id. The
Code key listed only the `eri-*` aliases: LiteLLM answered a bare 403 `key_model_access_denied`. Here a
fictional `base-27b` plays `local`, with NO level aliases (so every level goes by parameters)."""
import asyncio
import json

import httpx
import pytest

from assist import model_registry
from assist.code import key_access
from test_code import APP, _create, code_env  # noqa: F401 (fixture)

PARAMS = {"model": "base-27b", "off": {"enable_thinking": False},
          "levels": {"low": {"reasoning_effort": "low"}, "high": {"reasoning_effort": "high"}},
          "default_level": "high"}


@pytest.fixture
def key_env(code_env, monkeypatch):  # noqa: F811
    for k, v in {"ASSIST_MODEL": "base-nothink", "ASSIST_MODEL_DEEP": "base-high", "CODE_MODEL": "base-nothink",
                 "ASSIST_MODEL_LABEL": "Base 27B", "ASSIST_REASONING_PARAMS": json.dumps(PARAMS)}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ASSIST_REASONING_LEVELS", raising=False)
    from assist import config
    config.reset()
    model_registry.reset()
    key_access.reset()
    allowed = {"ids": None}

    def upstream_models(req: httpx.Request):
        assert req.headers["authorization"] == "Bearer rt"
        if allowed["ids"] is None:
            return httpx.Response(404, json={"error": {"code": "not_found", "message": "older runner"}})
        return httpx.Response(200, json={"models": allowed["ids"]})

    code_env["runner"].fake.routes["GET runner/egress/upstream-models"] = upstream_models
    yield {**code_env, "allowed": allowed}
    key_access.reset()
    config.reset()
    model_registry.reset()


def _rows(client):
    r = client.get("/v1/code/models", headers=APP)
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()["results"]}


def test_needs_resolves_what_the_session_really_calls(key_env):
    reg = model_registry.load()
    need = key_access.needs(reg.models["base-nothink"], reg)
    # off is the alias itself; every level goes out as the parameter model's upstream
    assert need == {"off": "base-nothink", "low": "base-27b", "high": "base-27b"}


def test_a_key_without_the_upstream_hides_the_levels_and_marks_the_alias(key_env, client):
    key_env["allowed"]["ids"] = ["base-nothink"]          # the eri-* aliases only, as the real key had
    rows = _rows(client)
    base = rows["base-nothink"]
    assert base["available"] is True
    assert base["reasoning_options"] == ["off"]
    assert set(base["reasoning_denied"]) == {"low", "high"}
    assert base["start_reasoning"] in (None, "off")
    assert "base-27b" in base["key_note"]
    deep = rows["base-high"]
    assert deep["available"] is False and "base-high" in deep["reason"]


def test_create_with_a_refused_level_is_a_clear_422(key_env, client):
    key_env["allowed"]["ids"] = ["base-nothink", "base-high"]
    r = _create(client, model="base-nothink", reasoning="high")
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "code.model_key" and "base-27b" in err["message"]
    assert not [c for c in key_env["runner"].calls if c[:2] == ("POST", "/sessions")]   # nothing started


def test_create_passes_when_the_key_allows_it(key_env, client):
    key_env["allowed"]["ids"] = ["base-nothink", "base-high", "base-27b"]
    r = _create(client, model="base-nothink", reasoning="high")
    assert r.status_code == 200, r.text
    rows = _rows(client)
    assert rows["base-nothink"]["reasoning_options"] == ["off", "low", "high"]
    assert "reasoning_denied" not in rows["base-nothink"]


def test_unknown_key_fails_open(key_env, client):
    # an older runner (no endpoint) or LiteLLM down: nothing hidden, nothing refused here
    r = _create(client, model="base-nothink", reasoning="high")
    assert r.status_code == 200, r.text
    assert "reasoning_denied" not in _rows(client)["base-nothink"]


def test_doctor_names_each_refused_model(key_env):
    key_env["allowed"]["ids"] = ["base-nothink"]
    problems = asyncio.run(key_access.check())
    assert "base-nothink@high -> base-27b" in problems and "base-nothink@low -> base-27b" in problems
    assert any(p.startswith("base-high") for p in problems)
    assert key_access.status()["problems"] == problems


def test_a_widened_key_clears_the_doctor_at_once(key_env, client):
    key_env["allowed"]["ids"] = ["base-nothink"]
    assert asyncio.run(key_access.check())
    key_env["allowed"]["ids"] = ["base-nothink", "base-high", "base-27b"]
    asyncio.run(key_access.allowed(fresh=True))
    assert key_access.status()["problems"] == []


def test_a_runtime_registered_id_the_key_allows_is_not_flagged(key_env, client):
    """The runner merges the key's own allow-list (`/key/info`) into what it reports, so an id that the router's
    `/v1/models` never lists (a provider-bundle id) is not flagged when the key may call it."""
    key_env["allowed"]["ids"] = ["base-nothink", "base-high", "base-27b", "bundle-a/vendor/model-x"]
    rows = _rows(client)
    assert rows["base-nothink"]["available"] is True
    assert "reasoning_denied" not in rows["base-nothink"]
    assert asyncio.run(key_access.check()) == []


def test_refusal_wording_names_the_router_key(key_env, client):
    key_env["allowed"]["ids"] = ["x"]
    rows = _rows(client)
    texts = " ".join(str(r.get("reason") or "") + str(r.get("key_note") or "") for r in rows.values())
    assert "router key" in texts and "LiteLLM" not in texts


def test_a_malformed_runner_answer_fails_open(key_env, client):
    key_env["runner"].fake.routes["GET runner/egress/upstream-models"] = lambda req: httpx.Response(200, json={"models": "oops"})
    key_access.reset()
    rows = _rows(client)
    assert all(r.get("available", True) for r in rows.values())
