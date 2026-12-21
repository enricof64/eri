# SPDX-License-Identifier: MPL-2.0
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from docs_index import build as B  # noqa: E402
from test_build_search import inputs, make_tree  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch, fake):
    tree = make_tree(tmp_path / "src")
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    assert B.build_shard("ours", inputs(tree), str(tmp_path / "idx"), embedder=E, log=lambda *_: None) == 0
    B.write_root_manifest(str(tmp_path / "idx"))
    import docs_index.service as svc
    monkeypatch.setattr(svc, "INDEX_DIR", str(tmp_path / "idx"))
    monkeypatch.setattr(svc, "TOKEN", "t0k")
    svc._state.clear()
    monkeypatch.setattr(svc, "make_index", lambda: svc.DocsIndex(str(tmp_path / "idx")))
    return TestClient(svc.app)


H = {"Authorization": "Bearer t0k"}


def test_auth_required_but_health_open(client):
    assert client.get("/health").json()["shards"] == 1
    assert client.post("/v1/search", json={"query": "x"}).status_code == 401
    assert client.get("/v1/stats", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_search_open_manifest_and_validation(client):
    r = client.post("/v1/search", headers=H, json={"query": "ktor request timeout", "limit": 2}).json()
    assert r["results"] and r["mode"] == "keyword"
    uid = r["results"][0]["id"]
    o = client.post("/v1/open", headers=H, json={"id": uid, "max_chars": 800})
    assert o.status_code == 200 and o.json()["id"] == uid
    assert client.post("/v1/open", headers=H, json={"id": "nope:1"}).status_code == 404
    assert client.post("/v1/search", headers=H, json={"query": "x", "limit": 9}).status_code == 422
    assert client.post("/v1/search", headers=H, json={"query": "x" * 301}).status_code == 422
    assert client.post("/v1/open", headers=H, json={"id": uid, "max_chars": 10}).status_code == 422
    assert "ours" in client.get("/v1/manifest", headers=H).json()["shards"]


def test_non_ascii_wrong_token_is_401_not_500(client):
    """compare_digest on str raises TypeError for non-ASCII: a refusal, never a 500."""
    r = client.get("/v1/stats", headers={"Authorization": "Bearer t\u00f6ken".encode("latin-1")})
    assert r.status_code == 401
