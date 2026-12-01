# SPDX-License-Identifier: AGPL-3.0-only
"""The server side of the laptop pack: hot tier, profiles, local_only, file serving with Range (SPEC 781.6)."""
import json
import sqlite3

import numpy as np
import pytest

from docs_index.derive import derive_hot
from docs_index.profiles import PROFILES, pack_listing, servable
from docs_index.search import DocsIndex
from docs_index.shard import Shard, ShardWriter


def qa(i, score, accepted, hot, lic="CC BY-SA 4.0"):
    return {"id": f"so:{i}", "doc": f"so:{i}", "book": "so", "title": f"question {i} about git", "kind": "qa", "text": f"Q: question {i} about git\nA: use git thing {i}",
            "tags": "git", "score": score, "accepted": accepted, "year": 2021, "licence": lic, "author": "Ann", "url_path": f"questions/{i}", "hot": hot}


@pytest.fixture
def idx(tmp_path, fake):
    w = ShardWriter(tmp_path, "so")
    for i, (sc, acc, hot) in enumerate([(50, 1, 1), (3, 0, 0), (12, 1, 1), (7, 1, 0)], 1):
        w.add(qa(i, sc, acc, hot), fake.vec(f"question {i} about git"))
    w.checkpoint("x")
    w.finalize({"family": "so", "embedder": fake.name})
    w = ShardWriter(tmp_path, "devdocs")
    w.add({"id": "devdocs:python/a#1", "doc": "python/a", "book": "python", "title": "a", "text": "hello docs", "licence": "PSF-2.0", "url_path": "a"}, None)
    w.checkpoint("x"); w.finalize({"family": "devdocs", "embedder": None})
    w = ShardWriter(tmp_path, "swiftui-xcode")
    w.add({"id": "swiftui-xcode:v#1", "doc": "v", "book": "swiftui", "title": "v", "text": "x", "licence": "proprietary", "url_path": "x"}, None)
    w.checkpoint("x"); w.finalize({"family": "swiftui-xcode", "local_only": True})
    return tmp_path


def test_finished_shard_is_one_plain_file_with_hashes(idx):
    m = json.loads((idx / "so.manifest.json").read_text())
    assert set(m["files"]) == {"sqlite", "vec", "scale"} and m["sha256"] == m["files"]["sqlite"]["sha256"]
    assert m["files"]["vec"]["size"] == 4 * 1024
    assert sqlite3.connect(idx / "so.sqlite").execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert not list(idx.glob("*-wal"))


def test_hot_tier_keeps_only_accepted_score_10_with_its_vectors(idx, fake):
    m = derive_hot(idx, log=lambda *_: None)
    assert m["units"] == 2 and m["derived_from"] == "so" and m["embedder"] == fake.name
    hot = Shard(idx, "so-hot")
    assert {r[0] for r in hot.iter_hashes()} == {"so:1", "so:3"}
    v = hot.vector(1)
    assert v is not None and float(np.dot(v / np.linalg.norm(v), fake.vec("question 1 about git") / np.linalg.norm(fake.vec("question 1 about git")))) > 0.99
    assert hot.get_by_id("so:3")["licence"] == "CC BY-SA 4.0"


def test_hot_shard_is_searchable_and_hidden_when_the_full_one_is_there(idx, fake, tmp_path_factory):
    derive_hot(idx, log=lambda *_: None)
    both = DocsIndex(idx)
    assert "so-hot" not in both.shards                              # subset of so: not searched twice
    only = tmp_path_factory.mktemp("only")
    for e in ("sqlite", "vec", "scale", "manifest.json"):
        (only / f"so-hot.{e}").write_bytes((idx / f"so-hot.{e}").read_bytes())
    r = DocsIndex(only, embed=fake.embed_one, embed_name=fake.name).search("question 1 about git", source="stackoverflow")
    assert r["results"][0]["id"] == "so:1" and r["results"][0]["attribution"].startswith("Stack Overflow post 1 by Ann")


def test_listing_offers_profile_shards_and_never_local_only(idx):
    derive_hot(idx, log=lambda *_: None)
    lite = pack_listing(idx, "lite")
    assert [s["name"] for s in lite["shards"]] == ["devdocs", "so-hot"]
    full = pack_listing(idx, "full")
    assert [s["name"] for s in full["shards"]] == ["devdocs", "so"]
    assert "swiftui-xcode" not in json.dumps([lite, full])
    assert set(lite["shards"][1]["files"]) == {"sqlite", "vec", "scale"}
    with pytest.raises(KeyError):
        pack_listing(idx, "huge")
    assert set(PROFILES) == {"lite", "full"}


def test_servable_validates_names_and_refuses_local_only(idx):
    assert servable(idx, "so.vec") is not None and servable(idx, "so.manifest.json") is not None
    for bad in ("../so.vec", "so.vec.prev", "swiftui-xcode.sqlite", "nope.sqlite", "so", "SO.vec", "so.sqlite.new", "a/b.vec"):
        assert servable(idx, bad) is None, bad


def test_service_serves_files_with_range_and_the_listing(idx, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import docs_index.service as svc
    derive_hot(idx, log=lambda *_: None)
    monkeypatch.setattr(svc, "INDEX_DIR", str(idx))
    monkeypatch.setattr(svc, "TOKEN", "t")
    H = {"Authorization": "Bearer t"}
    c = TestClient(svc.app)
    assert c.get("/v1/pack").status_code == 401
    pk = c.get("/v1/pack?profile=lite", headers=H).json()
    assert [s["name"] for s in pk["shards"]] == ["devdocs", "so-hot"]
    assert c.get("/v1/pack?profile=huge", headers=H).status_code == 404
    full = (idx / "so.vec").read_bytes()
    assert c.get("/v1/file/so.vec", headers=H).content == full
    part = c.get("/v1/file/so.vec", headers={**H, "Range": "bytes=100-"})
    assert part.status_code == 206 and part.content == full[100:]
    assert c.get("/v1/file/swiftui-xcode.sqlite", headers=H).status_code == 404
    assert c.get("/v1/file/..%2Fso.vec", headers=H).status_code == 404
