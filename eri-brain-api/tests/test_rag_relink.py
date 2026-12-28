# SPDX-License-Identifier: MPL-2.0
"""The relink planner (no database) and the mapping builder, on an invented dataset (Nova, Luna, example names only)."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from brain_api import rag_relink as R

ROOT = Path(__file__).resolve().parents[2]


def _nc(acct, path):
    return f"/remote.php/dav/files/{acct}/{path}"


def entry(**kw):
    base = dict(file_id="f1", source="nextcloud", old_hrefs=(), path="", accounts=(), scope="nova",
                new_source="files", new_doc_id="/files/nova/a.pdf")
    base.update(kw)
    return R.Entry(**base)


def doc(user="nova", doc_id=None, h="h1", pv="v1"):
    return R.Doc(user, doc_id or _nc("nova", "a.pdf"), h, pv)


def plan(docs, entries, **kw):
    return R.build_plan(docs, entries, "nextcloud", "files", **kw)


def test_exact_href_is_an_identity_match():
    p = plan([doc()], [entry(old_hrefs=(_nc("nova", "a.pdf"),))])
    assert [m.how for m in p.moves] == ["identity"]
    assert p.moves[0].new_key == ("nova", "files", "/files/nova/a.pdf")


def test_hex_case_of_the_href_does_not_matter():
    p = plan([doc(doc_id=_nc("nova", "caf%c3%a9.pdf"))], [entry(old_hrefs=(_nc("nova", "caf%C3%A9.pdf"),))])
    assert len(p.moves) == 1


def test_hash_match_wins_over_a_different_href():
    # the file was moved by the restructure: the old href is gone, only the content hash still says which file it is
    p = plan([doc(h="abc")], [entry(old_md5="abc", old_hrefs=())])
    assert [m.how for m in p.moves] == ["hash"]


def test_same_hash_in_two_files_is_settled_by_the_exact_href_else_ambiguous():
    e1 = entry(file_id="f1", old_md5="abc", old_hrefs=(_nc("nova", "a.pdf"),), new_doc_id="/files/nova/a.pdf")
    e2 = entry(file_id="f2", old_md5="abc", old_hrefs=(_nc("nova", "copy.pdf"),), new_doc_id="/files/nova/copy.pdf")
    p = plan([doc(h="abc")], [e1, e2])
    assert p.moves[0].entry.file_id == "f1"
    p = plan([doc(doc_id=_nc("nova", "elsewhere.pdf"), h="abc")], [e1, e2])
    assert not p.moves and p.counts["nova"]["ambiguous"] == 1


def test_path_match_is_the_last_resort_and_respects_the_account():
    e = entry(path="Docs/b.pdf", accounts=("nova",), new_doc_id="/files/nova/Docs/b.pdf")
    assert plan([doc(doc_id=_nc("nova", "Docs/b.pdf"))], [e]).moves[0].how == "path"
    p = plan([doc(doc_id=_nc("luna", "Docs/b.pdf"), user="luna")], [e])
    assert not p.moves and p.counts["luna"]["unmatched"] == 1


def test_a_file_that_changed_since_it_was_indexed_is_left_alone():
    p = plan([doc(h="old")], [entry(old_hrefs=(_nc("nova", "a.pdf"),), old_md5="new")])
    assert not p.moves and p.counts["nova"]["changed"] == 1


def test_a_document_is_never_re_owned_unless_asked():
    e = entry(old_hrefs=(_nc("nova", "a.pdf"),), scope="luna", new_doc_id="/files/luna/a.pdf")
    p = plan([doc()], [e])
    assert not p.moves and p.counts["nova"]["scope_mismatch"] == 1 and p.counts["nova"]["scope_mismatch_to_luna"] == 1
    p = plan([doc()], [e], allow_scope_change=True)
    assert p.moves[0].new_user == "luna"
    assert R.summary(p)["total"]["to_move"] == 1


def test_two_documents_wanting_the_same_new_key_are_both_skipped():
    e = entry(old_hrefs=(_nc("nova", "a.pdf"), _nc("nova", "a-copy.pdf")))
    p = plan([doc(), doc(doc_id=_nc("nova", "a-copy.pdf"))], [e])
    assert not p.moves and p.counts["nova"]["duplicate_target"] == 2


def test_the_same_file_seen_by_two_users_moves_for_each_without_collision():
    e1 = entry(old_hrefs=(_nc("nova", "a.pdf"),), scope="nova")
    e2 = entry(file_id="f1", old_hrefs=(_nc("luna", "a.pdf"),), scope="luna")
    p = plan([doc(), doc(user="luna", doc_id=_nc("luna", "a.pdf"))], [e1, e2])
    assert sorted(m.new_user for m in p.moves) == ["luna", "nova"]


def test_an_existing_target_and_an_already_linked_document_are_counted_not_moved():
    e = entry(old_hrefs=(_nc("nova", "a.pdf"),))
    p = plan([doc()], [e], existing_targets={("nova", "files", "/files/nova/a.pdf")})
    assert not p.moves and p.counts["nova"]["target_exists"] == 1
    same = entry(old_hrefs=(_nc("nova", "a.pdf"),), new_source="nextcloud", new_doc_id=_nc("nova", "a.pdf"))
    p = R.build_plan([doc()], [same], "nextcloud", "nextcloud")
    assert not p.moves and p.counts["nova"]["already_linked"] == 1


def test_the_writer_hash_is_adopted_only_when_the_entry_carries_it():
    e = entry(old_hrefs=(_nc("nova", "a.pdf"),), new_content_hash="b3", new_pipeline_version="files-v1")
    m = plan([doc(h="md5", pv="old")], [e]).moves[0]
    assert (m.new_hash, m.new_pv) == ("b3", "files-v1")
    m = plan([doc(h="md5", pv="old")], [entry(old_hrefs=(_nc("nova", "a.pdf"),))]).moves[0]
    assert (m.new_hash, m.new_pv) == ("md5", "old")


def test_the_summary_is_counts_per_user_and_never_names_a_document():
    p = plan([doc(), doc(doc_id=_nc("nova", "x.pdf")), doc(user="luna", doc_id=_nc("luna", "y.pdf"))],
             [entry(old_hrefs=(_nc("nova", "a.pdf"),))])
    s = R.summary(p)
    assert s["per_user"]["nova"] == {"matched_by_identity": 1, "unmatched": 1} and s["per_user"]["luna"] == {"unmatched": 1}
    assert "a.pdf" not in json.dumps(s)


def test_the_report_is_private_and_holds_digests_only(tmp_path):
    p = plan([doc()], [entry(old_hrefs=(_nc("nova", "a.pdf"),))])
    f = tmp_path / "r.jsonl"
    R.write_report(str(f), p, {"from": "nextcloud"})
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
    assert "a.pdf" not in f.read_text()


def test_load_mapping_counts_what_it_skips(tmp_path):
    f = tmp_path / "m.jsonl"
    good = {"file_id": "f1", "source": "nextcloud", "scope": "nova", "new_doc_id": "/files/nova/a", "old_href": "/x"}
    f.write_text("\n".join([json.dumps(good), "not json", json.dumps({**good, "source": "paperless"}),
                            json.dumps({**good, "new_source": "other"}), json.dumps({"source": "nextcloud"})]))
    es, c = R.load_mapping(str(f), "nextcloud", "files")
    assert len(es) == 1 and es[0].old_hrefs == ("/x",)
    assert (c["bad_line"], c["other_source"], c["other_target"], c["incomplete"]) == (1, 1, 1, 1)


def test_refusals():
    with pytest.raises(R.RelinkError):
        R.run(None, "Bad Name", "files", "m", apply=False)
    with pytest.raises(R.RelinkError):
        R.run(None, "nextcloud", "files", "m", apply=True, confirm="other")


# ── the mapping builder ───────────────────────────────────────────────────────

DDL = """
CREATE TABLE space(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, scope TEXT NOT NULL, volume TEXT NOT NULL,
  quota_bytes INTEGER, epoch INTEGER NOT NULL DEFAULT 1, journal_floor INTEGER NOT NULL DEFAULT 0, root_item INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL, root_path TEXT);
