# SPDX-License-Identifier: MPL-2.0
"""One conformance suite for EVERY file provider: the same behaviour, whatever is behind the interface.

Run against: generic WebDAV (a root that is not Nextcloud's layout), the Nextcloud flavour (`/remote.php/dav/files/<u>/`)
and a local folder. A provider-specific extra (tags, trash, previews, deep links) is tested through its capability flag:
present where declared, a typed `Unsupported` everywhere else, never an unexpected error.
"""
import asyncio
import os

import pytest

from brain_core.files import (AccessDenied, ERIFilesStore, Exists, LocalDirStore, NextcloudStore, NotFound, StoreError, TooLarge,
                              Unsupported, WebDavStore, norm_path)
from brain_core.files.testing import FakeDav


def run(coro):
    return asyncio.run(coro)


def _generic(tmp_path):
    srv = FakeDav("/dav/alice")
    return srv, WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)


def _generic_ignoring_if_none_match(tmp_path):
    srv = FakeDav("/dav/alice", honour_if_none_match=False)
    return srv, WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)


def _nextcloud(tmp_path):
    srv = FakeDav("/remote.php/dav/files/alice", nextcloud_extras=True)
    return srv, NextcloudStore("http://files.example", "alice", "pw", client=srv.client,
                               public_url="https://cloud.example")


def _eri_files(tmp_path):
    """The ERI Files provider against the in-memory WebDAV fake (the real server is `eri-files-real`)."""
    srv = FakeDav("/dav/personal-alice", user="eri-files", password="erif_token")
    return srv, ERIFilesStore("http://files.example", "personal-alice", "erif_token", client=srv.client)


