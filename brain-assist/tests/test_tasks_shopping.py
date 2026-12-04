# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §36.10: ERI Task's list management from the drawer (delete with the
owner rule) and the Mealie shopping list at `/v1/tasks/shopping/*`.

The shopping routes forward to chef-agent's `/app/spesa/*` (mocked here)
with the CALLER's own Mealie token from the connector registry, never
anybody else's. Fictional users: alice and bob (each their own Mealie token),
carol (no Mealie). No network.
"""
import json

import httpx
import pytest

from conftest import bearer

A, B, C, D = (bearer(f"sbmcp_{u}") for u in ("alice", "bob", "carol", "dave"))

LIST = {"list": {"id": "L1", "name": "Spesa"}, "unchecked": 1, "items": [
    {"id": "i1", "text": "2 kg patate", "quantity": 2, "unit": "kg", "food": "patate", "note": "",
     "checked": False, "position": 0, "label": {"id": "lab", "name": "Frutta e verdura", "color": None,
                                                 "position": 0},
     "recipes": [{"id": "r1", "name": "Gnocchi", "slug": "gnocchi", "url": "https://mealie.example/g/home/r/gnocchi"}]}]}


@pytest.fixture
def chef(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human"},
        {"user_id": "bob", "display_name": "Bob", "kind": "human"},
        {"user_id": "carol", "display_name": "Carol", "kind": "human"},
    ]
    for u in ("alice", "bob", "carol"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.routes["GET mem0/v1/internal/connections/mealie"] = lambda r: httpx.Response(200, json={
        "service": "mealie", "scope": "per_user", "users": {
            "alice": {"token": "tok-alice"}, "bob": {"token": "tok-bob", "url": "http://mealie-bob:9000"}}})
    monkeypatch.setenv("MCP_USER_CONNECTORS", "mealie=http://chef:8000")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    from assist.mcp_client import userconn
    userconn.reset()
    seen = []

    def route(op):
        def h(req):
            seen.append({"op": op, "user": req.headers.get("x-brain-user"),
                         "token": req.headers.get("x-connector-token"),
                         "url": req.headers.get("x-connector-url"), "auth": req.headers.get("authorization"),
                         "identity": req.headers.get("x-brain-identity"),
                         "query": dict(req.url.params), "body": json.loads(req.content) if req.content else None})
            if op == "GET /app/spesa" and req.url.params.get("lista") == "nope":
                return httpx.Response(404, json={"detail": "non trovato in Mealie"})
            return httpx.Response(200, json=LIST if op != "GET /app/spesa/liste" else {
                "lists": [{"id": "L1", "name": "Spesa", "unchecked": 1}], "default_id": "L1", "default_name": "Spesa"})
        return h
    for op in ("GET /app/spesa", "GET /app/spesa/liste", "POST /app/spesa/voci", "POST /app/spesa/spunta",
               "POST /app/spesa/elimina", "POST /app/spesa/svuota"):
        method, path = op.split(" ")
        fake.routes[f"{method} chef{path}"] = route(op)
    yield seen
    userconn.reset()


def test_status_needs_chef_and_own_connector(client, chef, monkeypatch):
    assert client.get("/v1/tasks/shopping/status", headers=A).json() == {"available": True, "reason": None}
    assert client.get("/v1/tasks/shopping/status", headers=C).json() == {
        "available": False, "reason": "shopping.not_linked"}
    assert client.get("/v1/tasks/shopping/status").status_code == 401
    assert chef == []                                           # status never calls chef-agent
    monkeypatch.setenv("MCP_USER_CONNECTORS", "")
    assert client.get("/v1/tasks/shopping/status", headers=A).json()["reason"] == "shopping.unavailable"


def test_each_person_with_their_own_token(client, chef):
    r = client.get("/v1/tasks/shopping", headers=A)
    assert r.status_code == 200 and r.json()["items"][0]["recipes"][0]["name"] == "Gnocchi"
    r = client.get("/v1/tasks/shopping", headers=B, params={"list_id": "L1"})
    assert r.status_code == 200
    assert [(s["user"], s["token"], s["url"]) for s in chef] == [
        ("alice", "tok-alice", None), ("bob", "tok-bob", "http://mealie-bob:9000")]
    assert chef[1]["query"] == {"lista": "L1"}
    # carol has no Mealie: refused here, chef-agent never called with anybody's token
    r = client.get("/v1/tasks/shopping", headers=C)
    assert r.status_code == 409 and r.json()["error"]["code"] == "shopping.not_linked"
    assert len(chef) == 2


def test_calls_to_chef_carry_the_signed_identity(client, chef):
    """chef-agent verifies X-Brain-Identity (V3-C1): the Spesa screen must send it,
    for THIS person, aimed at chef-agent (aud) and good for one request (jti)."""
    import base64
    import json

    def claims(tok):
        return json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))

    assert client.get("/v1/tasks/shopping", headers=A).status_code == 200
    assert client.get("/v1/tasks/shopping", headers=B).status_code == 200
    assert client.get("/v1/tasks/shopping", headers=A).status_code == 200
    toks = [s["identity"] for s in chef]
    assert all(toks), toks
    cs = [claims(t) for t in toks]
    assert [c["sub"] for c in cs] == ["alice", "bob", "alice"]
    assert {c["aud"] for c in cs} == {"http://chef:8000"}
    assert len({c["jti"] for c in cs}) == 3


def test_writes_are_forwarded(client, chef):
    assert client.get("/v1/tasks/shopping/lists", headers=A).json()["default_id"] == "L1"
    r = client.post("/v1/tasks/shopping/items", headers=A, json={"text": " 2 kg patate "})
    assert r.status_code == 200 and r.json()["list"]["id"] == "L1"
    client.post("/v1/tasks/shopping/items", headers=A, json={"list_id": "L1", "texts": ["latte", "", 3]})
    client.post("/v1/tasks/shopping/check", headers=A, json={"list_id": "L1", "ids": ["i1"], "checked": False})
    client.post("/v1/tasks/shopping/delete", headers=A, json={"list_id": "L1", "ids": ["i1"]})
    client.post("/v1/tasks/shopping/clear-checked", headers=A, json={"list_id": "L1"})
    bodies = [(s["op"], s["body"]) for s in chef]
    assert bodies == [
        ("GET /app/spesa/liste", None),
        ("POST /app/spesa/voci", {"lista": "", "voci": ["2 kg patate"]}),
        ("POST /app/spesa/voci", {"lista": "L1", "voci": ["latte"]}),
        ("POST /app/spesa/spunta", {"lista": "L1", "ids": ["i1"], "checked": False}),
        ("POST /app/spesa/elimina", {"lista": "L1", "ids": ["i1"]}),
        ("POST /app/spesa/svuota", {"lista": "L1"}),
    ]
    assert all(s["token"] == "tok-alice" for s in chef)


def test_validation_and_errors(client, chef):
    assert client.post("/v1/tasks/shopping/items", headers=A, json={"text": "  "}).status_code == 422
    assert client.post("/v1/tasks/shopping/check", headers=A, json={"list_id": "L1", "ids": []}).status_code == 422
    assert client.post("/v1/tasks/shopping/delete", headers=A, json={"ids": ["x"]}).status_code == 422
    assert client.post("/v1/tasks/shopping/clear-checked", headers=A, content=b"[]").status_code == 422
    r = client.get("/v1/tasks/shopping", headers=A, params={"list_id": "nope"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "shopping.not_found"
    assert chef[-1]["op"] == "GET /app/spesa"


def test_chef_api_key_from_the_registered_server(client, chef, fake):
    from assist.mcp_client import crypto, store
    store.insert({"id": "chefsrv0001", "owner": "alice", "slug": "chef", "name": "Chef", "url": "http://chef:8000",
                  "kind": "openapi", "auth_header": "Authorization",
                  "auth_enc": crypto.encrypt("Bearer chef-key", "mcp-server|chefsrv0001|auth")})
    client.get("/v1/tasks/shopping", headers=B)
    assert chef[-1]["auth"] == "Bearer chef-key" and chef[-1]["token"] == "tok-bob"


def test_mealie_refusal_is_a_provider_error(client, chef, fake):
    fake.routes["GET chef/app/spesa"] = lambda r: httpx.Response(
        502, json={"detail": "Mealie ha rifiutato il token di questa persona: va ricollegato"})
    r = client.get("/v1/tasks/shopping", headers=A)
    assert r.status_code == 502 and "ricollegato" in r.json()["error"]["message"]


# ── lists from the drawer: delete, owner only (§36.10) ─────────────────────

def _lists(client, h):
    r = client.get("/v1/tasks/lists", headers=h)
    assert r.status_code == 200, r.text
    return {x["name"]: x for x in r.json()["lists"]}


def test_create_rename_delete_own_list(client, home):
    r = client.post("/v1/tasks/lists", headers=A, json={"name": "Viaggio", "color": "#E53935"})
    assert r.status_code == 201 and r.json()["color"] == "#E53935"
    lid = r.json()["id"]
    r = client.patch(f"/v1/tasks/lists/{lid}", headers=A, json={"name": "Viaggio Lisbona"})
    assert r.status_code == 200 and r.json()["name"] == "Viaggio Lisbona"
    assert client.delete(f"/v1/tasks/lists/{lid}", headers=A).status_code == 204
    assert "Viaggio Lisbona" not in _lists(client, A)
    assert client.delete(f"/v1/tasks/lists/{lid}", headers=A).status_code == 404


def test_delete_shared_with_me_is_refused(client, home):
    out = client.post("/v1/tasks/shared-lists", headers=A, json={"name": "Casa", "members": ["bob", "carol"]})
    assert out.status_code == 201, out.text
    casa_b = _lists(client, B)["Casa"]
    r = client.delete(f"/v1/tasks/lists/{casa_b['id']}", headers=B)
    assert r.status_code == 403 and r.json()["error"]["code"] == "tasks.not_owner"
    assert "Alice" in r.json()["error"]["message"]
    assert "Casa" in _lists(client, B)
    # the owner deletes it: gone for everybody, the pending share (carol) dropped
    from assist.tasks import shared
    key = _lists(client, A)["Casa"]["key"]
    assert shared.pending_for_list(key)
    assert client.delete(f"/v1/tasks/lists/{_lists(client, A)['Casa']['id']}", headers=A).status_code == 204
    assert "Casa" not in _lists(client, A) and "Casa" not in _lists(client, B)
    assert shared.pending_for_list(key) == []


def test_delete_someone_elses_list_by_id_is_not_found(client, home):
    lid = _lists(client, A)["Inbox"]["id"]
    assert client.delete(f"/v1/tasks/lists/{lid}", headers=D).status_code == 404
    assert "Inbox" in _lists(client, A)
