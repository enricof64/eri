# SPDX-License-Identifier: AGPL-3.0-only
"""code-hostd: the host broker behind the sandbox's host_* tools (SPEC §27.7).

    python -m code_runner.hostd          (in the `code-hostd` container)

The runner holds NO host access: no bind of `/`, no real Docker socket. When
an agent in an allowed project (CODE_HOST_PROJECTS, default `server`) calls
host_ls / host_read / host_write / host_exec, the runner asks this broker over
a unix socket on a volume shared only by the two containers. The broker runs
`hostops` with HOST_ROOT=/proc/1/root and CODE_HOST_EXEC=nsenter: files are
reached through the host's own mount namespace (nothing of /mnt is pinned in
a private copy, the array can stop), commands run in the host's namespaces
with real paths. Container: `pid: host`, `privileged`, `network_mode: none`,
read-only root, no volumes but the socket.

Protocol: one JSON request per connection, one JSON response, then close.

    request   {"action": "ping" | "preview" | "execute",
               "req": {op, path, content, command, cwd, timeout, _approved_target},
               "meta": {"session": str, "project": str, "approval": str}}
    response  preview -> hostops.approval_preview(req)
              execute -> hostops.execute(req)  ({ok, output} | {ok: false, error})
              ping    -> {ok, mode, root}

Defence in depth (the runner is the trusted side and does the phone approval;
the broker cannot verify it): `execute` of write/exec is refused without
`meta.approval` (the approval request id), a read/ls of a denylisted path is
refused (`protected: true`) unless it carries one, an `auto:` id (read-only) or
`semiauto:`/`fullauto:` id (the mode's ask list, `asklist.py`) is re-checked here, and every request is written as
one JSON line to stdout (`docker logs code-hostd` = the audit trail: op,
path or command, session, project, approval id, outcome, duration; never a
write's content).
"""
from __future__ import annotations

import json
import os
import socket
import socketserver
import sys
import threading
import time
from typing import Any, Dict, Optional

from . import fullauto, hostops, readonly

SOCKET = os.environ.get("CODE_HOSTD_SOCKET", "/run/code-hostd/hostd.sock")
MAX_REQUEST = 16 * 1024 * 1024      # a host_write's content travels in the request
MAX_PARALLEL = 4                    # ops at once (no parallel I/O storms on the host)
MUTATING = ("write", "exec")
AUDIT_CHARS = 400


class BrokerError(Exception):
    """The broker could not be reached / answered garbage (fail closed)."""