CREATE TABLE item(id INTEGER PRIMARY KEY AUTOINCREMENT, uid BLOB NOT NULL UNIQUE, space INTEGER NOT NULL, parent INTEGER NOT NULL,
  name TEXT NOT NULL, name_key TEXT NOT NULL, is_dir INTEGER NOT NULL, size INTEGER NOT NULL DEFAULT 0, mtime_ns INTEGER NOT NULL DEFAULT 0,
  hash BLOB, content_rev INTEGER NOT NULL DEFAULT 1, place_rev INTEGER NOT NULL DEFAULT 1, dir_rev INTEGER NOT NULL DEFAULT 0,
  dev INTEGER NOT NULL DEFAULT 0, ino INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, legacy_doc_id TEXT,
  index_policy TEXT NOT NULL DEFAULT 'index', conflict_of INTEGER);
CREATE TABLE doc_identity(id INTEGER PRIMARY KEY, item INTEGER NOT NULL, source TEXT NOT NULL, owner TEXT NOT NULL, href TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'indexed', created INTEGER NOT NULL, updated INTEGER NOT NULL,
  UNIQUE(source, owner, href));
"""


def _mapper():
    spec = importlib.util.spec_from_file_location("files_relink_mapping", ROOT / "scripts" / "files-relink-mapping.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def tree(tmp_path):
    db = tmp_path / "meta.sqlite"
    c = sqlite3.connect(db)
    c.executescript(DDL)
    c.execute("INSERT INTO space(id,name,kind,scope,volume,created) VALUES(1,'personal-nova','personal','nova','main',0)")
    c.execute("INSERT INTO space(id,name,kind,scope,volume,created) VALUES(2,'shared-home','family','family','main',0)")

    def item(iid, space, parent, name, is_dir, h=None):
        c.execute("INSERT INTO item(id,uid,space,parent,name,name_key,is_dir,hash) VALUES(?,?,?,?,?,?,?,?)",
                  (iid, bytes([iid]) * 16, space, parent, name, name.lower(), is_dir, h))
    item(1, 1, 0, "", 1)
    item(2, 1, 1, "Docs", 1)
    item(3, 1, 2, "Café plan.pdf", 0, b"\x01" * 32)
    item(4, 2, 0, "", 1)
    item(5, 2, 4, "Trips", 1)
    item(6, 2, 5, "rome.md", 0, b"\x02" * 32)
    c.execute("INSERT INTO doc_identity(item,source,owner,href,created,updated) VALUES(3,'nextcloud','nova',?,0,0)",
              (_nc("nova", "Docs/Caf%c3%a9%20plan.pdf"),))
    c.execute("INSERT INTO doc_identity(item,source,owner,href,created,updated) VALUES(3,'paperless','nova','paperless:7',0,0)")
    c.commit()
    c.close()
    compat = tmp_path / "compat.json"
    compat.write_text(json.dumps({"aliases": {"nova": "personal-nova", "family": "shared-home"},
                                  "mounts": [{"alias": "luna", "at": "Shared/Trips", "space": "shared-home", "to": "Trips"}]}))
    return db, compat


def _read(p):
    return [json.loads(x) for x in Path(p).read_text().splitlines()]


def test_mapper_ingest_writes_one_entry_per_account_with_the_compat_href(tree, tmp_path, capsys):
    db, compat = tree
    out = tmp_path / "map.jsonl"
    assert _mapper().main(["--db", str(db), "--writer", "ingest", "--compat-file", str(compat), "--out", str(out)]) == 0
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    es = _read(out)
    by = {(e["accounts"][0], e["path"]): e for e in es}
    nova = by[("nova", "Docs/Café plan.pdf")]
    assert nova["new_doc_id"] == _nc("nova", "Docs/Caf%c3%a9%20plan.pdf") and nova["old_hrefs"] == [_nc("nova", "Docs/Caf%c3%a9%20plan.pdf")]
    assert nova["new_source"] == "nextcloud" and "new_content_hash" not in nova      # hash stays as indexed
    assert nova["space"] == "personal-nova" and nova["new_etag"] == "1-" + "01" * 8   # content_rev 1, first 8 bytes of the hash
    assert by[("family", "Trips/rome.md")]["scope"] == "family"
    assert by[("luna", "Shared/Trips/rome.md")]["new_doc_id"] == _nc("luna", "Shared/Trips/rome.md")
    assert all(e["source"] == "nextcloud" for e in es)             # nothing for paperless: no python writer reads it
    assert json.loads(capsys.readouterr().out)["skipped_source_without_python_writer"] == 1


def test_mapper_stage6_carries_the_writer_hash_and_every_identity(tree, tmp_path):
    db, _ = tree
    md5 = tmp_path / "ids.jsonl"
    md5.write_text(json.dumps({"href": "paperless:7", "content_md5": "AA"}) + "\n")
    out = tmp_path / "map6.jsonl"
    assert _mapper().main(["--db", str(db), "--writer", "stage6", "--out", str(out), "--md5-file", str(md5)]) == 0
    es = {(e["source"], e["file_id"]): e for e in _read(out)}
    pl = es[("paperless", "03030303-0303-0303-0303-030303030303")]
    assert pl["new_source"] == "files" and pl["new_content_hash"] == "01" * 32 and pl["new_pipeline_version"] == "files-v1"
    assert pl["new_doc_id"] == "/files/nova/Docs/Caf%c3%a9%20plan.pdf" and pl["old_md5"] == "AA"


def test_mapper_opens_the_database_read_only(tree, tmp_path):
    db, compat = tree
    before = db.read_bytes()
    _mapper().main(["--db", str(db), "--writer", "ingest", "--compat-file", str(compat), "--out", str(tmp_path / "o.jsonl")])
    assert db.read_bytes() == before and not (tmp_path / "meta.sqlite-wal").exists()


def test_the_command_refuses_before_it_touches_the_database(capsys):
    from brain_api import admin_cli
    assert admin_cli._run(["rag-relink-source"]) == 2
    assert admin_cli._run(["rag-relink-source", "--from", "nextcloud", "--to", "files", "--mapping", "m", "--apply"]) == 2
    assert admin_cli._run(["rag-relink-source", "--from", "nextcloud", "--to", "files", "--mapping", "m", "--apply",
                           "--confirm", "files"]) == 2
    assert "refused" in capsys.readouterr().err


def test_a_shared_file_is_not_lost_when_re_owning_is_allowed():
    # the same file seen by both people; its place belongs to nova. nova's document moves, luna's copy is counted, not guessed.
    e1 = entry(old_hrefs=(_nc("nova", "a.pdf"),), scope="nova")
    e2 = entry(old_hrefs=(_nc("luna", "a.pdf"),), scope="nova")
    docs = [doc(), doc(user="luna", doc_id=_nc("luna", "a.pdf"))]
    p = plan(docs, [e1, e2], allow_scope_change=True)
    assert [m.old.user_id for m in p.moves] == ["nova"] and p.counts["luna"]["shared_copy"] == 1
    p = plan([doc(user="x", doc_id=_nc("nova", "a.pdf")), doc(user="y", doc_id=_nc("luna", "a.pdf"))], [e1, e2], allow_scope_change=True)
    assert not p.moves and p.counts["x"]["duplicate_target"] == 1          # nobody owns it: nobody moves


def test_mapper_attaches_the_old_hrefs_of_the_bulk_copy_state(tree, tmp_path, capsys):
    db, compat = tree
    state = tmp_path / "state.jsonl"
    state.write_text("\n".join(json.dumps(r) for r in [
        {"k": "Old Folder/caf\u00e9 plan.pdf", "t": "f", "st": "done", "space": "personal-nova", "dest": "Docs/Caf\u00e9 plan.pdf"},
        {"k": "gone.txt", "t": "f", "st": "done", "space": "personal-nova", "dest": "Nope/gone.txt"},
        {"k": "Old Folder", "t": "d", "st": "done", "space": "personal-nova", "dest": "Docs"}]))
    out = tmp_path / "m.jsonl"
    assert _mapper().main(["--db", str(db), "--writer", "stage6", "--out", str(out), "--migrate-state", str(state),
                           "--migrate-account", "oldnova"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["state_records_attached"] == 1 and stats["state_records_unresolved"] == 1 and stats["identities_total"] == 2
    nc = [e for e in _read(out) if e["source"] == "nextcloud"][0]
    assert _nc("oldnova", "Old%20Folder/caf%c3%a9%20plan.pdf") in nc["old_hrefs"]
    assert _mapper().main(["--db", str(db), "--writer", "stage6", "--out", str(out), "--migrate-state", str(state)]) == 2
