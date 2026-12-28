# SPDX-License-Identifier: MPL-2.0
"""`rag-relink-source` on a real Postgres: the SQL of the in-place move, its batches, its idempotence, its revert, and the one
property that matters: after the move the NEXT WRITER finds the document unchanged (POST /v1/ingest answers `unchanged`, stores
nothing), and no vector or text moved. Invented data only."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys

import pytest

import rag_harness as h
from conftest import ROOT
from rag_harness import T_SERVICE, bearer

_spec = importlib.util.spec_from_file_location("rag_relink_under_test", ROOT / "eri-brain-api" / "brain_api" / "rag_relink.py")
R = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = R
_spec.loader.exec_module(R)

NC = "/remote.php/dav/files/nova/"


def _href(name):
    return NC + name


@pytest.fixture
def world(migrated_db, monkeypatch, fake_embedder, tmp_path):
    srv = h.load_server()
    dsn = h.target_db(migrated_db)
    h.seed_world(dsn)
    for i, hot in ((1, 1), (2, 2), (3, 3)):
        for chunk in (0, 1):
            h.add_doc(dsn, "alice", _href(f"doc{i}.pdf"), f"text of doc {i} chunk {chunk}", chunk=chunk, hot=hot,
                      extra={"content_hash": f"md5-{i}", "pipeline_version": "v9"})
    h.add_doc(dsn, "bob", _href("doc1.pdf"), "same doc id, another person", extra={"content_hash": "md5-b"})
    h.run(dsn, "INSERT INTO ingest_tombstones(user_id,source,doc_id) VALUES('alice','nextcloud',%s)", (_href("deleted.pdf"),))
    h.run(dsn, "INSERT INTO distill_candidates(candidate_key,logical_key,user_id,source,doc_id,title,content_hash) "
               "VALUES('k','l','alice','nextcloud',%s,'t','md5-1')", (_href("doc1.pdf"),))
    mapping = tmp_path / "map.jsonl"
    rows = [{"file_id": f"F{i}", "source": "nextcloud", "scope": "alice", "old_hrefs": [_href(f"doc{i}.pdf")],
             "new_source": "files", "new_doc_id": f"/files/alice/doc{i}.pdf", "new_content_hash": f"b3-{i}",
             "new_pipeline_version": "files-v1"} for i in (1, 2)]
    rows.append({"file_id": "FD", "source": "nextcloud", "scope": "alice", "old_hrefs": [_href("deleted.pdf")],
                 "new_source": "files", "new_doc_id": "/files/alice/deleted.pdf"})
    mapping.write_text("\n".join(json.dumps(r) for r in rows))
    h.forget_caches(srv)
    with h.client_for(srv, monkeypatch, dsn, fake_embedder) as client:
        yield client, dsn, str(mapping), tmp_path


def _conn(dsn):
    return h.connect(dsn)


def _keys(dsn):
    return h.run(dsn, "SELECT payload->>'source', payload->>'user_id', payload->>'doc_id', payload->>'content_hash', "
                      "payload->>'pipeline_version', count(*) FROM eri_rag GROUP BY 1,2,3,4,5 ORDER BY 1,2,3", fetch=True)


def _vectors(dsn):
    return h.run(dsn, "SELECT id::text, embedding::text, payload->>'text', payload->>'chunk_index' FROM eri_rag ORDER BY id", fetch=True)


def test_dry_run_changes_nothing_and_counts_per_user(world):
    _, dsn, mapping, out = world
    before = _keys(dsn)
    c = _conn(dsn)
    rep = R.run(c, "nextcloud", "files", mapping, out_dir=str(out))
    c.close()
    assert rep["mode"] == "dry_run" and rep["total"]["matched_by_identity"] == 2 and rep["total"]["unmatched"] == 1   # doc3
    assert rep["per_user"]["alice"] == {"matched_by_identity": 2, "unmatched": 1, "tombstones_to_move": 1}
    # bob has a row with the same doc_id as alice's doc1: the file belongs to alice's scope, so it is counted, never re-owned
    assert rep["per_user"]["bob"] == {"scope_mismatch": 1, "scope_mismatch_to_alice": 1}
    assert _keys(dsn) == before
    assert stat.S_IMODE(os.stat(rep["report_file"]).st_mode) == 0o600


def test_apply_moves_the_key_in_place_and_leaves_vectors_and_text_alone(world):
    client, dsn, mapping, out = world
    v0 = _vectors(dsn)
    c = _conn(dsn)
    with pytest.raises(R.RelinkError):                                   # the exact source name is the confirmation
        R.run(c, "nextcloud", "files", mapping, apply=True, confirm="files", out_dir=str(out))
    rep = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", batch=1, out_dir=str(out))
    c.close()
    assert rep["applied"]["documents"] == 2 and rep["applied"]["chunks"] == 4
    assert _vectors(dsn) == v0                                           # same rows, same embeddings, same text
    keys = {k[:5] for k in _keys(dsn)}
    assert ("files", "alice", "/files/alice/doc1.pdf", "b3-1", "files-v1") in keys
    assert ("nextcloud", "alice", _href("doc3.pdf"), "md5-3", "v9") in keys       # unmatched: untouched
    assert ("nextcloud", "bob", _href("doc1.pdf"), "md5-b", "v1") in keys         # another person's row, same doc_id: untouched
    assert stat.S_IMODE(os.stat(rep["backup_file"]).st_mode) == 0o600
    assert "text of doc" not in open(rep["backup_file"]).read()
    # the side tables moved with it
    assert h.run(dsn, "SELECT source, doc_id FROM ingest_tombstones", fetch=True) == [("files", "/files/alice/deleted.pdf")]
    assert rep["applied"]["tombstones"] == 1
    d = h.run(dsn, "SELECT source, doc_id, content_hash, candidate_key <> 'k' FROM distill_candidates", fetch=True)
    assert d == [("files", "/files/alice/doc1.pdf", "b3-1", True)]


def test_the_next_writer_finds_the_document_unchanged_and_embeds_nothing(world):
    client, dsn, mapping, out = world
    c = _conn(dsn)
    R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    c.close()
    r = client.post("/v1/ingest", headers=bearer(T_SERVICE), json={
        "text": "The quarterly plan of Nova's workshop, written for Luna. " * 12, "source": "files", "title": "doc1", "doc_id": "/files/alice/doc1.pdf",
        "file_type": "pdf", "user_id": "alice", "content_hash": "b3-1", "pipeline_version": "files-v1"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unchanged" and r.json()["stored"] == 0
    assert h.run(dsn, "SELECT count(*) FROM eri_rag WHERE payload->>'doc_id'='/files/alice/doc1.pdf'", fetch=True) == [(2,)]


def test_apply_twice_is_a_no_op_and_a_crash_is_resumed_by_running_again(world):
    _, dsn, mapping, out = world
    c = _conn(dsn)
    first = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    again = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    c.close()
    assert first["applied"]["documents"] == 2
    assert again["total"]["to_move"] == 0 and again["applied"] == {}


def test_a_batch_that_fails_rolls_back_whole_and_earlier_batches_stay(world, monkeypatch):
    _, dsn, mapping, out = world
    real = R._apply_side_tables
    calls = {"n": 0}

    def boom(cur, rec, res):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk full")
        return real(cur, rec, res)
    monkeypatch.setattr(R, "_apply_side_tables", boom)
    c = _conn(dsn)
    with pytest.raises(RuntimeError):
        R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", batch=1, out_dir=str(out))
    keys = {k[:3] for k in _keys(dsn)}
    assert ("files", "alice", "/files/alice/doc1.pdf") in keys and ("nextcloud", "alice", _href("doc2.pdf")) in keys
    monkeypatch.setattr(R, "_apply_side_tables", real)
    rep = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", batch=1, out_dir=str(out))
    c.close()
    assert rep["applied"]["documents"] == 1                              # only the one left


def test_revert_restores_every_key_and_does_not_touch_what_changed_since(world):
    _, dsn, mapping, out = world
    before = _keys(dsn)
    c = _conn(dsn)
    rep = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    dry = R.revert_file(c, rep["backup_file"], live=False)
    assert dry["chunks"] == 4 and _keys(dsn) != before
    # somebody re-ingested doc2 under its new name with other content meanwhile: its rows no longer carry the keys we wrote
    h.run(dsn, "UPDATE eri_rag SET payload = payload || '{\"content_hash\":\"newer\"}' WHERE payload->>'doc_id'='/files/alice/doc2.pdf'")
    done = R.revert_file(c, rep["backup_file"], live=True)
    assert done["chunks"] == 2
    again = R.revert_file(c, rep["backup_file"], live=True)
    c.close()
    assert again["chunks"] == 0
    after = {k[:3] for k in _keys(dsn)}
    assert ("nextcloud", "alice", _href("doc1.pdf")) in after and ("files", "alice", "/files/alice/doc2.pdf") in after
    assert h.run(dsn, "SELECT source FROM ingest_tombstones", fetch=True) == [("nextcloud",)]


def test_apply_is_refused_while_ingest_jobs_of_the_source_are_queued(world):
    _, dsn, mapping, out = world
    h.run(dsn, "INSERT INTO ingest_jobs(job_key,kind,payload) VALUES('j','ingest',%s::jsonb)", (json.dumps({"source": "nextcloud"}),))
    c = _conn(dsn)
    with pytest.raises(R.RelinkError, match="queued or running"):
        R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    c.close()
    assert ("nextcloud", "alice", _href("doc1.pdf")) in {k[:3] for k in _keys(dsn)}


def test_a_document_already_present_under_the_new_name_is_not_overwritten(world):
    _, dsn, mapping, out = world
    h.add_doc(dsn, "alice", "/files/alice/doc1.pdf", "already indexed by the new writer", source="files")
    c = _conn(dsn)
    rep = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    c.close()
    assert rep["per_user"]["alice"]["target_exists"] == 1 and rep["applied"]["documents"] == 1


def test_a_tombstone_with_no_document_left_moves_on_its_own_and_is_counted_in_the_dry_run(world):
    _, dsn, mapping, out = world
    h.run(dsn, "INSERT INTO ingest_tombstones(user_id,source,doc_id) VALUES('alice','nextcloud',%s)", (_href("doc2.pdf"),))
    c = _conn(dsn)
    rep = R.run(c, "nextcloud", "files", mapping, out_dir=str(out))
    assert rep["total"]["tombstones_to_move"] == 1                       # `deleted.pdf` has no row; doc2's goes with doc2
    live = R.run(c, "nextcloud", "files", mapping, apply=True, confirm="nextcloud", out_dir=str(out))
    c.close()
    assert live["applied"]["tombstones"] == 2
    assert {r[0] for r in h.run(dsn, "SELECT source FROM ingest_tombstones", fetch=True)} == {"files"}
