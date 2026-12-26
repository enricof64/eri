# SPDX-License-Identifier: MPL-2.0
"""Semi-auto, the policy review (2026-12): reads and searches NEVER ask; what is undoable inside the session's own
worktree does not ask either (a snapshot comes first); what leaves the server, publishes or cannot be taken back still
asks. Invented paths only."""
import asyncio

import pytest

import json
import os

from code_runner import approval_policy, asklist, autorules, fullauto, hostd, hostops, readonly, workspace
from code_runner.sessions import Manager

from test_code_modes_matrix import _host_session
from test_hostops import host  # noqa: F401  (fixture)

WT = "/projects/server"
ENV = "/mnt/pool/appdata/demo/.env"


def hc(cmd, cwd="/"):
    return readonly.classify(cmd, host=True, cwd=cwd)


# ── 1. reads: the classifier recognises the shapes the agent really writes ────────────────────────────

READS = [
    "ls -la /mnt/pool/appdata/demo; grep -n demo /mnt/pool/appdata/demo/config.yaml | tail -5",
    "ls /mnt/pool/appdata/demo && grep -c x /mnt/pool/appdata/demo/a.log | head",
    "cat /proc/meminfo", "cat /proc/loadavg; cat /proc/uptime",
    "docker exec demo ls /app", "docker exec -i demo sh -c \"ls /app/dist; grep -n createUser /app/dist/index.js\"",
    "docker exec demo sh -c 'ls /app | head -5'",
    "python3 -c \"import json;d=json.load(open('/mnt/pool/appdata/demo/settings.json'));print(list(d.keys()))\"",
    "python3 -c \"print(open('/mnt/pool/appdata/demo/a.log').read()[-500:])\"",
    "python3 -c \"import sqlite3;db=sqlite3.connect('file:/mnt/pool/appdata/demo/a.db?mode=ro',uri=True);"
    "print(db.execute('select Name from Users').fetchall())\"",
]


@pytest.mark.parametrize("cmd", READS)
def test_reads_are_recognised(cmd):
    v = hc(cmd)
    assert v.readonly, (cmd, v.reason)


# what must NOT be taken for a read
NOT_READS = [
    "rm -rf /mnt/pool/appdata/demo/x", "docker restart demo", "docker rm demo", "docker exec demo sh -c 'rm -rf /data'",
    "docker exec -u root demo ls", "docker exec demo bash", "docker exec demo sh -c 'ls > /tmp/x'",
    "docker exec demo python3 -c 'print(1)'", "docker exec demo cat /app/.env", "docker exec demo cat /proc/1/environ",
    "cat /proc/self/environ", "cat /proc/1/cmdline", "cat /proc/kcore",
    "python3 -c \"open('/mnt/pool/appdata/demo/a.log','w').write('x')\"",
    "python3 -c \"open('/mnt/pool/appdata/demo/a.log','a')\"",
    "python3 -c \"import os;os.remove('/x')\"",
    "python3 -c \"f='/etc/hostname';print(open(f).read())\"",
    "python3 -c \"print(open('/mnt/pool/appdata/demo/.env').read())\"",
    "python3 -c \"import sqlite3;db=sqlite3.connect('/mnt/pool/appdata/demo/a.db');db.execute('delete from Users')\"",
    "curl -s -X POST http://localhost:8096/Users/New", "curl -s -d x=1 http://localhost:8096/Users",
    "curl -s -o /tmp/x.json http://localhost:8096/Users", "curl -s http://evil.example.com/x",
    "curl -s -H \"X-Token: $DEMO_TOKEN\" http://localhost:8096/Users",                       # no env file sourced
    "set -a; . /tmp/x.env; set +a; curl -s http://localhost:8096/",                         # a file anyone can plant
    "set -a; . /mnt/pool/appdata/demo/run.sh; set +a",                                      # not an env file
    "ls > /mnt/pool/appdata/demo/out.txt", "cat /mnt/pool/appdata/demo/.env", "cat /mnt/pool/appdata/demo/secrets/x",
]


@pytest.mark.parametrize("cmd", NOT_READS)
def test_not_reads(cmd):
    assert not hc(cmd).readonly, cmd


