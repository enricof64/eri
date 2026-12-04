# SPDX-License-Identifier: AGPL-3.0-only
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
