# SPDX-License-Identifier: AGPL-3.0-only
"""The read-only file browser (SPEC §147): listing and serving the files of a
project folder or a session workspace, without leaving the tree, entering
.git, serving secrets or special files, and within the size caps."""
import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from code_runner import api, browse
from code_runner.paths import PathError
from code_runner.sessions import Manager

from conftest import make_repo, requires_git

MODELS = [{"id": "eri-nothink"}]
H = {"Authorization": "Bearer runner-token"}


def _w(base, rel, data=b"x"):
    p = os.path.join(str(base), rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    return p


@pytest.fixture
def tree(tmp_path):
    t = tmp_path / "tree"
    _w(t, "README.md", "# hi\n")
    _w(t, "src/app.py", "x = 1\n")
    _w(t, ".env", "KEY=1\n")
    _w(t, "app/gradle.properties", "signing=1\n")
    _w(t, "keys/server.pem", "-----BEGIN-----\n")
    _w(t, ".git/config", "[core]\n")
    _w(t, ".uploads/photo.png", b"\x89PNG")
    _w(t, "img.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 10)
    _w(t, "blob.bin", b"\x00\x01\x02")
    _w(tmp_path / "outside", "secret.txt", "nope\n")
    return t


def _names(d):
    return [e["name"] for e in d["entries"]]


# ── listing ─────────────────────────────────────────────────────────────────

def test_listing_hides_git_and_uploads_locks_secrets(tree):
    d = browse.listing(str(tree), "")
    assert _names(d) == ["app", "keys", "src", ".env", "blob.bin", "img.png", "README.md"]
    by = {e["name"]: e for e in d["entries"]}
    assert by[".env"]["locked"] and not by["README.md"]["locked"]
    assert by["src"]["kind"] == "dir" and by["README.md"]["size"] == 5
    assert by["img.png"]["mime"] == "image/png" and isinstance(by["README.md"]["modified"], int)
    sub = browse.listing(str(tree), "app")
    assert sub["entries"][0]["name"] == "gradle.properties" and sub["entries"][0]["locked"]
    keys = browse.listing(str(tree), "keys")
    assert keys["entries"][0]["locked"]


def test_listing_uploads_shown_only_when_asked(tree):
    assert ".uploads" in _names(browse.listing(str(tree), "", hide_uploads=False))
    with pytest.raises(PathError):
        browse.listing(str(tree), ".uploads")
    assert _names(browse.listing(str(tree), ".uploads", hide_uploads=False)) == ["photo.png"]


@pytest.mark.parametrize("bad", ["..", "../outside", "src/../..", "/etc", "a\x00b", ".git", ".git/config",
                                 "src\\..\\..", "nope"])
def test_listing_refuses_escapes_git_and_missing(tree, bad):
    with pytest.raises(PathError) as e:
        browse.listing(str(tree), bad)
    assert e.value.code == "browse.not_found"


def test_symlinks_inside_followed_outside_invisible(tree, tmp_path):
    os.symlink(str(tmp_path / "outside"), str(tree / "out"))
    os.symlink(str(tmp_path / "outside" / "secret.txt"), str(tree / "leak.txt"))
    os.symlink(str(tree / "src"), str(tree / "srclink"))
    os.symlink(str(tree / ".git"), str(tree / "gitlink"))
    os.symlink(str(tree / ".env"), str(tree / "harmless.txt"))
    names = _names(browse.listing(str(tree), ""))
    assert "out" not in names and "leak.txt" not in names and "gitlink" not in names
    assert "srclink" in names
    by = {e["name"]: e for e in browse.listing(str(tree), "")["entries"]}
    assert by["srclink"]["link"] and by["harmless.txt"]["locked"]
    assert _names(browse.listing(str(tree), "srclink")) == ["app.py"]
    for bad in ("out", "out/secret.txt", "leak.txt", "gitlink/config"):
        with pytest.raises(PathError):
            browse.open_file(str(tree), bad, 1 << 20)
    with pytest.raises(PathError) as e:
        browse.open_file(str(tree), "harmless.txt", 1 << 20)
    assert e.value.code == "browse.locked"


def test_special_files_not_listed_nor_served(tree):
    os.mkfifo(str(tree / "pipe"))
    assert "pipe" not in _names(browse.listing(str(tree), ""))
    with pytest.raises(PathError):
        browse.open_file(str(tree), "pipe", 1 << 20)


def test_listing_is_capped(tree, monkeypatch):
    monkeypatch.setattr(browse, "MAX_ENTRIES", 3)
    d = browse.listing(str(tree), "")
    assert len(d["entries"]) == 3 and d["truncated"]


@requires_git
def test_gitignored_entries_are_flagged(tmp_path):
    repo = make_repo(tmp_path / "r", {"README.md": "x\n", ".gitignore": "build/\n*.log\n"})
    _w(repo, "build/app.apk", b"APK")
    _w(repo, "run.log", "l\n")
    by = {e["name"]: e for e in browse.listing(repo, "")["entries"]}
    assert by["build"]["ignored"] and by["run.log"]["ignored"]
    assert not by["README.md"]["ignored"] and not by[".gitignore"]["ignored"]
    assert ".git" not in by


# ── serving ─────────────────────────────────────────────────────────────────

def test_open_file_checks_and_caps(tree):
    fd, st, name = browse.open_file(str(tree), "src/app.py", 1 << 20)
    assert name == "app.py" and b"".join(browse.chunks(fd, st.st_size)) == b"x = 1\n"
    for secret in (".env", "app/gradle.properties", "keys/server.pem"):
        with pytest.raises(PathError) as e:
            browse.open_file(str(tree), secret, 1 << 20)
        assert e.value.code == "browse.locked"
    with pytest.raises(PathError) as e:
        browse.open_file(str(tree), "README.md", 2)
    assert e.value.code == "browse.too_large"
    for bad in ("", "src", ".git/config", ".uploads/photo.png", "../outside/secret.txt"):
        with pytest.raises(PathError) as e:
            browse.open_file(str(tree), bad, 1 << 20)
        assert e.value.code == "browse.not_found"


def test_preview_types(tree):
    for rel, want in (("README.md", "text/plain; charset=utf-8"), ("img.png", "image/png"), ("blob.bin", None)):
        fd, _st, name = browse.open_file(str(tree), rel, 1 << 20)
        try:
            assert browse.preview_type(name, fd) == want
        finally:
            os.close(fd)
    _w(tree, "x.svg", "<svg onload='alert(1)'/>")
    _w(tree, "x.html", "<script>alert(1)</script>")
    for rel in ("x.svg", "x.html"):
        fd, _st, name = browse.open_file(str(tree), rel, 1 << 20)
        try:
            assert browse.preview_type(name, fd) == "text/plain; charset=utf-8"
        finally:
            os.close(fd)


# ── API ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(env):
    m = Manager()

    async def factory(sess, run_no, model):
        raise AssertionError("no engine in browse tests")

    m.engine_factory = factory
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c, m
    api.MANAGER = None


@requires_git
def test_api_project_folder(client, env, monkeypatch):
    c, _m = client
    repo = make_repo(env["root"] / "repo", {"README.md": "# Repo\n", ".gitignore": "out/\n"})
    _w(repo, "out/app-release.apk", b"A" * 2048)
    _w(repo, ".env", "TOKEN=1\n")
    _w(repo, ".uploads/other.png", b"\x89PNG")
    assert c.get("/browse", params={"folder": "repo"}).status_code in (401, 403)
    d = c.get("/browse", headers=H, params={"folder": "repo"}).json()
    by = {e["name"]: e for e in d["entries"]}
    assert by["out"]["ignored"] and by[".env"]["locked"] and ".uploads" not in by and ".git" not in by
    r = c.get("/browse/file", headers=H, params={"folder": "repo", "path": "README.md", "mode": "preview"})
    assert r.status_code == 200 and r.text == "# Repo\n"
    assert r.headers["content-type"] == "text/plain; charset=utf-8"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["content-disposition"].startswith("inline")
    assert "sandbox" in r.headers["content-security-policy"]
    r = c.get("/browse/file", headers=H, params={"folder": "repo", "path": "out/app-release.apk"})
    assert r.status_code == 200 and r.content == b"A" * 2048
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert r.headers["content-disposition"].startswith('attachment; filename="app-release.apk"')
    r = c.get("/browse/file", headers=H, params={"folder": "repo", "path": "out/app-release.apk", "mode": "preview"})
    assert r.status_code == 415 and r.json()["error"]["code"] == "browse.binary"
    r = c.get("/browse/file", headers=H, params={"folder": "repo", "path": ".env"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "browse.locked"
    for q in ({"folder": "repo", "path": ".git/config"}, {"folder": "repo", "path": "../x"},
              {"folder": "repo", "path": ".uploads/other.png"}):
        assert c.get("/browse/file", headers=H, params=q).status_code == 404
    for folder in ("..", "/etc", "repo/../..", ".hidden", "missing"):
        assert c.get("/browse", headers=H, params={"folder": folder}).status_code in (404, 422)
    # caps
    monkeypatch.setenv("CODE_BROWSE_PREVIEW_KB", "1")
    monkeypatch.setenv("CODE_BROWSE_MAX_MB", "0.01")
    from code_runner import config
    config.reset()
    _w(repo, "big.txt", "y" * 20000)
    r = c.get("/browse/file", headers=H, params={"folder": "repo", "path": "big.txt", "mode": "preview"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "browse.too_large"
    r = c.get("/browse/file", headers=H, params={"folder": "repo", "path": "big.txt"})
    assert r.status_code == 413


@requires_git
def test_api_session_workspace(client, env):
    c, m = client
    make_repo(env["root"] / "repo")
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    _w(sess.ws.path, ".uploads/mine.png", b"\x89PNG\r\n\x1a\n")
    _w(sess.ws.path, "dist/report.md", "# Report\n")
    d = c.get(f"/sessions/{sess.id}/browse", headers=H).json()
    names = _names(d)
    assert ".uploads" in names and "dist" in names and ".git" not in names
    r = c.get(f"/sessions/{sess.id}/browse/file", headers=H, params={"path": "dist/report.md", "mode": "preview"})
    assert r.status_code == 200 and r.text == "# Report\n"
    r = c.get(f"/sessions/{sess.id}/browse/file", headers=H, params={"path": ".uploads/mine.png", "mode": "preview"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert c.get(f"/sessions/{sess.id}/browse/file", headers=H, params={"path": ".git"}).status_code == 404
    assert c.get("/sessions/nope/browse", headers=H).status_code == 404