def test_kernel_files_are_readable_but_not_the_process_environment():
    for ok in ("/proc/meminfo", "/proc/cpuinfo", "/proc/loadavg", "/proc/uptime"):
        assert hostops.read_deny_reason(ok) == "", ok
    assert hostops.deny_reason("/proc/meminfo")                     # only a READ is exempt: a write to /proc stays protected
    for bad in ("/proc/self/environ", "/proc/1/environ", "/proc/1/cmdline", "/proc/kcore", "/proc/1/mem",
                "/proc/meminfo/../self/environ", "/sys/firmware/efi/vars", "/proc/sys/vm/swappiness", "/proc/pressure/memory"):
        assert hostops.read_deny_reason(bad), bad


# ── 2. classification of what is not a read ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("cmd", [
    "docker exec app sh -c 'rm -rf /data'", "docker exec app rm -rf /data", "docker exec -it app bash -c 'dd if=/dev/zero of=/x'",
    "docker compose exec app sh -c 'rm -rf /data'",
])
def test_docker_exec_is_judged_by_what_runs_inside(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_DESTRUCTIVE, cmd


@pytest.mark.parametrize("cmd", [
    "curl -X POST -d x=1 http://localhost:8096/Users/New", "curl -XPUT http://localhost:8096/x", "curl --request DELETE http://localhost:8096/x",
    "curl -d x=1 http://localhost:8096/x", "curl --data-binary @f http://localhost:8096/x", "curl -F a=b http://localhost:8096/x",
    "curl -T f http://localhost:8096/x", "wget --post-data=x http://localhost/x", "scp f other:/tmp/", "rsync -a f other:/tmp/",
    "ssh other ls", "npm publish", "docker push registry.example.test/app:1", "pip install requests", "npm install -g left-pad",
    "gh pr merge 12", "gh release create v1", "gh api -X POST repos/acme/app/issues", "twine upload dist/*",
])
def test_what_sends_data_out_or_publishes_asks_in_semi_auto(cmd):
    cat, _ = fullauto.host_exec_class(cmd)
    assert cat == asklist.HOST_NET_WRITE, (cmd, cat)
    assert asklist.verdict("semi_auto", cat) == "ask"
    assert asklist.verdict("classic", cat) == "ask"


@pytest.mark.parametrize("cmd", [
    "curl -s http://localhost:8096/x", "curl -X GET http://localhost:8096/x", "pip install --target /tmp/x requests",
    "gh pr view 12", "gh pr list", "npm install", "python3 -m pytest",
])
def test_plain_work_does_not_become_a_network_write(cmd):
    assert fullauto.host_exec_class(cmd)[0] != asklist.HOST_NET_WRITE, cmd


# ── 3. cleanup inside the own worktree: undoable, so no tap (snapshot first) ──────────────────────────

REWRITES = ["rm -rf build", "rm -rf build dist/*", "rm -f a.pyc", "find . -name '*.pyc' -delete", "cd src && rm -rf tmp",
            "rm -rf build; rm -rf dist"]
NOT_REWRITES = ["git reset --hard", "git clean -fd", "git checkout -- .", "rm -rf build; git reset --hard", "rm -rf /", "rm -rf .", "rm -rf ..", "rm -rf .git", "rm -rf /mnt/pool/other", "rm -rf $HOME", "rm -rf build | cat",
                "git branch -D old", "git stash drop", "git stash clear", "git push -f", "git push origin HEAD", "git reset --soft HEAD~1",
                "git checkout main", "find /mnt/pool -delete", "find . -exec rm {} +", "cd .. && rm -rf x", "rm -rf ../other",
                "git -C /mnt/pool/other clean -fd", "git tag -d v1", "git reflog expire --all", "git gc --prune=now",
                "git remote remove origin", "rm -rf build > /dev/sda"]


@pytest.mark.parametrize("cmd", REWRITES)
def test_own_worktree_cleanup_is_recognised(cmd):
    assert autorules.host_own_rewrite(cmd, WT, (WT,)), cmd


@pytest.mark.parametrize("cmd", NOT_REWRITES)
def test_the_rest_is_not_a_cleanup(cmd):
    assert not autorules.host_own_rewrite(cmd, WT, (WT,)), cmd


def test_cleanup_needs_the_cwd_inside_the_worktree():
    assert not autorules.host_own_rewrite("rm -rf build", "/mnt/pool/other", (WT,))
    assert not autorules.host_own_rewrite("rm -rf build", "", (WT,))
    assert not autorules.host_own_rewrite("rm -rf build", WT, ())


def _rig(env, host, monkeypatch, mode, snapshot=True):  # noqa: F811
    (host / "srv").mkdir(exist_ok=True)
    m = Manager()
    asked, ran, snaps = [], [], []

    async def ask(sess, tool, reason, args, remember_key=None, **_kw):
        asked.append(args)
        return False, "rid", "no"

    async def call(action, req, meta, signed=False):
        if action == "preview":
            return {"reason": f"{req['op']} on the server", "args": req.get("command") or req.get("path"),
                    **({"target": req["path"]} if req["op"] == "write" else {})}
        ran.append((req.get("command") or req.get("path"), meta.get("approval", "")))
        return {"ok": True, "output": "ok"}

    def snap(ws, why="", tracked_only=False):
        snaps.append(why)
        return {"ref": "refs/eri/snapshots/20261221-000000-abc1234", "sha": "abc"} if snapshot else {}

    m._ask_owner, m._host_call = ask, call
    monkeypatch.setattr(workspace, "snapshot", snap)
    return m, _host_session(m, mode), asked, ran, snaps


def test_semi_auto_cleans_its_own_worktree_after_a_snapshot(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")

    async def go():
        for c in ("rm -rf build", "rm -rf dist/*", "find . -name '*.pyc' -delete"):
            await m._host(sess, {"req": {"op": "exec", "command": c, "cwd": WT}})
    asyncio.run(go())
    assert asked == [] and len(snaps) == 3
    assert [r[0] for r in ran] == ["rm -rf build", "rm -rf dist/*", "find . -name '*.pyc' -delete"]
    assert all(r[1].startswith("semiauto-admin:ownrw:") for r in ran)      # an administrator: the signed `-admin` id
    risky = [r for r in sess.meta.get("risky_run", []) if r["category"] == "host_own_rewrite"]
    assert len(risky) == 3 and risky[0]["safety"]["ref"].startswith("refs/eri/snapshots/")     # in the end-of-run summary


def test_semi_auto_still_asks_outside_the_worktree_and_for_the_irreversible(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    cmds = [("rm -rf /srv/other", WT), ("rm -rf ../other", WT), ("rm -rf build", "/srv/other"), ("rm -rf .git", WT)]

    async def go():
        for c, cwd in cmds:
            await m._host(sess, {"req": {"op": "exec", "command": c, "cwd": cwd}})
    asyncio.run(go())
    assert asked == [c for c, _ in cmds] and ran == [] and snaps == []


def test_git_on_the_session_repository_is_still_refused_in_semi_auto(env, host, monkeypatch):  # noqa: F811
    """`git reset --hard`, branch deletion, push through host_exec: refused (the session's own git tools do it, snapshotted)."""
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    for c in ("git reset --hard", "git branch -D old", "git push -f origin HEAD", "git stash drop"):
        out = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": c, "cwd": WT}}))
        assert out["ok"] is False, c
    assert ran == []


def test_no_snapshot_no_automatic_cleanup(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto", snapshot=False)
    out = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "rm -rf build", "cwd": WT}}))
    # nobody can be asked about a command nobody may log: it is refused, category only
    assert asked == [] and ran == [] and out["ok"] is False and "snapshot" in out["error"] and "build" not in out["error"]


