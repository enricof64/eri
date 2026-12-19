# SPDX-License-Identifier: MPL-2.0
"""A small process supervisor: starts the roles, restarts the ones that die, forwards signals, prefixes their logs.

Standard library only, on purpose. What it does, and the whole of it:

* starts every role in its own session (so a role and its children can be signalled as one group);
* copies each role's output line by line to stdout, prefixed `[role]`;
* restarts a role that exits, with a backoff (1 s, 2 s, 4 s ... capped), and gives up on the whole unit (exit 1, so the
  container's restart policy takes over and `docker ps` shows it) when a role has died more than `max_restarts` times in
  `window` seconds;
* on SIGTERM / SIGINT stops the roles in reverse start order: SIGTERM to the group, a grace period, then SIGKILL;
* reaps orphans when it is PID 1 (compose also sets `init: true`; this is for a bare `docker run`);
* writes `state.json` so `python -m eri_core --check` can say which role is down and how often it restarted.

What it does NOT do: it does not order the roles by readiness (they retry their own upstreams), it does not reload a
role's configuration (restart the container), and it is not a security boundary (one uid, one network namespace).
"""
from __future__ import annotations

import json
import os
import pwd
import signal
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional

from .roles import ROLES, Role


class Child:
    def __init__(self, role: Role):
        self.role = role
        self.proc: Optional[subprocess.Popen] = None
        self.pid = 0
        self.started = 0.0
        self.deaths: List[float] = []      # monotonic times of unexpected exits, inside the window
        self.restarts = 0                  # total, for state.json
        self.next_start = 0.0              # monotonic: when a pending restart may happen (0 = none pending)
        self.state = "stopped"             # starting | running | backoff | stopped | failed
        self.last_exit: Optional[int] = None


