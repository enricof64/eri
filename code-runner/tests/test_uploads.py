# SPDX-License-Identifier: MPL-2.0
"""Uploaded files (SPEC §25.18): the phone's photos and plans land in the
session's workspace `.uploads/` — served by the runner, attached to a message,
excluded from git (the agent's diff never contains them)."""
import asyncio
import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from code_runner import api
from code_runner.paths import PathError
from code_runner.sessions import Manager
from code_runner.workspace import EXCLUDED_DIRS, UPLOAD_DIR, exclude_uploads

from conftest import make_repo, requires_git
from test_sessions import SETTLED, ScriptPipe, manager_with, text, types

MODELS = [{"id": "eri-nothink"}]
H = {"Authorization": "Bearer runner-token"}


@pytest.fixture
def client(env):
    m = Manager()

    async def factory(sess, run_no, model):          # never used: start=False
        raise AssertionError("no engine in upload tests")

    m.engine_factory = factory
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c
    api.MANAGER = None


def _sid(client, env):
    make_repo(env["root"] / "repo")
    r = client.post("/sessions", headers=H, json={"owner": "alice", "mode": "worktree", "path": "repo",
                                                   "task": "Do it", "model": "eri-nothink",
                                                   "models": MODELS, "start": False})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _git_status(path):
    return subprocess.run(["git", "-C", path, "status", "--porcelain"],
                          check=True, capture_output=True, text=True).stdout


