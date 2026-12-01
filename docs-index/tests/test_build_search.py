# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import zipfile
from pathlib import Path

import numpy as np
import pytest

from docs_index import build as B
from docs_index.search import DocsIndex, fts_match, query_terms
from docs_index.shard import Shard, ShardWriter, expand_identifiers, quantise


def make_tree(root: Path, n=12):
    root.mkdir(parents=True, exist_ok=True)
    (root / "coroutines.md").write_text(
        "# Coroutines\n\n## Cancellation\n\nCancelling a coroutine is cooperative. Call ensureActive() in loops.\n\n"
        "```kotlin\nwhile (isActive) {\n    doWork()\n}\n```\n\n## Timeouts\n\nUse withTimeout to bound work.\n\n"
        "## Appendix\n\n" + "Structured concurrency keeps child jobs inside their scope. " * 30 + "\n")
    (root / "ktor.md").write_text("# Ktor client\n\n## Timeout per request\n\nSet `timeout { requestTimeoutMillis = 5000 }` in the request builder.\n")
    for i in range(n):
        (root / f"filler{i:02d}.md").write_text(f"# Filler {i}\n\nGradle build cache number {i} stores task outputs. " * 5)
    return root


def inputs(tree):
    return [{"type": "tree", "dir": str(tree), "shard": "ours", "book": "kmp", "licence": "Apache-2.0", "url": "https://example.test/docs"}]


@pytest.fixture
def built(tmp_path, fake):
    tree = make_tree(tmp_path / "src")
    out = tmp_path / "idx"
    class E:  # adapter with the Embedder surface the builder needs
        name = fake.name
        embed = staticmethod(fake.embed)
    rc = B.build_shard("ours", inputs(tree), str(out), embedder=E, workers=1, checkpoint_units=3, log=lambda *_: None)
    assert rc == 0
    return tree, out, fake, E


def test_quantise_roundtrip_preserves_similarity(fake):
    a, b = fake.vec("cancel coroutine"), fake.vec("cancel coroutine job")
    qa, sa = quantise(a); qb, sb = quantise(b)
    approx = float(qa.astype(np.float32) @ qb.astype(np.float32)) * sa * sb
    exact = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
    assert abs(approx - exact) < 0.02


def test_expand_identifiers_splits_camel_and_snake():
    assert "ensure" in expand_identifiers("call ensureActive() and request_timeout_millis") and "timeout" in expand_identifiers("request_timeout_millis")


def test_build_manifest_and_files(built):
    tree, out, fake, E = built
    m = json.loads((out / "ours.manifest.json").read_text())
    assert m["units"] > 10 and m["embedder"] == fake.name and len(m["sha256"]) == 64
    assert m["licences"]["kmp"]["Apache-2.0"] == m["units"]
    root = json.loads((out / "manifest.json").read_text()) if (out / "manifest.json").exists() else None
    B.write_root_manifest(str(out))
    assert "ours" in json.loads((out / "manifest.json").read_text())["shards"]
    assert not list(out.glob("*.new"))


def test_resume_gives_the_same_shard_as_a_straight_run(tmp_path, fake):
    tree = make_tree(tmp_path / "src")
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    a = tmp_path / "a"; b = tmp_path / "b"
    assert B.build_shard("ours", inputs(tree), str(a), embedder=E, checkpoint_units=2, log=lambda *_: None) == 0
    rc = B.build_shard("ours", inputs(tree), str(b), embedder=E, checkpoint_units=2, max_units=5, log=lambda *_: None)
    assert rc == B.EX_RESUME and (b / "ours.sqlite.new").exists()
    assert B.build_shard("ours", inputs(tree), str(b), embedder=E, checkpoint_units=2, log=lambda *_: None) == 0
    sa, sb = Shard(a, "ours"), Shard(b, "ours")
    assert [r[0] for r in sa.iter_hashes()] == [r[0] for r in sb.iter_hashes()]
    assert [r[1] for r in sa.iter_hashes()] == [r[1] for r in sb.iter_hashes()]
    assert sa.manifest["units"] == sb.manifest["units"]
    assert np.array_equal(np.asarray(sa.vec), np.asarray(sb.vec))