def test_classic_still_asks_for_a_cleanup(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "classic")
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "rm -rf build", "cwd": WT}}))
    assert asked == ["rm -rf build"] and ran == []


def test_semi_auto_asks_for_a_network_write_and_a_publish(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    cmds = ["curl -X POST -d x=1 http://localhost:8096/Users/New", "npm publish", "docker exec app sh -c 'rm -rf /data'"]

    async def go():
        for c in cmds:
            await m._host(sess, {"req": {"op": "exec", "command": c, "cwd": WT}})
    asyncio.run(go())
    assert asked == [fullauto.harden_curl(c) for c in cmds] and ran == []


# ── 4. the rule: a read never asks in Semi-auto ───────────────────────────────────────────────────────

SERVER_READS = [
    "ls /srv/projects/demo", "ls /srv/projects/demo; grep -n hello /srv/projects/demo/README.md | tail -3",
    "cat /proc/meminfo", "docker logs --tail 20 app", "docker ps --format '{{.Names}}'", "find /srv/projects -name '*.md'",
    "grep -rn hello /srv/projects/demo", "df -h; free -m", "journalctl -u demo --since today",
    "python3 -c \"print(open('/srv/projects/demo/README.md').read())\"",
]


@pytest.mark.parametrize("cmd", SERVER_READS)
def test_semi_auto_never_asks_for_a_read(env, host, monkeypatch, cmd):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    out = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": cmd, "cwd": "/"}}))
    assert asked == [] and out.get("ok"), (cmd, asked, out)
    assert ran and ran[0][1].startswith("adminread:")      # an administrator: the wider classifier, under a signed id


def test_semi_auto_never_asks_for_host_ls_and_read_of_a_plain_path(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")

    async def go():
        await m._host(sess, {"req": {"op": "ls", "path": "/srv/projects/demo"}})
        await m._host(sess, {"req": {"op": "read", "path": "/srv/projects/demo/README.md"}})
        await m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}})
    asyncio.run(go())
    assert asked == []


