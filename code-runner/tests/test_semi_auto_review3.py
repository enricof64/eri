# SPDX-License-Identifier: MPL-2.0
"""Third review round of the approval policy (2026-12-22): what cannot be classified is never automatic for a member, the server's
tools need an administrator (or CODE_HOST_OWNERS) whatever the config, curl is a structured http(s) GET/HEAD and hardened, an invalid
policy fails closed, no raw cleanup command on the approval fallback, and the symlink checks. Invented paths only."""
import asyncio
import json

import pytest

from code_runner import approval_policy, asklist, autorules, config, fullauto, hostd, hostops, readonly, workspace
from code_runner.sessions import Manager

from test_code_modes_matrix import _host_session
from test_hostops import host  # noqa: F401  (fixture)
from test_host_access import _manager, _sess
from test_semi_auto_policy import WT, _rig

UNCHECKED = ["python3 -c 'print(1)'", "env python3 -c 'print(1)'", "node -e 1", "awk 'BEGIN{system(\"id\")}'", "find / -exec cat {} \;",
             "python3 /tmp/x.py", "bash /tmp/x.sh", "/tmp/x", "/var/tmp/a/run", "env python3 /var/tmp/x.py", "sh /tmp/x.sh"]


# ── 1. what cannot be classified ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cmd", UNCHECKED)
def test_unclassifiable_commands_are_host_unchecked(cmd):
    assert fullauto.host_exec_class(cmd, session="s1", cwd="/srv")[0] == asklist.HOST_UNCHECKED, cmd


@pytest.mark.parametrize("cmd,cwd", [("python3 payload.py", "/tmp"), ("sh -c 'python3 /tmp/payload.py'", "/srv"), ("./run.sh", "/var/tmp/q"),
                                      ("cd /tmp && python3 x.py", "/srv"), ("bash -c 'cd /tmp; ./x'", "/"), ("sudo -u root /tmp/x", "/srv"),
                                      ("python3 /tmp/payload.py -m", "/srv"), ("python3 -W ignore /tmp/payload.py", "/srv"),
                                      ("python3 -m pytest /tmp/t.py", "/srv"),
                                      ("python3 payload", "/tmp"), ("bash payload", "/var/tmp/q"),
                                      ("bash -- -job /usr/share", "/tmp")])
def test_scripts_in_writable_folders_are_unchecked_through_relative_paths_and_nested_shells(cmd, cwd):
    assert fullauto.host_exec_class(cmd, session="s1", cwd=cwd)[0] == asklist.HOST_UNCHECKED, (cmd, cwd)


@pytest.mark.parametrize("cmd,cwd", [("python3 -m pytest", "/srv/w"), ("ls", "/tmp"), ("cat x.py", "/tmp"), ("python3 payload.py", "/srv/projects/x"),
                                      ("sudo rm /tmp/x", "/srv"), ("make test", "/tmp/x")])
def test_plain_work_in_a_writable_folder_is_not_taken_for_a_script(cmd, cwd):
    assert fullauto.host_exec_class(cmd, session="s1", cwd=cwd)[0] != asklist.HOST_UNCHECKED, (cmd, cwd)


@pytest.mark.parametrize("mode", ["classic", "semi_auto", "full_auto", "plan"])
def test_a_member_never_gets_an_unclassifiable_command_by_itself(mode):
    for pol in (approval_policy.NONE, approval_policy.Policy({}, False),
                approval_policy.Policy({"full_auto": {"host_unchecked": "allow"}, "semi_auto": {"host_unchecked": "allow"},
                                        "classic": {"host_unchecked": "allow"}}, False)):
        tok = approval_policy.use(pol)
        try:
            assert asklist.verdict(mode, asklist.HOST_UNCHECKED) == "ask", (mode, pol)
        finally:
            approval_policy.restore(tok)


def test_an_administrator_keeps_it_in_full_auto_only():
    tok = approval_policy.use(approval_policy.Policy({}, True))
    try:
        assert asklist.verdict("full_auto", asklist.HOST_UNCHECKED) == "auto"
        assert asklist.verdict("semi_auto", asklist.HOST_UNCHECKED) == "ask"
    finally:
        approval_policy.restore(tok)


