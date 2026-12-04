# SPDX-License-Identifier: AGPL-3.0-only
"""N9: the optional one-line context in front of an embedded chunk (off by default; the stored text is untouched)."""
import test_isolation as ti

srv = ti.srv


def test_header_is_empty_when_the_feature_is_off(monkeypatch):
    monkeypatch.setattr(srv, "CONTEXTUAL_EMBED", False)
    assert srv.embed_header("Lease 2024", "paperless", "2024-03-01") == ""


def test_header_names_the_document(monkeypatch):
    monkeypatch.setattr(srv, "CONTEXTUAL_EMBED", True)
    assert srv.embed_header("Lease 2024", "paperless", "2024-03-01") == "Lease 2024 | paperless | 2024-03-01\n"
    assert srv.embed_header("", "notes", None) == "notes\n"
    assert srv.embed_header("", "", None) == ""
    assert len(srv.embed_header("t" * 500, "s", None)) < 140