@pytest.mark.parametrize("cmd", ["cat /srv/appdata/litellm/.env", "grep -r KEY /srv/appdata/litellm/.env",
                                 "cat /srv/appdata/brain-assist/litellm-eri-token", "cat /proc/1/environ"])
def test_secrets_still_ask(env, host, monkeypatch, cmd):  # noqa: F811
    """The one exception to «a read never asks»: files of the secrets denylist keep their phone tap (reported in the PR:
    redacting their values would be the alternative)."""
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": cmd, "cwd": "/"}}))
    assert asked == [cmd] and ran == []


# ── 5. code-hostd checks the same thing again ─────────────────────────────────────────────────────────

def test_hostd_accepts_a_cleanup_id_only_for_a_cleanup_in_the_cwd(monkeypatch, tmp_path):
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    seen = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: seen.append(req["command"]) or {"ok": True, "output": "ok"})

    def call(cmd, cwd, approval="semiauto-admin:ownrw:abc"):
        req = {"op": "exec", "command": cmd, "cwd": cwd}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval})})

    assert call("rm -rf build", WT)["ok"] is True
    assert call("find . -name '*.pyc' -delete", WT)["ok"] is True
    for bad in ("rm -rf /srv/other", "rm -rf ../x", "git branch -D x", "git push -f", "rm -rf .git", "git reset --hard"):
        r = call(bad, WT)
        assert r["ok"] is False and "refused by code-hostd" in r["error"], bad
    # the same command with an ordinary mode id (no snapshot was announced) is still refused
    r = call("rm -rf build", WT, approval="semiauto-admin:abc")
    assert r["ok"] is False and "refused by code-hostd" in r["error"]
    assert seen == ["rm -rf build", "find . -name '*.pyc' -delete"]


# ── 6. what Semi-auto asks, in one place (the app shows the same list) ────────────────────────────────

SEMI_AUTO_ASKS = {"push_default", "force_push", "merge_default", "host_destructive", "host_unchecked", "host_exec", "host_boot",
                  "host_protected_read", "host_protected_write", "exfil_unknown", "dependency", "host_service", "host_data", "host_move",
                  "host_net_write", "host_file_write", "mcp_write"}


@pytest.mark.admin_default
def test_the_ask_list_of_semi_auto():
    assert set(asklist.asks("semi_auto")) == SEMI_AUTO_ASKS
    for never in (asklist.LOCAL, asklist.HOST_OWN, asklist.HOST_OWN_REWRITE, asklist.NET_READ, asklist.FORGE_READ,
                  asklist.SANDBOX_LOCAL, asklist.GIT_REWRITE, asklist.PUSH_BRANCH, asklist.HOST_WRITE):
        assert asklist.verdict("semi_auto", never) == "auto", never


# ── 7. review fixes: symlinks, writes outside the worktree, unknown hosts, containers, MCP, the policy context ──

def test_a_planted_symlink_does_not_turn_a_cleanup_into_a_deletion_elsewhere(tmp_path):
    wt, out = tmp_path / "wt", tmp_path / "outside"
    (wt / "src").mkdir(parents=True)
    out.mkdir()
    (wt / "dist").symlink_to(out)
    own = (str(wt),)
    for ok in ("rm -rf src/tmp", "rm -rf dist", "rm -rf src/*", "find . -name '*.pyc' -delete"):      # the link itself is removed as a link
        assert autorules.host_own_rewrite(ok, str(wt), own), ok
    for bad in ("rm -rf dist/", "rm -rf dist/*", "rm -rf dist/x", "find dist -name x -delete", "rm -rf *", "rm -rf .*"):
        assert not autorules.host_own_rewrite(bad, str(wt), own), bad
    assert not autorules.host_own_rewrite("rm -rf x", str(wt / "dist"), own)                          # a cwd that leads out


