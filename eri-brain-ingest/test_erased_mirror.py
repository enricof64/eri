# SPDX-License-Identifier: MPL-2.0
"""Audit P-1: the Markdown mirror of an erased person is removed, and only that."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent / "packages")):
    if p not in sys.path:
        sys.path.insert(0, p)

from ingest_core import erased  # noqa: E402


def _tree(base):
    for d in ("bob/paperless", "bob/notes", "carol/paperless", "paperless", "notes"):
        os.makedirs(os.path.join(base, d))
        Path(base, d, "doc.md").write_text("invented text")


def test_only_the_erased_persons_folder_goes(tmp_path):
    _tree(str(tmp_path))
    assert erased.sweep_erased(["bob"], str(tmp_path)) == 1
    assert not (tmp_path / "bob").exists()
    assert (tmp_path / "carol" / "paperless" / "doc.md").exists() and (tmp_path / "paperless" / "doc.md").exists()
    assert erased.sweep_erased(["bob"], str(tmp_path)) == 0          # idempotent


def test_hostile_ids_never_reach_rmtree(tmp_path):
    _tree(str(tmp_path))
    outside = tmp_path.parent / "outside-erase-test"
    outside.mkdir(exist_ok=True)
    (tmp_path / "escape").symlink_to(outside)
    for bad in ("", ".", "..", "../x", "/etc", "a/b", "paperless", "notes", "escape", "BOB", None):
        assert erased.sweep_erased([bad], str(tmp_path)) == 0, bad
    assert outside.exists() and (tmp_path / "paperless" / "doc.md").exists() and (tmp_path / "bob").exists()


def test_a_folder_with_files_in_it_is_a_source_folder_and_is_never_swept(tmp_path):
    """Structural guard: even an id that is not on the reserved list cannot remove a folder shaped like a source mirror."""
    (tmp_path / "newsource").mkdir()
    (tmp_path / "newsource" / "doc.md").write_text("invented")           # files directly inside = the primary user's layout
    assert erased.sweep_erased(["newsource"], str(tmp_path)) == 0 and (tmp_path / "newsource" / "doc.md").exists()


def test_forgotten_contact_documents_lose_their_markdown_copy(tmp_path, monkeypatch):
    """`forget this person`: the ids the Brain queued are swept from the mirror (primary layout and a person's subtree)."""
    from ingest_core import files
    monkeypatch.setattr(files, "MARKDOWN_DIR", str(tmp_path))
    monkeypatch.setattr(files, "INGEST_USER", "alice")
    for user, source, doc in (("alice", "pim", "pim:12"), ("bob", "pim", "pim:12"), ("alice", "monica", "monica:77"),
                              ("alice", "pim", "pim:13")):
        files.write_markdown("# Invented Person\n" + "x" * 200, source, "t", doc, "h", user=user)
    assert files.md_exists("pim", "", "pim:12", "alice") and files.md_exists("pim", "", "pim:12", "bob")
    n = erased.sweep_forgotten_docs([{"user": "alice", "source": "pim", "doc_id": "pim:12"},
                                     {"user": "alice", "source": "monica", "doc_id": "monica:77"},
                                     {"user": "../x", "source": "pim", "doc_id": "pim:99"},      # hostile: ignored
                                     {"user": "alice", "source": "paperless", "doc_id": "pim:1"},
                                     {"user": "alice", "source": "pim", "doc_id": "monica:1"}, None, {}])
    assert n == 2
    assert not files.md_exists("pim", "", "pim:12", "alice") and not files.md_exists("monica", "", "monica:77", "alice")
    assert files.md_exists("pim", "", "pim:12", "bob") and files.md_exists("pim", "", "pim:13", "alice")
    assert erased.sweep_forgotten_docs([{"user": "alice", "source": "pim", "doc_id": "pim:12"}]) == 1    # idempotent