def test_hostd_refuses_unclassifiable_for_a_member_id_and_takes_the_admin_one(monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    seen = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: seen.append(req["command"]) or {"ok": True, "output": "ok"})

    def call(cmd, approval):
        req = {"op": "exec", "command": cmd, "cwd": "/"}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval})})

    cmd = "python3 -c 'print(1)'"
    for pre in ("fullauto:", "semiauto:", "policy:"):
        r = call(cmd, pre + "abc")
        assert r["ok"] is False and "refused by code-hostd" in r["error"], pre
    assert call(cmd, "fullauto-admin:abc")["ok"] is True
    assert call(cmd, "policy-admin:abc")["ok"] is True
    assert seen == [cmd, cmd]
    # the admin id is signed with the request: a forged prefix without the runner's signature is refused
    req = {"op": "exec", "command": cmd, "cwd": "/"}
    forged = hostd.handle({"action": "execute", "req": req, "meta": {"session": "s1", "approval": "fullauto-admin:abc"}})
    assert forged["ok"] is False


def test_a_member_session_asks_for_an_unclassifiable_command_even_in_full_auto(env, host, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CODE_HOST_OWNERS", "alice")        # alice may use the server's tools, she is not an administrator
    config.reset()
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "full_auto")
    sess.meta["approval_policy"] = {"overrides": {}, "admin": False}
    prog = "python3 -c 'import os; os.system(\"id\")'"
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": prog, "cwd": WT}}))
    assert asked == [prog] and ran == []
    # the same session, an administrator: no tap (the owner's explicit Full-auto)
    sess.meta["approval_policy"] = {"overrides": {}, "admin": True}
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": prog.replace("id", "ls"), "cwd": WT}}))
    assert len(ran) == 1 and ran[0][1].startswith("fullauto-admin:")


# ── 1c. who may use the server's tools at all ──────────────────────────────────────────────────

def test_empty_host_owners_does_not_mean_every_member(monkeypatch):
    for extra in ({"CODE_HOST_DEFAULT_ON": "1"}, {"CODE_HOST_PROJECTS": "*"}, {"CODE_HOST_PROJECTS": "some-repo"}):
        m, _ = _manager(extra, monkeypatch)
        assert not m.host_allowed(_sess(admin=False)), extra                  # a member: nothing, whatever the project or default
        assert m.host_allowed(_sess(admin=True)), extra                       # an administrator
        why = m.host_request_problem(_sess(admin=False))
        assert why and "administrator" in why


def test_the_admin_bit_must_be_a_valid_policy(monkeypatch):
    m, _ = _manager({"CODE_HOST_DEFAULT_ON": "1"}, monkeypatch)
    s = _sess(admin=True)
    s.meta["approval_policy"] = {"overrides": {}, "admin": "true"}           # not a boolean: invalid, so not an administrator
    assert not m.host_allowed(s)
    s.meta.pop("approval_policy")                                            # a session from before this change: no tools until recreated
    assert not m.host_allowed(s)


def test_host_owners_is_the_list_when_it_is_set(monkeypatch):
    m, _ = _manager({"CODE_HOST_DEFAULT_ON": "1", "CODE_HOST_OWNERS": "alice"}, monkeypatch)
    assert m.host_allowed(_sess(owner="alice", admin=False))                 # in the list: yes
    assert not m.host_allowed(_sess(owner="bob", admin=True))                # an administrator that is not in the list: no


def test_a_grant_cannot_be_given_to_a_member(monkeypatch):
    m, _ = _manager({"CODE_HOST_DEFAULT_ON": "0"}, monkeypatch)
    s = _sess(admin=False)
    assert "administrator" in m.host_request_problem(s, "alice")
    with pytest.raises(Exception):
        asyncio.run(m.grant_host(s, "alice", "app", "rid-1"))
    assert not m.host_allowed(s)


# ── 2. curl ────────────────────────────────────────────────────────────────────────────────────

CURL_BAD = ["curl file:///etc/shadow", "curl gopher://localhost:25/_x", "curl ftp://localhost/x", "curl dict://localhost:11211/stats",
            "curl localhost:8080", "curl ftp.example.test/x", "curl http://0x7f000001/", "curl http://2130706433/", "curl 'http://localhost:8080/{a,b}'",
            "curl 'http://localhost:8080/[1-9]'", "curl -w @/etc/shadow http://localhost:8080/", "curl --write-out=@/etc/shadow http://localhost:8080/",
            "curl -A @/etc/passwd http://localhost:8080/", "curl -z /etc/shadow http://localhost:8080/", "curl --next http://localhost:8080/",
            "curl --url file:///etc/shadow", "curl -n http://localhost:8080/", "curl --proto =file http://localhost:8080/",
            "curl --proto-redir =all http://localhost:8080/", "curl http://user:pw@localhost:8080/", "curl http://localhost:8080/ file:///etc/shadow",
            "env curl http://localhost:8080/", "timeout 5 curl http://localhost:8080/", "sh -c 'curl http://localhost:8080/'", "/usr/bin/curl http://localhost:8080/",
            "curl -o /tmp/../etc/x http://localhost:8080/", "curl -o /tmp/x http://localhost:8080/",
            "curl http://localhost:8080/ -o /dev/null -w '%output{/var/tmp/t}x'", "curl --write-out '%OUTPUT{/var/tmp/t}x' http://localhost:8080/",
            "docker exec app curl http://localhost:8080/", "docker exec app sh -c 'curl http://localhost:8080/'"]