def test_crash_between_vector_write_and_commit_is_repaired(tmp_path):
    w = ShardWriter(tmp_path, "x")
    u = {"id": "x:1", "doc": "d", "book": "b", "title": "t", "text": "hello world", "licence": "MIT"}
    w.add(u, np.ones(1024, np.float32)); w.checkpoint("1:1")
    w.add(dict(u, id="x:2"), np.ones(1024, np.float32))        # vectors written, never committed
    w.db.close()
    w2 = ShardWriter(tmp_path, "x")
    assert w2.count == 1 and w2.cursor() == "1:1"
    assert os.path.getsize(w2.p_vec) == 1024 and os.path.getsize(w2.p_scale) == 4


def test_incremental_run_reembeds_only_changed_units(built):
    tree, out, fake, E = built
    n0 = fake.units
    (tree / "ktor.md").write_text("# Ktor client\n\n## Timeout per request\n\nChanged text about requestTimeoutMillis.\n")
    assert B.build_shard("ours", inputs(tree), str(out), embedder=E, checkpoint_units=4, log=lambda *_: None) == 0
    assert 0 < fake.units - n0 <= 2, fake.units - n0          # only the changed file's unit(s)
    assert (out / "ours.sqlite.prev").exists()                  # the previous generation is kept one cycle
    assert Shard(out, "ours").get_by_id("ours:kmp/ktor.md#1")["text"].startswith("Changed")


def test_plan_change_discards_stale_checkpoint(tmp_path, fake):
    tree = make_tree(tmp_path / "src")
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    assert B.build_shard("ours", inputs(tree), str(tmp_path / "o"), embedder=E, max_units=3, checkpoint_units=2, log=lambda *_: None) == B.EX_RESUME
    other = inputs(tree); other[0]["book"] = "other"
    assert B.build_shard("ours", other, str(tmp_path / "o"), embedder=E, log=lambda *_: None) == 0
    assert Shard(tmp_path / "o", "ours").get_by_id("ours:other/ktor.md#1") is not None


def test_embedder_failure_stops_at_checkpoint_and_keeps_old_shard(built):
    tree, out, fake, E = built
    from docs_index.embedder import EmbedError
    class Dead:
        name = fake.name
        @staticmethod
        def embed(_):
            raise EmbedError("down")
    (tree / "new.md").write_text("# New\n\nbrand new content here for the shard.")
    rc = B.build_shard("ours", inputs(tree), str(out), embedder=Dead, checkpoint_units=100, log=lambda *_: None)
    assert rc == 2
    assert Shard(out, "ours").manifest["units"] > 10            # the published shard is untouched


def test_keyword_only_build_and_search(tmp_path):
    tree = make_tree(tmp_path / "src")
    assert B.build_shard("ours", inputs(tree), str(tmp_path / "o"), embedder=None, log=lambda *_: None) == 0
    idx = DocsIndex(tmp_path / "o")
    r = idx.search("cancel coroutine ensureActive", limit=3)
    assert r["mode"] == "keyword" and r["results"][0]["id"].startswith("ours:kmp/coroutines.md")
    assert idx.shards["ours"].manifest["embedder"] is None


def test_hybrid_search_dense_finds_what_keywords_miss(built):
    tree, out, fake, E = built
    idx = DocsIndex(out, embed=fake.embed_one, embed_name=fake.name)
    r = idx.search("cancelling coroutines cooperatively", limit=3)
    assert r["mode"] == "hybrid"
    assert any("coroutines.md" in x["id"] for x in r["results"])
    for x in r["results"]:
        assert len(x["excerpt"]) <= 550 and x["copy"] == "ok" and x["licence"] == "Apache-2.0"


