# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §136: the runner's automatic commits never sweep junk in, and the
agent can drop broken local commits itself.

The 2026-10-30 incident: a Full-auto session built an Android fork inside the
sandbox (a JDK, an SDK, a Gradle home, the APKs, all untracked under /work).
Its real commits were already published with git_publish; then the WIP commit
of open_pr (`git add -A`) swallowed ~70,000 files and 46 MB, its push died on
a UnicodeDecodeError, and the agent could only ask the owner to run
`git reset --hard` in a host terminal."""
# ruff: noqa: F811  (the `fa` fixture is imported, then used as an argument)
import asyncio
import dataclasses
import os
import pathlib
import subprocess
import sys

import pytest

from code_runner import config, engine, workspace

from conftest import requires_git
from test_publish_tools import _git, _manager, _publish, _session, _setup, fa  # noqa: F401
from test_sessions import full_env  # noqa: F401


def _junk(wt):
    """What the incident's sandbox left in /work."""
    w = pathlib.Path(wt)
    for rel, data in {".toolchain/jdk/bin/java": b"\x7fELF\x00\xff",
                      ".gradle-home/caches/x.bin": b"\x00\xff" * 10,
                      ".sqltmp/t.db": b"x", ".gradletmp/a": b"x",
                      "app/build/outputs/apk/app-debug.apk": b"PK\x03\x04\xff",
                      "app/build/tmp/Main.class": b"\xca\xfe\xba\xbe",
                      "release.apk": b"PK\x03\x04", "libs/libfoo.so": b"\x7fELF",
                      "node_modules/x/index.js": b"x"}.items():
        p = w / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def _small(s, **kw):
    return dataclasses.replace(s, **kw)


# ── automatic commits ───────────────────────────────────────────────────────

@requires_git
def test_commit_all_leaves_toolchains_build_outputs_binaries_and_big_files_out(fa, tmp_path):
    _setup(fa["root"], tmp_path)
    sess = asyncio.run(_session(_manager(None)))
    wt = sess.ws.path
    _junk(wt)
    pathlib.Path(wt, "app.py").write_text("x = 2\n")
    pathlib.Path(wt, "src").mkdir()
    pathlib.Path(wt, "src", "Main.kt").write_text("fun main() {}\n")
    pathlib.Path(wt, "data.bin").write_bytes(b"\0" * (2 * 1024 * 1024))
    s = _small(config.settings(), autocommit_file_mb=1)
    rep = {}
    sha = workspace.commit_all(sess.ws, "WIP: x", s, None, rep)
    committed = sorted(_git(wt, "show", "--name-only", "--format=", sha).split())
    assert committed == ["app.py", "src/Main.kt"]
    why = {x["path"]: x["why"] for x in rep["skipped"]}
    assert why["data.bin"] == "larger than 1 MB"
    assert why["release.apk"] == "*.apk" and why["libs/libfoo.so"] == "*.so"
    assert why["app/build/outputs/apk/app-debug.apk"] == "under build/"
    # the toolchain/cache folders are in info/exclude: not even listed
    assert not any(p.startswith((".toolchain/", ".gradle-home/", ".sqltmp/", "node_modules/")) for p in why)
    assert "left out" in workspace.skip_summary(rep["skipped"])
    status = _git(wt, "-c", "safe.directory=*", "status", "--porcelain", "-uall")
    assert ".toolchain" not in status and ".gradle-home" not in status and ".sqltmp" not in status
    assert pathlib.Path(wt, ".toolchain", "jdk", "bin", "java").exists()             # nothing deleted
    assert not pathlib.Path(wt, ".gitignore").exists()                               # the repo's file untouched