def _eri_files_real(tmp_path):
    """The REAL `eri-files` binary on a throw-away volume, when `ERI_FILES_BIN` points at one (the Rust build
    is not part of this job): what the fake cannot prove, in particular the commit path behind PUT/MOVE/DELETE."""
    import socket
    import subprocess
    import time
    exe = os.environ.get("ERI_FILES_BIN")
    if not exe or not os.path.exists(exe):
        pytest.skip("ERI_FILES_BIN is not set")
    vol = tmp_path / "files-volume"
    vol.mkdir()
    env = {**os.environ, "ERI_FILES_VOLUMES": f"main={vol}", "ERI_FILES_SCAN_INTERVAL": "0", "ERI_FILES_RESERVE_MB": "0"}
    subprocess.run([exe, "space-add", "--name", "personal-alice", "--scope", "alice"], env=env, check=True,
                   stdout=subprocess.DEVNULL)
    token = subprocess.run([exe, "device-add", "--name", "t", "--scope", "alice"], env=env, check=True,
                           capture_output=True, text=True).stdout.strip()
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    proc = subprocess.Popen([exe, "serve"], env={**env, "ERI_FILES_LISTEN": f"127.0.0.1:{port}"},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _PROCS.append(proc)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    import httpx
    return None, ERIFilesStore(f"http://127.0.0.1:{port}", "personal-alice", token,
                               client=lambda: httpx.AsyncClient(follow_redirects=False))


def _local(tmp_path):
    return None, LocalDirStore(str(tmp_path), writable=True)


def _rclone(tmp_path):
    """A REAL WebDAV server (`rclone serve webdav`, a plain local process) when the binary is installed: what the
    in-memory fake cannot prove. It ignores `If-None-Match: *` (measured), which is exactly why the generic flavour
    checks the name first."""
    import shutil
    import socket
    import subprocess
    import time
    exe = shutil.which("rclone")
    if not exe:
        pytest.skip("rclone is not installed")
    root = tmp_path / "dav-root"
    root.mkdir()
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    proc = subprocess.Popen([exe, "serve", "webdav", str(root), "--addr", f"127.0.0.1:{port}", "--user", "u", "--pass", "p"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _PROCS.append(proc)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    # a fresh client per request: every `run()` of this suite is its own event loop (a shared client would outlive it)
    import httpx
    return None, WebDavStore(f"http://127.0.0.1:{port}", "u", "p", client=lambda: httpx.AsyncClient(follow_redirects=False))


_PROCS: list = []


@pytest.fixture(autouse=True)
def _stop_servers():
    yield
    while _PROCS:
        p = _PROCS.pop()
        p.terminate()
        p.wait(timeout=10)


PROVIDERS = {"generic": _generic, "generic-no-inm": _generic_ignoring_if_none_match, "nextcloud": _nextcloud,
             "local": _local, "rclone-real": _rclone, "eri-files": _eri_files, "eri-files-real": _eri_files_real}


@pytest.fixture(params=sorted(PROVIDERS))
def store(request, tmp_path):
    srv, st = PROVIDERS[request.param](tmp_path)
    st._srv = srv
    st._param = request.param
    return st


def test_write_new_never_overwrites_and_renames(store):
    run(store.mkdirs("/Docs"))
    assert run(store.write_new("/Docs", "a.txt", b"one", "text/plain")) == "a.txt"
    assert run(store.write_new("/Docs", "a.txt", b"two", "text/plain")) == "a (2).txt"
    assert run(store.read("/Docs/a.txt")) == b"one"
    assert run(store.read("/Docs/a (2).txt")) == b"two"


def test_write_new_streams_a_big_upload(store):
    run(store.mkdirs("/Big"))

    async def gen():
        for _ in range(8):
            yield b"x" * 100_000
    name = run(store.write_new("/Big", "big.bin", gen(), "application/octet-stream"))
    assert run(store.stat(f"/Big/{name}")).size == 800_000


def test_write_replace_replaces(store):
    run(store.mkdirs("/B"))
    run(store.write_replace("/B", "backup.json", b"v1"))
    run(store.write_replace("/B", "backup.json", b"v2"))
    assert run(store.read("/B/backup.json")) == b"v2"


def test_children_stat_and_missing(store):
    run(store.mkdirs("/A/B"))
    run(store.write_new("/A", "f.txt", b"hello", "text/plain"))
    kids = {e.name: e for e in run(store.children("/A"))}
    assert set(kids) == {"B", "f.txt"}
    assert kids["B"].is_dir and not kids["f.txt"].is_dir
    assert kids["f.txt"].size == 5 and kids["f.txt"].path == "/A/f.txt"
    assert run(store.stat("/A/f.txt")).etag
    assert run(store.children("/nope")) is None
    assert run(store.stat("/nope")) is None
    assert run(store.exists("/A/f.txt")) and not run(store.exists("/A/zzz"))


def test_mkdir_is_idempotent_and_needs_a_parent(store):
    run(store.mkdir("/X"))
    run(store.mkdir("/X"))
    with pytest.raises(StoreError):
        run(store.mkdir("/no/parent"))


def test_move_never_overwrites_by_default(store):
    run(store.mkdirs("/M"))
    run(store.write_new("/M", "a.txt", b"A"))
    run(store.write_new("/M", "b.txt", b"B"))
    with pytest.raises(Exists):
        run(store.move("/M/a.txt", "/M/b.txt"))
    run(store.move("/M/a.txt", "/M/c.txt"))
    assert run(store.read("/M/c.txt")) == b"A" and run(store.read("/M/b.txt")) == b"B"
    assert not run(store.exists("/M/a.txt"))
    run(store.move("/M/c.txt", "/M/b.txt", overwrite=True))
    assert run(store.read("/M/b.txt")) == b"A"


def test_delete_and_missing(store):
    run(store.mkdirs("/D"))
    run(store.write_new("/D", "x.txt", b"x"))
    run(store.delete("/D/x.txt"))
    assert not run(store.exists("/D/x.txt"))
    with pytest.raises(NotFound):
        run(store.delete("/D/x.txt"))


def test_read_missing_and_too_large(store):
    run(store.mkdirs("/R"))
    run(store.write_new("/R", "f.bin", b"y" * 50))
    with pytest.raises(NotFound):
        run(store.read("/R/none.bin"))
    with pytest.raises(TooLarge):
        run(store.read("/R/f.bin", max_bytes=10))


def test_download_to_streams_and_caps(store, tmp_path):
    run(store.mkdirs("/Dl"))
    run(store.write_new("/Dl", "f.bin", b"z" * 3000))
    dest = str(tmp_path / "out.bin")
    assert run(store.download_to("/Dl/f.bin", dest)) == 3000 and os.path.getsize(dest) == 3000
    with pytest.raises(TooLarge):
        run(store.download_to("/Dl/f.bin", dest, max_bytes=100))


def test_walk_is_bounded_breadth_first_and_prunes(store):
    run(store.mkdirs("/W/a/b"))
    run(store.mkdirs("/W/skip"))
    run(store.mkdirs("/W/private"))
    run(store.write_new("/W", "top.txt", b"1"))
    run(store.write_new("/W/a/b", "deep.txt", b"2"))
    run(store.write_new("/W/skip", "no.txt", b"3"))
    run(store.write_new("/W/private", ".nobrain", b""))
    run(store.write_new("/W/private", "secret.txt", b"4"))

    async def collect(**kw):
        return [e.path async for e in store.walk("/W", **kw)]
    paths = run(collect(skip_dir=lambda e: e.name == "skip", marker=".nobrain"))
    assert "/W/top.txt" in paths and "/W/a/b/deep.txt" in paths
    assert not any(p.startswith("/W/skip") for p in paths)
    assert not any(p.startswith("/W/private") for p in paths if not p.endswith("/W/private"))
    with pytest.raises(StoreError):
        run(collect(max_dirs=2))


def test_search_names_is_a_best_effort_hint(store):
    run(store.mkdirs("/S/Lavoro/Contratti"))
    hits = run(store.search_names("/S", "contratti", folders_only=True))
    assert [h.name for h in hits] == ["Contratti"]


def test_paths_never_leave_the_root(store):
    with pytest.raises(StoreError):
        run(store.read("/../etc/passwd"))
    with pytest.raises(StoreError):
        norm_path("a/../../b")


def test_optional_features_follow_the_capability_flags(store):
    caps = store.capabilities
    run(store.mkdirs("/F"))
    run(store.write_new("/F", "p.png", b"img"))
    if caps.tags:
        store._srv.tags["/F/p.png"] = ["nobrain"]
        assert run(store.tags("/F/p.png")) == ["nobrain"]
    else:
        with pytest.raises(Unsupported) as e:
            run(store.tags("/F/p.png"))
        assert "tags" in str(e.value)              # a readable message, not an error code
    if caps.preview:
        assert run(store.preview("/F/p.png"))[0]
    else:
        with pytest.raises(Unsupported):
            run(store.preview("/F/p.png"))
    if caps.trash:
        assert run(store.list_trash()) == []
    else:
        with pytest.raises(Unsupported):
            run(store.list_trash())
    link = store.deep_link("/F", "p.png")
    assert (link is not None) == caps.deep_link


def test_read_only_local_store_refuses_writes(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    st = LocalDirStore(str(tmp_path), writable=False)
    assert not st.capabilities.write
    with pytest.raises(AccessDenied):
        run(st.write_new("/", "b.txt", b"x"))
    assert run(st.read("/a.txt")) == b"x"


def test_local_store_hides_secrets_and_symlinks_out(tmp_path):
    (tmp_path / ".env").write_text("K=1")
    (tmp_path / "ok.txt").write_text("fine")
    os.symlink("/etc", tmp_path / "out")
    st = LocalDirStore(str(tmp_path), writable=True)
    assert [e.name for e in run(st.children("/"))] == ["ok.txt"]
    with pytest.raises(AccessDenied):
        run(st.read("/.env"))
    with pytest.raises(AccessDenied):
        run(st.read("/out/hostname"))


def test_streamed_upload_never_overwrites_even_when_the_server_ignores_if_none_match():
    srv = FakeDav("/dav/alice", honour_if_none_match=False)
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    srv.put_file("/big.bin", b"original")

    async def gen():
        yield b"new-1"
        yield b"new-2"
    name = run(st.write_new("/", "big.bin", gen()))
    assert name == "big (2).bin"
    assert srv.files["/big.bin"] == b"original" and srv.files["/big (2).bin"] == b"new-1new-2"


def test_the_owncloud_flavour_does_not_trust_if_none_match_either():
    srv = FakeDav("/remote.php/dav/files/alice", honour_if_none_match=False)
    st = WebDavStore("http://files.example", "alice", "pw", flavor="owncloud", client=srv.client)
    srv.put_file("/a.txt", b"original")
    assert run(st.write_new("/", "a.txt", b"new")) == "a (2).txt"
    assert srv.files["/a.txt"] == b"original"


# ── the provider through the factory, with the SSRF guard (SPEC 784.2e) ─────────────────────────────────────────

def test_eri_files_through_the_factory_is_guarded_like_every_new_kind(monkeypatch):
    """`make_store` gives the provider the `webdav` guard: the server sits on the Docker network, so an operator
    allows it with OUTBOUND_ALLOWED_HOSTS (or _NETWORKS), exactly as for any other URL a person types."""
    from brain_core import netguard
    from brain_core.files import make_store
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    monkeypatch.delenv("OUTBOUND_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("OUTBOUND_ALLOWED_NETWORKS", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["172.30.0.9"])
    netguard._cache.clear() if hasattr(netguard, "_cache") else None
    srv = FakeDav("/dav/personal-alice", user="eri-files", password="erif_t")
    cfg = {"url": "http://eri-files:8795", "space": "personal-alice", "token": "erif_t"}
    st = make_store("eri-files", cfg, client=srv.client)
    assert isinstance(st, ERIFilesStore) and st.guard_kind == "webdav" and st.space == "personal-alice"
    with pytest.raises(StoreError) as e:
        run(st.stat("/"))
    assert "guard" in str(e.value)
    monkeypatch.setenv("OUTBOUND_ALLOWED_HOSTS", "eri-files")
    netguard._cache.clear() if hasattr(netguard, "_cache") else None
    st = make_store("eri-files", cfg, client=srv.client)
    assert run(st.stat("/")) is not None


def test_eri_files_row_without_a_space_is_a_typed_error_not_a_keyerror():
    from brain_core.files import make_store
    with pytest.raises(ValueError):
        make_store("eri-files", {"url": "http://eri-files:8795"})
