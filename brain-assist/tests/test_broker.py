# SPDX-License-Identifier: AGPL-3.0-only
"""Connector credential broker (SPEC §32), end to end.

brain-assist signs the caller's identity and, for a server the operator
trusts, hands over the caller's own credentials of the connectors the server
DECLARES. The server is the real example (integrations/broker-example) running
on 127.0.0.1 and verifying with brain_core.broker. Fictional people: alice,
bob (household members), carol (no mailbox)."""
import asyncio
import importlib.util
import os
import sys
from pathlib import Path

import httpx
import pytest

from conftest import bearer
from test_openapi_userconn import KEY, SEEN, _start, api_url  # noqa: F401  (echo server fixture)

from assist.auth import Principal
from assist.mcp_client import broker, protocol, registry, store, userconn
from assist.tools import ToolContext

pytest.importorskip("cryptography")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "packages") not in sys.path:
    sys.path.insert(0, str(ROOT / "packages"))
from brain_core.broker import BrokerError, verify  # noqa: E402

_spec = importlib.util.spec_from_file_location("sb_broker_example",
                                               ROOT / "integrations/broker-example/server.py")
example = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(example)

ALICE = Principal("alice", ("alice", "household"), "app-alice", "alice+household")
BOB = Principal("bob", ("bob", "household"), "app-bob", "bob+household")
CAROL = Principal("carol", ("carol", "household"), "app-carol", "carol+household")
EMAIL = {"alice": {"instances": {"personale": {"address": "alice@example.com", "password": "pw-ALICE",
                                               "imap_host": "imap.gmail.com", "label": "personale",
                                               "imap_port": 993, "default": True}}},
         "bob": {"instances": {"lavoro": {"address": "bob@work.example", "password": "pw-BOB",
                                          "imap_host": "imap.work.example", "label": "lavoro"}}}}


@pytest.fixture(scope="module")
def example_url():
    return _start(example.app)


