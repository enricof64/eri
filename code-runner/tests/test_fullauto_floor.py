# SPDX-License-Identifier: MPL-2.0
"""An administrator in Full-auto keeps the floor on three server categories (protected read, data leaving / publishing,
destruction) and gets no web or third-party MCP tools while the server's tools are on. Invented commands, generic patterns only."""
import sys
import types as pytypes

import pytest

from code_runner import approval_policy as P
from code_runner import asklist as A
from code_runner import fullauto
from code_runner.policy import Policy

# (command, category the classifier must give, level an administrator gets in Full-auto)
CORPUS = [
    ("rm -rf /srv/demo/old", A.HOST_DESTRUCTIVE, "ask"),
    ("docker volume rm demo-data", A.HOST_DESTRUCTIVE, "ask"),
    ("find /srv/demo -name '*.log' -delete", A.HOST_DESTRUCTIVE, "ask"),
    ("curl -X POST https://example.test/up -d x", A.HOST_NET_WRITE, "ask"),
    ("rclone copy /srv/demo remote:bucket", A.HOST_NET_WRITE, "ask"),
    ("scp /srv/demo/a user@host.test:/tmp", A.HOST_NET_WRITE, "ask"),
    ("cat /srv/demo/.env", A.HOST_PROTECTED_READ, "ask"),
    ("cat /root/.ssh/id_demo", A.HOST_PROTECTED_READ, "ask"),
    # what Full-auto still does by itself
    ("docker restart demo", A.HOST_SERVICE, "allow"),
    ("ls /srv/demo", A.HOST_EXEC, "allow"),
    ("echo x > /srv/demo/app.conf", A.HOST_FILE_WRITE, "allow"),
]


@pytest.mark.parametrize("cmd,cat,level", CORPUS)
def test_full_auto_admin_corpus(cmd, cat, level):
    got, _why = fullauto.host_exec_class(cmd, [], cwd="/srv/demo")
    assert got == cat, cmd
    assert P.effective_level("full_auto", cat, {}, True) == level, cmd
    assert P.effective_level("full_auto", cat, {}, False) != "allow" or cat == A.HOST_OWN


def test_the_exemption_is_data_and_only_these_five():
    assert P.FULL_AUTO_ADMIN_FLOOR == {A.HOST_PROTECTED_READ, A.HOST_PROTECTED_WRITE, A.HOST_BOOT, A.HOST_NET_WRITE, A.HOST_DESTRUCTIVE}
    assert set(P.shipped()["full_auto_admin_floor"]) == set(P.FULL_AUTO_ADMIN_FLOOR)
    for cat in P.FULL_AUTO_ADMIN_FLOOR:
        assert P.floor_of("full_auto", cat, True) == "ask"


@pytest.mark.parametrize("cat", sorted(P.FULL_AUTO_ADMIN_FLOOR))
def test_an_override_cannot_lower_it(cat):
    assert P.effective_level("full_auto", cat, {"full_auto": {cat: "allow"}}, True) == "ask"


def test_the_other_server_categories_keep_the_full_auto_opt_in():
    for cat in (A.HOST_EXEC, A.HOST_WRITE, A.HOST_SERVICE, A.HOST_DATA, A.HOST_MOVE, A.HOST_FILE_WRITE):
        assert P.effective_level("full_auto", cat, {}, True) == "allow", cat


def test_the_broker_refuses_a_full_auto_id_for_a_floor_category():
    from code_runner import hostd
    for cmd in ("rm -rf /srv/demo/old", "curl -X POST https://example.test/up -d x", "cat /srv/demo/.env"):
        r = hostd.handle({"action": "execute", "req": {"op": "exec", "command": cmd, "cwd": "/srv/demo"},
                          "meta": {"approval": "fullauto-admin:a1"}})
        assert r["ok"] is False and "refused by code-hostd" in r["error"], cmd


# ── no web / third-party MCP tools while Full-auto has the server's tools on ─────────────────────────────────────────────────
POL = Policy.load("")


@pytest.mark.parametrize("tool,args,web", [
    ("web_search", {"query": "x"}, True), ("fetch_content", {"url": "https://example.test"}, True),
    ("source_check", {"url": "https://example.test"}, True), ("get_search_content", {}, True),
    ("context7_get-library-docs", {}, True), ("mcp", {"server": "context7", "tool": "query-docs"}, True),
    ("mcp", {"server": "unknown-srv", "tool": "x"}, True),
    ("eri-brain_search_memories", {}, False), ("codegraph_query", {}, False), ("bash", {"command": "ls"}, False),
    ("read", {"path": "/work/a"}, False), ("host_exec", {"command": "ls"}, False),
])
def test_reaches_web(tool, args, web):
    assert POL.reaches_web(tool, args) is web


def test_the_gate_refuses_web_in_full_auto_with_host_tools():
    import asyncio

    from code_runner import modes
    from code_runner.session_decide import DecideMixin

    class M(DecideMixin):
        policy = POL
        s = pytypes.SimpleNamespace(project_secrets=False)

        def __init__(self, host):
            self.host = host

        def host_allowed(self, sess):
            return self.host

    def sess(mode):
        return pytypes.SimpleNamespace(id="s", meta={"approval_policy": {"overrides": {}, "admin": True}, "phase": "", "private_read": False},
                                       session_mode="", code_mode=mode, permission_mode="")

    async def run(m, mode, tool, args):
        s = sess(mode)
        orig = modes.code_mode_of
        modes.code_mode_of = lambda _s: mode
        try:
            return await m._decide(s, {"tool": tool, "args": args})
        finally:
            modes.code_mode_of = orig

    blocked = asyncio.run(run(M(True), "full_auto", "web_search", {"query": "x"}))
    assert blocked["allow"] is False and "Full-auto" in blocked["reason"]
    blocked = asyncio.run(run(M(True), "full_auto", "context7_query-docs", {}))
    assert blocked["allow"] is False


def test_outside_full_auto_every_web_call_is_a_tap_while_host_tools_are_on():
    import asyncio

    from code_runner import modes
    from code_runner.session_decide import DecideMixin

    asked = []

    class M(DecideMixin):
        policy = POL
        s = pytypes.SimpleNamespace(project_secrets=False)

        def host_allowed(self, sess):
            return True

        async def _ask_owner(self, sess, tool, reason, args, **kw):
            asked.append((tool, kw.get("category")))
            return False, "r", "no"

        def refused_text(self, why, dflt):
            return dflt

    sess = pytypes.SimpleNamespace(id="s", meta={"approval_policy": {"overrides": {}, "admin": True}, "phase": "", "private_read": False},
                                   session_mode="", code_mode="semi_auto", permission_mode="")
    orig = modes.code_mode_of
    modes.code_mode_of = lambda _s: "semi_auto"
    try:
        out = asyncio.run(M()._decide(sess, {"tool": "fetch_content", "args": {"url": "https://example.test"}}))
    finally:
        modes.code_mode_of = orig
    assert out["allow"] is False and asked == [("fetch_content", "exfil_unknown")]