@pytest.mark.parametrize("cmd", CURL_BAD)
def test_curl_outside_a_structured_http_get_is_a_floor_category(cmd):
    cat, _ = fullauto.host_exec_class(cmd)
    assert cat in (asklist.HOST_NET_WRITE, asklist.HOST_UNCHECKED, asklist.HOST_PROTECTED_READ), (cmd, cat)
    assert approval_policy.effective_level("full_auto", cat, {}, False) == "ask"


@pytest.mark.parametrize("cmd", ["curl http://localhost:8080/x", "curl -sS -m 5 -H 'A: b' https://github.com/a/b", "curl -I http://192.168.1.50:8096/",
                                 "curl -fsSL -w '%{http_code}' -o /dev/null http://localhost:8080/", "curl -X HEAD http://eri-brain-api:8050/health"])
def test_a_structured_get_stays_free(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC, cmd


def test_curl_is_hardened_before_it_is_signed_and_checked_again(monkeypatch):
    c = "curl -sS http://localhost:8080/x | head -3; curl http://localhost:8080/y"
    h = fullauto.harden_curl(c)
    assert h.count(fullauto.CURL_HARDEN) == 2 and h.startswith("curl -q --proto =http,https --proto-redir =http,https -sS")
    assert fullauto.harden_curl(h) == h                                       # idempotent
    assert fullauto.harden_curl("echo curl") == "echo curl" and fullauto.harden_curl("echo 'unterminated") == "echo 'unterminated"
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    seen = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: seen.append(req["command"]) or {"ok": True, "output": "ok"})

    def call(cmd, approval="fullauto-admin:abc"):
        req = {"op": "exec", "command": cmd, "cwd": "/"}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval})})

    assert call("curl http://localhost:8080/x")["ok"] is False                # an automatic id for a curl the runner did not harden
    assert call(fullauto.harden_curl("curl http://localhost:8080/x"))["ok"] is True
    assert seen == [fullauto.harden_curl("curl http://localhost:8080/x")]


def test_the_runner_runs_the_hardened_curl(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "full_auto")
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "curl -sSL https://github.com/a/b", "cwd": WT}}))
    assert asked == [] and ran and ran[0][0].startswith("curl -q --proto =http,https --proto-redir =http,https -sSL")


# ── 3. an invalid policy fails closed ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["classic", "semi_auto", "full_auto"])
def test_an_invalid_session_policy_asks_for_everything_that_is_not_a_read(mode):
    bad = approval_policy.from_meta({"approval_policy": {"overrides": {"classic": None}, "admin": True}})
    assert bad.invalid and bad.admin is False
    tok = approval_policy.use(bad)
    try:
        for cat in (asklist.SANDBOX, asklist.MCP_WRITE, asklist.PUSH_BRANCH, asklist.HOST_EXEC, asklist.HOST_WRITE, asklist.HOST_UNCHECKED,
                    asklist.PUSH_DEFAULT, asklist.HOST_DATA):
            assert asklist.verdict(mode, cat) in ("ask", "block"), (mode, cat)
        assert asklist.verdict("full_auto", asklist.DEPENDENCY) == "block"
        assert asklist.verdict(mode, asklist.NET_READ) == "auto" and asklist.verdict(mode, asklist.HOST_OWN) == "auto"      # a read never asks
    finally:
        approval_policy.restore(tok)
    for null in ({"overrides": None, "admin": False}, {"overrides": [], "admin": False}, {"overrides": "x"}):
        assert approval_policy.from_meta({"approval_policy": null}).invalid, null          # an explicit null is not «no overrides»
    absent = approval_policy.from_meta({"source": "x"})
    assert absent is approval_policy.NONE and not absent.invalid


# ── 4. redaction on the approval fallback ───────────────────────────────────────────────────────

def test_a_failed_snapshot_puts_no_command_in_any_approval_event_or_log(env, host, monkeypatch, caplog):  # noqa: F811
    marker = "private-name-77c1"
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto", snapshot=False)
    events = []

    async def emit(s, ev):
        events.append(ev)
    m.emit = emit
    with caplog.at_level("DEBUG"):
        out = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": f"rm -rf {marker}", "cwd": WT}}))
    assert out["ok"] is False and asked == [] and ran == []
    blob = json.dumps(events, default=str) + json.dumps(sess.meta, default=str) + json.dumps(out) + caplog.text
    assert marker not in blob and not [e for e in events if e.get("type") == "approval_pending"]


