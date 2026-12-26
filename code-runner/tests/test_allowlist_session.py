# SPDX-License-Identifier: MPL-2.0
"""The member's positive allowlist (SPEC §998.4) through the runner's `_host` and the sandbox's `_category`: what a family member
notices (a tap for what is not one of the known forms, in Semi-auto AND Full-auto) and what an administrator does not (nothing)."""
import asyncio

import pytest

from code_runner import allowlist, approval_policy, asklist
from code_runner.sessions import Manager

from test_code_modes_matrix import _host_session
from test_hostops import host  # noqa: F401  (fixture)
from test_semi_auto_policy import WT, _rig  # noqa: F401

pytestmark = pytest.mark.member


def _member(sess, m=None):
    """A person who is NOT an administrator but is on the server's own list (CODE_HOST_OWNERS): the only way a member has host tools."""
    sess.meta["approval_policy"] = {"overrides": {}, "admin": False}
    if m is not None:
        object.__setattr__(m.s, "host_owners", ("alice",))
        m._refresh_host(sess)


def _drive(env, host, monkeypatch, mode, cmds, admin=False, snapshot=True):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, mode, snapshot=snapshot)
    if not admin:
        _member(sess, m)
    seen = []
    inner = m._host_call

    async def call(action, req, meta, signed=False):
        if action == "execute":
            seen.append((req.get("command") or req.get("path"), meta.get("approval", ""), req.get("_own_root")))
        return await inner(action, req, meta, signed)
    m._host_call = call

    async def go():
        for c in cmds:
            await m._host(sess, {"req": {"op": "exec", "command": c, "cwd": WT}})
    asyncio.run(go())
    return asked, seen, snaps


@pytest.mark.parametrize("mode", ["semi_auto", "full_auto"])
def test_a_member_runs_the_known_forms_and_is_asked_for_the_rest(env, host, monkeypatch, mode):  # noqa: F811
    known = ["pytest -q tests", "make test", "npm test", "touch notes.txt", "echo ok > out.txt", "rm -rf build", "cp a b", "npm ci", "git fetch origin"]
    other = ["python3 -c 'import os;os.remove(\"x\")'", "bash -c 'rm -rf /'", "make deploy", "cp a /srv/x", "pytest -q; id", "rm -rf /srv/x",
             "npm install left-pad", "git fetch https://x.example.com/y"]
    asked, seen, snaps = _drive(env, host, monkeypatch, mode, known + other)
    assert [s[0] for s in seen] == known, seen
    assert asked == other
    assert all(s[1].startswith("semiauto:") or s[1].startswith("fullauto:") for s in seen)
    assert all(s[2] == WT for s in seen)                         # the worktree root travels in the signed request
    assert len(snaps) == 2                                       # the one cleanup and the one copy (an overwrite must be undoable)


def test_the_same_commands_run_by_themselves_for_an_administrator(env, host, monkeypatch):  # noqa: F811
    cmds = ["touch /srv/x", "pytest -q tests", "python3 -c 'import os;os.remove(\"x\")'", "cp a /srv/b"]
    asked, seen, _ = _drive(env, host, monkeypatch, "full_auto", cmds, admin=True)
    assert asked == [] and [s[0] for s in seen] == cmds
    assert all(s[1].startswith("fullauto-admin:") for s in seen)


def test_a_member_read_is_strict_and_an_administrator_one_is_signed_apart(env, host, monkeypatch):  # noqa: F811
    reads = ["ls /srv/projects/demo", "grep -n x /srv/projects/demo/a.txt"]
    asked, seen, _ = _drive(env, host, monkeypatch, "semi_auto", reads)
    assert asked == [] and all(s[1].startswith("auto:readonly:") for s in seen)
    lax = ["python3 -c \"print(open('/srv/projects/demo/README.md').read())\"", "echo $(uname)"]
    asked, seen, _ = _drive(env, host, monkeypatch, "semi_auto", lax)
    assert len(asked) == 2 and seen == []                       # a member is asked
    asked, seen, _ = _drive(env, host, monkeypatch, "semi_auto", lax, admin=True)
    assert asked == [] and all(s[1].startswith("adminread:") for s in seen)


def test_a_member_file_write_is_automatic_only_in_the_worktree(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    _member(sess, m)

    async def go():
        a = await m._host(sess, {"req": {"op": "write", "path": WT + "/a.txt", "content": "x"}})
        b = await m._host(sess, {"req": {"op": "write", "path": "/srv/other/a.txt", "content": "x"}})
        return a, b
    a, _b = asyncio.run(go())
    assert [r[0] for r in ran] == [WT + "/a.txt"] and asked == ["/srv/other/a.txt"]


def test_the_sandbox_categories_of_a_member_ask_in_the_auto_modes():
    tok = approval_policy.use(approval_policy.Policy({}, False))
    try:
        for mode in ("semi_auto", "full_auto"):
            for cat in (asklist.SANDBOX_LOCAL, asklist.SANDBOX, asklist.HOST_EXEC, asklist.HOST_WRITE, asklist.HOST_FILE_WRITE, asklist.HOST_MOVE):
                assert asklist.verdict(mode, cat) == "ask", (mode, cat)
            for cat in allowlist.NON_ADMIN_AUTO:
                assert asklist.verdict(mode, cat) == "auto", (mode, cat)
        assert asklist.verdict("classic", asklist.SANDBOX_LOCAL) == "auto"          # Classic is left as it was
    finally:
        approval_policy.restore(tok)
    tok = approval_policy.use(approval_policy.Policy({}, True))
    try:
        for mode in ("semi_auto", "full_auto"):
            assert asklist.verdict(mode, asklist.SANDBOX_LOCAL) == "auto"
            assert asklist.verdict(mode, asklist.HOST_EXEC) == ("ask" if mode == "semi_auto" else "auto")      # option A (SPEC 998.2d)
    finally:
        approval_policy.restore(tok)


def test_an_invalid_policy_is_still_fail_closed():
    tok = approval_policy.use(approval_policy.INVALID)
    try:
        assert asklist.verdict("full_auto", asklist.HOST_EXEC) == "ask"
    finally:
        approval_policy.restore(tok)


# ── the sandbox, through the real decision path and the policy a SESSION carries (no stand-in for a missing policy) ──
from test_code_modes_matrix import MODELS, _gh_repo, _wire, config, full_env, manager_with, requires_git, ScriptPipe  # noqa: E402,F401


@requires_git
def test_the_policy_of_the_session_decides_who_is_a_member_in_the_sandbox(full_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    _gh_repo(full_env["root"])
    m = manager_with([ScriptPipe([])])
    calls = []
    _wire(m, calls)
    cmds = [{"command": "pip install requests"}, {"command": "python3 -c 'print(1)'"}]

    async def go():
        got = {}
        for mode in ("semi_auto", "full_auto"):
            for admin in (True, False):
                sess = await m.create("owner", "worktree", "", "eri-nothink", MODELS, path="repo", start=False, code_mode=mode,
                                      full_auto_approval="ap1" if mode == "full_auto" else "")
                sess.meta["approval_policy"] = {"overrides": {}, "admin": admin}
                for args in cmds:
                    before = len(calls)
                    await m._decide(sess, {"tool": "bash", "args": args})
                    got[(mode, admin, args["command"])] = "phone" if len(calls) > before else "auto"
                    sess.loop = type(sess.loop)()
        return got

    got = asyncio.run(go())
    for (mode, admin, cmd), v in got.items():
        assert v == ("auto" if admin else "phone"), (mode, admin, cmd, v)
    config.reset()