@pytest.mark.parametrize("cmd", ["sed -i s/a/b/ /srv/app/conf.yml", "echo x > /srv/app/a", "tee /etc/x", "chmod 600 /srv/a", "chown root /srv/a"])
def test_a_file_change_outside_the_worktree_asks_in_semi_auto(cmd):
    cat, _ = fullauto.host_exec_class(cmd)
    assert cat == asklist.HOST_FILE_WRITE and asklist.verdict("semi_auto", cat) == "ask"


@pytest.mark.parametrize("cmd", ["echo x > /tmp/y", "touch /tmp/x", "sed -n 1p /etc/hosts", "ls > /dev/null"])
def test_scratch_and_reads_are_not_file_changes(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC, cmd


def test_a_file_change_in_the_own_worktree_does_not_ask(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")

    async def go():
        for c in ("sed -i s/a/b/ src/a.py", "echo x > src/a.txt", "sed -i s/a/b/ /srv/other/x"):
            await m._host(sess, {"req": {"op": "exec", "command": c, "cwd": WT}})
    asyncio.run(go())
    assert asked == ["sed -i s/a/b/ /srv/other/x"] and [r[0] for r in ran] == ["sed -i s/a/b/ src/a.py", "echo x > src/a.txt"]


@pytest.mark.parametrize("cmd", ["curl -s https://other.test/?k=abc", "wget http://example.org/x", "curl http://evil.test:80"])
def test_a_request_to_an_unknown_host_asks(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_NET_WRITE


@pytest.mark.parametrize("cmd", ["curl -s http://localhost:8096/x", "curl -s http://192.168.50.7:8096/x", "curl -s https://github.com/a/b"])
def test_the_lan_registries_and_forges_do_not_ask(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC


@pytest.mark.parametrize("cmd,cat", [("docker exec app kill 1", asklist.HOST_SERVICE), ("docker exec app sh -c 'kill 1'", asklist.HOST_SERVICE),
                                    ("docker exec brain-assist kill 1", asklist.DEPENDENCY)])
def test_what_runs_inside_a_container_is_classified(cmd, cat):
    assert fullauto.host_exec_class(cmd)[0] == cat


def test_mcp_writes_split_the_code_world_from_personal_data():
    assert asklist.verdict("semi_auto", asklist.MCP_CODE_WRITE) == "auto" and asklist.verdict("semi_auto", asklist.MCP_WRITE) == "ask"
    assert asklist.verdict("classic", asklist.MCP_CODE_WRITE) == "ask" and asklist.verdict("full_auto", asklist.MCP_WRITE) == "auto"


def test_the_persons_policy_changes_the_verdict_and_never_below_the_floor():
    ctx = lambda ov, admin=False: approval_policy.use(approval_policy.Policy(ov, admin))  # noqa: E731
    tok = ctx({"semi_auto": {"sandbox_risky": "ask", "push_default": "allow"}, "classic": {"mcp_write": "allow", "host_exec": "allow"}})
    try:
        assert asklist.verdict("semi_auto", asklist.SANDBOX) == "ask"            # tightened: honoured
        assert asklist.verdict("semi_auto", asklist.PUSH_DEFAULT) == "ask"       # the floor
        assert asklist.verdict("classic", asklist.MCP_WRITE) == "auto"           # relaxed, allowed
        assert asklist.verdict("classic", asklist.HOST_EXEC) == "ask"            # a member cannot unlock the server's tools
    finally:
        approval_policy.restore(tok)
    tok = ctx({"classic": {"host_exec": "allow"}}, admin=True)
    try:
        assert asklist.verdict("classic", asklist.HOST_EXEC) == "auto"
    finally:
        approval_policy.restore(tok)
    tok = ctx({"semi_auto": {"net_read": "ask"}, "full_auto": {"dependency": "allow"}})
    try:
        assert asklist.verdict("semi_auto", asklist.NET_READ) == "auto"          # a read never asks
        assert asklist.verdict("full_auto", asklist.DEPENDENCY) == "block"
    finally:
        approval_policy.restore(tok)
    assert asklist.verdict("classic", asklist.MCP_WRITE) == "ask"                # outside any session: the system defaults


def test_a_malformed_policy_in_the_session_is_ignored():
    """Present but invalid is NOT the defaults: it asks for everything that is not a read (`approval_policy.INVALID`). Absent is the defaults."""
    for bad in ({"overrides": {"yolo": {"x": "allow"}}}, {"overrides": {"classic": {"mcp_write": "maybe"}}}, "x", None, {"overrides": 3},
                {"overrides": {}, "admin": "yes"}, {"overrides": {}, "extra": 1}, []):
        assert approval_policy.from_meta({"approval_policy": bad}) == approval_policy.INVALID, bad
    assert approval_policy.from_meta({}) == approval_policy.NONE and approval_policy.from_meta(None) == approval_policy.NONE


def test_forge_tools_run_under_the_persons_policy(env, host, monkeypatch):  # noqa: F811
    m, sess, *_ = _rig(env, host, monkeypatch, "semi_auto")
    sess.meta["approval_policy"] = {"overrides": {"semi_auto": {"push_branch": "ask"}}, "admin": False}
    seen = []

    async def inner(s, ev):
        seen.append(asklist.verdict("semi_auto", asklist.PUSH_BRANCH))
        return {"ok": True}
    monkeypatch.setattr(m, "_forge_inner", inner)
    asyncio.run(m._forge(sess, {"req": {"op": "status"}}))
    assert seen == ["ask"] and asklist.verdict("semi_auto", asklist.PUSH_BRANCH) == "auto"


def test_policy_tables_are_derived_from_asklist():
    d = approval_policy.defaults()
    assert d["semi_auto"][asklist.PUSH_DEFAULT] == "ask" and d["semi_auto"][asklist.HOST_EXEC] == "ask"
    assert d["full_auto"][asklist.DEPENDENCY] == "deny" and d["classic"][asklist.HOST_OWN] == "allow"
    for lvl in ("host_net_write", "host_file_write", "mcp_write"):
        assert d["semi_auto"][lvl] == "ask"
    assert set(approval_policy.FLOOR) <= set(asklist.CATEGORIES) and approval_policy.ADMIN_ONLY <= set(asklist.CATEGORIES)


def test_hostd_policy_ids_stop_at_the_floor(monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    seen = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: seen.append(req["command"]) or {"ok": True, "output": "ok"})

    def call(cmd):
        req = {"op": "exec", "command": cmd, "cwd": "/"}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": "policy-admin:abc"})})

    def call_as(cmd, approval):
        req = {"op": "exec", "command": cmd, "cwd": "/"}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval})})

    assert call_as("echo broker-ok", "policy-admin:abc")["ok"] is True     # an administrator's policy let it through
    r = call_as("echo broker-ok", "policy:abc")                            # a member's policy never runs the server's own categories
    assert r["ok"] is False and "refused by code-hostd" in r["error"]
    for floor_cmd in ("rm -rf /etc", "docker restart app", "curl -X POST http://localhost:80/x", "git push origin main"):
        r = call(floor_cmd)
        assert r["ok"] is False and "refused by code-hostd" in r["error"], floor_cmd
    assert seen == ["echo broker-ok"]


