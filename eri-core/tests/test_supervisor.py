# SPDX-License-Identifier: MPL-2.0
"""The supervisor with real (tiny) child processes: start, prefix, restart, give up, stop, health."""
import io
import json
import os
import signal
import sys
import threading
import time

import pytest

from eri_core import health
from eri_core.roles import Probe, Role
from eri_core.supervisor import Supervisor

PY = sys.executable


def role(name, code, probe=None, cwd="/tmp"):
    return Role(name, (PY, "-u", "-c", code), cwd, (), probe or Probe("cmd", argv=(PY, "-c", "pass")),
                lambda env: dict(os.environ), name)


def make(tmp_path, table, names=None, **kw):
    out = io.StringIO()
    kw.setdefault("poll", 0.02)
    kw.setdefault("backoff", 0.05)
    kw.setdefault("stop_timeout", 3.0)
    sup = Supervisor(names or list(table), {}, out=out, state_dir=str(tmp_path / "st"), roles=table, **kw)
    return sup, out


def run_in_thread(sup):
    box = {}
    t = threading.Thread(target=lambda: box.update(rc=sup.run(install_signals=False)), daemon=True)
    t.start()
    return t, box


def wait_for(pred, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


SLEEP = "import time\nwhile True: time.sleep(0.05)"


def test_lines_are_prefixed_with_the_role(tmp_path):
    table = {"a": role("a", "print('hello from a'); import time; time.sleep(30)"),
             "b": role("b", "import sys; print('to stderr', file=sys.stderr); import time; time.sleep(30)")}
    sup, out = make(tmp_path, table)
    t, box = run_in_thread(sup)
    assert wait_for(lambda: "[a] hello from a" in out.getvalue() and "[b] to stderr" in out.getvalue())
    sup.request_stop(signal.SIGTERM)
    t.join(10)
    assert box["rc"] == 0
    assert "[supervisor] roles: a, b" in out.getvalue()


def test_a_role_that_dies_is_restarted_and_the_others_are_left_alone(tmp_path):
    marker = tmp_path / "n"
    crash = f"""
import os, time
p = {str(marker)!r}
n = int(open(p).read()) if os.path.exists(p) else 0
open(p, 'w').write(str(n + 1))
if n < 2: raise SystemExit(3)
time.sleep(30)
"""
    table = {"steady": role("steady", SLEEP), "flaky": role("flaky", crash)}
    sup, out = make(tmp_path, table)
    steady_pid = []
    t, box = run_in_thread(sup)
    assert wait_for(lambda: sup.children["flaky"].state == "running" and sup.children["flaky"].restarts == 2)
    steady_pid.append(sup.children["steady"].pid)
    assert sup.children["steady"].restarts == 0 and steady_pid[0] > 0
    assert "flaky exited with status 3" in out.getvalue()
    sup.request_stop(signal.SIGTERM)
    t.join(10)
    assert box["rc"] == 0


def test_a_crash_loop_ends_the_unit_with_a_failure(tmp_path):
    table = {"ok": role("ok", SLEEP), "bad": role("bad", "raise SystemExit(1)")}
    sup, out = make(tmp_path, table, max_restarts=3, backoff=0.01, backoff_max=0.02)
    t, box = run_in_thread(sup)
    t.join(15)
    assert not t.is_alive() and box["rc"] == 1
    assert "giving up" in out.getvalue()
    state = json.loads((tmp_path / "st" / "state.json").read_text())["roles"]
    assert state["bad"]["state"] == "failed" and state["ok"]["state"] == "stopped"
    assert sup.children["ok"].pid == 0   # the healthy neighbour was stopped, not left running


def test_a_binary_that_does_not_exist_is_a_restart_not_a_crash_of_the_supervisor(tmp_path):
    missing = Role("ghost", ("/nonexistent/binary",), "/tmp", (), Probe("cmd", argv=(PY, "-c", "pass")), lambda e: {}, "x")
    sup, out = make(tmp_path, {"ghost": missing}, max_restarts=2, backoff=0.01)
    t, box = run_in_thread(sup)
    t.join(10)
    assert box["rc"] == 1 and "cannot start ghost" in out.getvalue()


def test_sigterm_reaches_the_children_and_their_own_children(tmp_path):
    pidfile = tmp_path / "grandchild"
    code = f"""
import subprocess, sys, time
g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
open({str(pidfile)!r}, 'w').write(str(g.pid))
time.sleep(60)
"""
    sup, out = make(tmp_path, {"p": role("p", code)})
    t, box = run_in_thread(sup)
    assert wait_for(pidfile.exists)
    gpid = int(pidfile.read_text())
    sup.request_stop(signal.SIGTERM)
    t.join(10)
    assert box["rc"] == 0 and not t.is_alive()
    # the grandchild went with the group
    assert wait_for(lambda: not _alive(gpid), 5)


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:   # a zombie is dead for our purposes
        return "Z" not in open(f"/proc/{pid}/stat").read().split(") ")[1][:1]
    except OSError:
        return False


def test_a_role_that_ignores_sigterm_is_killed_after_the_grace_period(tmp_path):
    stubborn = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('ready', flush=True)\nwhile True: time.sleep(0.05)"
    sup, out = make(tmp_path, {"s": role("s", stubborn)}, stop_timeout=0.5)
    t, box = run_in_thread(sup)
    assert wait_for(lambda: "[s] ready" in out.getvalue())
    t0 = time.time()
    sup.request_stop(signal.SIGTERM)
    t.join(10)
    assert not t.is_alive() and time.time() - t0 < 8
    assert "did not stop" in out.getvalue() and "SIGKILL" in out.getvalue()


def test_stop_order_is_the_reverse_of_start_order(tmp_path):
    handler = "import signal, sys, time\ndef h(*a):\n    print('bye', flush=True); sys.exit(0)\nsignal.signal(signal.SIGTERM, h)\nprint('up', flush=True)\nwhile True: time.sleep(0.05)"
    table = {"first": role("first", handler), "second": role("second", handler)}
    sup, out = make(tmp_path, table)
    t, box = run_in_thread(sup)
    assert wait_for(lambda: out.getvalue().count("] up") == 2)
    sup.request_stop(signal.SIGTERM)
    t.join(10)
    text = out.getvalue()
    assert text.index("stopping second") < text.index("stopping first")


# ── health ──────────────────────────────────────────────────────────────────

def test_check_reports_each_role_and_fails_when_one_is_down(tmp_path):
    import http.server
    import socketserver

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            code = 200 if self.path == "/health" else 500
            self.send_response(code); self.end_headers()
        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        table = {
            "up": Role("up", (), "/tmp", (port,), Probe("http", port, ("/health",)), lambda e: {}, ""),
            "half": Role("half", (), "/tmp", (port,), Probe("http", port, ("/health", "/broken")), lambda e: {}, ""),
            "closed": Role("closed", (), "/tmp", (1,), Probe("http", 1, ("/health",)), lambda e: {}, ""),
        }
        res = {n: (ok, why) for n, ok, why in health.check(["up", "half", "closed"], {}, str(tmp_path), table)}
        assert res["up"][0] is True
        assert res["half"][0] is False and "/broken answered HTTP 500" in res["half"][1]
        assert res["closed"][0] is False
    finally:
        srv.shutdown()


def test_check_trusts_the_supervisor_when_it_says_a_role_is_in_backoff(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"roles": {"a": {"state": "backoff", "restarts": 4, "last_exit": 1}}}))
    ok_role = Role("a", (), "/tmp", (), Probe("cmd", argv=(PY, "-c", "pass")), lambda e: dict(os.environ), "")
    (n, ok, why), = health.check(["a"], {}, str(tmp_path), {"a": ok_role})
    assert not ok and "backoff" in why and "restarts: 4" in why


