# SPDX-License-Identifier: MPL-2.0
"""code-hostd (SPEC §27.7): the host broker, its wire protocol, the nsenter
exec argv, the project gate and the runner's fail-closed wiring.

No privileges needed: the broker runs on a unix socket in a tmp dir against
a fake server root (local exec mode); the nsenter argv is checked as data."""
import asyncio
import io
import json
import os
import threading
import time
import types

import pytest

from code_runner import config, engine, hostd, hostops
from code_runner.sessions import Manager


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "srv"
    (root / "etc").mkdir(parents=True)
    (root / "etc" / "hosts").write_text("127.0.0.1 localhost\n")
    (root / "etc" / "app.conf").write_text("a=1\nb=2\n")
    (root / "srv" / "appdata" / "x").mkdir(parents=True)
    (root / "srv" / "appdata" / "x" / ".env").write_text("K=v\n")
    monkeypatch.setattr(hostops, "HOST_ROOT", str(root))
    monkeypatch.setattr(hostops, "EXEC_MODE", "local")
    return root


@pytest.fixture
def broker(host, tmp_path):
    # AF_UNIX paths are short (108 bytes): not under pytest's long tmp_path
    import tempfile
    d = tempfile.mkdtemp(prefix="hd")
    path = os.path.join(d, "hostd.sock")
    srv = hostd.serve(path)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield path
    srv.shutdown()
    srv.server_close()
    os.unlink(path)
    os.rmdir(d)


def sess_in(project, sid="s1"):
    return types.SimpleNamespace(pending={}, pending_info={}, status="running", id=sid,
                                 meta={"approval_policy": {"overrides": {}, "admin": True}}, owner="alice",
                                 ws=types.SimpleNamespace(path=f"/projects/{project}", repo=None))


# ── broker protocol ────────────────────────────────────────────────────────
def test_socket_is_private(broker):
    assert oct(os.stat(broker).st_mode & 0o777) == "0o600"


def test_ping_and_reads_over_the_socket(broker):
    r = hostd.call(broker, "ping", {})
    assert r["ok"] and r["mode"] == "local"
    r = hostd.call(broker, "execute", {"op": "read", "path": "/etc/hosts"})
    assert r["ok"] and r["output"] == "127.0.0.1 localhost\n"
    r = hostd.call(broker, "execute", {"op": "read", "path": "/srv/appdata/x/.env"})
    assert not r["ok"] and "denylist" in r["error"]


