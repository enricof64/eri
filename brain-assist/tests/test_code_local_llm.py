# SPDX-License-Identifier: MPL-2.0
"""SPEC §93.5: the `eri` CLI's models, relayed to code-egress.

The runner (`POST /egress-tokens`) and code-egress are httpx MockTransport
routes; the person is the ERI Code owner from their own clients, as in
test_code.py.
"""
import json

import httpx
import pytest

from assist import model_registry
from assist.code import local_llm

from conftest import bearer

APP = bearer("sbmcp_app")
CLI = bearer("sbmcp_cli")


@pytest.fixture
def local(fake, tmp_path, monkeypatch):
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "erin",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0", "MODEL_REGISTRY_FILE": "", "CODE_MODEL": "eri-nothink",
                 "CODE_LOCAL_LLM": "1", "CODE_EGRESS_URL": "http://code-egress:8080/v1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("CODE_TOKEN_NAMES", raising=False)
    model_registry.reset()
    local_llm.reset()
    fake.add_token("sbmcp_app", "erin+family", ["erin", "family"], name="app-erin")
    fake.add_token("sbmcp_cli", "erin+family", ["erin", "family"], name="eri-cli-erin-mac")
    fake.add_token("sbmcp_hermes", "erin+family", ["erin", "family"], name="hermes-erin")
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"], name="app-cleo")
    st = {"minted": [], "relayed": [], "egress_status": 200}

    def mint(req: httpx.Request):
        assert req.headers["authorization"] == "Bearer rt"
        body = json.loads(req.content)
        st["minted"].append(body)
        return httpx.Response(200, json={"token": f"ecs1.tok{len(st['minted'])}.sig", "expires_in": body["ttl_s"]})

    def egress(req: httpx.Request):
        body = json.loads(req.content)
        st["relayed"].append({"auth": req.headers["authorization"], "body": body})
        if st["egress_status"] == 401 and len(st["relayed"]) == 1:
            return httpx.Response(401, json={"error": {"code": "egress.token"}})
        sse = (b'data: {"choices":[{"delta":{"content":"Ciao"}}]}\n\n'
               b'data: [DONE]\n\n')
        return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

    fake.routes["POST runner/egress-tokens"] = mint
    fake.routes["POST code-egress/v1/chat/completions"] = egress
    yield st
    model_registry.reset()
    local_llm.reset()


def _chat(client, headers=CLI, **kw):
    body = {"model": "eri-nothink", "stream": True, "messages": [{"role": "user", "content": "ciao"}], **kw}
    return client.post("/v1/code/llm/v1/chat/completions", json=body, headers=headers)


def test_models_are_the_callers_code_executors(client, local):
    d = client.get("/v1/code/llm/v1/models", headers=CLI).json()
    assert d["object"] == "list"
    assert [m["id"] for m in d["data"]] == ["eri-nothink", "eri-high"]
    assert {"context_window", "max_tokens", "name"} <= set(d["data"][0])


def test_chat_is_relayed_to_egress_with_a_local_token(client, local):
    r = _chat(client)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    assert b"Ciao" in r.content and b"[DONE]" in r.content
    minted = local["minted"][0]
    assert minted["sid"].startswith("local-") and minted["ttl_s"] == local_llm.TOKEN_TTL_S
    assert sorted(minted["models"]) == ["eri-high", "eri-nothink"]
    rel = local["relayed"][0]
    assert rel["auth"] == "Bearer ecs1.tok1.sig"
    assert rel["body"]["model"] == "eri-nothink" and rel["body"]["messages"][0]["content"] == "ciao"
    # the egress token is reused, not minted per call
    assert _chat(client).status_code == 200
    assert len(local["minted"]) == 1


def test_an_expired_token_is_replaced_once(client, local):
    local["egress_status"] = 401
    r = _chat(client)
    assert r.status_code == 200
    assert len(local["minted"]) == 2
    assert local["relayed"][1]["auth"] == "Bearer ecs1.tok2.sig"


def test_one_egress_session_per_person_and_client(client, local):
    assert _chat(client, headers=CLI).status_code == 200
    assert _chat(client, headers=APP).status_code == 200
    sids = {m["sid"] for m in local["minted"]}
    assert len(sids) == 2


def test_who_may(client, local, monkeypatch):
    # another person, and a token of the owner that is not one of their clients
    assert _chat(client, headers=bearer("sbmcp_cleo")).status_code == 403
    assert _chat(client, headers=bearer("sbmcp_hermes")).status_code == 403
    assert client.get("/v1/code/llm/v1/models", headers=bearer("sbmcp_cleo")).status_code == 403
    assert client.get("/v1/code/llm/v1/models").status_code == 401
    assert local["minted"] == [] and local["relayed"] == []
    monkeypatch.setenv("CODE_LOCAL_LLM", "")
    assert client.get("/v1/code/llm/v1/models", headers=CLI).status_code == 404


def test_unknown_model_and_bad_body(client, local):
    r = _chat(client, model="gpt-who")
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.model"
    r = client.post("/v1/code/llm/v1/chat/completions", content=b"not json", headers=CLI)
    assert r.status_code == 400
    assert local["relayed"] == []


def test_egress_down_is_a_502(client, local, fake):
    def down(req):
        raise httpx.ConnectError("boom")
    fake.routes["POST code-egress/v1/chat/completions"] = down
    r = _chat(client)
    assert r.status_code == 502 and r.json()["error"]["code"] == "code.egress_down"
