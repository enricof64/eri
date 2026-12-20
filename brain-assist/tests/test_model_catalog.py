# SPDX-License-Identifier: MPL-2.0
"""ONE model catalog for ERI Chat and ERI Code (19/12 request: one picker, one thing to maintain).

`GET /v1/models/registry?use=chat|code` and `GET /v1/code/models` answer with the same structure: every row has the
same keys whatever the surface, the top-level keys are the same, and what differs (sliders, default row, pins,
on-device model, roles) is declared in `surface`. Fictional data only."""
import json

import pytest

from assist import model_catalog, model_registry
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_model_choice import base_env  # noqa: F401 (fixture)

LOCAL = [{"id": "dense-27b", "label": "Dense 27B", "uses": ["chat", "code"], "code_roles": ["executor", "planner"],
          "thinking": {"preset": "qwen3.8"}},
         {"id": "big-95b", "label": "Big 95B", "uses": ["chat", "code"]}]


@pytest.fixture
def env(base_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ASSIST_CHAT_MODELS", json.dumps(LOCAL))
    from assist import config
    config.reset()
    model_registry.reset()
    yield base_env
    config.reset()
    model_registry.reset()


def test_same_top_level_keys_for_every_surface(env, client):
    chat = client.get("/v1/models/registry?use=chat", headers=APP).json()
    code = client.get("/v1/models/registry?use=code", headers=APP).json()
    assert set(chat) == set(code)
    assert {"results", "defaults", "surface", "default_model", "auto", "attachments", "space_scoped"} <= set(chat)


def test_code_models_is_the_same_catalog(env, client):
    a = client.get("/v1/code/models", headers=APP).json()
    b = client.get("/v1/models/registry?use=code", headers=APP).json()
    assert a == b


def test_a_model_on_both_surfaces_has_the_same_row_keys(env, client):
    chat = {r["id"]: r for r in client.get("/v1/models/registry?use=chat", headers=APP).json()["results"]}
    code = {r["id"]: r for r in client.get("/v1/models/registry?use=code", headers=APP).json()["results"]}
    both = sorted(set(chat) & set(code))
    assert {"dense-27b", "big-95b"} <= set(both)
    for mid in both:
        # the code rows add what only Code needs (start option, caps by name); nothing a chat row has is missing
        assert set(chat[mid]) <= set(code[mid]), (mid, set(chat[mid]) - set(code[mid]))
        assert "code_roles" in chat[mid] and "description" in code[mid] or "description" not in chat[mid]
        assert chat[mid]["label"] == code[mid]["label"]


def test_surface_declares_what_differs(env, client):
    chat = client.get("/v1/models/registry?use=chat", headers=APP).json()["surface"]
    code = client.get("/v1/models/registry?use=code", headers=APP).json()["surface"]
    assert chat == model_catalog.surface("chat") and code == model_catalog.surface("code")
    assert chat["default_row"] is True and code["default_row"] is False        # Code always names its executor
    assert chat["on_device"] is True and code["on_device"] is False            # the phone's model has no server tools
    assert code["sliders"] == {"reasoning": True, "style": False} and chat["sliders"]["style"] is True
    assert code["roles"] == ["executor", "planner"] and chat["roles"] == []
    assert chat["pins"] is True and code["pins"] is True                       # the same cloud group as Chat


def test_surface_copy_is_not_shared():
    s = model_catalog.surface("code")
    s["sliders"]["style"] = True
    s["roles"].append("x")
    assert model_catalog.surface("code")["sliders"]["style"] is False and model_catalog.surface("code")["roles"] == ["executor", "planner"]