# ── server ─────────────────────────────────────────────────────────────────
def _clip(v: Any, n: int = AUDIT_CHARS) -> str:
    t = " ".join(str(v if v is not None else "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def ensure_scratch(session: str) -> None:
    """The session's scratch folder on the server, root-only (SPEC §744): where `rm` and `mv`
    of the session's own files need no tap. Never raises: no folder just means no exemption."""
    d = fullauto.scratch_dir(session)
    if not d:
        return
    try:
        host_d = hostops._on_host(d)
        if os.path.islink(os.path.dirname(host_d)):
            return
        os.makedirs(os.path.dirname(host_d), mode=0o700, exist_ok=True)
        os.makedirs(host_d, mode=0o700, exist_ok=True)
        if not os.path.islink(host_d):
            os.chmod(host_d, 0o700)
    except OSError:
        pass


def handle(msg: Dict[str, Any]) -> Dict[str, Any]:
    """One request -> one response (also the unit under test)."""
    action = str(msg.get("action") or "")
    req = msg.get("req") if isinstance(msg.get("req"), dict) else {}
    meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
    if action == "ping":
        return {"ok": True, "mode": hostops.EXEC_MODE, "root": hostops.HOST_ROOT}
    if action == "preview":
        return hostops.approval_preview(req)
    if action == "execute":
        op = str(req.get("op") or "")
        approval = str(meta.get("approval") or "").strip()
        if op in MUTATING and not approval:
            return {"ok": False, "error": f"host_{op} refused by code-hostd: no approval id "
                                          "(mutating ops need the owner's phone approval)"}
        if approval.startswith("auto:"):
            # the runner ran its read-only classifier (SPEC §27.8): check it again
            # here, so a runner bug cannot turn into an unapproved write
            if op != "exec" or not readonly.classify(str(req.get("command") or ""), host=True,
                                                     cwd=str(req.get("cwd") or "/")).readonly:
                return {"ok": False, "error": f"host_{op} refused by code-hostd: not a read-only command "
                                              "(it needs the owner's phone approval)"}
            approval = ""                 # never lifts the read denylist
        elif approval.startswith(("semiauto:", "fullauto:")):
            # SPEC §25.22: an action the session's mode approved without the phone;
            # the mode's ask list is checked again here (defence in depth)
            from . import asklist
            mode = "full_auto" if approval.startswith("fullauto:") else "semi_auto"
            protected = [x for x in os.environ.get("CODE_PROTECTED_CONTAINERS", "").split(",") if x.strip()] \
                or list(fullauto.DEFAULT_PROTECTED)
            if op == "exec":
                cat, why = fullauto.host_exec_class(
                    str(req.get("command") or ""), protected, resolve=hostops.container_identity,
                    session=str(meta.get("session") or ""), real=lambda p: hostops._resolve(p, strict=False),
                    cwd=str(req.get("cwd") or ""))
            elif op == "write":
                why = (fullauto.host_write_risk(str(req.get("path") or ""))
                       or fullauto.host_write_risk(str(req.get("_approved_target") or "")))
                cat = asklist.HOST_BOOT if why else asklist.HOST_WRITE
            else:
                cat, why = asklist.HOST_PROTECTED_READ, "a protected path"
            if asklist.verdict(mode, cat) != "auto":
                return {"ok": False, "error": f"host_{op} refused by code-hostd: {why or cat} "
                                              "(it needs the owner's phone approval)"}
            if op not in ("read", "ls"):
                approval = ""             # lifts nothing for writes/execs anyway
        if op in ("exec", "write"):
            ensure_scratch(str(meta.get("session") or ""))
        # an approval id lifts the read denylist for this call only (SPEC §27.8)
        return hostops.execute(req, approved=bool(approval))
    return {"ok": False, "error": f"unknown action {action!r}"}


def audit(msg: Dict[str, Any], res: Dict[str, Any], ms: int, out=None) -> None:
    req = msg.get("req") if isinstance(msg.get("req"), dict) else {}
    meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
    op = str(req.get("op") or "")
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": _clip(msg.get("action"), 20),
           "op": _clip(op, 10), "session": _clip(meta.get("session"), 64),
           "project": _clip(meta.get("project"), 80), "approval": _clip(meta.get("approval"), 64),
           "ms": ms}
    if op == "exec":
        rec["command"] = _clip(req.get("command"))
        rec["cwd"] = _clip(req.get("cwd"), 200)
    elif req.get("path") is not None:
        rec["path"] = _clip(req.get("path"), 300)
    if op == "write" and isinstance(req.get("content"), str):
        rec["bytes"] = len(req["content"].encode("utf-8", "replace"))
    if "ok" in res:
        rec["ok"] = bool(res.get("ok"))
    if res.get("error"):
        rec["error"] = _clip(res.get("error"), 200)
    if op == "exec" and isinstance(res.get("output"), str) and res["output"].startswith("[exit "):
        rec["exit"] = res["output"][6:res["output"].find("]")]
    print(json.dumps(rec, ensure_ascii=False), file=out or sys.stdout, flush=True)


def _read_all(sock: socket.socket, limit: int) -> bytes:
    chunks, size = [], 0
    while True:
        b = sock.recv(1 << 16)
        if not b:
            break
        chunks.append(b)
        size += len(b)
        if size > limit:
            raise ValueError(f"request larger than {limit} bytes")
        if b.endswith(b"\n"):
            break
    return b"".join(chunks)


class _Handler(socketserver.BaseRequestHandler):
    slots = threading.BoundedSemaphore(MAX_PARALLEL)

    def handle(self) -> None:
        t0 = time.monotonic()
        msg: Dict[str, Any] = {}
        try:
            raw = _read_all(self.request, MAX_REQUEST)
            msg = json.loads(raw.decode("utf-8"))
            if not isinstance(msg, dict):
                raise ValueError("request is not a JSON object")
            with self.slots:
                res = handle(msg)
        except Exception as e:  # noqa: BLE001 - always answer, fail closed
            res = {"ok": False, "error": f"code-hostd: {type(e).__name__}: {e}"}
        audit(msg, res, int((time.monotonic() - t0) * 1000))
        try:
            self.request.sendall(json.dumps(res).encode("utf-8") + b"\n")
        except OSError:
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve(path: str = SOCKET) -> Server:
    """Bind the socket (0600, owner root) and return the server (not started)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    old = os.umask(0o177)
    try:
        srv = Server(path, _Handler)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    return srv


def main() -> None:
    if not os.path.isdir(hostops.HOST_ROOT):
        sys.exit(f"code-hostd: server root {hostops.HOST_ROOT} is not a directory")
    srv = serve(SOCKET)
    # Opt-in by profile (`code-host`); the log says it again so nobody runs it by accident.
    print("code-hostd: PRIVILEGED root broker for the HOST (pid host). Every write/exec needs the "
          "owner's phone approval, but this container can act on the whole server. Stop it when "
          "ERI Code does not need to operate the host (docs/operate/hardening.md).",
          file=sys.stderr, flush=True)
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": "start",
                      "socket": SOCKET, "mode": hostops.EXEC_MODE, "root": hostops.HOST_ROOT}),
          flush=True)
    srv.serve_forever()


# ── client (the runner) ────────────────────────────────────────────────────
def call(path: str, action: str, req: Dict[str, Any], meta: Optional[Dict[str, Any]] = None,
         timeout: float = 60.0) -> Dict[str, Any]:
    """Send one request to the broker. Raises BrokerError when it cannot be
    reached or answers garbage: the caller fails closed."""
    body = json.dumps({"action": action, "req": req, "meta": meta or {}}).encode("utf-8") + b"\n"
    if len(body) > MAX_REQUEST:
        raise BrokerError(f"request too large for code-hostd ({len(body)} bytes)")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall(body)
        s.shutdown(socket.SHUT_WR)
        raw = _read_all(s, MAX_REQUEST)
    except (OSError, ValueError) as e:
        raise BrokerError(f"code-hostd unreachable at {path}: {e}") from e
    finally:
        s.close()
    try:
        res = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise BrokerError(f"code-hostd answered garbage: {e}") from e
    if not isinstance(res, dict):
        raise BrokerError("code-hostd answered a non-object")
    return res


if __name__ == "__main__":
    main()
