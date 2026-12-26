# SPDX-License-Identifier: MPL-2.0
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
the broker verifies the HMAC signature of the approval id, see `verify`): `execute` of write/exec is refused without
`meta.approval` (the approval request id) and its signature, a read/ls of a denylisted path is
refused (`protected: true`) unless it carries one, an `auto:` id (read-only) or
`semiauto:`/`fullauto:` id (the mode's ask list, `asklist.py`) is re-checked here, and every request is written as
one JSON line to stdout (`docker logs code-hostd` = the audit trail: op,
path or command, session, project, approval id, outcome, duration; never a
write's content).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import socketserver
import sys
import threading
import time
from typing import Any, Dict, Optional

from . import fullauto, hostops, protectedwrite, readonly

SOCKET = os.environ.get("CODE_HOSTD_SOCKET", "/run/code-hostd/hostd.sock")
MAX_REQUEST = 16 * 1024 * 1024      # a host_write's content travels in the request
MAX_PARALLEL = 4                    # ops at once (no parallel I/O storms on the host)
MUTATING = ("write", "exec")
AUDIT_CHARS = 400


# ── signed approvals (security audit 2026-12-04, N3) ────────────────────────
# `call()` stays dumb: the runner signs (`sign`) only where a phone approval, or a session rule born from one, or
# the owner's own typed `!` command exists (session_host `_host_call(signed=True)`).
# A mutating op approved by the phone (`rid`, `session:<rid>`) used to be accepted by the broker as "any
# non-empty string". Now the runner signs, after the approval, HMAC-SHA256(key, session|op|digest|approval|
# nonce|exp) with a key shared ONLY by runner and broker (CODE_HOSTD_KEY, or a 600 file CODE_HOSTD_KEY_FILE;
# hex, >= 32 bytes). The broker checks it in constant time, refuses an expired or replayed nonce and any
# change of op/path/command/content. Only `auto:` ids need no signature (the broker re-classifies the command and
# clears the id); `semiauto:`/`fullauto:` are signed too, or a caller could claim a mode. No key = refused (fail closed).
SIG_TTL_S = 120
SIG_MAX_TTL_S = 300
_STRUCTURAL = ("auto:",)      # the broker re-classifies a read-only command itself and clears this id
_seen_nonces: Dict[str, float] = {}
_nonce_lock = threading.Lock()
MAX_NONCES = 4096


def key_from_environment() -> bool:
    """True when the signing key sits in the CODE_HOSTD_KEY environment variable (visible in `docker inspect` and
    /proc/<pid>/environ) instead of a mode-0400 file named by CODE_HOSTD_KEY_FILE."""
    return bool(os.environ.get("CODE_HOSTD_KEY", "").strip())


def warn_if_key_in_environment(logger: Any) -> bool:
    """One warning line at startup when the key comes from the environment (never the value)."""
    if not key_from_environment():
        return False
    logger.warning("CODE_HOSTD_KEY is set in the environment: it is readable with `docker inspect` and in "
                   "/proc/<pid>/environ. Put the key in a file with mode 0400 and set CODE_HOSTD_KEY_FILE "
                   "(docs/operate/env/code-sandbox.md), then unset CODE_HOSTD_KEY.")
    return True


def load_key() -> Optional[bytes]:
    raw = os.environ.get("CODE_HOSTD_KEY", "").strip()
    if not raw:
        path = os.environ.get("CODE_HOSTD_KEY_FILE", "").strip()
        if path:
            try:
                st = os.lstat(path)
                if st.st_mode & 0o077 or not os.path.isfile(path) or os.path.islink(path):
                    return None
                with open(path, "r", encoding="ascii") as f:
                    raw = f.read().strip()
            except (OSError, UnicodeDecodeError):
                return None
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        return None
    return key if len(key) >= 32 else None


def _digest(req: Dict[str, Any]) -> str:
    h = hashlib.sha256()
    for k in ("op", "path", "command", "cwd", "content", "_approved_target", "_own_root"):
        v = str(req.get(k) if req.get(k) is not None else "")
        h.update(k.encode() + b"\0" + str(len(v)).encode() + b"\0" + v.encode("utf-8", "replace") + b"\0")
    return h.hexdigest()


def _mac(key: bytes, session: str, approval: str, req: Dict[str, Any], nonce: str, exp: int) -> str:
    msg = "\n".join(("eri-hostd.v1", session, str(req.get("op") or ""), _digest(req), approval, nonce, str(exp)))
    return hmac.new(key, msg.encode("utf-8", "replace"), hashlib.sha256).hexdigest()


def sign(req: Dict[str, Any], meta: Dict[str, Any], key: Optional[bytes] = None,
         now: Optional[float] = None) -> Dict[str, Any]:
    """`meta` plus the signature, when the call needs one and a key exists (client side)."""
    approval = str(meta.get("approval") or "").strip()
    if not approval or approval.startswith(_STRUCTURAL):
        return meta
    key = key if key is not None else load_key()
    if key is None:
        return meta                   # the broker will refuse: no key, no signed approval
    exp = int((now if now is not None else time.time()) + SIG_TTL_S)
    nonce = secrets.token_hex(16)
    return {**meta, "approval_nonce": nonce, "approval_exp": exp,
            "approval_sig": _mac(key, str(meta.get("session") or ""), approval, req, nonce, exp)}


def verify(req: Dict[str, Any], meta: Dict[str, Any], key: Optional[bytes] = None,
           now: Optional[float] = None) -> Optional[str]:
    """None when the approval is genuine, else the reason (broker side)."""
    key = key if key is not None else load_key()
    if key is None:
        return "no CODE_HOSTD_KEY configured on code-hostd (signed approvals are required)"
    approval = str(meta.get("approval") or "").strip()
    nonce = str(meta.get("approval_nonce") or "")
    sig = str(meta.get("approval_sig") or "")
    try:
        exp = int(meta.get("approval_exp"))
    except (TypeError, ValueError):
        return "approval is not signed"
    t = now if now is not None else time.time()
    if not nonce or not sig:
        return "approval is not signed"
    if exp < t or exp > t + SIG_MAX_TTL_S:
        return "approval signature expired"
    want = _mac(key, str(meta.get("session") or ""), approval, req, nonce, exp)
    if not hmac.compare_digest(want.encode(), sig.encode("utf-8", "replace")):
        return "approval signature does not match this request"
    with _nonce_lock:
        for n in [n for n, e in _seen_nonces.items() if e < t]:
            del _seen_nonces[n]
        if nonce in _seen_nonces:
            return "approval already used"
        if len(_seen_nonces) >= MAX_NONCES:
            return "too many approvals in flight"
        _seen_nonces[nonce] = float(exp)
    return None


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
    if action == "facts":
        # typed read-only host facts (docs/dev/eri-code-host-facts.md): fixed operations, off unless CODE_HOST_FACTS=1
        from . import hostfacts
        return hostfacts.handle(req)
    if action == "preview":
        return hostops.approval_preview(req)
    if action == "execute":
        op = str(req.get("op") or "")
        approval = str(meta.get("approval") or "").strip()
        if op in MUTATING and not approval:
            return {"ok": False, "error": f"host_{op} refused by code-hostd: no approval id "
                                          "(mutating ops need the owner's phone approval)"}
        if approval and not approval.startswith(_STRUCTURAL):
            # every other approval id (a phone `rid`, `session:<rid>`, and also `semiauto:` / `fullauto:`, whose mode
            # the broker would otherwise take on the caller's word) must carry the runner's signature, for a read
            # that lifts the denylist as much as for a write or an exec
            why = verify(req, meta)
            if why:
                return {"ok": False, "error": f"host_{op} refused by code-hostd: {why} "
                                              "(it needs the owner's phone approval)"}
        if approval.startswith("auto:"):
            # the runner ran its read-only classifier (SPEC §27.8): check it again
            # here, so a runner bug cannot turn into an unapproved write
            # unsigned, so the broker cannot know who sent it: it takes the STRICT classifier (a member's form (a), SPEC §998.4);
            # an administrator's wider reads come under the signed `adminread:` id below
            if op != "exec" or not readonly.classify(str(req.get("command") or ""), host=True,
                                                     cwd=str(req.get("cwd") or "/"), strict=True).readonly:
                return {"ok": False, "error": f"host_{op} refused by code-hostd: not a read-only command "
                                              "(it needs the owner's phone approval)"}
            approval = ""                 # never lifts the read denylist
        elif approval.startswith("adminread:"):
            if op != "exec" or not readonly.classify(str(req.get("command") or ""), host=True,
                                                     cwd=str(req.get("cwd") or "/")).readonly:
                return {"ok": False, "error": f"host_{op} refused by code-hostd: not a read-only command "
                                              "(it needs the owner's phone approval)"}
            approval = ""
        elif approval.startswith(("semiauto:", "semiauto-admin:", "fullauto:", "fullauto-admin:", "policy:", "policy-admin:")):
            # SPEC §25.22: an action the session's mode approved without the phone;
            # the mode's ask list is checked again here (defence in depth)
            from . import allowlist, asklist
            mode = "full_auto" if approval.startswith(("fullauto:", "fullauto-admin:")) else "semi_auto"
            adm = approval.startswith(("fullauto-admin:", "semiauto-admin:"))
            is_policy = approval.startswith(("policy:", "policy-admin:"))
            policy_adm = approval.startswith("policy-admin:")       # the runner says the person is an administrator (signed)
            protected = [x for x in os.environ.get("CODE_PROTECTED_CONTAINERS", "").split(",") if x.strip()] \
                or list(fullauto.DEFAULT_PROTECTED)
            if op == "exec" and fullauto.harden_curl(str(req.get("command") or "")) != str(req.get("command") or ""):
                return {"ok": False, "error": f"host_{op} refused by code-hostd: a curl that was not hardened by the runner "
                                              "(it needs the owner's phone approval)"}
            if op == "exec":
                cat, why = fullauto.host_exec_class(
                    str(req.get("command") or ""), protected, resolve=hostops.container_identity,
                    session=str(meta.get("session") or ""), real=lambda p: hostops._resolve(p, strict=False),
                    cwd=str(req.get("cwd") or ""))
                member = not (adm or approval.startswith("policy-admin:"))
                if not member and cat in (asklist.HOST_EXEC, asklist.HOST_FILE_WRITE, asklist.HOST_DESTRUCTIVE, asklist.HOST_NET_WRITE):
                    # SPEC §998.5: an administrator's command that a form of the positive allowlist recognises is not asked for
                    # either; the same function as the runner, with the root the runner signed (no root: no worktree form)
                    c2, _f = allowlist.member_exec_category(
                        cat, str(req.get("command") or ""), str(req.get("cwd") or ""),
                        allowlist.own_roots(str(req.get("_own_root") or ""), str(meta.get("session") or "")),
                        real=lambda p: hostops._resolve(p, strict=False), cleanup_snapshotted=":ownrw:" in approval)
                    if c2 in (asklist.HOST_OWN, asklist.HOST_OWN_REWRITE, asklist.NET_READ):
                        cat = c2
                if member:
                    # everyone who is not an administrator: the positive allowlist (SPEC §998.4), the same function the runner
                    # called, with the worktree root the runner signed. No form = `host_unchecked` = refused here.
                    root = str(req.get("_own_root") or "")
                    cat, _form = allowlist.member_exec_category(
                        cat, str(req.get("command") or ""), str(req.get("cwd") or ""),
                        allowlist.own_roots(root, str(meta.get("session") or "")),
                        real=lambda p: hostops._resolve(p, strict=False), cleanup_snapshotted=":ownrw:" in approval)
                elif cat == asklist.HOST_EXEC and ":own:" in approval:
                    # the runner judged it the session's own toolchain call (or a plain read) in its worktree; the broker re-judges with the
                    # (signed) working directory as the only place it may touch. Anything else is an unclassified command: it asks.
                    from . import autorules
                    cwd = str(req.get("cwd") or "")
                    if (cwd and autorules.host_own_exec(str(req.get("command") or ""), cwd, (cwd,))) \
                            or fullauto.plain_read(str(req.get("command") or "")):
                        cat = asklist.HOST_OWN
                elif cat == asklist.HOST_DESTRUCTIVE and ":ownrw:" in approval:
                    # the runner took a snapshot of the session's worktree and judged this a cleanup inside it; the
                    # broker re-judges with the (signed) working directory as the only place it may touch
                    from . import autorules
                    cwd = str(req.get("cwd") or "")
                    if autorules.host_own_rewrite(str(req.get("command") or ""), cwd, (cwd,),
                                                  real=lambda p: hostops._resolve(p, strict=False)):
                        cat = asklist.HOST_OWN_REWRITE
            elif op == "write":
                why = (fullauto.host_write_risk(str(req.get("path") or ""))
                       or fullauto.host_write_risk(str(req.get("_approved_target") or "")))
                cat = asklist.HOST_BOOT if why else asklist.HOST_WRITE
                pw = protectedwrite.write_reason(str(req.get("path") or ""), str(req.get("_approved_target") or ""),
                                                 real=lambda p: hostops._resolve(p, strict=False), protected=protected)
                if pw and cat == asklist.HOST_WRITE:
                    cat, why = asklist.HOST_PROTECTED_WRITE, f"a protected file: {pw}"
                if not (adm or approval.startswith("policy-admin:")):
                    root = str(req.get("_own_root") or "")
                    cat = allowlist.member_write_category(
                        cat, hostops._server_path(str(req.get("_approved_target") or req.get("path") or "")),
                        (root,) if root else (), real=lambda p: hostops._resolve(p, strict=False))
            else:
                cat, why = asklist.HOST_PROTECTED_READ, "a protected path"
            from . import approval_policy
            # the floor binds EVERY automatic approval, unconditionally; only a signed administrator Full-auto id lifts it,
            # and only for the server's own `host_*` categories (never `dependency`)
            pmode = "classic" if is_policy else mode
            lvl = approval_policy.effective_level(pmode, cat, {}, adm)
            if is_policy:
                # the person's own policy let it through where the mode's list would ask: allowed only above the floor, and
                # only an administrator's policy (`policy-admin:`) may run the server's own categories or what cannot be classified
                refused = (cat in approval_policy.FLOOR or cat == asklist.DEPENDENCY
                           or (not policy_adm and (cat in approval_policy.ADMIN_ONLY or cat in approval_policy.FLOOR_NON_ADMIN
                                                   or cat not in approval_policy.NON_ADMIN_MAY_AUTO)))
            else:
                refused = lvl != "allow"
            if refused:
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
    if op == "exec" and msg.get("action") == "preview":
        # a preview comes BEFORE the runner classified anything (a cleanup's operands may be personal or secret): what was run is in
        # the `execute` line (category only for a snapshotted cleanup), what was only asked stays in the session's own record
        rec["command"] = "(preview: command not logged)"
        rec["cwd"] = _clip(req.get("cwd"), 200)
    elif op == "exec":
        # a cleanup the runner approved after a snapshot: nobody saw its operands (file names may be personal or secret): category only
        rec["command"] = ("cleanup in the session worktree" if ":ownrw:" in str(meta.get("approval") or "")
                          else _clip(req.get("command")))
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
