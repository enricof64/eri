# SPDX-License-Identifier: AGPL-3.0-only
"""After a key is saved, the person picks WHICH of the provider's models to use, from the whole catalog, with
suggestions (SPEC §194). The catalog used to be cut at 300 in alphabetical order, so z-ai (GLM) and x-ai never showed;
the selection makes the provider's models exactly the ticked ones (add + remove, idempotent). Fictional ids only."""
import httpx
import pytest

from assist import paid_models
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import WEB, _add_provider, paid_env  # noqa: F401 (fixtures)

OR_KEY = "sk-or-FAKE-000000000000"


def _m(mid, created, pin=1.0, pout=2.0, tools=True, ctx=128000, name=None):
    return {"id": mid, "name": name or mid, "created": created, "context_length": ctx,
            "pricing": {"prompt": str(pin / 1e6), "completion": str(pout / 1e6)},
            "supported_parameters": (["tools", "temperature"] if tools else ["temperature"])}


CATALOG = (
    [_m("aaa/filler-%03d" % i, 1000 + i) for i in range(340)]                    # alphabetically BEFORE the vendors below
    + [_m("z-ai/glm-5", 5000, 0.6, 2.2), _m("z-ai/glm-4.6", 4000, 0.4, 1.6), _m("z-ai/glm-4.5", 3000, 0.3, 1.2),
       _m("z-ai/glm-4", 2000), _m("z-ai/glm-5:free", 5001, 0, 0), _m("z-ai/glm-5-preview", 5002),
       _m("deepseek/deepseek-v4-pro", 6000, 1.2, 4.0), _m("deepseek/deepseek-chat", 3000),
       _m("deepseek/deepseek-v4-flash", 6500), _m("google/gemini-3-pro", 7000, 2.0, 12.0),
       _m("google/gemini-3-pro-image", 7100), _m("google/gemini-3-flash", 7050, 0.3, 2.5),
       _m("x-ai/grok-5", 8000, 3.0, 15.0, tools=False), _m("moonshotai/kimi-k3", 8100, 0.6, 2.5)]
)


@pytest.fixture
def orouter(client, code_env, paid_env, fake):  # noqa: F811
    fake.routes["GET openrouter.test/api/v1/models"] = lambda req: httpx.Response(200, json={"data": CATALOG})
    pid = _add_provider(client, kind="openrouter", key=OR_KEY, budget=50.0).json()["id"]
    return {"pid": pid, "litellm": paid_env["litellm"], "deleted": paid_env["deleted"]}


def _catalog(client, pid):
    r = client.get(f"/v1/models/paid/providers/{pid}/catalog", headers=WEB)
    assert r.status_code == 200, r.text
    return r.json()["results"]


def _select(client, pid, upstreams, headers=WEB):
    return client.post(f"/v1/models/paid/providers/{pid}/selection", headers=headers, json={"upstreams": upstreams})


def test_the_whole_catalog_comes_back_not_the_first_300(client, orouter):
    rows = _catalog(client, orouter["pid"])
    assert len(rows) == len(CATALOG) > 300
    ids = {r["upstream"] for r in rows}
    assert {"z-ai/glm-5", "x-ai/grok-5", "moonshotai/kimi-k3"} <= ids
    glm = next(r for r in rows if r["upstream"] == "z-ai/glm-5")
    assert glm["vendor"] == "z-ai" and glm["created"] == 5000 and glm["tools"] is True
    assert glm["cost"]["input_per_mtok"] == pytest.approx(0.6)
    assert next(r for r in rows if r["upstream"] == "x-ai/grok-5")["tools"] is False
    assert next(r for r in rows if r["upstream"] == "z-ai/glm-5:free")["free"] is True


def test_recommendations_are_the_newest_plain_tool_capable_models_of_the_favoured_vendors(client, orouter):
    rec = {r["upstream"] for r in _catalog(client, orouter["pid"]) if r.get("recommended")}
    # GLM: the newest three that are plain, priced, with tools — not the :free, the -preview, nor the old one
    assert {"z-ai/glm-5", "z-ai/glm-4.6", "z-ai/glm-4.5"} <= rec
    assert not rec & {"z-ai/glm-5:free", "z-ai/glm-5-preview", "z-ai/glm-4"}
    assert {"deepseek/deepseek-v4-flash", "deepseek/deepseek-v4-pro"} <= rec and "deepseek/deepseek-chat" not in rec
    # Google: no image model; no tool support (grok-5) = not recommended for ERI Code
    assert "google/gemini-3-pro" in rec and "google/gemini-3-pro-image" not in rec
    assert "x-ai/grok-5" not in rec
    assert not any(u.startswith("aaa/") for u in rec)                    # an unknown vendor is never suggested


