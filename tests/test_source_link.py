# SPDX-License-Identifier: MPL-2.0
"""The web UI offers the source of the running version (audit 2026-12-04, section 7)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/enricof64/eri"


def test_the_dashboard_links_to_the_source_on_desktop_and_mobile():
    assert REPO in (ROOT / "eri-brain-dashboard" / "index.html").read_text(encoding="utf-8")
    app = (ROOT / "eri-brain-dashboard" / "js" / "app.js").read_text(encoding="utf-8")
    assert "source-link" in app and "app.source_link" in app          # the mobile «Altro» sheet reuses the sidebar's link
    assert "github.com" not in app                                    # ui-lint: no external URL literal in js/


def test_the_link_text_is_translated():
    for lang in ("en", "it"):
        loc = json.loads((ROOT / "eri-brain-dashboard" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert "MPL-2.0" in loc["app"]["source_link"]
