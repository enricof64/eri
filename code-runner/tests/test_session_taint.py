# SPDX-License-Identifier: MPL-2.0
"""Sticky session taint: after a read of text written by strangers, Semi-auto asks for server writes, commands and pushes for the rest
of the session; Full-auto keeps the owner's floor settings but records the taint and says so on the card. Invented data only."""
import asyncio

import pytest

from code_runner import asklist, config, modes, taint, workspace
from code_runner.policy import Policy
from code_runner.sessions import Manager
from test_hostops import host  # noqa: F401  (fixture)
from test_semi_auto_policy import WT, _rig

POL = Policy.load("")


@pytest.mark.parametrize("tool,args,cls", [
    ("bash", {"command": "gh issue view 12 --repo example/app"}, "forge"),
    ("bash", {"command": "gh pr list"}, "forge"),
    ("bash", {"command": "curl -sS https://example.test/readme"}, "net"),
    ("bash", {"command": "cd /work && wget -q https://example.test/a"}, "net"),
    ("host_exec", {"command": "gh issue list"}, "forge"),
    ("web_search", {"query": "x"}, "web"),
    ("fetch_content", {"url": "https://example.test"}, "web"),
    ("mcp", {"server": "unknown-srv", "tool": "x"}, "mcp"),
    ("mailbox_read_message", {}, "content"),
    ("list_issues", {}, "content"),
])
def test_untrusted_reads_are_classed(tool, args, cls):
    assert taint.tool_class(POL, tool, args) == cls


@pytest.mark.parametrize("tool,args", [
    ("bash", {"command": "ls -la"}), ("bash", {"command": "git status"}), ("bash", {"command": "pytest -q"}),
    ("read", {"path": "/work/a.py"}), ("eri-brain_search_memories", {}), ("codegraph_query", {}),
    ("host_exec", {"command": "cat /etc/hostname"}), ("create_issue_note", {}),
])
def test_local_reads_do_not_taint(tool, args):
    assert taint.tool_class(POL, tool, args) == ""


def test_the_verdict_is_raised_only_in_a_tainted_semi_auto_session():
    meta = {}
    assert taint.verdict("auto", "semi_auto", asklist.HOST_WRITE, meta) == "auto"
    assert taint.mark(meta, "forge", 1000.0) is True and taint.mark(meta, "net", 2000.0) is False
    assert meta["tainted"] == {"at": 1000, "source": "forge"}
    for cat in (asklist.HOST_WRITE, asklist.HOST_EXEC, asklist.PUSH_BRANCH, asklist.MERGE_OTHER, asklist.HOST_MOVE):
        assert taint.verdict("auto", "semi_auto", cat, meta) == "ask", cat
    assert taint.verdict("auto", "semi_auto", asklist.HOST_OWN, meta) == "auto"       # the session's own worktree work stays free
    assert taint.verdict("auto", "full_auto", asklist.HOST_WRITE, meta) == "auto"     # Full-auto: the owner's floor settings govern
    assert taint.verdict("block", "semi_auto", asklist.HOST_WRITE, meta) == "block"


def test_forge_read_then_host_write_in_semi_auto_asks(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    asyncio.run(m._host(sess, {"req": {"op": "write", "path": "/srv/work/a.txt", "content": "x"}}))
    assert not asked and len(ran) == 1                      # before any read: an administrator's Semi-auto write runs
    assert not taint.is_tainted(sess.meta)
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "gh issue view 12 --repo example/app", "cwd": WT}}))
    assert taint.is_tainted(sess.meta)
    n_ran = len(ran)
    asyncio.run(m._host(sess, {"req": {"op": "write", "path": "/srv/work/b.txt", "content": "x"}}))
    assert asked and len(ran) == n_ran                       # now it asks (the fake owner refuses)


def test_local_reads_never_taint_a_host_session(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "cat /etc/hostname", "cwd": WT}}))
    assert not taint.is_tainted(sess.meta)


@pytest.mark.parametrize("tool,args", [("bash", {"command": "gh issue view 3"}), ("bash", {"command": "curl -sS https://github.com/a/b"}),
                                       ("web_search", {"query": "x"})])
def test_a_sandbox_read_taints_after_it_is_allowed(env, tool, args, monkeypatch):
    m = Manager()
    from test_code_modes_matrix import _host_session
    sess = _host_session(m, "semi_auto")

    async def go():
        return await m._decide(sess, {"tool": tool, "args": args})

    asyncio.run(go())
    # whatever the decision (a tap, or refused for lack of an owner), a read that was LET THROUGH is what taints; a refused one is not a read
    out = asyncio.run(go())
    assert taint.is_tainted(sess.meta) == bool(out.get("allow"))


def test_the_taint_survives_a_restart_and_a_resume(env):
    m = Manager()
    from test_code_modes_matrix import _host_session
    sess = _host_session(m, "semi_auto")
    taint.mark(sess.meta, "forge", 1234.0)
    m.save(sess)
    m2 = Manager()
    assert m2.load_all() >= 1
    assert taint.is_tainted(m2.get(sess.id).meta) and m2.get(sess.id).meta["tainted"]["source"] == "forge"


def test_the_card_says_the_session_is_tainted_in_every_mode(env):
    m = Manager()
    from test_code_modes_matrix import _host_session
    for mode in ("semi_auto", "full_auto"):
        sess = _host_session(m, mode)
        taint.mark(sess.meta, "net", 1.0)

        async def go():
            import asyncio as a
            t = a.ensure_future(m._ask_owner(sess, "host_exec", "r", "do a thing"))
            await a.sleep(0.05)
            info = next(iter(sess.pending_info.values()))
            for f in sess.pending.values():
                f.set_result((False, "no"))
            t.cancel()
            return info

        try:
            info = asyncio.run(go())
        except Exception:
            info = next(iter(sess.pending_info.values()))
        assert info.get("tainted") is True and taint.NOTE in info["args"], mode