@requires_git
def test_info_exclude_holds_the_toolchain_dirs(fa, tmp_path):
    _setup(fa["root"], tmp_path)
    sess = asyncio.run(_session(_manager(None)))
    excl = pathlib.Path(fa["root"], "repo", ".git", "info", "exclude")
    lines = excl.read_text().split()
    for d in (".uploads/", ".toolchain/", ".gradle-home/", ".gradle/", ".sqltmp/", ".gradletmp/", "node_modules/"):
        assert lines.count(d) == 1, d
    before = excl.read_text()
    assert workspace.exclude_uploads(sess.ws) is True
    assert excl.read_text() == before                                                # idempotent


@requires_git
def test_commit_all_refuses_a_staged_set_above_the_totals(fa, tmp_path):
    _setup(fa["root"], tmp_path)
    sess = asyncio.run(_session(_manager(None)))
    wt = sess.ws.path
    head = _git(wt, "rev-parse", "HEAD").strip()
    for i in range(5):
        pathlib.Path(wt, f"f{i}.txt").write_text(f"{i}\n")
    rep = {}
    assert workspace.commit_all(sess.ws, "WIP", _small(config.settings(), autocommit_max_files=3), None, rep) is None
    assert "refused" in rep["refused"] and "5 files" in rep["refused"] and "git_publish" in rep["refused"]
    assert _git(wt, "rev-parse", "HEAD").strip() == head
    assert _git(wt, "-c", "safe.directory=*", "diff", "--cached", "--name-only").strip() == ""   # nothing staged
    rep = {}
    pathlib.Path(wt, "big.txt").write_text("y" * (600 * 1024))
    s = _small(config.settings(), autocommit_max_mb=0.5, autocommit_file_mb=5)
    assert workspace.commit_all(sess.ws, "WIP", s, None, rep) is None and "MB" in rep["refused"]


@requires_git
def test_commit_all_keeps_the_sandboxs_staged_removals(fa, tmp_path):
    _setup(fa["root"], tmp_path, {"README.md": "hi\n", "shots/a.png": "png\n"})
    sess = asyncio.run(_session(_manager(None)))
    wt = sess.ws.path
    _git(wt, "-c", "safe.directory=*", "rm", "-q", "--cached", "shots/a.png")
    sha = workspace.commit_all(sess.ws, "WIP")
    assert ("D", "shots/a.png") in {(x["status"], x["path"]) for x in workspace.committed_files(sess.ws, sha)}


@requires_git
def test_the_wip_of_open_pr_is_skipped_when_refused_and_the_commits_are_still_pushed(fa, tmp_path, monkeypatch):
    """The incident: the real commits are published; the WIP must not stop the PR."""
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))
    wt = sess.ws.path
    pathlib.Path(wt, "app.py").write_text("x = 9\n")
    assert _publish(m, sess, message="fix: nine")["ok"]
    head = _git(wt, "rev-parse", "HEAD").strip()
    for i in range(5):
        pathlib.Path(wt, f"gen{i}.txt").write_text("x\n")
    monkeypatch.setattr(m, "s", _small(m.s, autocommit_max_files=3))
    sha, out = asyncio.run(m._push_session(sess, f))
    assert sha is None and "refused" in out["wip"]["refused"]
    assert _git(bare, "rev-parse", sess.ws.branch).strip() == head
    note = m._wip_note(sha, out["wip"])
    assert "no WIP commit was made" in note and "already committed" in note


@requires_git
def test_publish_of_a_folder_leaves_its_build_outputs_out_but_an_exact_path_goes_in(fa, tmp_path):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))
    wt = pathlib.Path(sess.ws.path)
    (wt / "app" / "build").mkdir(parents=True)
    (wt / "app" / "src.kt").write_text("x\n")
    (wt / "app" / "build" / "out.apk").write_bytes(b"PK")
    (wt / "prebuilt").mkdir()
    (wt / "prebuilt" / "libx.so").write_bytes(b"\x7fELF")
    out = _publish(m, sess, message="feat: app", paths=["app", "prebuilt/libx.so"])
    assert out["ok"], out
    files = _git(wt, "show", "--name-only", "--format=", "HEAD").split()
    assert sorted(files) == ["app/src.kt", "prebuilt/libx.so"]
    assert "left out" in out["output"] and "exact path" in out["output"]


