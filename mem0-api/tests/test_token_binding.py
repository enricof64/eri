# SPDX-License-Identifier: AGPL-3.0-only
"""MCP tokens bound to one project and narrowed to capabilities (SPEC §65).

* minting: a project of the token's space the issuer reads (a project-scoped
  member may now mint for one of their projects), known capabilities only;
* using: the project narrows the space like a project-scoped membership (an
  owner's token sees only that project's memories); capabilities refuse
  every route outside them (unmapped routes too), `/v1/me` always answers;
* verify: a project that is gone, or no longer readable, kills the token.
Fictional people only."""
from __future__ import annotations

import hashlib
import time

import pytest

import conftest
import rest_auth
from conftest import FAKE_DB, srv
from test_spaces_resolution import (AG2, H, P_WORK2, PA, SC2, WS, WS2,  # noqa: F401
                                    spaces_world, texts)

T_PROJ = "sbmcp_test_alice_acme_only"


def _bind(token, row):
    h = hashlib.sha256(token.encode()).hexdigest()
    conftest.TOKENS[token] = (row[0], row[1])
    rest_auth._cache[h] = (time.time() + 3600, row[1])
    prev = FAKE_DB.handler

    def handler(sql, params):
        s = " ".join(sql.split())
        if "UPDATE mcp_tokens SET last_used_at" in s and params and params[0] == h:
            return [row]
        return prev(sql, params) if prev else None
    FAKE_DB.handler = handler
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def unbind():
    yield
    conftest.TOKENS.pop(T_PROJ, None)


def test_minting_a_project_token(client):
    seen = []
    FAKE_DB.handler = lambda sql, params: seen.append((" ".join(sql.split()), params)) or None
    # bob is project-scoped in WS2 (acme): he may mint for acme now
    r = client.post("/v1/mcp-tokens/", headers=H("oidc-bob"),
                    json={"name": "bob-acme", "space_id": WS2, "project_id": PA,
                          "capabilities": ["tickets.read", "memory.read", "TICKETS.READ"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["project_id"] == PA and d["capabilities"] == ["memory.read", "tickets.read"]
    ins = [p for s, p in seen if s.startswith("INSERT INTO mcp_tokens")][-1]
    assert ins[7] == WS2 and ins[8] == PA and ins[9] == ["memory.read", "tickets.read"]
    for body, code in (
            ({"name": "b1", "space_id": WS2, "project_id": "pr_01JZZZZZZZZZZZZZZZZZZZZZZZ"}, "project.not_found"),
            ({"name": "b2", "space_id": WS2, "project_id": PA, "capabilities": ["root"]}, "token.bad_capabilities"),
            ({"name": "b3", "space_id": WS2, "project_id": PA, "capabilities": []}, "token.bad_capabilities"),
            ({"name": "b4", "project_id": PA}, "token.binding_needs_space"),
            ({"name": "b5", "space_id": WS2}, "space.project_scoped")):           # still: whole space
        rr = client.post("/v1/mcp-tokens/", headers=H("oidc-bob"), json=body)
        assert rr.headers.get("X-Error-Code") == code, (body, rr.status_code, rr.text)
    # a token without binding is written exactly as before (no 0009 columns)
    seen.clear()
    assert client.post("/v1/mcp-tokens/", headers=H("oidc-bob"),
                       json={"name": "bob-ws", "space_id": WS}).status_code == 200
    ins = [s for s, p in seen if s.startswith("INSERT INTO mcp_tokens")][-1]
    assert "project_id" not in ins


def test_project_token_narrows_and_capabilities_refuse(client, unbind):
    h = _bind(T_PROJ, ("alice-acme", f"{SC2}+{AG2}", WS2, "alice", PA, ["memory.read"]))
    srv.memory.seed("m-acme", SC2, "CANARY-acme")
    srv.memory.store["m-acme"]["metadata"] = {"project": "acme"}
    r = client.get("/v1/memories/", headers=h)
    assert r.status_code == 200, r.text
    assert texts(r) == {"CANARY-acme"}                         # not the untagged space memory
    assert P_WORK2 not in r.text
    r = client.post("/v1/memories/", headers=h, json={"messages": [{"role": "user", "content": "x"}],
                                                     "infer": False, "project": "acme"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "token.capability"
    assert client.get("/v1/me", headers=h).status_code == 200
    r = client.get("/v1/users/", headers=h)
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "token.capability"   # unmapped


def test_verify_drops_a_token_whose_project_is_gone(client, unbind):
    h = _bind(T_PROJ, ("alice-acme", f"{SC2}+{AG2}", WS2, "alice", PA, None))
    assert client.get("/v1/memories/", headers=h).status_code == 200
    srv._REG_CACHE["projects"] = {}
    assert client.get("/v1/memories/", headers=h).status_code == 403