def test_cmd_probe_failure_is_reported(tmp_path):
    bad = Role("m", (), "/tmp", (), Probe("cmd", argv=(PY, "-c", "import sys; print('not listening: brain:8766', file=sys.stderr); sys.exit(1)")),
               lambda e: dict(os.environ), "")
    (n, ok, why), = health.check(["m"], {}, str(tmp_path), {"m": bad})
    assert not ok and why == "not listening: brain:8766"


@pytest.mark.skipif(os.geteuid() != 0 or not any(True for _ in [0] if __import__("pwd").getpwall() and "nobody" in [u.pw_name for u in __import__("pwd").getpwall()]),
                    reason="needs root and an account called nobody")
def test_a_role_drops_to_its_own_account_and_can_still_write_to_its_log_pipe(tmp_path):
    import pwd
    code = "import os, sys; print('uid', os.getuid()); open('/dev/stdout', 'w').write('by path\\n'); sys.stdout.flush()\nimport time; time.sleep(30)"
    r = role("dropped", code)
    r = Role(r.name, r.argv, r.cwd, r.ports, r.probe, r.env, r.what, "nobody")
    sup, out = make(tmp_path, {"dropped": r})
    t, box = run_in_thread(sup)
    assert wait_for(lambda: "by path" in out.getvalue())
    assert f"[dropped] uid {pwd.getpwnam('nobody').pw_uid}" in out.getvalue()
    sup.request_stop(signal.SIGTERM)
    t.join(10)
    assert box["rc"] == 0


def test_a_missing_account_keeps_the_role_running_and_says_so(tmp_path):
    r = role("x", "print('up'); import time; time.sleep(30)")
    r = Role(r.name, r.argv, r.cwd, r.ports, r.probe, r.env, r.what, "no-such-account-xyz")
    sup, out = make(tmp_path, {"x": r})
    t, box = run_in_thread(sup)
    assert wait_for(lambda: "[x] up" in out.getvalue())
    if os.geteuid() == 0:
        assert "no account 'no-such-account-xyz'" in out.getvalue()
    sup.request_stop(signal.SIGTERM)
    t.join(10)


def test_pid1_orphan_sweep_does_not_swallow_a_supervised_death(tmp_path, monkeypatch):
    """As PID 1 `reap` also collects orphans with waitpid(-1). A role that dies between the per-pid
    pass and that sweep must be recorded with its REAL exit status, not as 0 on the next tick."""
    sup, _out = make(tmp_path, {"a": role("a", SLEEP)})
    sup.start(sup.children["a"])
    child = sup.children["a"]
    real_pid = child.pid
    swept = []

    def fake_waitpid(pid, flags):
        if pid == real_pid:
            return (0, 0)                      # the per-pid pass: still running
        if pid == -1 and not swept:
            swept.append(1)
            return (real_pid, 3 << 8)          # ...and it exits with 3 right before the sweep
        return (0, 0)

    real_getpid, real_waitpid = os.getpid, os.waitpid
    try:
        monkeypatch.setattr(os, "getpid", lambda: 1)
        monkeypatch.setattr(os, "waitpid", fake_waitpid)
        sup.reap()
    finally:
        monkeypatch.setattr(os, "getpid", real_getpid)
        monkeypatch.setattr(os, "waitpid", real_waitpid)
        os.killpg(real_pid, signal.SIGKILL)
        real_waitpid(real_pid, 0)
    assert child.last_exit == 3 and child.restarts == 1 and child.state == "backoff"
