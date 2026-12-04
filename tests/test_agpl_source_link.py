# SPDX-License-Identifier: AGPL-3.0-only
"""AGPL-3.0 section 13: the web UI offers the source of the running version (audit 2026-12-04, section 7)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/enricof64/eri"


def test_the_dashboard_links_to_the_source_on_desktop_and_mobile():
    assert REPO in (ROOT / "mem0-dashboard" / "index.html").read_text(encoding="utf-8")
    app = (ROOT / "mem0-dashboard" / "js" / "app.js").read_text(encoding="utf-8")
    assert "source-link" in app and "app.source_link" in app          # the mobile «Altro» sheet reuses the sidebar's link
    assert "github.com" not in app                                    # ui-lint: no external URL literal in js/


def test_the_link_text_is_translated():
    for lang in ("en", "it"):
        loc = json.loads((ROOT / "mem0-dashboard" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert "AGPL" in loc["app"]["source_link"]
