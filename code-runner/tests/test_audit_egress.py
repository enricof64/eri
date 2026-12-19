# SPDX-License-Identifier: MPL-2.0
"""Audit 19/12: the egress proxy refuses remote image URLs and backend-steering keys, answers 400 to a non-object body,
and refuses an encoded dot/slash in a registry path."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import egress, tokens
from conftest import EGRESS_KEY


class Up:
    def __init__(self):
        self.bodies = []

    def __call__(self, req):
        if req.url.path.endswith("/priority"):
            return httpx.Response(200, json={"interactive": 0})
        self.bodies.append(json.loads(req.content))
        return httpx.Response(200, content=b'data: [DONE]\n\n', headers={"content-type": "text/event-stream"})


@pytest.fixture
def cl(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "k")
    monkeypatch.setenv("CODE_PRIORITY_URL", "")
    monkeypatch.setenv("CODE_LLAMA_SWAP_URL", "")
    up = Up()
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app) as c:
        yield c, up
    egress.TRANSPORT = None


def h():
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, "s1", ["eri-high"], 60)}


@pytest.mark.parametrize("raw", ["[1,2]", '"x"', '{"model":"eri-high","messages":[1]}'])
def test_non_object_body_is_400(cl, raw):
    c, _ = cl
    r = c.post("/v1/chat/completions", headers={**h(), "Content-Type": "application/json"}, content=raw)
    assert r.status_code == 400


def test_remote_image_url_is_refused():
    body = {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://10.0.0.5/x.png"}}]}]}
    assert egress.image_problem(body, 8 << 20, 20)


def test_backend_steering_keys_are_dropped(cl):
    c, up = cl
    r = c.post("/v1/chat/completions", headers=h(),
               json={"model": "eri-high", "messages": [], "api_base": "http://evil", "api_key": "x",
                     "fallbacks": ["a"], "litellm_params": {}, "temperature": 0.2})
    assert r.status_code == 200
    sent = up.bodies[0]
    assert sent["temperature"] == 0.2 and not ({"api_base", "api_key", "fallbacks", "litellm_params"} & set(sent))


def test_encoded_dots_in_a_registry_path_are_refused():
    conf = {"pypi": "https://pypi.org", "pypi_files": "https://files.pythonhosted.org", "npm": "https://registry.npmjs.org"}
    assert egress.registry_target(conf, "npm", "%252e%252e/x") is None
    assert egress.registry_target(conf, "npm", "a%2fb") is None
    assert egress.registry_target(conf, "npm", "left-pad") is not None
