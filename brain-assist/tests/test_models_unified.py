# SPDX-License-Identifier: AGPL-3.0-only
"""One model list for ERI Chat and ERI Code, named once, and an API key that brings its models
(regression, 2026-11-14).

Before: a saved Claude key created a provider and NO model, so the pickers listed nothing of it; the
local model showed up as «Auto», «ERI» and «ERI (ragiona)» (three names for one Qwen), and Chat and
Code listed different things. Now the local model is one row «<name>» (its `locale-1-high` /
`eri-high` aliases fold into it) and the API models carry their own short names, in both lists; where a model runs
is a coloured tag the clients draw (SPEC §197).
Fictional data only; the provider and LiteLLM are httpx MockTransport routes."""
import json

import httpx
import pytest

from assist import model_registry as mr
from assist import paid_models
from assist.code import model_choice as mc
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import KEY, WEB, _add_model, _add_provider, paid_env  # noqa: F401 (fixtures)

CATALOG = [{"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "max_input_tokens": 1000000},
           {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "max_input_tokens": 1000000},
           {"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5", "max_input_tokens": 1000000},
           {"id": "claude-sonnet-4-6", "display_name": "Claude Sonnet 4.6"},       # no known price
           {"id": "claude-fable-5-1", "display_name": "Claude Fable 5.1"}]         # priced, not seeded


@pytest.fixture
def anthropic(paid_env, fake):  # noqa: F811
    fake.routes["GET anthropic.test/v1/models"] = lambda req: (
        httpx.Response(200, json={"data": CATALOG}) if req.headers.get("x-api-key") == KEY
        else httpx.Response(401, json={"error": {"message": "invalid x-api-key"}}))
    return paid_env


# ── the key brings its models ───────────────────────────────────────────────

def test_saving_a_key_registers_the_recommended_models(client, code_env, anthropic):  # noqa: F811
    r = _add_provider(client)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert sorted(m["upstream"] for m in r.json()["seeded"]) == [
        "claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"]
    assert sorted(m["model_name"] for m in anthropic["litellm"]) == sorted(
        f"{pid}/{u}" for u in ("claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"))
    # priced models only: the unpriced and the not-recommended ones are the person's to add
    assert not any("sonnet-4-6" in m["model_name"] or "fable" in m["model_name"] for m in anthropic["litellm"])
    stored = {m["upstream"]: m for m in paid_models.models()}
    assert stored["claude-opus-5-5"]["label"] == "Claude Opus 5.5"
    assert json.loads(stored["claude-opus-5-5"]["cost"])["input_per_mtok"] == 4.0


def test_seed_is_idempotent_and_repairs_an_old_key(client, code_env, anthropic):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    n = len(anthropic["litellm"])
    again = client.post(f"/v1/models/paid/providers/{pid}/seed", headers=WEB)
    assert again.status_code == 200 and again.json() == {"seeded": []}
    assert len(anthropic["litellm"]) == n
    # a key saved before the seed existed: no model yet -> the endpoint registers them
    for m in paid_models.models():
        paid_models._q("DELETE FROM paid_models WHERE id=?", (m["id"],))
    fixed = client.post(f"/v1/models/paid/providers/{pid}/seed", headers=WEB)
    assert len(fixed.json()["seeded"]) == 3
    assert client.post(f"/v1/models/paid/providers/{pid}/seed", headers=APP).status_code == 403   # web only


def test_a_litellm_refusal_never_blocks_the_key(client, code_env, anthropic, fake):  # noqa: F811
    fake.routes["POST llm/model/new"] = lambda req: httpx.Response(500, json={"error": {"message": "no db"}})
    r = _add_provider(client)
    assert r.status_code == 200 and r.json()["seeded"] == []
    assert len(paid_models.providers()) == 1 and paid_models.models() == []


def test_chat_and_code_list_the_same_api_models_with_the_same_names(client, code_env, anthropic):  # noqa: F811
    _add_provider(client)
    chat = client.get("/v1/models/registry?use=chat", headers=APP).json()["results"]
    code = client.get("/v1/code/models", headers=APP).json()["results"]
    api = lambda rows: {m["id"]: m["label"] for m in rows if m["paid"]}  # noqa: E731
    assert len(api(chat)) == 3 and api(chat) == api(code)
    assert "Claude Opus 5.5" in api(chat).values()
    # another person never sees them
    other = client.get("/v1/models/registry?use=chat", headers=bearer("sbmcp_cleo")).json()["results"]
    assert not any(m["paid"] for m in other)


# ── the local model is named once ───────────────────────────────────────────

@pytest.fixture
def prod_like(code_env, monkeypatch):  # noqa: F811
    """The live naming: chat default `base-nothink`, Code executor `locale-1-high`, planner `base-high`."""
    for k, v in {"ASSIST_MODEL": "base-nothink", "ASSIST_MODEL_DEEP": "base-high", "CODE_MODEL": "locale-1-high",
                 "ASSIST_MODEL_LABEL": "Qwen 3.8 27B",
                 "ASSIST_REASONING_LEVELS": "low=base-low,medium=base-medium,high=base-high"}.items():
        monkeypatch.setenv(k, v)
    from assist import config
    config.reset()
    mr.reset()
    yield
    config.reset()
    mr.reset()


def test_local_model_is_one_row_named_once(client, prod_like):  # noqa: F811
    chat = client.get("/v1/models/registry?use=chat", headers=APP).json()
    code = client.get("/v1/code/models", headers=APP).json()
    assert chat["default_model"]["label"] == "Qwen 3.8 27B"
    # the chat's picker lists no alias of the local model: no «ERI», no «ERI (ragiona)»
    assert [m["id"] for m in chat["results"]] == []
    base = next(m for m in code["results"] if m["id"] == "base-nothink")
    assert base["label"] == chat["default_model"]["label"]
    assert base["reasoning_options"] == chat["default_model"]["reasoning_options"]
    # Code's executor / planner aliases fold into it (the clients hide rows with `variant_of`)
    variants = {m["id"]: m for m in code["results"] if m.get("variant_of")}
    assert set(variants) == {"locale-1-high", "base-high"}
    assert {v["variant_of"] for v in variants.values()} == {"base-nothink"}
    assert {v["label"] for v in variants.values()} == {"Qwen 3.8 27B"}
    assert variants["locale-1-high"]["variant_reasoning"] == "high"
    # ... and the defaults the server uses for a new session stay as they were
    assert code["defaults"] == {"code_executor": "locale-1-high", "code_planner": "base-high"}


def test_a_stored_locale_alias_is_described_as_the_base_model(prod_like):
    d = mc.describe("locale-1-high")
    assert (d["model"], d["label"], d["reasoning"]) == ("base-nothink", "Qwen 3.8 27B", "high")
    assert mc.describe("locale-1-nothink")["reasoning"] == "off"
    assert mc.describe("locale-1-medium")["reasoning"] == "medium"


# ── the naming rule ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("label,paid,out", [
    ("Qwen 3.8 27B", False, "Qwen 3.8 27B"),
    ("Claude Opus 5.5", True, "Claude Opus 5.5"),
    ("Qwen 3.8 27B - locale", False, "Qwen 3.8 27B"),                    # an old tail goes
    ("Claude Opus 5.5 - API", True, "Claude Opus 5.5"),
    ("Claude Opus 5.5 · API", True, "Claude Opus 5.5"),
    ("Google: Gemini 4 Hydrogen", True, "Gemini 4 Hydrogen"),           # an aggregator's company prefix goes
    ("MoonshotAI: Kimi K3.1 Pro - API", True, "Kimi K3.1 Pro"),
    ("Z.ai: GLM 5.3 Prime", True, "GLM 5.3 Prime"),
    ("Qwen: Qwen3.8 Max Prime", True, "Qwen3.8 Max Prime"),
    ("ERI (ragiona)", False, "ERI (ragiona)"),
    ("Note: a local model keeps its colon", False, "Note: a local model keeps its colon"),
    ("", False, ""),
])
def test_display_name(label, paid, out):
    assert mr.display_name(label, paid) == out


@pytest.mark.parametrize("mid,opt", [("locale-1-high", "high"), ("locale-2-low", "low"),
                                     ("locale-1-nothink", "off"), ("locale-1", None),
                                     ("eri-high", None), ("alice", None), (None, None)])
def test_local_variant(mid, opt):
    assert mr.local_variant(mid) == opt
