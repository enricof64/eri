# SPDX-License-Identifier: AGPL-3.0-only
"""share_file (SPEC §137): the agent hands a file of /work to the user. The
runner validates the path, freezes a copy in the session's state, records its
metadata, serves it, and drops it with the session."""
import asyncio
import hashlib
import os

import pytest
from fastapi.testclient import TestClient

from code_runner import api, config, engine, modes, shared
from code_runner.paths import PathError
from code_runner.policy import Policy
from code_runner.sessions import Manager

from conftest import make_repo, requires_git

MODELS = [{"id": "eri-nothink"}]
H = {"Authorization": "Bearer runner-token"}


def _session(env):
    make_repo(env["root"] / "repo")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    return m, sess


def _write(ws, rel, data=b"APK"):
    p = os.path.join(ws, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def _share(m, sess, path, note=""):
    return asyncio.run(m._forge(sess, {"req": {"op": "share", "path": path, "note": note}}))


# ── path validation ─────────────────────────────────────────────────────────

def test_resolve_accepts_work_and_relative_paths(tmp_path):
    ws = tmp_path / "ws"
    (ws / "app").mkdir(parents=True)
    (ws / "app" / "a.apk").write_bytes(b"x")
    real = os.path.realpath(ws / "app" / "a.apk")
    for p in ("/work/app/a.apk", "app/a.apk", "./app/a.apk", "app//a.apk"):
        assert shared.resolve(str(ws), p) == (real, "app/a.apk")


@pytest.mark.parametrize("bad", ["", "/work", "/work/", "/etc/passwd", "/tmp/x", "../x", "app/../../x",
                                 "/work/../x", "a\x00b"])
def test_resolve_refuses_escapes(tmp_path, bad):
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(PathError):
        shared.resolve(str(ws), bad)


def test_symlink_out_of_the_workspace_is_refused(tmp_path):
    ws, out = tmp_path / "ws", tmp_path / "outside"
    ws.mkdir()
    out.mkdir()
    (out / "loot.txt").write_bytes(b"private")
    os.symlink(out / "loot.txt", ws / "link.txt")
    os.symlink(out, ws / "dirlink")
    for p in ("link.txt", "dirlink/loot.txt"):
        with pytest.raises(PathError) as e:
            shared.share(str(ws), str(tmp_path / "state"), p)
        assert e.value.code == "share.outside"
    assert not os.path.exists(tmp_path / "state" / "shared")


def test_symlink_inside_the_workspace_shares_its_target(tmp_path):
    ws = tmp_path / "ws"
    _write(str(ws), "build/out.apk", b"v1")
    os.symlink(ws / "build" / "out.apk", ws / "latest.apk")
    e = shared.share(str(ws), str(tmp_path / "state"), "latest.apk")
    assert e["path"] == "build/out.apk" and e["name"] == "out.apk"


@pytest.mark.parametrize("rel", [".env", "config/.env.local", "certs/server.pem", "keys/release.key",
                                 "app/release.jks", "app/my.keystore", "home/.ssh/config", "id_rsa",
                                 "id_ed25519.pub", ".git/config", "sub/.git/HEAD", "credentials.json",
                                 "local.properties", "client_secret.json", ".npmrc", ".git-credentials"])
def test_secrets_are_never_shared(tmp_path, rel):
    ws = tmp_path / "ws"
    _write(str(ws), rel, b"secret")
    with pytest.raises(PathError) as e:
        shared.share(str(ws), str(tmp_path / "state"), rel)
    assert e.value.code == "share.secret"


def test_symlink_to_a_secret_is_refused_by_its_target(tmp_path):
    ws = tmp_path / "ws"
    _write(str(ws), "conf/.env", b"K=V")
    os.symlink(ws / "conf" / ".env", ws / "notes.txt")
    with pytest.raises(PathError) as e:
        shared.share(str(ws), str(tmp_path / "state"), "notes.txt")
    assert e.value.code == "share.secret"


def test_folders_missing_and_special_files_are_refused(tmp_path):
    ws = tmp_path / "ws"
    (ws / "dist").mkdir(parents=True)
    with pytest.raises(PathError) as e:
        shared.share(str(ws), str(tmp_path / "state"), "dist")
    assert e.value.code == "share.not_file"
    with pytest.raises(PathError) as e:
        shared.share(str(ws), str(tmp_path / "state"), "nope.apk")
    assert e.value.code == "share.missing"
    os.mkfifo(ws / "pipe")
    with pytest.raises(PathError) as e:
        shared.share(str(ws), str(tmp_path / "state"), "pipe")
    assert e.value.code == "share.not_file"


def test_size_caps(tmp_path):
    ws, st = tmp_path / "ws", str(tmp_path / "state")
    _write(str(ws), "big.bin", b"x" * 2000)
    with pytest.raises(PathError) as e:
        shared.share(str(ws), st, "big.bin", max_bytes=1000)
    assert e.value.code == "share.too_large"
    _write(str(ws), "a.bin", b"x" * 600)
    shared.share(str(ws), st, "a.bin", max_bytes=1000, total_bytes=1000)
    with pytest.raises(PathError) as e:          # the session's total
        shared.share(str(ws), st, "a.bin", max_bytes=1000, total_bytes=1000)
    assert e.value.code == "share.too_large"
    assert len(shared.entries(st)) == 1
    assert not [n for n in os.listdir(os.path.join(st, "shared")) if n.endswith(".part")]


# ── copy + metadata ─────────────────────────────────────────────────────────

def test_copy_is_frozen_and_described(tmp_path):
    ws, st = tmp_path / "ws", str(tmp_path / "state")
    src = _write(str(ws), "app/build/outputs/apk/foss/release/app foss release.apk", b"PK\x03\x04v1")
    e = shared.share(str(ws), st, "/work/app/build/outputs/apk/foss/release/app foss release.apk",
                     note="  release\nbuild  ")
    assert e["name"] == "app_foss_release.apk"
    assert e["size"] == 6 and e["sha256"] == hashlib.sha256(b"PK\x03\x04v1").hexdigest()
    assert e["mime"] == "application/vnd.android.package-archive"
    assert e["note"] == "release build" and e["created"] > 0
    # a rebuild changes /work, never what was shared (a copy, not a link)
    with open(src, "wb") as f:
        f.write(b"v2-rebuilt")
    p, got = shared.get(st, e["id"])
    assert open(p, "rb").read() == b"PK\x03\x04v1" and got == e
    assert os.stat(p).st_ino != os.stat(src).st_ino
    assert shared.entries(st) == [e]
    assert "path" not in shared.public(e)


def test_unknown_ids_are_missing(tmp_path):
    for fid in ("", "../index.json", "abc", "0" * 12):
        with pytest.raises(PathError) as e:
            shared.get(str(tmp_path), fid)
        assert e.value.code == "share.missing"


def test_mime_types():
    assert shared.mime_of("x.apk") == "application/vnd.android.package-archive"
    assert shared.mime_of("x.pdf") == "application/pdf"
    assert shared.mime_of("x.unknownext") == "application/octet-stream"


# ── the tool through the session manager ────────────────────────────────────

@requires_git
def test_tool_shares_emits_a_card_step_and_answers_the_agent(env):
    m, sess = _session(env)
    _write(sess.ws.path, "dist/report.pdf", b"%PDF-1.7")
    out = _share(m, sess, "/work/dist/report.pdf", "the audit")
    assert out["ok"] and "report.pdf" in out["output"] and "Scarica" in out["output"]
    steps = [e["step"] for e in sess.events if e["type"] == "step" and e["step"].get("kind") == "shared_file"]
    assert len(steps) == 1
    st = steps[0]
    assert st["name"] == "report.pdf" and st["size"] == 8 and st["mime"] == "application/pdf"
    assert st["note"] == "the audit" and st["status"] == "ok" and st["id"] == f"share-{st['file_id']}"
    assert st["session"] == sess.id
    assert m.shared_files(sess.id)[0]["id"] == st["file_id"]


@requires_git
def test_tool_refusals_reach_the_agent(env):
    m, sess = _session(env)
    _write(sess.ws.path, ".env", b"K=V")
    for p in (".env", "/etc/hostname", "../x", "nope.apk"):
        out = _share(m, sess, p)
        assert out["ok"] is False and out["error"]
    assert not [e for e in sess.events if e["type"] == "step" and e["step"].get("kind") == "shared_file"]


@requires_git
def test_tool_works_in_plan_mode_and_needs_no_approval(env):
    m, sess = _session(env)
    sess.code_mode = "plan"
    _write(sess.ws.path, "out.txt", b"hello")
    assert _share(m, sess, "out.txt")["ok"]
    ok, _ = modes.plan_decide("share_file", {"path": "out.txt"}, "")
    assert ok
    assert "share_file" in engine.FORGE_TOOLS
    for full in (False, True):
        assert Policy.load(full_access=full).decide("share_file", {"path": "/work/out.txt"}).action == "allow"


def test_the_prompt_tells_the_agent_to_share():
    argv = engine.PiEngine.command("m", "sid")
    assert engine.SHARE_NOTE in argv
    assert "share_file" in engine.tool_list() and "+share_file" in engine._tools_arg(True, True)


@requires_git
def test_config_caps_apply(env, monkeypatch):
    monkeypatch.setenv("CODE_SHARE_MAX_MB", "0.01")      # ~10 KB (the floor)
    config.reset()
    m, sess = _session(env)
    _write(sess.ws.path, "big.bin", b"x" * 40960)
    out = _share(m, sess, "big.bin")
    assert out["ok"] is False and "CODE_SHARE_MAX_MB" in out["error"]


# ── API: list, download, removal with the session ───────────────────────────

@pytest.fixture
def client(env):
    m = Manager()

    async def factory(sess, run_no, model):
        raise AssertionError("no engine in share tests")

    m.engine_factory = factory
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c, m
    api.MANAGER = None


@requires_git
def test_api_list_download_and_delete(client, env):
    c, m = client
    make_repo(env["root"] / "repo")
    r = c.post("/sessions", headers=H, json={"owner": "alice", "mode": "worktree", "path": "repo",
                                             "task": "Do it", "model": "eri-nothink", "models": MODELS,
                                             "start": False})
    sid = r.json()["id"]
    sess = m.get(sid)
    data = os.urandom(3 * 1024 * 1024 + 17)
    _write(sess.ws.path, "app/build/app-debug.apk", data)
    assert c.get(f"/sessions/{sid}/shared", headers=H).json() == {"files": []}
    assert _share(m, sess, "app/build/app-debug.apk")["ok"]
    files = c.get(f"/sessions/{sid}/shared", headers=H).json()["files"]
    assert len(files) == 1 and files[0]["name"] == "app-debug.apk" and "path" not in files[0]
    fid = files[0]["id"]
    r = c.get(f"/sessions/{sid}/shared/{fid}", headers=H)
    assert r.status_code == 200 and r.content == data
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert 'attachment; filename="app-debug.apk"' in r.headers["content-disposition"]
    assert r.headers["x-content-sha256"] == hashlib.sha256(data).hexdigest()
    # auth, unknown ids, unknown sessions
    assert c.get(f"/sessions/{sid}/shared/{fid}").status_code in (401, 403)
    r = c.get(f"/sessions/{sid}/shared/000000000000", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "share.missing"
    assert c.get("/sessions/nope/shared", headers=H).status_code == 404
    # deleting the session removes its shared files
    stored = m.shared_file(sid, fid)[0]
    assert os.path.isfile(stored)
    asyncio.run(m.finish(sid, "discard"))
    assert c.get(f"/sessions/{sid}/shared/{fid}", headers=H).status_code == 200   # still there until deleted
    assert c.delete(f"/sessions/{sid}", headers=H).status_code == 200
    assert not os.path.exists(stored)
    assert c.get(f"/sessions/{sid}/shared", headers=H).status_code == 404