def test_mutating_ops_need_an_approval_id(broker, host, monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    for req in ({"op": "write", "path": "/etc/app.conf", "content": "x\n"},
                {"op": "exec", "command": "echo hi"}):
        r = hostd.call(broker, "execute", req, {"session": "s1"})
        assert not r["ok"] and "no approval id" in r["error"], r
    assert (host / "etc" / "app.conf").read_text() == "a=1\nb=2\n"
    req = {"op": "exec", "command": "echo hi"}
    r = hostd.call(broker, "execute", req, {"approval": "r1"})            # a bare string: refused
    assert not r["ok"] and "not signed" in r["error"]
    r = hostd.call(broker, "execute", req, hostd.sign(req, {"approval": "r1"}))
    assert r["ok"] and "hi" in r["output"]


def test_preview_over_the_socket(broker):
    pv = hostd.call(broker, "preview", {"op": "write", "path": "/etc/app.conf", "content": "a=1\nb=3\n"})
    assert pv["reason"] == "write a file on the server: /etc/app.conf"
    assert "-b=2" in pv["args"] and pv["target"] == "/etc/app.conf"


def test_garbage_and_unknown_action(broker):
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(broker)
    s.sendall(b"not json\n")
    s.shutdown(socket.SHUT_WR)
    resp = json.loads(s.recv(65536))
    s.close()
    assert resp["ok"] is False and "code-hostd" in resp["error"]
    assert hostd.call(broker, "rm-rf", {})["ok"] is False


def test_unreachable_broker_raises(tmp_path):
    with pytest.raises(hostd.BrokerError):
        hostd.call(str(tmp_path / "nope.sock"), "ping", {})


def test_audit_line_never_has_write_content():
    buf = io.StringIO()
    msg = {"action": "execute", "req": {"op": "write", "path": "/etc/app.conf", "content": "SECRET=1\n"},
           "meta": {"session": "s1", "project": "server", "approval": "r1"}}
    hostd.audit(msg, {"ok": True, "output": "wrote"}, 3, out=buf)
    rec = json.loads(buf.getvalue())
    assert rec["op"] == "write" and rec["path"] == "/etc/app.conf" and rec["bytes"] == 9
    assert rec["approval"] == "r1" and rec["ok"] is True
    assert "SECRET" not in buf.getvalue()
    buf = io.StringIO()
    hostd.audit({"action": "execute", "req": {"op": "exec", "command": "docker restart x"}},
                {"ok": False, "output": "[exit 1] on the server"}, 5, out=buf)
    rec = json.loads(buf.getvalue())
    assert rec["command"] == "docker restart x" and rec["exit"] == "1"


# ── exec: nsenter argv, process group kill ────────────────────────────────
def test_nsenter_argv_passes_cwd_and_command_as_arguments(monkeypatch):
    monkeypatch.setattr(hostops, "EXEC_MODE", "nsenter")
    cmd = "echo \"$HOME\"; cd /tmp && ls '; rm -rf /'"
    argv, cwd = hostops.exec_argv(cmd, "/srv/my dir")
    assert cwd is None
    assert argv[:9] == ["nsenter", "--target", "1", "--mount", "--uts", "--ipc", "--net", "--pid", "--"]
    # never interpolated into the wrapper: positional $1 / $2
    assert argv[9:] == ["/bin/sh", "-c", hostops.NSENTER_WRAP, "sh", "/srv/my dir", cmd]
    assert "DOCKER_HOST" in hostops.exec_env()
    monkeypatch.delenv("CODE_HOST_DOCKER_HOST", raising=False)
    assert hostops.exec_env()["DOCKER_HOST"] == "unix:///var/run/docker.sock"


def test_nsenter_wrapper_semantics(tmp_path):
    """The wrapper itself (without nsenter): cd into $1, run $2 verbatim."""
    import subprocess
    d = tmp_path / "a b"
    d.mkdir()
    r = subprocess.run(["/bin/sh", "-c", hostops.NSENTER_WRAP, "sh", str(d), "pwd; echo '$1'"],
                       capture_output=True, text=True)
    assert r.stdout.splitlines() == [str(d), "$1"]
    r = subprocess.run(["/bin/sh", "-c", hostops.NSENTER_WRAP, "sh", str(tmp_path / "missing"), "echo no"],
                       capture_output=True, text=True)
    assert r.returncode == 125 and "no" not in r.stdout


def test_local_exec_cwd_and_timeout_kills_the_group(host, monkeypatch):
    monkeypatch.setattr(hostops, "EXEC_TIMEOUT", 600)
    out = hostops.execute({"op": "exec", "command": "pwd", "cwd": "/etc"})
    assert out["ok"] and out["output"].rstrip().endswith(str(host / "etc"))
    marker = host / "survivor"
    t0 = time.monotonic()
    # a background child must die with the group, not outlive the timeout
    r = hostops.execute({"op": "exec", "timeout": 5,
                         "command": f"(sleep 7; touch {marker}) & sleep 30"})
    assert not r["ok"] and "timed out after 5s" in r["error"]
    assert time.monotonic() - t0 < 15
    time.sleep(3)
    assert not marker.exists()


# ── runner: project gate, broker wiring, fail closed ──────────────────────
def _manager(env_extra, monkeypatch):
    for k, v in env_extra.items():
        monkeypatch.setenv(k, v)
    config.reset()
    m = Manager()
    events = []

    async def emit(sess, ev):
        events.append(ev)

    async def set_status(sess, status, **extra):
        sess.status = status

    m.emit, m.set_status = emit, set_status
    return m, events


def test_host_tools_only_in_allowed_projects(env, host, monkeypatch):
    # the §27.9 by-project rule; SPEC §25.22 turns them on everywhere by default
    monkeypatch.setenv("CODE_HOST_DEFAULT_ON", "0")
    m, _ = _manager({}, monkeypatch)
    assert m.s.host_projects == ("server",)
    res = asyncio.run(m._host(sess_in("some-repo"), {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert not res["ok"] and "off in this session (project 'some-repo')" in res["error"]
    s = sess_in("ignored")
    s.ws = types.SimpleNamespace(path="/projects/wt-code-abc", repo="/projects/server")
    assert m.host_allowed(s)                        # worktree of the server project
    assert not m.host_allowed(types.SimpleNamespace(id="x"))   # no workspace: fail closed
    m2, _ = _manager({"CODE_HOST_PROJECTS": "*"}, monkeypatch)
    assert m2.host_allowed(sess_in("anything"))
    m3, _ = _manager({"CODE_HOST_PROJECTS": ""}, monkeypatch)
    assert not m3.host_allowed(sess_in("server"))
    config.reset()


def test_engine_hides_host_tools_outside_allowed_projects():
    on = engine.PiEngine.command("m", "a" * 32)
    off = engine.PiEngine.command("m", "a" * 32, host_tools=False)
    tools_on = on[on.index("--tools") + 1].split(",")
    tools_off = off[off.index("--tools") + 1].split(",")
    assert set(engine.HOST_TOOLS) <= set(tools_on)
    assert not set(engine.HOST_TOOLS) & set(tools_off)
    assert "bash" in tools_off and "graph_query" in tools_off


def test_runner_goes_through_the_broker(env, host, broker, monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    m, events = _manager({"CODE_HOSTD_SOCKET": broker}, monkeypatch)
    sess = sess_in("server")
    res = asyncio.run(m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert res["ok"] and "localhost" in res["output"]

    async def go():
        t = asyncio.create_task(m._host(sess, {"req": {
            "op": "write", "path": "/etc/app.conf", "content": "a=1\nb=3\n", "_approved_target": "/x"}}))
        for _ in range(300):
            if sess.pending:
                break
            await asyncio.sleep(0.01)
        rid, fut = next(iter(sess.pending.items()))
        fut.set_result({"approved": True})
        return rid, await t

    rid, res = asyncio.run(go())
    assert res["ok"], res
    assert (host / "etc" / "app.conf").read_text() == "a=1\nb=3\n"
    pend = [e for e in events if e["type"] == "approval_pending"][0]
    assert pend["request_id"] == rid and "+b=3" in pend["args"]
    config.reset()


def test_broker_down_fails_closed_without_a_card(env, host, tmp_path, monkeypatch):
    m, events = _manager({"CODE_HOSTD_SOCKET": str(tmp_path / "gone.sock")}, monkeypatch)
    sess = sess_in("server")
    res = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "docker restart caddy"}}))
    assert not res["ok"] and "code-hostd" in res["error"]
    assert not events and not sess.pending          # nothing reached the phone
    res = asyncio.run(m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert not res["ok"] and "unavailable" in res["error"]
    config.reset()


def test_server_root_env_is_not_code_host_root():
    # CODE_HOST_ROOT is config.host_root (projects dir on the Docker host);
    # the server root of the host tools has its own variable.
    import inspect
    assert "CODE_SERVER_ROOT" in inspect.getsource(hostops)
    assert 'environ.get("CODE_HOST_ROOT"' not in inspect.getsource(hostops)


def test_work_space_session_has_no_host_tools_and_one_graph(env, host, monkeypatch):
    """brain-assist SPEC §55: a work space's session (meta.space_id) never gets
    the host tools, whatever CODE_HOST_PROJECTS says, and reads the code graph
    of its own repository only."""
    from code_runner import graph as graph_mod
    m, _ = _manager({"CODE_HOST_PROJECTS": "*"}, monkeypatch)
    s = sess_in("server")
    s.meta = {"space_id": "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "graph_repo": "acme"}
    assert m.host_allowed(sess_in("server"))
    assert not m.host_allowed(s)
    res = asyncio.run(m._host(s, {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert not res["ok"]
    seen = []

    async def fake_execute(req, default, owner, settings=None, **_kw):
        seen.append((req, default))
        return {"ok": True, "output": "graph"}
    monkeypatch.setattr(graph_mod, "execute", fake_execute)
    s.owner = "w-7k2m9q4z"
    other = asyncio.run(m._graph(s, {"req": {"op": "query", "repo": "personal-diary", "question": "x"}}))
    assert not other["ok"] and seen == []
    listed = asyncio.run(m._graph(s, {"req": {"op": "repos"}}))
    assert listed["ok"] and "acme" in listed["output"] and seen == []
    mine = asyncio.run(m._graph(s, {"req": {"op": "query", "repo": "acme", "question": "x"}}))
    assert mine["ok"] and seen[0][1] == "acme"
    asyncio.run(m._graph(s, {"req": {"op": "query", "question": "x"}}))
    assert len(seen) == 2
    config.reset()


# ── signed approvals (security audit 2026-12-04, N3) ─────────────────────────
KEY = "ab" * 32


@pytest.fixture
def hostd_key(monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", KEY)
    hostd._seen_nonces.clear()


def test_unsigned_approval_string_is_refused(broker, host, monkeypatch):
    """Anyone who can write to the socket used to run root commands with approval='x'."""
    monkeypatch.setenv("CODE_HOSTD_KEY", KEY)
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(broker)
    s.sendall(json.dumps({"action": "execute", "req": {"op": "exec", "command": "echo pwned"},
                          "meta": {"approval": "x"}}).encode() + b"\n")
    s.shutdown(socket.SHUT_WR)
    r = json.loads(s.recv(65536))
    s.close()
    assert not r["ok"] and "not signed" in r["error"]


def test_no_key_on_the_broker_fails_closed(broker, monkeypatch):
    monkeypatch.delenv("CODE_HOSTD_KEY", raising=False)
    monkeypatch.delenv("CODE_HOSTD_KEY_FILE", raising=False)
    r = hostd.call(broker, "execute", {"op": "exec", "command": "echo hi"}, {"approval": "r1"})
    assert not r["ok"] and "CODE_HOSTD_KEY" in r["error"]


def test_signed_approval_runs_once(hostd_key):
    req = {"op": "exec", "command": "echo hi"}
    meta = hostd.sign(req, {"session": "s1", "approval": "r1"})
    assert hostd.verify(req, meta) is None
    assert hostd.verify(req, meta) == "approval already used"      # replay


def test_signature_binds_the_request(hostd_key):
    req = {"op": "exec", "command": "echo hi"}
    meta = hostd.sign(req, {"session": "s1", "approval": "r1"})
    assert "does not match" in hostd.verify({"op": "exec", "command": "rm -rf /"}, meta)
    assert "does not match" in hostd.verify(req, {**meta, "session": "other"})
    assert "does not match" in hostd.verify(req, {**meta, "approval": "r2"})


def test_signature_expires(hostd_key):
    req = {"op": "exec", "command": "echo hi"}
    meta = hostd.sign(req, {"session": "s1", "approval": "r1"}, now=time.time() - 1000)
    assert "expired" in hostd.verify(req, meta)


def test_only_auto_ids_need_no_signature(hostd_key):
    req = {"op": "exec", "command": "ls /etc"}
    assert hostd.sign(req, {"approval": "auto:readonly:abc"}) == {"approval": "auto:readonly:abc"}
    assert "approval_sig" in hostd.sign(req, {"approval": "fullauto:abc"})
    assert "approval_sig" in hostd.sign({"op": "read", "path": "/srv/appdata/x/.env"}, {"approval": "r1"})


def _raw(path, msg):
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(path)
    s.sendall(json.dumps(msg).encode() + b"\n")
    s.shutdown(socket.SHUT_WR)
    r = json.loads(s.recv(65536))
    s.close()
    return r


def test_claimed_mode_is_not_trusted_without_a_signature(broker, host, monkeypatch):
    """A caller on the socket must not be able to claim `fullauto:` and run a host exec with no approval."""
    monkeypatch.setenv("CODE_HOSTD_KEY", KEY)
    for claim in ("fullauto:x", "semiauto:x"):
        r = _raw(broker, {"action": "execute", "req": {"op": "exec", "command": "id > /tmp/pwned"},
                          "meta": {"approval": claim, "session": "s1"}})
        assert not r["ok"] and "not signed" in r["error"], r
    assert not (host / "tmp" / "pwned").exists()


def test_unsigned_approval_cannot_lift_the_read_denylist(broker, host, monkeypatch):
    monkeypatch.setenv("CODE_HOSTD_KEY", KEY)
    req = {"op": "read", "path": "/srv/appdata/x/.env"}
    r = _raw(broker, {"action": "execute", "req": req, "meta": {"approval": "r1"}})
    assert not r["ok"] and "not signed" in r["error"]
    r = hostd.call(broker, "execute", req, hostd.sign(req, {"approval": "r1"}))     # the runner's signed one
    assert r["ok"] and "K=v" in r["output"]
    r = hostd.call(broker, "execute", req)                                         # no approval: still protected
    assert not r["ok"] and "denylist" in r["error"]


def test_non_ascii_signature_is_a_refusal_not_a_type_error(hostd_key):
    req = {"op": "exec", "command": "echo hi"}
    meta = hostd.sign(req, {"session": "s1", "approval": "r1"})
    for bad in ("caf\u00e9", "\ud800"):
        assert "does not match" in hostd.verify(req, {**meta, "approval_sig": bad})


# ── the key from a 0400 file (default way) and the startup warning for an environment key ──

def test_key_from_a_0400_file(tmp_path, monkeypatch):
    monkeypatch.delenv("CODE_HOSTD_KEY", raising=False)
    f = tmp_path / "hostd.key"
    f.write_text(KEY + "\n")
    f.chmod(0o400)
    monkeypatch.setenv("CODE_HOSTD_KEY_FILE", str(f))
    assert hostd.load_key() == bytes.fromhex(KEY)
    req = {"op": "exec", "command": "echo hi"}
    meta = hostd.sign(req, {"session": "s1", "approval": "r1"})
    assert hostd.verify(req, meta) is None


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o666])
def test_key_file_with_group_or_other_access_counts_as_missing(tmp_path, monkeypatch, mode):
    monkeypatch.delenv("CODE_HOSTD_KEY", raising=False)
    f = tmp_path / "hostd.key"
    f.write_text(KEY)
    f.chmod(mode)
    monkeypatch.setenv("CODE_HOSTD_KEY_FILE", str(f))
    assert hostd.load_key() is None


def test_key_file_symlink_and_device_count_as_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("CODE_HOSTD_KEY", raising=False)
    real = tmp_path / "real.key"
    real.write_text(KEY)
    real.chmod(0o400)
    link = tmp_path / "link.key"
    link.symlink_to(real)
    monkeypatch.setenv("CODE_HOSTD_KEY_FILE", str(link))
    assert hostd.load_key() is None
    monkeypatch.setenv("CODE_HOSTD_KEY_FILE", "/dev/null")      # what compose mounts when CODE_HOSTD_KEY_PATH is unset
    assert hostd.load_key() is None


def test_runner_warns_when_the_key_comes_from_the_environment(monkeypatch, caplog):
    import logging
    monkeypatch.setenv("CODE_HOSTD_KEY", KEY)
    with caplog.at_level(logging.WARNING):
        assert hostd.warn_if_key_in_environment(logging.getLogger("t")) is True
    assert "CODE_HOSTD_KEY_FILE" in caplog.text and KEY not in caplog.text
    caplog.clear()
    monkeypatch.delenv("CODE_HOSTD_KEY")
    with caplog.at_level(logging.WARNING):
        assert hostd.warn_if_key_in_environment(logging.getLogger("t")) is False
    assert caplog.text == ""


def test_the_runner_startup_calls_the_warning():
    import inspect

    from code_runner import api
    assert "hostd.warn_if_key_in_environment(log)" in inspect.getsource(api._lifespan)
