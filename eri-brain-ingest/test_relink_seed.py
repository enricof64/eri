# SPDX-License-Identifier: MPL-2.0
"""relink_seed: the ingest's state file and Markdown mirror, re-keyed after `rag-relink-source`. Invented data, temp folders only."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ingest_core import files as F  # noqa: E402
from ingest_core import relink_seed as R  # noqa: E402

OLD = "/remote.php/dav/files/nova/Docs/a%20b.pdf"
NEW = "/remote.php/dav/files/nova/Papers/a%20b.pdf"
TXT = "A long enough text about the quarterly plan of the workshop. " * 4


@pytest.fixture
def world(tmp_path, monkeypatch):
    md = tmp_path / "markdown"
    md.mkdir()
    monkeypatch.setattr(F, "MARKDOWN_DIR", str(md))
    monkeypatch.setattr(F, "INGEST_USER", "nova")
    return md


def _old_mirror(md, doc_id=OLD, user="nova", source="nextcloud"):
    F.write_markdown(TXT, source, "a b.pdf", doc_id, "md5old", "pdf", user=user)
    return F.md_path(source, "", doc_id, user)


def _backup(tmp_path, old=OLD, new=NEW):
    b = tmp_path / "backup.jsonl"
    row = {"ids": ["x"], "old": {"source": "nextcloud", "user_id": "nova", "doc_id": old, "content_hash": "md5old",
                                 "pipeline_version": "v1"},
           "new": {"source": "nextcloud", "user_id": "nova", "doc_id": new, "content_hash": "md5old", "pipeline_version": "v1"}}
    b.write_text(json.dumps({"rows": [row]}) + "\n")
    return str(b)


def _mapping(tmp_path, new=NEW, etag="3-aabbccdd00112233"):
    m = tmp_path / "map.jsonl"
    m.write_text(json.dumps({"source": "nextcloud", "new_source": "nextcloud", "new_doc_id": new, "new_etag": etag,
                             "space": "personal-nova", "file_id": "0000-1", "old_hrefs": [OLD]}) + "\n")
    return str(m)


def test_the_mirror_rule_matches_the_ingest_rule(world):
    for user in ("nova", "luna"):
        assert R.mirror_path(str(world), "nova", "nextcloud", OLD, user) == F.md_path("nextcloud", "", OLD, user)


def test_preflight_counts_what_the_first_pass_would_still_read(world, tmp_path):
    _old_mirror(world)
    state = {f"nc:{OLD}": {"source_version": "old-etag", "content_hash": "md5old", "status": "ok"},
             "nc:/remote.php/dav/files/nova/scan.pdf": {"source_version": "e", "status": "ok"},
             "nc:/remote.php/dav/files/nova/e.txt": {"source_version": "e", "status": "empty"}}
    sf = world / ".ingest-state.json"
    sf.write_text(json.dumps(state))
    m = tmp_path / "m.jsonl"
    rows = [{"source": "nextcloud", "old_hrefs": [OLD], "new_doc_id": NEW, "new_etag": "3-aa"},
            {"source": "nextcloud", "old_hrefs": ["/remote.php/dav/files/nova/scan.pdf"], "new_doc_id": "/x/scan.pdf", "new_etag": "1-bb"},
            {"source": "nextcloud", "old_hrefs": ["/remote.php/dav/files/nova/e.txt"], "new_doc_id": "/x/e.txt"},
            {"source": "nextcloud", "old_hrefs": ["/remote.php/dav/files/nova/never.pdf"], "new_doc_id": "/x/never.pdf"}]
    m.write_text("\n".join(json.dumps(r) for r in rows))
    c = R.preflight(str(m), str(sf), str(world))
    assert c["entries_with_state"] == 3 and c["entries_never_processed"] == 1
    assert c["without_seed_ocr"] == 2 and c["without_seed_extract"] == 2          # both pdfs would be read and OCRed
    assert c["with_seed_no_download"] == 1                                         # mirror + new etag: nothing at all
    assert c["with_seed_download_and_extract"] == 1 and c["with_seed_ocr"] == 1    # the scan has no mirror file: still OCR
    assert c["with_seed_download_once"] == 1                                       # `empty` without an etag: fetched once
    assert "a b" not in json.dumps(c)


def test_seed_is_a_dry_run_until_it_is_confirmed(world, tmp_path, monkeypatch):
    old = _old_mirror(world)
    sf = world / ".ingest-state.json"
    sf.write_text(json.dumps({f"nc:{OLD}": {"source_version": "old-etag", "content_hash": "md5old", "status": "ok"}}))
    monkeypatch.setattr("ingest_core.config.MARKDOWN_DIR", str(world))
    monkeypatch.setattr("ingest_core.config.INGEST_USER", "nova")
    args = ["seed", "--backup", _backup(tmp_path), "--mapping", _mapping(tmp_path)]
    assert R.main(args) == 0
    assert not os.path.exists(R.mirror_path(str(world), "nova", "nextcloud", NEW, "nova")) and f"nc:{NEW}" not in json.loads(sf.read_text())
    assert R.main(args + ["--apply"]) == 2                                       # no confirmation
    assert R.main(args + ["--apply", "--confirm", "seed"]) == 2                  # ingest not declared stopped
    assert R.main(args + ["--apply", "--confirm", "seed", "--ingest-stopped"]) == 0
    new = R.mirror_path(str(world), "nova", "nextcloud", NEW, "nova")
    assert os.path.exists(new) and os.path.exists(old), "the old file stays until `prune-old`"
    body = open(new).read()
    assert json.dumps(NEW) in body and TXT.strip() in body and OLD not in body
    st = json.loads(sf.read_text())
    assert st[f"nc:{NEW}"]["source_version"] == "3-aabbccdd00112233" and st[f"nc:{NEW}"]["status"] == "ok"
    assert f"nc:{OLD}" in st
    assert F.md_exists("nextcloud", "", NEW, "nova")                              # what the ingest asks before skipping a file
    lists = list((world / ".relink").glob("seed-*.list.jsonl"))
    assert len(lists) == 1 and stat.S_IMODE(os.stat(lists[0]).st_mode) == 0o600
    # a second run finds everything in place
    assert R.main(args + ["--apply", "--confirm", "seed", "--ingest-stopped"]) == 0
    # revert removes only what was added, then prune-old is refused for a file whose new copy is gone
    assert R.main(["revert", str(lists[0]), "--apply"]) == 0
    assert not os.path.exists(new) and f"nc:{NEW}" not in json.loads(sf.read_text()) and os.path.exists(old)
    assert R.prune_old(str(lists[0]), True) == {}


def test_prune_old_deletes_only_when_the_new_copy_exists(world, tmp_path, monkeypatch):
    old = _old_mirror(world)
    (world / ".ingest-state.json").write_text("{}")
    monkeypatch.setattr("ingest_core.config.MARKDOWN_DIR", str(world))
    monkeypatch.setattr("ingest_core.config.INGEST_USER", "nova")
    R.main(["seed", "--backup", _backup(tmp_path), "--mapping", _mapping(tmp_path), "--apply", "--confirm", "seed", "--ingest-stopped"])
    lf = next((world / ".relink").glob("seed-*.list.jsonl"))
    assert R.prune_old(str(lf), False) == {"old_to_remove": 1} and os.path.exists(old)
    assert R.prune_old(str(lf), True) == {"old_removed": 1} and not os.path.exists(old)


def test_stage6_lines_point_at_the_new_mirror_file(world, tmp_path, monkeypatch):
    old_id, new_id = OLD, "/files/nova/Papers/a%20b.pdf"
    _old_mirror(world)
    (world / ".ingest-state.json").write_text("{}")
    b = tmp_path / "b.jsonl"
    b.write_text(json.dumps({"rows": [{"ids": ["x"], "old": {"source": "nextcloud", "user_id": "nova", "doc_id": old_id,
                                                              "content_hash": "m", "pipeline_version": "v1"},
                                       "new": {"source": "files", "user_id": "nova", "doc_id": new_id,
                                               "content_hash": "b3", "pipeline_version": "files-v1"}}]}) + "\n")
    m = tmp_path / "m.jsonl"
    m.write_text(json.dumps({"source": "nextcloud", "new_source": "files", "new_doc_id": new_id, "space": "personal-nova",
                             "file_id": "0000-1"}) + "\n")
    out = tmp_path / "s6.jsonl"
    monkeypatch.setattr("ingest_core.config.MARKDOWN_DIR", str(world))
    monkeypatch.setattr("ingest_core.config.INGEST_USER", "nova")
    assert R.main(["seed", "--backup", str(b), "--mapping", str(m), "--stage6-out", str(out), "--apply", "--confirm", "seed",
                   "--ingest-stopped"]) == 0
    line = json.loads(out.read_text())
    assert line["space"] == "personal-nova" and line["doc_id"] == new_id
    assert (world / line["text_file"]).exists() and line["text_file"].startswith("files/")
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
