# SPDX-License-Identifier: AGPL-3.0-only
"""Connector plugin interface, conformance suite and the read-only Google Drive plugin
(design 2026-12-05-business-projects). Offline: ``httpx.MockTransport``, no network."""
from __future__ import annotations

import ast
from pathlib import Path

import httpx
import pytest

from brain_core.connectors import conformance, gdrive
from brain_core.connectors import plugin as pl

ACC = {"id": "acc1"}


# ── levels and the write guard ───────────────────────────────────────────────

def test_effective_level_is_the_lowest_and_never_write_auto():
    f = pl.effective_level
    assert f("write_approved", admin_ceiling="read", connector_max="write_approved") == "read"
    assert f("write_approved", admin_ceiling="write_approved", connector_max="draft") == "draft"
    assert f("write_auto", admin_ceiling="write_auto", connector_max="write_auto") == "write_approved"
    assert f("nonsense", admin_ceiling="write_approved", connector_max="write_approved") == "read"


@pytest.mark.parametrize("granted", ["read", "draft", "write_auto", "", "nonsense"])
def test_guard_write_refuses_everything_but_write_approved(granted):
    with pytest.raises(pl.WriteRefused):
        pl.guard_write(granted)
    pl.guard_write("write_approved")


def test_approved_draft_is_frozen_by_its_digest():
    d = pl.ApprovedDraft.seal("d1", "mastodon", "acc1", "Hello", "2026-12-10T09:00:00Z", "alice")
    assert d.verify()
    import dataclasses
    assert not dataclasses.replace(d, text="Hello!").verify()          # an edit after approval invalidates it
    assert not dataclasses.replace(d, approved_by="").verify()


# ── conformance ──────────────────────────────────────────────────────────────

class _Good:
    info = pl.Info(key="plausible", label="Plausible", capabilities=("stats",), levels={"stats": "read"},
                   hosts=("plausible.example.com",), docs="docs/connectors/plausible.md",
                   manual_fallback="Import a CSV export.")

    def collect(self, account, items, since):
        return []


def test_a_conforming_plugin_registers_once():
    reg = pl.Registry()
    reg.register(_Good())
    assert reg.get("plausible") and reg.catalog()[0]["capabilities"] == ["stats"]
    with pytest.raises(ValueError):
        reg.register(_Good())


def _with(**kw):
    base = dict(key="x_plugin", label="X", capabilities=("stats",), levels={"stats": "read"},
                hosts=("api.example.com",), docs="docs/connectors/x.md", manual_fallback="CSV")
    base.update(kw)

    class P:
        info = pl.Info(**base)

        def collect(self, a, i, s):
            return []
    return P()


@pytest.mark.parametrize("kw,needle", [
    ({"levels": {}}, "permission level not declared"),
    ({"levels": {"stats": "write_auto"}}, "write_auto"),
    ({"capabilities": ("publish",), "levels": {"publish": "read"}}, "needs at least write_approved"),
    ({"hosts": ()}, "allow-list"),
    ({"hosts": ("http://x",)}, "plain host"),
    ({"docs": "README.md"}, "docs"),
    ({"manual_fallback": ""}, "manual_fallback"),
    ({"cost": "free-ish"}, "cost"),
    ({"key": "Bad Key"}, "key"),
    ({"capabilities": ("stats", "telepathy"), "levels": {"stats": "read", "telepathy": "read"}}, "unknown capability"),
])
def test_conformance_catches(kw, needle):
    assert any(needle in p for p in conformance.check(_with(**kw))), conformance.check(_with(**kw))


def test_missing_method_hidden_entry_point_and_shipped_credential():
    class NoCollect:
        info = _with().info
    assert any("missing method collect" in p for p in conformance.check(NoCollect()))

    class Hidden(_Good):
        def send(self, account, approved):          # a publish method without the capability
            return {}
        def preview(self, d): return {}
        def delete(self, a, e): return None
    assert any("capability publish is not declared" in p for p in conformance.check(Hidden()))

    class Shipped(_Good):
        client_secret = "abc"                       # an OAuth client baked into the code
    assert any("credential-like" in p for p in conformance.check(Shipped()))
    assert conformance.check(object())[0].startswith("plugin has no")