def test_embedder_mismatch_disables_dense_leg(built):
    tree, out, fake, E = built
    idx = DocsIndex(out, embed=fake.embed_one, embed_name="other-model@2")
    assert "ours" in idx.dense_disabled
    assert idx.search("coroutine cancellation", limit=2)["mode"] == "keyword"


def test_query_embedding_failure_falls_back_to_keywords(built):
    tree, out, fake, E = built
    def boom(_): raise RuntimeError("embedder down")
    idx = DocsIndex(out, embed=boom, embed_name=fake.name)
    r = idx.search("timeout per request", limit=2)
    assert r["mode"] == "keyword" and r["results"]


def test_rerank_failure_is_silent_and_rerank_reorders(built, monkeypatch):
    tree, out, fake, E = built
    idx = DocsIndex(out, embed=fake.embed_one, embed_name=fake.name, rerank_url="http://127.0.0.1:9")   # nothing listens
    assert "+rerank" not in idx.search("timeout per request")["mode"]
    import docs_index.search as S
    class R:
        def raise_for_status(self): pass
        def json(self_): return {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]}
    monkeypatch.setattr(S.httpx, "post", lambda *a, **k: R())
    idx.rerank_url = "http://reranker"
    base = DocsIndex(out, embed=fake.embed_one, embed_name=fake.name).search("timeout per request", limit=2)["results"]
    rr = idx.search("timeout per request", limit=2)
    assert rr["mode"].endswith("+rerank") and rr["results"][0]["id"] == base[1]["id"]


def test_source_and_book_filters(tmp_path, fake):
    tree = make_tree(tmp_path / "src")
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    B.build_shard("ours", inputs(tree), str(tmp_path / "o"), embedder=E, log=lambda *_: None)
    idx = DocsIndex(tmp_path / "o", embed=fake.embed_one, embed_name=fake.name)
    assert idx.search("timeout", source="ours")["results"]
    assert idx.search("timeout", source="devdocs")["results"] == []       # family with no shard
    assert idx.search("timeout", source="kmp")["results"]                 # a book id
    assert idx.search("timeout", source="nonexistent-book")["results"] == []


def test_open_clamps_and_navigates(built):
    tree, out, fake, E = built
    idx = DocsIndex(out)
    uid = "ours:kmp/coroutines.md#1"
    o = idx.open(uid, max_chars=100)
    assert o and 0 < len(o["text"]) <= 505                    # clamped to the 500 floor
    assert len(idx.open(uid, max_chars=99999)["text"]) <= 4000 + 5
    assert idx.open("ours:nope#1") is None
    nxt = idx.open(uid, part="next")
    assert nxt["id"] != uid and nxt["id"].startswith("ours:kmp/coroutines.md")


def test_fts_query_builder():
    assert query_terms("How do I cancel a coroutine in Kotlin?") == ["cancel", "coroutine", "kotlin"]
    assert "ensure" in query_terms("ensureActive") and 'AND' not in fts_match(query_terms("a b"))
    assert fts_match(["cancel", "x1"]) == '"cancel"* OR "x1"'
    assert fts_match(['we"ird']) == '"weird"*'


def test_tldr_and_default_plan(tmp_path):
    z = tmp_path / "tldr.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("pages/common/tar.md", "# tar\n\n> Archiving utility.\n\n- Create an archive:\n\n`tar cf target.tar file1`\n")
        f.writestr("pages/linux/ip.md", "# ip\n\n> Show network.\n")
        f.writestr("README.md", "not a page")
    plan = B.default_plan(str(tmp_path / "nozim"), str(tmp_path))
    assert plan["shards"]["tldr"][0]["type"] == "tldr" and "so" in plan["missing"]
    assert B.build_shard("tldr", plan["shards"]["tldr"], str(tmp_path / "o"), embedder=None, log=lambda *_: None) == 0
    idx = DocsIndex(tmp_path / "o")
    assert idx.search("create tar archive")["results"][0]["id"] == "tldr:common/tar"