class Supervisor:
    def __init__(self, names: List[str], env: Mapping[str, str], *, out=None, state_dir: str = "/tmp/eri-core",
                 max_restarts: int = 8, window: float = 300.0, backoff: float = 1.0, backoff_max: float = 30.0,
                 stop_timeout: float = 25.0, healthy_after: float = 60.0, poll: float = 0.2,
                 roles: Optional[Mapping[str, Role]] = None, clock: Callable[[], float] = time.monotonic):
        self.names = list(names)
        self.env = dict(env)
        self.out = out or sys.stdout
        self.state_dir = state_dir
        self.max_restarts, self.window = max_restarts, window
        self.backoff, self.backoff_max = backoff, backoff_max
        self.stop_timeout, self.healthy_after, self.poll = stop_timeout, healthy_after, poll
        table = roles or ROLES
        self.children: Dict[str, Child] = {n: Child(table[n]) for n in self.names}
        self.clock = clock
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._signal = 0
        self.exit_code = 0

    # ── output ────────────────────────────────────────────────────────────────
    def log(self, who: str, text: str) -> None:
        with self._lock:
            self.out.write(f"[{who}] {text}\n")
            self.out.flush()

    def _pump(self, child: Child, fd: int) -> None:
        try:
            with os.fdopen(fd, "rb", buffering=0) as stream:
                for raw in iter(stream.readline, b""):
                    self.log(child.role.name, raw.decode("utf-8", "replace").rstrip("\r\n"))
        except (OSError, ValueError):
            pass

    def _account(self, role: Role):
        """(uid, gid) the role drops to, or None: not root (nothing to drop), no account named, or the account is missing."""
        if not role.user or os.geteuid() != 0:
            return None
        try:
            pw = pwd.getpwnam(role.user)
        except KeyError:
            self.log("supervisor", f"no account {role.user!r}: {role.name} stays root")
            return None
        return pw.pw_uid, pw.pw_gid

    # ── processes ─────────────────────────────────────────────────────────────
    def start(self, child: Child) -> None:
        role = child.role
        who = self._account(role)
        r = w = -1
        try:
            env = role.env(self.env)
            # The role's output goes through a pipe the role itself owns: a path like /dev/stdout (nginx's access log) is opened
            # by name, and a pipe owned by root is refused to a role that has dropped to its own account.
            r, w = os.pipe()
            if who:
                os.fchown(w, who[0], who[1])
                os.fchmod(w, 0o600)
            extra = {"user": who[0], "group": who[1], "extra_groups": []} if who else {}
            child.proc = subprocess.Popen(
                list(role.argv), cwd=role.cwd if os.path.isdir(role.cwd) else None, env=env,
                stdin=subprocess.DEVNULL, stdout=w, stderr=w, start_new_session=True, **extra)
        except (OSError, ValueError) as e:
            for fd in (r, w):
                if fd >= 0:
                    os.close(fd)
            self.log("supervisor", f"cannot start {role.name}: {e}")
            child.proc, child.pid = None, 0
            self._died(child, 127)
            return
        os.close(w)
        child.pid = child.proc.pid
        child.started = self.clock()
        child.next_start = 0.0
        child.state = "running"
        threading.Thread(target=self._pump, args=(child, r), daemon=True).start()
        self.log("supervisor", f"started {role.name} (pid {child.pid}{', uid ' + str(who[0]) if who else ''})")

    def _died(self, child: Child, status: int) -> None:
        now = self.clock()
        child.last_exit = status
        child.pid = 0
        if self._stop.is_set():
            child.state = "stopped"
            return
        ran = now - child.started if child.started else 0.0
        if ran >= self.healthy_after:
            child.deaths.clear()
        child.deaths = [t for t in child.deaths if now - t <= self.window] + [now]
        if len(child.deaths) > self.max_restarts:
            child.state = "failed"
            self.log("supervisor", f"{child.role.name} died {len(child.deaths)} times in {int(self.window)} s: giving up, the unit exits")
            self.exit_code = 1
            self._stop.set()
            return
        delay = min(self.backoff_max, self.backoff * (2 ** (len(child.deaths) - 1)))
        child.state = "backoff"
        child.next_start = now + delay
        child.restarts += 1
        self.log("supervisor", f"{child.role.name} exited with status {status} after {ran:.0f} s; restart in {delay:.0f} s")

    @staticmethod
    def _status(raw: int) -> int:
        return os.waitstatus_to_exitcode(raw)

    def reap(self) -> None:
        """Collect exited children. Per pid, so a test process's other children are left alone; as PID 1 also orphans."""
        for child in self.children.values():
            if child.proc is None or child.pid == 0:
                continue
            try:
                pid, raw = os.waitpid(child.pid, os.WNOHANG)
            except ChildProcessError:
                pid, raw = child.pid, 0
            if pid:
                try:
                    child.proc.returncode = self._status(raw)   # Popen must not wait on a pid we already reaped
                except Exception:
                    pass
                self._died(child, self._status(raw))
        if os.getpid() == 1:
            try:
                while True:
                    pid, raw = os.waitpid(-1, os.WNOHANG)
                    if not pid:
                        break
                    # a supervised role can die between the per-pid pass above and this one: it is
                    # theirs, with its real status (the next tick would see ChildProcessError and call it 0)
                    child = next((c for c in self.children.values() if c.pid == pid and c.proc is not None), None)
                    if child is not None:
                        try:
                            child.proc.returncode = self._status(raw)
                        except Exception:
                            pass
                        self._died(child, self._status(raw))
            except ChildProcessError:
                pass

    def tick(self) -> None:
        self.reap()
        now = self.clock()
        for child in self.children.values():
            if child.state == "backoff" and now >= child.next_start and not self._stop.is_set():
                self.start(child)
        self.write_state()

    def write_state(self) -> None:
        data = {n: {"state": c.state, "pid": c.pid, "restarts": c.restarts, "last_exit": c.last_exit}
                for n, c in self.children.items()}
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            tmp = os.path.join(self.state_dir, "state.json.tmp")
            with open(tmp, "w") as f:
                json.dump({"roles": data, "time": time.time()}, f)
            os.replace(tmp, os.path.join(self.state_dir, "state.json"))
        except OSError:
            pass

    # ── stop ──────────────────────────────────────────────────────────────────
    def request_stop(self, signum: int = 0) -> None:
        self._signal = signum
        self._stop.set()

    def _group(self, child: Child, sig: int) -> None:
        if child.pid:
            try:
                os.killpg(child.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass

    def stop_all(self) -> None:
        live = [self.children[n] for n in reversed(self.names) if self.children[n].pid]
        for c in live:
            self.log("supervisor", f"stopping {c.role.name}")
            self._group(c, signal.SIGTERM)
        deadline = self.clock() + self.stop_timeout
        while self.clock() < deadline and any(c.pid for c in live):
            self.reap()
            time.sleep(0.05)
        for c in live:
            if c.pid:
                self.log("supervisor", f"{c.role.name} did not stop in {self.stop_timeout:.0f} s: SIGKILL")
                self._group(c, signal.SIGKILL)
        end = self.clock() + 5
        while self.clock() < end and any(c.pid for c in live):
            self.reap()
            time.sleep(0.05)
        for c in live:   # leftovers of a role's group (a child that outlived its parent)
            self._group(c, signal.SIGKILL)
        for c in self.children.values():
            c.state = "stopped" if c.state != "failed" else "failed"
        self.write_state()

    # ── main ──────────────────────────────────────────────────────────────────
    def run(self, install_signals: bool = True) -> int:
        if install_signals:
            for s in (signal.SIGTERM, signal.SIGINT):
                signal.signal(s, lambda n, _f: self.request_stop(n))
        self.log("supervisor", "roles: " + ", ".join(self.names))
        for n in self.names:
            self.start(self.children[n])
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.poll)
        if self._signal:
            self.log("supervisor", f"signal {self._signal}: shutting down")
        self.stop_all()
        return self.exit_code