# ── Google Drive, read only ──────────────────────────────────────────────────

def _drive(handler):
    calls = []

    def h(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return handler(req)
    cl = gdrive.DriveReadClient(lambda: "access-token", httpx.Client(transport=httpx.MockTransport(h)))
    return gdrive.DrivePlugin(lambda acc: cl), calls


def _fake_drive(req: httpx.Request) -> httpx.Response:
    path, q = req.url.path, dict(req.url.params)
    if path.endswith("/files") and "'root1' in parents" in q.get("q", ""):
        if not q.get("pageToken"):
            return httpx.Response(200, json={"nextPageToken": "p2", "files": [
                {"id": "d1", "name": "Plan", "mimeType": "application/vnd.google-apps.document",
                 "modifiedTime": "2026-12-01T10:00:00Z", "headRevisionId": "r1", "webViewLink": "https://docs.example/d1"},
                {"id": "sub", "name": "Sub", "mimeType": gdrive.FOLDER}]})
        return httpx.Response(200, json={"files": [
            {"id": "gone", "name": "Old", "mimeType": "text/plain", "trashed": True}]})
    if path.endswith("/files") and "'sub' in parents" in q.get("q", ""):
        return httpx.Response(200, json={"files": [
            {"id": "t1", "name": "notes.txt", "mimeType": "text/plain", "size": "11", "md5Checksum": "m1"},
            {"id": "b1", "name": "photo.png", "mimeType": "image/png", "size": "5"}]})
    if path.endswith("/files/d1/export"):
        assert q["mimeType"] == "text/plain"
        return httpx.Response(200, content=b"Launch plan text")
    if path.endswith("/files/t1") and q.get("alt") == "media":
        return httpx.Response(200, content=b"hello notes")
    m = {"d1": {"id": "d1", "name": "Plan", "mimeType": "application/vnd.google-apps.document",
                "modifiedTime": "2026-12-01T10:00:00Z", "headRevisionId": "r1", "parents": ["sub"]},
         "sub": {"id": "sub", "name": "Sub", "mimeType": gdrive.FOLDER, "parents": ["root1"]},
         "root1": {"id": "root1", "name": "Root", "mimeType": gdrive.FOLDER},
         "t1": {"id": "t1", "name": "notes.txt", "mimeType": "text/plain", "size": "11", "modifiedTime": "t"},
         "b1": {"id": "b1", "name": "photo.png", "mimeType": "image/png", "size": "5"},
         "other": {"id": "other", "name": "Elsewhere", "mimeType": "text/plain", "parents": ["elsewhere"]},
         "elsewhere": {"id": "elsewhere", "name": "E", "mimeType": gdrive.FOLDER}}
    fid = path.rsplit("/", 1)[-1]
    if "/changes/startPageToken" in path:
        return httpx.Response(200, json={"startPageToken": "tok0"})
    if path.endswith("/changes"):
        if q["pageToken"] == "tok0":
            return httpx.Response(200, json={"nextPageToken": "tok1", "changes": [{"fileId": "d1", "file": {}}]})
        return httpx.Response(200, json={"newStartPageToken": "tok2", "changes": [
            {"fileId": "t1", "removed": True}, {"fileId": "b1", "file": {"trashed": True}}]})
    if fid in m:
        return httpx.Response(200, json=m[fid])
    return httpx.Response(404, json={})


def test_drive_plugin_conforms_and_is_read_only_level():
    p = gdrive.DrivePlugin(lambda a: None)
    assert conformance.check(p) == []
    assert p.info.levels == {"sync": "read"} and p.info.cost == "free"


def test_list_walks_the_tree_skips_trashed_and_ids_are_stable():
    p, calls = _drive(_fake_drive)
    items = list(p.list(ACC, {"folders": ["root1"]}))
    assert [i.ref_id for i in items] == ["gdrive:acc1/d1", "gdrive:acc1/t1", "gdrive:acc1/b1"]
    assert items[0].version == "2026-12-01T10:00:00Z||r1" and items[0].url == "https://docs.example/d1"
    assert all(c.method == "GET" and c.headers["Authorization"] == "Bearer access-token" for c in calls)
    assert all(c.url.host == "www.googleapis.com" and c.url.scheme == "https" for c in calls)


def test_fetch_exports_native_docs_downloads_text_and_leaves_binaries_to_the_ingest():
    p, _ = _drive(_fake_drive)
    d = p.fetch(ACC, "gdrive:acc1/d1")
    assert d["text"] == "Launch plan text" and d["content_hash"]
    assert p.fetch(ACC, "gdrive:acc1/t1")["text"] == "hello notes"
    b = p.fetch(ACC, "gdrive:acc1/b1")
    assert b["text"] == "" and b["mime"] == "image/png" and b["content_hash"] == ""


def test_changes_cursor_membership_and_removed():
    p, _ = _drive(_fake_drive)
    assert p.changes(ACC, "") == {"changed": [], "removed": [], "cursor": "tok0"}
    out = p.changes(ACC, "tok0")
    assert out["changed"] == ["d1"] and out["removed"] == ["t1", "b1"] and out["cursor"] == "tok2"
    assert p.in_tree(ACC, "d1", ["root1"]) and not p.in_tree(ACC, "other", ["root1"])


@pytest.mark.parametrize("status,exc", [(401, gdrive.NeedsReauth), (403, gdrive.DriveError),
                                        (429, gdrive.DriveError), (503, gdrive.DriveError)])
def test_errors_are_typed_and_carry_no_body(status, exc):
    p, _ = _drive(lambda r: httpx.Response(status, json={"error": {"message": "secret detail"}}))
    with pytest.raises(exc) as e:
        list(p.list(ACC, {"folders": ["root1"]}))
    assert "secret detail" not in str(e.value)


def test_redirects_are_not_followed_and_other_hosts_refused():
    p, calls = _drive(lambda r: httpx.Response(302, headers={"Location": "https://evil.example/x"}))
    with pytest.raises(gdrive.DriveError):
        p.fetch(ACC, "gdrive:acc1/d1")
    assert len(calls) == 1
    cl = gdrive.DriveReadClient(lambda: "t", httpx.Client(transport=httpx.MockTransport(_fake_drive)))
    old = gdrive.API
    gdrive.API = "https://evil.example/drive/v3"
    try:
        with pytest.raises(gdrive.DriveError, match="not the Drive API"):
            cl.file("x")
    finally:
        gdrive.API = old


def test_writes_refuse_below_write_approved_and_write_auto_everywhere():
    p, _ = _drive(_fake_drive)
    for g in ("read", "draft", "write_auto"):
        with pytest.raises(pl.WriteRefused):
            p.create_file(ACC, g, "name")
        with pytest.raises(pl.WriteRefused):
            p.update_file(ACC, g, "id")
    with pytest.raises(NotImplementedError):                  # allowed by the guard, not built yet
        p.update_file(ACC, "write_approved", "id")


def test_the_client_can_only_build_a_get():
    """Same bar as GmailReadClient: no write verb anywhere in the client class."""
    src = Path(gdrive.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "DriveReadClient")
    verbs = {"post", "put", "patch", "delete", "request", "send", "stream"}
    for n in ast.walk(cls):
        if isinstance(n, ast.Attribute) and n.attr in verbs:
            pytest.fail(f"DriveReadClient uses .{n.attr}")
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            assert n.value.upper() not in {"POST", "PUT", "PATCH", "DELETE"}
    sends = [n for n in ast.walk(cls) if isinstance(n, ast.Attribute) and n.attr == "get"
             and isinstance(n.value, ast.Attribute) and n.value.attr == "_c"]
    assert len(sends) == 1                                     # one request path: _get -> self._c.get


def test_no_credential_is_shipped():
    src = Path(gdrive.__file__).read_text(encoding="utf-8")
    assert "client_secret" not in src.lower() and "apps.googleusercontent" not in src
