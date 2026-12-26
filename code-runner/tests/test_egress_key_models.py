# SPDX-License-Identifier: MPL-2.0
"""ERI Code's model catalog vs the LiteLLM key (19/12): the egress proxy says which models its key may call,
and a model the key refuses comes back as a named error instead of LiteLLM's bare 403."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import egress, tokens
from conftest import EGRESS_KEY

DENIED = {"error": {"message": "The requested model 'local' is not available for this API key, or the model name "
                               "is invalid.", "type": "key_model_access_denied", "code": "403"}}


class Up:
    def __init__(self, allowed, key_info=None):
        self.allowed = allowed
        self.key_info = key_info          # (status, json) answered on /key/info; None = 404
        self.lists = 0

    def __call__(self, req):
        if req.url.path.endswith("/priority"):
            return httpx.Response(200, json={"interactive": 0})
        if req.url.path.endswith("/key/info"):
            st, body = self.key_info or (404, {"detail": "not found"})
            return httpx.Response(st, json=body)
        if req.url.path.endswith("/models"):
            self.lists += 1
            assert req.headers["authorization"] == "Bearer the-litellm-key"
            return httpx.Response(200, json={"data": [{"id": m} for m in self.allowed]})
        body = json.loads(req.content)
        if body["model"] not in self.allowed:
            return httpx.Response(403, json=DENIED)
        return httpx.Response(200, content=b"data: [DONE]\n\n", headers={"content-type": "text/event-stream"})


@pytest.fixture
def cl(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "the-litellm-key")
    monkeypatch.setenv("CODE_PRIORITY_URL", "")
    monkeypatch.setenv("CODE_LLAMA_SWAP_URL", "")
    up = Up(["eri-nothink", "eri-high"])
    egress.TRANSPORT = httpx.MockTransport(up)
    egress._UPSTREAM_MODELS.update(at=0.0, ids=None)
    with TestClient(egress.app) as c:
        yield c, up
    egress.TRANSPORT = None
    egress._UPSTREAM_MODELS.update(at=0.0, ids=None)


def _with(monkeypatch, up):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "the-litellm-key")
    monkeypatch.setenv("CODE_PRIORITY_URL", "")
    monkeypatch.setenv("CODE_LLAMA_SWAP_URL", "")
    egress.TRANSPORT = httpx.MockTransport(up)
    egress._UPSTREAM_MODELS.update(at=0.0, ids=None)
    return TestClient(egress.app)


def _ids(c):
    r = c.get("/upstream-models", headers=tok(()))
    assert r.status_code == 200
    return r.json()["models"]


def test_key_info_adds_models_missing_from_v1_models(monkeypatch):
    up = Up(["eri-nothink"], (200, {"info": {"models": ["eri-nothink", "bundle-a/vendor/model-x"]}}))
    with _with(monkeypatch, up) as c:
        assert _ids(c) == ["bundle-a/vendor/model-x", "eri-nothink"]


def test_key_info_top_level_models_shape(monkeypatch):
    up = Up(["eri-nothink"], (200, {"models": ["bundle-a/vendor/model-x"]}))
    with _with(monkeypatch, up) as c:
        assert _ids(c) == ["bundle-a/vendor/model-x", "eri-nothink"]


@pytest.mark.parametrize("ki", [None, (404, {}), (500, {}), (200, {"info": {"models": []}}),
                                (200, {"info": {"models": "all"}}), (200, ["x"]), (200, {"info": 3})])
def test_key_info_missing_or_malformed_falls_back_to_v1_models(monkeypatch, ki):
    up = Up(["eri-nothink", "eri-high"], ki)
    with _with(monkeypatch, up) as c:
        assert _ids(c) == ["eri-high", "eri-nothink"]


def test_key_info_not_json_falls_back(monkeypatch):
    class U(Up):
        def __call__(self, req):
            if req.url.path.endswith("/key/info"):
                return httpx.Response(200, content=b"<html>")
            return super().__call__(req)
    with _with(monkeypatch, U(["eri-nothink"])) as c:
        assert _ids(c) == ["eri-nothink"]


def test_v1_models_down_but_key_info_ok_still_answers(monkeypatch):
    class U(Up):
        def __call__(self, req):
            if req.url.path.endswith("/v1/models"):
                return httpx.Response(500)
            return super().__call__(req)
    with _with(monkeypatch, U([], (200, {"info": {"models": ["m1"]}}))) as c:
        assert _ids(c) == ["m1"]


def test_both_down_is_502(monkeypatch):
    class U(Up):
        def __call__(self, req):
            return httpx.Response(500)
    with _with(monkeypatch, U([])) as c:
        assert c.get("/upstream-models", headers=tok(())).status_code == 502


def tok(models=("eri-nothink",)):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, "s1", list(models), 60)}


def test_upstream_models_lists_what_the_key_allows_and_caches(cl):
    c, up = cl
    r = c.get("/upstream-models", headers=tok(()))
    assert r.status_code == 200 and r.json()["models"] == ["eri-high", "eri-nothink"]
    assert "the-litellm-key" not in r.text
    assert c.get("/upstream-models", headers=tok(())).json()["cached"] is True
    assert up.lists == 1


def test_upstream_models_needs_a_token(cl):
    c, _ = cl
    assert c.get("/upstream-models").status_code == 401
    assert c.get("/upstream-models", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_a_model_the_key_refuses_is_a_named_error(cl):
    c, _ = cl
    # a session whose model goes upstream as `local` (reasoning by parameters), which the key does not list
    t = tokens.mint(EGRESS_KEY, "s1", ["eri-nothink@high"], 60,
                    routes={"eri-nothink@high": {"model": "local", "kw": {"reasoning_effort": "high"}}})
    r = c.post("/v1/chat/completions", headers={"Authorization": "Bearer " + t},
               json={"model": "eri-nothink@high", "messages": []})
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "egress.model_not_allowed_by_key"
    assert "'local'" in err["message"] and "eri-nothink@high" in err["message"]


def test_an_allowed_model_still_streams(cl):
    c, _ = cl
    r = c.post("/v1/chat/completions", headers=tok(), json={"model": "eri-nothink", "messages": []})
    assert r.status_code == 200


def test_key_denied_only_matches_litellm_key_refusals():
    assert egress.key_denied(403, json.dumps(DENIED).encode())
    assert not egress.key_denied(400, json.dumps(DENIED).encode())
    assert not egress.key_denied(403, b'{"error": {"message": "budget exceeded"}}')