# ── 8. code review 2026-12-22: the floor binds the defaults, globs, curl, python symlinks, no commands in records ──

FLOOR_CATS = (asklist.HOST_SERVICE, asklist.HOST_DATA, asklist.HOST_DESTRUCTIVE, asklist.HOST_NET_WRITE, asklist.PUSH_DEFAULT,
              asklist.FORCE_PUSH, asklist.MERGE_DEFAULT, asklist.DELETE_OUTSIDE, asklist.EXFIL_UNKNOWN, asklist.HOST_BOOT)


@pytest.mark.parametrize("mode", ["classic", "semi_auto", "full_auto", "plan"])
@pytest.mark.parametrize("cat", FLOOR_CATS)
def test_the_floor_binds_the_defaults_with_no_policy_at_all(mode, cat):
    """No policy in the session: the system default under the floor, for everyone, Full-auto included."""
    assert asklist.verdict(mode, cat) in ("ask", "block"), (mode, cat)
    assert approval_policy.effective_level("full_auto", cat, {}, False) in ("ask", "deny")


def test_only_an_administrators_full_auto_lifts_the_floor_and_only_on_host_categories():
    for cat in (asklist.HOST_SERVICE, asklist.HOST_DATA):
        assert approval_policy.effective_level("full_auto", cat, {}, True) == "allow", cat           # the owner's explicit opt-in
    for cat in (asklist.HOST_SERVICE, asklist.HOST_DATA, asklist.HOST_DESTRUCTIVE, asklist.HOST_NET_WRITE):
        assert approval_policy.effective_level("full_auto", cat, {}, False) == "ask", cat            # a member: floored
        assert approval_policy.effective_level("semi_auto", cat, {}, True) == "ask", cat             # an admin outside Full-auto: floored
    for cat in (asklist.HOST_DESTRUCTIVE, asklist.HOST_NET_WRITE, asklist.HOST_PROTECTED_READ):
        assert approval_policy.effective_level("full_auto", cat, {}, True) == "ask", cat             # kept even for the admin's Full-auto
    for cat in (asklist.PUSH_DEFAULT, asklist.FORCE_PUSH, asklist.MERGE_DEFAULT, asklist.DELETE_OUTSIDE, asklist.EXFIL_UNKNOWN):
        assert approval_policy.effective_level("full_auto", cat, {}, True) == "ask", cat             # not a host category: floored for admins too
    assert approval_policy.effective_level("full_auto", asklist.DEPENDENCY, {}, True) == "deny"


