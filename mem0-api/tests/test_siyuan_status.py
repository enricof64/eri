# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/siyuan/status`: the dashboard's feature detection. Pure probe logic, no network."""
from __future__ import annotations

import mem0api.siyuan as sy


def test_not_configured_without_token(monkeypatch):
    monkeypatch.setattr(sy, "SIYUAN_TOKEN", "")
    assert sy._probe_siyuan() == {"configured": False, "reachable": False}


def test_source_off_means_not_configured(monkeypatch):
    monkeypatch.setattr(sy, "SIYUAN_TOKEN", "t")
    monkeypatch.setenv("WIKI_SIYUAN_SOURCE", "off")
    assert sy._probe_siyuan()["configured"] is False


def test_unreachable_never_raises(monkeypatch):
    monkeypatch.setattr(sy, "SIYUAN_TOKEN", "t")
    monkeypatch.delenv("WIKI_SIYUAN_SOURCE", raising=False)

    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(sy.httpx, "post", boom)
    assert sy._probe_siyuan() == {"configured": True, "reachable": False}


def test_reachable(monkeypatch):
    monkeypatch.setattr(sy, "SIYUAN_TOKEN", "t")
    monkeypatch.delenv("WIKI_SIYUAN_SOURCE", raising=False)

    class R:
        status_code = 200
    monkeypatch.setattr(sy.httpx, "post", lambda *a, **k: R())
    assert sy._probe_siyuan() == {"configured": True, "reachable": True}
