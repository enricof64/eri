# SPDX-License-Identifier: AGPL-3.0-only
"""The OpenUI renderer of the artifact viewer (issue #354): vendored, nonce'd,
offline, Italian labels, plain-text fallback."""
import json

from assist.artifacts import render

PROG = 'root = Card([h])\nh = CardHeader("Spese</script><b>", "ottobre")'


def _doc(lang="it", content=None):
    content = content or json.dumps({"openui": PROG, "testo": "Hai speso <poco>."})
    return render.document({"type": "ui", "title": "Spese"},
                           {"type": "ui", "title": "Spese", "content": content}, lang=lang)


def test_ui_page_runs_only_nonced_scripts_offline():
    doc, nonce = _doc()
    assert doc.count(f'<script nonce="{nonce}">') == 2           # bundle + boot
    assert "window.__OpenUI" in doc and "openuiChatLibrary" in doc
    assert "data-openui-theme" in doc                            # its own dark mode, never the OS one
    c = render.csp("ui", nonce, header=True)
    assert "'unsafe-inline'" not in c.split("style-src")[0]
    assert "connect-src 'none'" in c and "sandbox allow-scripts" in c


def test_ui_page_data_cannot_break_out():
    doc, _ = _doc()
    assert "</script><b>" not in doc and "<poco>" not in doc
    assert "Hai speso &lt;poco&gt;." in doc                       # <noscript> fallback


def test_ui_labels_exist_in_the_bundle_and_are_translated():
    raw = render._lib("openui-bundle.min.js")
    for old, _ in render.UI_LABELS["it"]:
        assert old in raw, old                                    # bundle update: recheck
    it = render._openui_bundle("it")
    assert 'children:"Nessun dato disponibile"' in it and 'children:"Fonti"' in it
    assert 'children:"No data available"' not in it
    assert 'children:"No data available"' in render._openui_bundle("en")


def test_ui_page_survives_a_broken_content():
    doc, _ = _doc(content="not json")
    assert '"openui": ""' in doc or '"openui":""' in doc


def test_ui_page_reports_only_its_height_and_only_in_a_frame():
    # the web chat draws the card inside the message and sizes the frame to it
    boot = render.UI_BOOT
    assert "type:'size',h:hh" in boot
    frame = boot[boot.index("if(window.parent!==window){var lh"):]
    assert frame.count("postMessage(") == 1                       # the height, nothing else
    assert "location" not in frame