@pytest.fixture
def env(fake, monkeypatch, tmp_path, example_url):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["household"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["household"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": ["household"]},
        {"user_id": "household", "display_name": "Household", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice+household", ["alice", "household"], name="app-alice")
    state = {"hits": 0}

    def conns(req):
        state["hits"] += 1
        return httpx.Response(200, json={"service": "email", "multi": True, "users": EMAIL})
    fake.routes["GET mem0/v1/internal/connections/email"] = conns
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    monkeypatch.setenv(userconn.ENV, "")
    monkeypatch.setenv("MCP_BROKER_TRUSTED", example_url)
    monkeypatch.delenv("MCP_BROKER_IDENTITY", raising=False)
    # the example verifies with the keys brain-assist publishes
    monkeypatch.setenv("BROKER_AUDIENCE", example_url)
    from assist import brain
    brain.reset_cache()
    protocol.reset()
    userconn.reset()
    broker.reset()
    example._KEYS.clear()
    example._KEYS["k"] = example.Jwks(broker.jwks())
    SEEN.clear()
    yield {"url": example_url, "state": state}
    protocol.reset()
    userconn.reset()
    broker.reset()


def add(client, url, name="Mailbot"):
    r = client.post("/v1/mcp/servers", headers=bearer("sbmcp_alice"),
                    json={"name": name, "type": "openapi", "url": url, "owner": "household"})
    assert r.status_code == 201, r.text
    asyncio.run(registry.refresh(r.json()["id"]))
    return store.get(r.json()["id"])


def call(p, name):
    tools = {t.name: t for t in registry.tools_for(p, ["oapi:*"])}
    return asyncio.run(tools[name].handler(ToolContext(principal=p), {}))


def test_jwks_is_public(client, env):
    r = client.get("/v1/broker/jwks")
    assert r.status_code == 200
    k = r.json()["keys"][0]
    assert k["kty"] == "OKP" and k["crv"] == "Ed25519" and k["alg"] == "EdDSA"
    # the key persists (0600) next to the MCP store
    path = Path(os.environ["MCP_STORE"]).parent / "broker_ed25519.pem"
    assert path.exists() and (path.stat().st_mode & 0o777) == 0o600


def test_declaration_is_stored_at_discovery(client, env):
    s = add(client, env["url"])
    assert s["server_info"]["broker"] == {"connectors": ["email"]}
    assert broker.plan(s) == {"trusted": True, "connectors": ["email"], "legacy": ""}


def test_each_caller_gets_only_their_own_mailboxes(client, env):
    add(client, env["url"])
    out = call(ALICE, "oapi__mailbot__mailboxes")
    assert '"user":"alice"' in out and "alice@example.com" in out
    assert "bob@work.example" not in out and "pw-ALICE" not in out      # example never echoes it
    out = call(BOB, "oapi__mailbot__mailboxes")
    assert '"user":"bob"' in out and "bob@work.example" in out and "alice" not in out
    out = call(CAROL, "oapi__mailbot__mailboxes")
    assert '"user":"carol"' in out and '"mailboxes":[]' in out


def test_untrusted_server_gets_identity_only(client, env, monkeypatch):
    monkeypatch.setenv("MCP_BROKER_TRUSTED", "")
    s = add(client, env["url"])
    assert broker.plan(s)["connectors"] == []
    out = call(ALICE, "oapi__mailbot__whoami")
    assert '"user":"alice"' in out and '"connectors":[]' in out
    out = call(ALICE, "oapi__mailbot__mailboxes")
    assert '"mailboxes":[]' in out
    assert env["state"]["hits"] == 0            # nobody's secrets were even read


def test_declaration_narrows_operator_grant(client, env, monkeypatch):
    monkeypatch.setenv("MCP_BROKER_TRUSTED", "")
    monkeypatch.setenv(userconn.ENV, f"email+mealie={env['url']}")
    s = add(client, env["url"])
    assert broker.plan(s)["connectors"] == ["email"]          # mealie granted but not declared
    h = asyncio.run(broker.headers_for(s, "alice"))
    c = verify(h, audience=env["url"], keys=broker.jwks())
    assert c.user == "alice" and set(c.connectors) == {"email"}
    assert userconn.HEADER_TOKEN not in h                       # not a #115 single rule


def test_identity_policy(client, env, monkeypatch):
    s = add(client, env["url"])
    monkeypatch.setenv("MCP_BROKER_TRUSTED", "")
    monkeypatch.setenv("MCP_BROKER_IDENTITY", "trusted")
    assert asyncio.run(broker.headers_for(s, "alice")) == {}
    monkeypatch.setenv("MCP_BROKER_IDENTITY", "off")
    monkeypatch.setenv("MCP_BROKER_TRUSTED", env["url"])
    h = asyncio.run(broker.headers_for(s, "alice"))
    assert broker.HEADER_IDENTITY not in h and broker.HEADER_BUNDLE in h


def test_token_is_bound_to_the_server(client, env):
    s = add(client, env["url"])
    h = asyncio.run(broker.headers_for(s, "alice"))
    with pytest.raises(BrokerError) as e:
        verify(h, audience="http://another-agent:8000", keys=broker.jwks())
    assert e.value.code == "broker.audience"
    h2 = dict(h, **{"X-Brain-User": "bob"})
    with pytest.raises(BrokerError):
        verify(h2, audience=env["url"], keys=broker.jwks())


def test_mcp_declaration_parsed():
    info = protocol._info({"serverInfo": {"name": "x"},
                           "capabilities": {"experimental": {"second-brain": {"connectors": ["email", "BAD!"]}}}})
    assert broker.parse_declaration(info["x-second-brain"]) == {"connectors": ["email"]}
    assert protocol._info({"serverInfo": {"name": "x"}}) == {"name": "x"}


def test_broker_headers_are_reserved():
    from assist.mcp_client import openapi, routes
    for h in ("x-brain-identity", "x-brain-connectors", "x-brain-user"):
        assert h in openapi.RESERVED_HEADERS and h in routes.RESERVED_HEADERS