def test_the_broker_audit_names_the_category_of_a_cleanup_not_its_operands(monkeypatch):
    out = []

    class Sink:
        def write(self, t):
            out.append(t)

        def flush(self):
            pass
    msg = {"action": "execute", "req": {"op": "exec", "command": "rm -rf private-name-77c1", "cwd": "/w"},
           "meta": {"session": "s1", "approval": "semiauto:ownrw:abc"}}
    hostd.audit(msg, {"ok": True}, 3, out=Sink())
    hostd.audit({**msg, "meta": {"session": "s1", "approval": "semiauto:abc"}}, {"ok": True}, 3, out=Sink())
    a, b = json.loads("".join(out[:2]).strip().splitlines()[0]), json.loads("".join(out[2:]).strip().splitlines()[0])
    assert a["command"] == "cleanup in the session worktree" and "private-name" not in json.dumps(a)
    assert "private-name" in b["command"]
    hostd.audit({**msg, "action": "preview", "meta": {"session": "s1"}}, {"reason": "x"}, 1, out=Sink())      # a preview is classified by nobody yet
    c = json.loads("".join(out[4:]).strip().splitlines()[0])
    assert "private-name" not in json.dumps(c)


# ── 5. symlinks ───────────────────────────────────────────────────────────────────────────────

def test_a_link_anywhere_on_the_cleanup_path_turns_it_into_a_question(tmp_path):
    wt = tmp_path / "wt"
    (wt / "real" / "sub").mkdir(parents=True)
    (wt / "alias").symlink_to(wt / "real")                                   # a link that stays INSIDE the worktree: still a link
    own = (str(wt),)
    assert autorules.host_own_rewrite("rm -rf real/sub/x", str(wt), own)
    assert autorules.host_own_rewrite("rm -rf real/*", str(wt), own)
    for cmd in ("rm -rf alias/sub/x", "rm -rf alias/*", "rm -rf alias/", "find alias -name '*.o' -delete", "cd alias && rm -rf x"):
        assert not autorules.host_own_rewrite(cmd, str(wt), own), cmd
    assert not autorules.host_own_rewrite("rm -rf x", str(wt / "alias"), own)         # the cwd itself behind a link


def test_the_broker_recheck_also_refuses_a_link_in_the_chain(tmp_path):
    wt = tmp_path / "wt"
    (wt / "real").mkdir(parents=True)
    (wt / "alias").symlink_to(wt / "real")
    real = lambda p: __import__("os").path.realpath(p)  # noqa: E731
    assert autorules.host_own_rewrite("rm -rf real/x", str(wt), (str(wt),), real=real)
    assert not autorules.host_own_rewrite("rm -rf alias/x", str(wt), (str(wt),), real=real)


def test_inline_python_through_a_link_is_not_read_only(host):  # noqa: F811
    (host / "srv" / "projects" / "demo").mkdir(parents=True, exist_ok=True)
    (host / "srv" / "projects" / "demo" / "plain").write_text("x\n")
    (host / "srv" / "projects" / "alias").symlink_to(host / "srv" / "projects" / "demo")        # harmless target, but a link
    ok = "python3 -c \"print(open('/srv/projects/demo/plain').read())\""
    via = "python3 -c \"print(open('/srv/projects/alias/plain').read())\""
    assert readonly.classify(ok, host=True, cwd="/").readonly
    v = readonly.classify(via, host=True, cwd="/")
    assert not v.readonly and "symlink" in v.reason, v.reason


def test_tool_events_carry_no_cleanup_operands():
    from code_runner.session_common import event_args, summarize_args
    for cmd in ("rm -rf private-name-77c1", "cd build && rm private-name-77c1", "find . -name 'private-name-77c1' -delete"):
        assert "private-name" not in summarize_args("host_exec", event_args("host_exec", {"command": cmd})), cmd
    for cmd in ("/bin/rm -rf private-name-77c1", "r'm' -rf private-name-77c1", "sudo rm private-name-77c1", "echo $(unbalanced private-name-77c1",
                "sh -c 'rm -rf private-name-77c1'", "bash -c \"cd x && rm private-name-77c1\"", "sh -c 'find . -name private-name-77c1 -delete'"):
        assert "private-name" not in summarize_args("host_exec", event_args("host_exec", {"command": cmd})), cmd
    assert summarize_args("host_exec", event_args("host_exec", {"command": "ls /srv/x"})) == "ls /srv/x"
    assert summarize_args("bash", event_args("bash", {"command": "rm -rf x"})) == "rm -rf x"      # the sandbox's own shell: unchanged