@requires_git
def test_api_upload_serve_and_message(client, env):
    sid = _sid(client, env)
    # no name header -> 422; a path collapses to its basename (it lands in .uploads)
    assert client.post(f"/sessions/{sid}/files", headers=H, content=b"x").status_code == 422
    r = client.post(f"/sessions/{sid}/files", headers={**H, "X-File-Name": "../etc/passwd"}, content=b"x")
    assert r.status_code == 200 and r.json()["name"] == "passwd"  # basename: it lands in .uploads
    # the plain bytes go in, and come back with the image content-type
    r = client.post(f"/sessions/{sid}/files", headers={**H, "X-File-Name": "bug.png"}, content=b"PNGDATA")
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "name": "bug.png", "size": 7}
    r = client.get(f"/sessions/{sid}/files/bug.png", headers=H)
    assert r.status_code == 200 and r.content == b"PNGDATA"
    assert r.headers["content-type"].startswith("image/")
    # a missing file is a 404 with the runner's code
    r = client.get(f"/sessions/{sid}/files/nope.png", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.file_missing"
    # a message can attach the uploaded file; the event keeps the original text
    r = client.post(f"/sessions/{sid}/message", headers=H,
                    json={"text": "Fix this", "attachments": ["bug.png"]})
    assert r.status_code == 200, r.text
    ev = [e for e in client.get(f"/sessions/{sid}/events?wait=0", headers=H).json()["events"]
          if e["type"] == "user_message"][0]
    assert ev["text"] == "Fix this"
    assert ev["attachments"] == [{"name": "bug.png", "image": True, "size": 7}]


@requires_git
def test_store_file_rules(env):
    make_repo(env["root"] / "repo")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    up = os.path.join(sess.ws.path, UPLOAD_DIR)

    # invalid names (empty, leading dot, forbidden chars, too long)
    for bad in ("", ".hidden", "bad\nname", "x" * 200):
        with pytest.raises(PathError):
            m.store_file(sess.id, bad, b"x")
    # a traversal collapses to its basename (safe: it lands in .uploads)
    assert m.store_file(sess.id, "../x", b"x")["name"] == "x"
    # size cap
    with pytest.raises(PathError):
        m.store_file(sess.id, "big.bin", b"x" * (Manager.MAX_FILE_BYTES + 1))
    # the same name overwrites ("the updated plan file")
    m.store_file(sess.id, "plan.md", b"v1")
    m.store_file(sess.id, "plan.md", b"v2")
    assert open(os.path.join(up, "plan.md"), "rb").read() == b"v2"
    # a closed session refuses new uploads
    asyncio.run(m.finish(sess.id, "discard"))
    with pytest.raises(RuntimeError):
        m.store_file(sess.id, "y.png", b"y")


@requires_git
def test_exclude_uploads_is_the_common_gitdir(env):
    make_repo(env["root"] / "repo")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    m.store_file(sess.id, "a.png", b"a")
    # the upload is invisible to git (a linked worktree's own info/exclude would
    # not be honoured: the rule must live in the COMMON git dir)
    assert UPLOAD_DIR not in _git_status(sess.ws.path)
    common = subprocess.run(["git", "-C", sess.ws.path, "rev-parse", "--git-common-dir"],
                            check=True, capture_output=True, text=True).stdout.strip()
    if not os.path.isabs(common):
        common = os.path.join(sess.ws.path, common)
    content = open(os.path.join(common, "info", "exclude")).read()
    assert UPLOAD_DIR + "/" in content
    # idempotent
    exclude_uploads(sess.ws)
    assert open(os.path.join(common, "info", "exclude")).read().count(UPLOAD_DIR + "/") == 1


@requires_git
def test_submit_with_attachments_reaches_the_engine(env):
    make_repo(env["root"] / "repo")
    pipe = ScriptPipe([[text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo")
        m.store_file(sess.id, "bug.png", b"PNG")
        m.store_file(sess.id, "notes.md", b"n")
        await m.submit(sess.id, "Fix this bug", attachments=["bug.png", "notes.md"])
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    ev = [e for e in sess.events if e["type"] == "user_message"][0]
    assert ev["text"] == "Fix this bug"
    assert {"name": "bug.png", "image": True, "size": 3} in ev["attachments"]
    prompt = [x for x in pipe.sent if x.get("type") == "prompt"][0]["message"]
    assert "Fix this bug" in prompt
    assert f"{UPLOAD_DIR}/bug.png" in prompt and f"{UPLOAD_DIR}/notes.md" in prompt


@requires_git
def test_submit_rejects_bad_attachments(env):
    make_repo(env["root"] / "repo")
    pipe = ScriptPipe([[text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo")
        m.store_file(sess.id, "a.png", b"x")
        with pytest.raises(PathError):
            await m.submit(sess.id, "hi", attachments=["a.png", "missing.png"])
        with pytest.raises(PathError):
            await m.submit(sess.id, "hi", attachments=[f"n{i}.png" for i in range(Manager.MAX_ATTACHMENTS + 1)])
        assert types(sess) == ["created"]
        await m.abort(sess.id)
        return sess

    asyncio.run(go())


@requires_git
def test_exclude_uploads_creates_a_missing_exclude_file(env):
    # a repo without info/exclude (git init --template= makes none): the rule
    # is still written, the file created (SPEC §25.18)
    make_repo(env["root"] / "repo")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    common = subprocess.run(["git", "-C", sess.ws.path, "rev-parse", "--git-common-dir"],
                            check=True, capture_output=True, text=True).stdout.strip()
    if not os.path.isabs(common):
        common = os.path.join(sess.ws.path, common)
    excl = os.path.join(common, "info", "exclude")
    if os.path.exists(excl):
        os.remove(excl)
    m.store_file(sess.id, "a.png", b"a")
    # with the toolchain/cache folders of SPEC §136
    assert open(excl).read().splitlines() == [UPLOAD_DIR + "/"] + [d + "/" for d in EXCLUDED_DIRS]
    assert UPLOAD_DIR not in _git_status(sess.ws.path)


@requires_git
def test_uploads_never_follow_a_symlinked_file(env, tmp_path):
    # the agent can write in .uploads: a file swapped for a symlink to a file
    # outside the workspace is neither served, attached nor overwritten
    make_repo(env["root"] / "repo")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"SECRET")
    m.store_file(sess.id, "plan.md", b"v1")
    p = os.path.join(sess.ws.path, UPLOAD_DIR, "plan.md")
    os.remove(p)
    os.symlink(secret, p)
    with pytest.raises(PathError) as e:
        m.file_path(sess.id, "plan.md")
    assert e.value.code == "path.outside"
    with pytest.raises(PathError):
        m._attachment_info(sess, ["plan.md"])
    with pytest.raises(PathError):
        m.store_file(sess.id, "plan.md", b"overwrite")
    assert secret.read_bytes() == b"SECRET"


@requires_git
def test_uploads_refuse_a_symlinked_uploads_dir(env, tmp_path):
    make_repo(env["root"] / "repo")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "", "eri-nothink", MODELS, path="repo"))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "plan.md").write_bytes(b"SECRET")
    os.symlink(outside, os.path.join(sess.ws.path, UPLOAD_DIR))
    for call in (lambda: m.file_path(sess.id, "plan.md"),
                 lambda: m._attachment_info(sess, ["plan.md"]),
                 lambda: m.store_file(sess.id, "new.png", b"x")):
        with pytest.raises(PathError) as e:
            call()
        assert e.value.code == "path.outside"
    assert sorted(os.listdir(outside)) == ["plan.md"]
    assert (outside / "plan.md").read_bytes() == b"SECRET"


@requires_git
def test_api_does_not_serve_a_symlinked_upload(client, env, tmp_path):
    sid = _sid(client, env)
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"SECRET")
    assert client.post(f"/sessions/{sid}/files", headers={**H, "X-File-Name": "a.png"},
                       content=b"x").status_code == 200
    sess = api.MANAGER.get(sid)
    p = os.path.join(sess.ws.path, UPLOAD_DIR, "a.png")
    os.remove(p)
    os.symlink(secret, p)
    r = client.get(f"/sessions/{sid}/files/a.png", headers=H)
    assert r.status_code == 422 and b"SECRET" not in r.content


@requires_git
def test_a_fifo_planted_in_uploads_does_not_block_the_runner(client, env):
    import stat
    sid = _sid(client, env)
    m = api.MANAGER
    d = m._uploads(m.get(sid))
    os.makedirs(d, exist_ok=True)
    os.mkfifo(os.path.join(d, "pic.png"))
    assert stat.S_ISFIFO(os.stat(os.path.join(d, "pic.png")).st_mode)
    with pytest.raises(PathError):
        m.store_file(sid, "pic.png", b"x")