@requires_git
def test_publish_of_every_change_skips_junk(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))
    _junk(sess.ws.path)
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 7\n")
    out = _publish(m, sess, message="fix: seven")
    assert out["ok"], out
    assert _git(sess.ws.path, "show", "--name-only", "--format=", "HEAD").split() == ["app.py"]


# ── git_reset_session ───────────────────────────────────────────────────────

def _reset(m, sess, **req):
    return asyncio.run(m._forge(sess, {"req": {"op": "reset", **req}}))


def _local_commit(wt, files, msg="WIP: junk"):
    for rel, data in files.items():
        p = pathlib.Path(wt, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    _git(wt, "-c", "safe.directory=*", "add", "-f", *files)
    _git(wt, "-c", "safe.directory=*", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)
    return _git(wt, "rev-parse", "HEAD").strip()


def _published(m, sess, text="x = 1\n"):
    pathlib.Path(sess.ws.path, "app.py").write_text(text)
    out = _publish(m, sess, message="fix: real work")
    assert out["ok"], out
    return _git(sess.ws.path, "rev-parse", "HEAD").strip()


@requires_git
@pytest.mark.parametrize("mode", ["classic", "semi_auto", "full_auto"])
def test_reset_drops_the_local_commits_after_a_phone_tap_in_every_mode(fa, tmp_path, mode):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m, mode))
    wt = sess.ws.path
    tip = _published(m, sess)
    m.asked.clear()
    wip = _local_commit(wt, {".toolchain2/jdk/java": b"\x7fELF\xff", "out/app.apk": b"PK\xff"})
    out = _reset(m, sess)
    assert out["ok"], out
    assert [a[0] for a in m.asked] == ["git_reset_session"]                         # Full-auto too
    card = m.asked[0][2]
    assert wip[:7] in card and "not on the forge" in card
    assert _git(wt, "rev-parse", "HEAD").strip() == tip == _git(bare, "rev-parse", sess.ws.branch).strip()
    assert wip[:7] in out["output"] and "refs/eri/backups/reset/" in out["output"]
    backup = out["output"].split("kept as ")[1].split(".")[0]
    assert _git(sess.ws.repo, "rev-parse", backup).strip() == wip                    # recoverable
    assert pathlib.Path(wt, "out", "app.apk").exists()                               # untracked, kept
    assert _git(wt, "-c", "safe.directory=*", "diff", "HEAD", "--name-only").strip() == ""


@requires_git
def test_reset_not_approved_changes_nothing(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f, approve=False)
    sess = asyncio.run(_session(m, "full_auto"))
    m_ok = _manager(f)
    _published(m_ok, sess)
    wip = _local_commit(sess.ws.path, {"junk.bin": b"\xff"})
    out = _reset(m, sess)
    assert not out["ok"] and "Not approved" in out["error"]
    assert _git(sess.ws.path, "rev-parse", "HEAD").strip() == wip


@requires_git
def test_reset_without_anything_to_discard_does_not_ask(fa, tmp_path):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m, "classic"))
    tip = _published(m, sess)
    m.asked.clear()
    out = _reset(m, sess)                                                            # already equal
    assert out["ok"] and m.asked == [] and "already was" in out["output"]
    # the forge moved ahead (another push): a fast-forward, still no tap
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", "-b", sess.ws.branch, str(bare), str(other)], check=True)
    (other / "more.txt").write_text("more\n")
    subprocess.run(["git", "-C", str(other), "add", "more.txt"], check=True)
    subprocess.run(["git", "-C", str(other), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "more"],
                   check=True)
    subprocess.run(["git", "-C", str(other), "push", "-q", "origin", sess.ws.branch], check=True)
    ahead = _git(other, "rev-parse", "HEAD").strip()
    out = _reset(m, sess)
    assert out["ok"] and m.asked == [] and "Fast-forward" in out["output"]
    assert _git(sess.ws.path, "rev-parse", "HEAD").strip() == ahead != tip
    assert pathlib.Path(sess.ws.path, "more.txt").read_text() == "more\n"
    # uncommitted changes of a tracked file are something to discard: it asks
    pathlib.Path(sess.ws.path, "app.py").write_text("dirty\n")
    out = _reset(m, sess)
    assert out["ok"] and [a[0] for a in m.asked] == ["git_reset_session"] and "snapshot" in out["output"]
    assert pathlib.Path(sess.ws.path, "app.py").read_text() == "x = 1\n"