def test_hostd_floors_every_automatic_id(monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    seen = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: seen.append(req["command"]) or {"ok": True, "output": "ok"})

    def call(cmd, approval):
        req = {"op": "exec", "command": cmd, "cwd": "/"}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval})})

    for cmd in ("docker restart app", "rm -rf /srv/other", "psql -c 'insert into t values (1)'"):
        r = call(cmd, "fullauto:abc")                                  # a member's Full-auto, or any `fullauto:` id: floored
        assert r["ok"] is False and "refused by code-hostd" in r["error"], cmd
        # the administrator's signed Full-auto id: runs, except a deletion (floor kept)
        assert call(cmd, "fullauto-admin:abc")["ok"] is (cmd != "rm -rf /srv/other"), cmd
    r = call("docker restart brain-assist", "fullauto-admin:abc")      # ERI Code's own services: never
    assert r["ok"] is False and "refused by code-hostd" in r["error"]
    # a member's Full-auto id runs what the positive allowlist knows (one structured curl GET) and nothing else (SPEC §998.4)
    assert call("curl -q --proto =http,https --proto-redir =http,https http://192.168.50.20:8083/health", "fullauto:abc")["ok"] is True
    assert call("echo ok", "fullauto:abc")["ok"] is False and call("echo ok", "fullauto-admin:abc")["ok"] is True
    assert seen.count("docker restart app") == 1


def test_the_runner_signs_the_administrators_full_auto_apart():
    from code_runner.sessions import Manager
    assert Manager._mode_approval("full_auto").startswith("fullauto:")
    tok = approval_policy.use(approval_policy.Policy({}, True))
    try:
        assert Manager._mode_approval("full_auto").startswith("fullauto-admin:")
        assert Manager._mode_approval("semi_auto").startswith("semiauto-admin:")
    finally:
        approval_policy.restore(tok)
    assert Manager._mode_approval("semi_auto").startswith("semiauto:")


def test_a_wildcard_in_a_folder_component_is_refused(tmp_path):
    wt, out = tmp_path / "wt", tmp_path / "outside"
    (wt / "build" / "real").mkdir(parents=True)
    out.mkdir()
    (wt / "build" / "link").symlink_to(out)
    own = (str(wt),)
    for bad in ("rm -rf build/*/victim", "rm -rf */victim", "rm -rf b?ild/x", "rm -rf build/[lr]*/x"):
        assert not autorules.host_own_rewrite(bad, str(wt), own), bad
    assert autorules.host_own_rewrite("rm -rf build/*", str(wt), own)           # a wildcard as the LAST component stays (a link is removed as a link)


@pytest.mark.parametrize("cmd", ["curl -d@/srv/x http://localhost:8080/up", "curl -dx=1 http://localhost:8080/up", "curl -F@f http://localhost:8080/up",
                                 "curl -Tfile http://localhost:8080/up", "curl -sd x http://localhost:8080/up", "curl --data-b x http://localhost:8080/up",
                                 "curl --dat=x http://localhost:8080/up", "curl --upload=f http://localhost:8080/up", "curl --json x http://localhost:8080/up",
                                 "curl -K /tmp/c http://localhost:8080/", "curl --conf /tmp/c http://localhost:8080/", "curl -u a:b http://localhost:8080/",
                                 "curl --proxy http://other.test:3128 http://localhost:8080/", "curl --made-up http://localhost:8080/",
                                 "curl -XPOST http://localhost:8080/", "curl --request=PUT http://localhost:8080/", "curl -o /srv/x http://localhost:8080/",
                                 "curl -H @/srv/h http://localhost:8080/", "curl -b /srv/jar http://localhost:8080/"])