def test_the_selection_registers_exactly_the_ticked_models(client, orouter):
    r = _select(client, orouter["pid"], ["z-ai/glm-5", "deepseek/deepseek-v4-pro", "x-ai/grok-5"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert sorted(m["upstream"] for m in out["added"]) == ["deepseek/deepseek-v4-pro", "x-ai/grok-5", "z-ai/glm-5"]
    assert out["removed"] == [] and out["skipped"] == []
    by = {m["upstream"]: m for m in out["models"]}
    # a model with tools serves chat AND code; one without tools is chat-only
    assert by["z-ai/glm-5"]["uses"] == ["chat", "code"] and by["x-ai/grok-5"]["uses"] == ["chat"]
    assert by["x-ai/grok-5"]["code_roles"] == []
    assert by["z-ai/glm-5"]["cost"]["input_per_mtok"] == pytest.approx(0.6)       # the catalog's price
    assert sorted(m["model_name"] for m in orouter["litellm"]) == sorted(
        f"{orouter['pid']}/{u}" for u in ("z-ai/glm-5", "deepseek/deepseek-v4-pro", "x-ai/grok-5"))


def test_the_selection_is_idempotent_and_removes_what_is_unticked(client, orouter):
    pid = orouter["pid"]
    _select(client, pid, ["z-ai/glm-5", "z-ai/glm-4.6"])
    n = len(orouter["litellm"])
    again = _select(client, pid, ["z-ai/glm-5", "z-ai/glm-4.6"]).json()
    assert again["added"] == [] and again["removed"] == [] and len(orouter["litellm"]) == n
    shrunk = _select(client, pid, ["z-ai/glm-5"]).json()
    assert shrunk["removed"] == ["z-ai/glm-4.6"] and [m["upstream"] for m in shrunk["models"]] == ["z-ai/glm-5"]
    assert len(orouter["deleted"]) == 1                                  # LiteLLM forgot it too
    assert _select(client, pid, []).json()["models"] == []


def test_models_the_catalog_cannot_register_are_skipped_with_the_reason(client, orouter):
    out = _select(client, orouter["pid"], ["z-ai/glm-5", "no/such-model"]).json()
    assert [m["upstream"] for m in out["added"]] == ["z-ai/glm-5"]
    assert out["skipped"] == [{"upstream": "no/such-model", "reason": "not_in_catalog"}]


def test_a_priceless_model_is_skipped_never_registered_at_zero(client, orouter, fake):
    fake.routes["GET openrouter.test/api/v1/models"] = lambda req: httpx.Response(200, json={"data": [
        {"id": "vendor/no-price", "name": "No price", "context_length": 100000}]})
    out = _select(client, orouter["pid"], ["vendor/no-price"]).json()
    assert out["added"] == [] and out["skipped"] == [{"upstream": "vendor/no-price", "reason": "no_price"}]
    assert paid_models.models() == []


def test_too_many_is_refused_before_anything_changes(client, orouter):
    many = [r["upstream"] for r in _catalog(client, orouter["pid"])][:paid_models.MAX_MODELS_PER_PROVIDER + 1]
    r = _select(client, orouter["pid"], many)
    assert r.status_code == 409 and r.json()["error"]["code"] == "models.too_many"
    assert paid_models.models() == []


def test_only_the_dashboard_owner_of_the_key_may_select(client, orouter):
    assert _select(client, orouter["pid"], ["z-ai/glm-5"], headers=APP).status_code == 403          # an app token
    assert _select(client, orouter["pid"], ["z-ai/glm-5"], headers=bearer("sbmcp_cleo")).status_code in (403, 404)
    assert _select(client, "pdoesnotexist", ["z-ai/glm-5"]).status_code == 404
    assert paid_models.models() == []
