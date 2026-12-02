# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/wiki/*` of brain-assist (SPEC §806): a proxy that acts AS the caller. The caller's name never comes from the
client, the flag answers 404 `wiki.disabled`, the ETag and the 412 body pass through, and a person cannot name another."""
import json

import httpx

from conftest import bearer

A = bearer("sbmcp_alice")


def _backend(fake, seen):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    def h(req: httpx.Request):
        seen.append((req.method, req.url.path, dict(req.url.params), req.headers.get("if-match")))
        if req.method == "PUT":
            return httpx.Response(412, json={"error": {"code": "wiki.stale", "message": "x"}, "page": {"rev": 3}})
        return httpx.Response(200, json={"wikis": []}, headers={"ETag": '"2"'})
    for m in ("GET", "PUT", "POST"):
        fake.routes[f"{m} mem0/v1/internal/wiki/wikis"] = h
        fake.routes[f"{m} mem0/v1/internal/wiki/page/ABC"] = h


def test_off_by_default_answers_404_wiki_disabled(client, fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.delenv("WIKI_ENABLED", raising=False)
    r = client.get("/v1/wiki/wikis", headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "wiki.disabled"


def test_forwards_as_the_caller_and_passes_etag_and_412(client, fake, monkeypatch):
    monkeypatch.setenv("WIKI_ENABLED", "1")
    seen = []
    _backend(fake, seen)
    r = client.get("/v1/wiki/wikis", headers=A, params={"as_user": "bob"})        # a client-supplied name is ignored
    assert r.status_code == 200 and r.headers["ETag"] == '"2"'
    method, path, params, _ = seen[-1]
    assert path == "/v1/internal/wiki/wikis" and params["as_user"] == "alice" and params["via"] == "eri"
    r = client.put("/v1/wiki/page/ABC", headers={**A, "If-Match": '"1"'}, content=json.dumps({"body": "x"}))
    assert r.status_code == 412 and r.json()["page"]["rev"] == 3
    assert seen[-1][3] == '"1"'


def test_unauthenticated_is_refused(client, fake, monkeypatch):
    monkeypatch.setenv("WIKI_ENABLED", "1")
    assert client.get("/v1/wiki/wikis").status_code in (401, 403)


def test_a_picture_upload_may_be_larger_than_a_page_but_not_than_eleven_mib(client, fake, monkeypatch):
    monkeypatch.setenv("WIKI_ENABLED", "1")
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.routes["POST mem0/v1/internal/wiki/wikis/personal:alice/notes/assets"] = lambda req: httpx.Response(201, json={"path": "uploads/x.png"})
    ok = client.post("/v1/wiki/wikis/personal:alice/notes/assets", headers=A, content=b"\x89PNG" + b"0" * (6 * 1024 * 1024))
    assert ok.status_code == 201
    big = client.post("/v1/wiki/wikis/personal:alice/notes/assets", headers=A, content=b"0" * (12 * 1024 * 1024))
    assert big.status_code == 413
    # any other write is still capped at 4 MiB
    other = client.post("/v1/wiki/pages", headers=A, content=b"0" * (5 * 1024 * 1024))
    assert other.status_code == 413