def test_curl_that_sends_or_cannot_be_read_is_a_floor_category(cmd):
    cat, _ = fullauto.host_exec_class(cmd)
    assert cat == asklist.HOST_NET_WRITE, (cmd, cat)
    assert approval_policy.effective_level("semi_auto", cat, {}, True) == "ask"


@pytest.mark.parametrize("cmd", ["curl -s http://localhost:8080/x", "curl -fsSL -m 5 -H 'A: b' http://localhost:8080/x", "curl -I http://localhost:8080/",
                                 "curl -X GET --max-time 3 http://localhost:8080/", "curl -sS -o /dev/null -w '%{http_code}' http://localhost:8080/"])
def test_a_plain_fetch_stays_free(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC, cmd


def test_python_open_judges_the_target_not_the_spelling(host):  # noqa: F811
    (host / "srv" / "projects" / "demo" / "report").symlink_to("/srv/appdata/litellm/.env")        # a planted link to a secrets file
    (host / "srv" / "projects" / "demo" / "plain").write_text("hello\n")
    bad = "python3 -c \"print(open('/srv/projects/demo/report').read())\""
    ok = "python3 -c \"print(open('/srv/projects/demo/plain').read())\""
    v = readonly.classify(bad, host=True, cwd="/")
    assert not v.readonly and "denylist" in v.reason, v.reason
    assert readonly.classify(ok, host=True, cwd="/").readonly
    # a link through a folder works the same
    (host / "srv" / "projects" / "demo" / "dir").symlink_to("/srv/appdata/litellm")
    assert not readonly.classify("python3 -c \"print(open('/srv/projects/demo/dir/.env').read())\"", host=True, cwd="/").readonly


def test_a_cleanup_leaves_no_command_in_the_snapshot_the_log_or_the_record(env, host, monkeypatch, caplog):  # noqa: F811
    marker = "private-name-9f3a"
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "semi_auto")
    events = []
    orig = m._auto_approved

    async def spy(s, tool, what, reason, **kw):
        events.append((what, reason, kw.get("note", "")))
        return await orig(s, tool, what, reason, **kw)
    monkeypatch.setattr(m, "_auto_approved", spy)
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": f"rm -rf {marker}", "cwd": WT}}))
    assert ran and snaps == ["a cleanup in the session worktree"]
    assert marker not in json.dumps(events) and marker not in json.dumps(sess.meta.get("risky_run", []))
    # a failing snapshot: nothing runs, and neither the command nor the exception text reaches the log
    def boom(ws, why="", tracked_only=False):
        raise RuntimeError(f"fatal: {marker}")
    monkeypatch.setattr(workspace, "snapshot", boom)
    caplog.clear()
    with caplog.at_level("DEBUG"):
        asyncio.run(m._host(sess, {"req": {"op": "exec", "command": f"rm -rf {marker}-2", "cwd": WT}}))
    assert marker not in caplog.text and asked == [] and ran == ran[:1]     # refused, no card, no log, nothing run


def test_option_a_own_marker_lets_only_the_own_toolchain_and_plain_reads_through(monkeypatch):
    """SPEC 998.2d: an unclassified command asks; the runner's `:own:` mark (own toolchain / a plain read) is re-judged by the broker."""
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    seen = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: seen.append(req["command"]) or {"ok": True, "output": "ok"})

    def call(cmd, approval):
        req = {"op": "exec", "command": cmd, "cwd": "/"}
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval})})

    assert call("sqlite3 -readonly db 'select 1'", "semiauto-admin:own:abc")["ok"] is True
    assert call("sqlite3 -readonly db 'select 1'", "semiauto-admin:abc")["ok"] is False           # no mark: the broker sees an unclassified command
    assert call("tar xf a.tar -C /etc", "semiauto-admin:own:abc")["ok"] is False                  # a mark does not make anything own
    assert call("mkdir /srv/x", "semiauto-admin:own:abc")["ok"] is False
