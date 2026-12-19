# SPDX-License-Identifier: MPL-2.0
"""docs-link-check also verifies #anchors of links between Markdown files."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dlc", ROOT / "scripts/docs-link-check.py")
dlc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dlc)


def test_slug_matches_github():
    assert dlc.slug("Before you push: `scripts/precheck.sh`") == "before-you-push-scriptsprechecksh"
    assert dlc.slug("The core image (`ERI_ROLES`)") == "the-core-image-eri_roles"


def test_repo_anchors_resolve():
    assert dlc.main() == 0


def test_headings_inside_code_fences_are_not_anchors(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("# Real\n```\n# Fake\n```\n")
    monkeypatch.setattr(dlc, "ROOT", tmp_path)
    dlc._ANCHORS.clear()
    assert dlc.anchors_of("a.md") == {"real"}