@requires_git
def test_reset_to_an_older_commit_of_the_forge_history_and_clean(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m, "full_auto"))
    first = _published(m, sess, "x = 1\n")
    _published(m, sess, "x = 2\n")
    pathlib.Path(sess.ws.path, "scratch.txt").write_text("tmp\n")
    pathlib.Path(sess.ws.path, ".uploads").mkdir(exist_ok=True)
    pathlib.Path(sess.ws.path, ".uploads", "shot.png").write_bytes(b"png")
    m.asked.clear()
    out = _reset(m, sess, to=first[:10], clean=True)
    assert out["ok"], out
    assert _git(sess.ws.path, "rev-parse", "HEAD").strip() == first
    assert "all still on the forge" in m.asked[0][2] and "removes 1 untracked" in m.asked[0][2]
    assert not pathlib.Path(sess.ws.path, "scratch.txt").exists()
    assert pathlib.Path(sess.ws.path, ".uploads", "shot.png").exists()               # never the uploads


@requires_git
def test_reset_refuses_other_branches_foreign_commits_and_plan(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m, "full_auto"))
    _published(m, sess)
    local = _local_commit(sess.ws.path, {"x.txt": b"x"})
    out = _reset(m, sess, to=local)
    assert not out["ok"] and "not on the forge's history" in out["error"]
    out = _reset(m, sess, to="not-a-sha;rm")
    assert not out["ok"] and "commit id" in out["error"]
    assert _git(sess.ws.path, "rev-parse", "HEAD").strip() == local
    sess.ws.branch = "main"
    out = _reset(m, sess)
    assert not out["ok"] and "not a session branch" in out["error"]
    assert m.asked == []
    sess2 = asyncio.run(_session(m, perm="plan"))
    out = _reset(m, sess2)
    assert not out["ok"] and "git_reset_session is refused" in out["error"]


@requires_git
def test_reset_of_a_branch_never_pushed_goes_back_to_the_session_base(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m, "semi_auto"))
    _local_commit(sess.ws.path, {"x.txt": b"x"})
    out = _reset(m, sess)
    assert out["ok"], out
    assert _git(sess.ws.path, "rev-parse", "HEAD").strip() == sess.ws.base and "session base" in out["output"]


# ── output that is not UTF-8 ─────────────────────────────────────────────────

def test_runner_commands_decode_binary_output_without_failing():
    r = workspace.run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'ok \\xff\\xfe\\x00 end')"])
    assert r.stdout.startswith("ok ") and "�" in r.stdout and r.stdout.endswith(" end")


@requires_git
def test_privacy_scan_of_a_commit_with_non_utf8_content_does_not_crash(fa, tmp_path):
    _setup(fa["root"], tmp_path)
    sess = asyncio.run(_session(_manager(None)))
    pathlib.Path(sess.ws.path, "notes.txt").write_bytes(b"caf\xe9 latin-1 text\n" * 50)
    sha = workspace.commit_all(sess.ws, "chore: notes")
    assert sha
    workspace.privacy_check(sess.ws)                    # no UnicodeDecodeError


# ── the agent is told ───────────────────────────────────────────────────────

def test_the_agent_is_told_about_the_exclusions_and_the_reset_tool():
    assert "git_reset_session" in engine.FORGE_TOOLS
    for want in ("git_reset_session", "build outputs", "terminal", "exact path"):
        assert want in engine.GIT_NOTE, want
    assert "+git_reset_session" in engine._tools_arg(True, True)
