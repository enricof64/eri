# SPDX-License-Identifier: AGPL-3.0-only
"""stato_server: READ-ONLY operations on the host (P9 «ops», 2026-10-07).

Owner's request: «Fai comandi operativi in sola lettura» (run operational commands, read-only). Design in
P9-harness-unico.md §4.5. No shell, ever: brain-assist executes nothing
on the host, it asks the `hermes-ops` broker (the same as Hermes, closed list
of verbs, fail-closed audit) via SSH with a DEDICATED key.

Layers of defense, each sufficient on its own for the verbs that modify:

1. **Who sees it**: only the owner (`OPS_OWNERS`, default: the primary user, see assist/owner.py),
   never partner, couple group, secretary, `all` token or other people's
   OpenAI keys. With `OPS_TOKENS` set, only those token names. To others
   the tool is not even offered (`ServerTool.allow`) and the handler
   rechecks anyway (also the channel's role).
2. **What it asks**: `verbo` is an enum of read verbs only; the argument
   is validated here against the SAME whitelists as the broker (container,
   log/script/health keys) or, for `compose-show`, against
   `^[A-Za-z0-9._-]{1,64}$`. No free text reaches the host.
3. **How it asks**: `create_subprocess_exec` (never `shell=True`), dedicated key,
   `BatchMode`, `StrictHostKeyChecking=yes` with pinned known_hosts,
   `-F /dev/null` (no inherited ssh config), timeout.
4. **The broker**: the authorized_keys line forces
   `hermes-ops --caller=brain-assist`; the broker grants that caller
   ONLY read-only (even if someone forced a `restart` by hand) and
   writes `caller=brain-assist` in the audit. If the audit is not writable
   it refuses (exit 75, fail-closed).

The output is truncated (4,000 characters; for logs the MOST RECENT lines
are kept) and cleaned of control bytes. It is registered only if the key is present:
without it, the tool does not appear in the prompt.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from ..auth import Principal
from . import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.ops")

TOOL_NAME = "stato_server"
MAX_OUT = 4000
TIMEOUT_S = 20.0
DEFAULT_KEY = "/config/ssh/eri-ops"
DEFAULT_KNOWN_HOSTS = "/config/ssh/known_hosts"
# No default: the host and its address belong to the installation
# (`OPS_SSH_TARGET`, e.g. root@192.0.2.10). Without it, the tool is not registered.
DEFAULT_TARGET = ""

# Whitelists COPIED from the broker (the host's `hermes-ops`): they belong to the installation, so they come from
# the environment and are EMPTY by default (V2-M5): on an install that sets none of them, `stato_server` accepts
# no container, log, script or health key and says so. The broker remains the authority (it revalidates
# everything); these serve to refuse BEFORE, without an SSH round trip and without a REFUSED line in the audit,
# and to tell the model which values exist. If the broker adds any, add them to the variable.
#   OPS_CONTAINERS, OPS_LOG_KEYS, OPS_SCRIPT_KEYS, OPS_HEALTH_KEYS, OPS_STOPPED_BY_DESIGN: comma lists.
# The RAG container has the installation's name: OPS_RAG_CONTAINER (like approvals.py).
def env_list(name: str) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(x.strip() for x in os.getenv(name, "").split(",") if x.strip()))


RAG_CONTAINER = (os.getenv("OPS_RAG_CONTAINER") or "eri-rag-api").strip()
CONTAINERS = env_list("OPS_CONTAINERS")
LOG_KEYS = env_list("OPS_LOG_KEYS")
SCRIPT_KEYS = env_list("OPS_SCRIPT_KEYS")
HEALTH_KEYS = env_list("OPS_HEALTH_KEYS")
# SPEC §114: still in the broker's lists (and so still checkable), but stopped
# on purpose (Hermes, decommissioned 2026-10-08: brain-assist replaced it). A
# result that names one says so, so "exited"/"down" is not reported as a fault.
STOPPED_BY_DESIGN = env_list("OPS_STOPPED_BY_DESIGN")
STOPPED_NOTE = ("Note: {names} is stopped by design (decommissioned, replaced by ERI): its "
                "stopped/down state is expected, not a fault; mention it only if asked.")
_STOPPED_RX = (re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, STOPPED_BY_DESIGN)) + r")(?![\w-])")
               if STOPPED_BY_DESIGN else None)
PROJECT_RX = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TOKEN_RX = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class Verb:
    arg: str = ""            # "" = no argument; otherwise the type
    choices: Tuple[str, ...] = ()
    lines_default: int = 0   # > 0: accetta `righe` (log)
    lines_max: int = 0
    tail: bool = False       # troncando, tieni la FINE (righe recenti)
    free: bool = False       # the argument is a free name (compose project), not one of `choices`


# ONLY level-0 verbs of the broker. pi-list excluded (the agent does not need it).
VERBS: Dict[str, Verb] = {
    "help": Verb(),
    "containers": Verb(),
    "status": Verb("container", CONTAINERS),
    "container-logs": Verb("container", CONTAINERS, 40, 200, tail=True),
    "logs": Verb("log", LOG_KEYS, 60, 300, tail=True),
    "health": Verb("servizio", HEALTH_KEYS),
    "checks": Verb(),
    "gpu": Verb(),
    "resources": Verb(),
    "models": Verb(),
    "disk-status": Verb(),
    "restic-status": Verb(),
    "versions": Verb(),
    "ports": Verb(),
    "cron-list": Verb(),
    "compose-list": Verb(),
    "compose-show": Verb("progetto", free=True),
    "read-script": Verb("script", SCRIPT_KEYS),
}

# Verbs the broker knows but that do NOT exist here, for an explicit refusal
# (a model asking for `restart` must understand it is not a naming error).
WRITE_VERBS = ("restart", "llama-test", "llama-test-stop", "model-load", "model-unload",
               "compose-up", "compose-down", "prune-images", "confirm", "pi-session")

DENIED = f"{TOOL_NAME}: not available in this conversation."


# ── chi puo' usarlo ─────────────────────────────────────────────────────────

def _csv(name: str, default: str = "") -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, default).split(",") if x.strip())


def allowed(p: Optional[Principal], channel: Optional[Dict[str, Any]] = None) -> bool:
    """Only the owner. Fail-closed on everything that is not clearly them."""
    if p is None:
        return False
    role = (channel or {}).get("role") or ""
    if role not in ("", "owner"):
        return False                       # partner, couple_group, secretary
    from .. import ops_devices
    if ops_devices.names("request"):
        # Explicit whitelist of token names (OPS_TOKENS ∪ the phones
        # chosen from the dashboard, ops_devices.py): wins over everything else
        # (even an `all` token passes only if named in OPS_TOKENS).
        if not ops_devices.has(p, "request"):
            return False
    elif p.unrestricted:
        return False                       # `all` token: it is not "the owner's"
    from .. import authz
    return authz.is_owner(p.user_id, "OPS_OWNERS")


def _visible(p: Principal) -> bool:
    return allowed(p, None)


# ── validazione ─────────────────────────────────────────────────────────────

class OpsArgError(ValueError):
    pass


def build_command(args: Dict[str, Any]) -> Tuple[str, Verb]:
    """From the model's call to the line for the broker, or OpsArgError.
    Every piece of the final line passes TOKEN_RX: no spaces, metacharacters,
    newlines, '/', options."""
    verb = str(args.get("verbo") or "").strip()
    if verb in WRITE_VERBS:
        from .. import owner
        raise OpsArgError(f"'{verb}' changes the server: stato_server is read-only. "
                          f"Tell {owner.name()}, do not retry.")
    spec = VERBS.get(verb)
    if spec is None:
        raise OpsArgError("verb not allowed. Verbs: " + ", ".join(VERBS))
    raw = args.get("argomento")
    arg = "" if raw is None else str(raw).strip()
    parts = [verb]
    if spec.arg:
        if not arg:
            hint = f" ({', '.join(spec.choices)})" if spec.choices else ""
            raise OpsArgError(f"'{verb}' needs the argument {spec.arg}{hint}.")
        if spec.choices:
            if arg not in spec.choices:
                raise OpsArgError(f"{spec.arg} not allowed. Allowed: {', '.join(spec.choices)}.")
        elif not spec.free:
            raise OpsArgError(f"'{verb}': no {spec.arg} is configured on this server (OPS_* lists).")
        elif not PROJECT_RX.match(arg) or arg in (".", "..") or arg.startswith("-"):
            raise OpsArgError(f"invalid {spec.arg} name (use compose-list for the names).")
        parts.append(arg)
    elif arg:
        raise OpsArgError(f"'{verb}' takes no argument.")
    if spec.lines_default:
        n = args.get("righe")
        if n is None or n == "":
            n = spec.lines_default
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise OpsArgError("righe must be a number.")
        n = max(1, min(n, spec.lines_max))
        parts.append(str(n))
    elif args.get("righe") not in (None, ""):
        raise OpsArgError(f"'{verb}' does not take righe.")
    for p in parts:   # belt and braces: no piece leaves the allowed form
        if not TOKEN_RX.match(p) or p.startswith("-"):
            raise OpsArgError("invalid argument.")
    return " ".join(parts), spec


# ── trasporto ───────────────────────────────────────────────────────────────

Runner = Callable[[list, float], Awaitable[Tuple[int, bytes, bytes]]]


def key_path() -> str:
    return os.getenv("OPS_SSH_KEY", "").strip() or DEFAULT_KEY


def ssh_argv(command: str) -> list:
    """ssh argv. `-F /dev/null`: no inherited config (ProxyCommand,
    LocalCommand...). The line goes as a SINGLE element after the destination;
    on the host it becomes SSH_ORIGINAL_COMMAND and the forced command ignores it as a
    command: it passes it to the broker as data."""
    kh = os.getenv("OPS_SSH_KNOWN_HOSTS", "").strip() or DEFAULT_KNOWN_HOSTS
    return [os.getenv("OPS_SSH_BIN", "").strip() or "ssh",
            "-F", "/dev/null", "-T",
            "-i", key_path(),
            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={kh}",
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5",
            "-o", "LogLevel=ERROR",
            "--", target(), command]


async def _ssh_runner(argv: list, timeout: float) -> Tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode, out[:256 * 1024], err[:16 * 1024]


# Replaceable in tests (fake SSH): no test opens a real connection.
RUNNER: Runner = _ssh_runner


def target() -> str:
    return os.getenv("OPS_SSH_TARGET", "").strip() or DEFAULT_TARGET


def configured() -> bool:
    k = key_path()
    return bool(target()) and os.path.isfile(k) and bool(shutil.which(os.getenv("OPS_SSH_BIN", "").strip() or "ssh"))


# ── output for the model ────────────────────────────────────────────────────

_CTRL = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]")


def clean(b: bytes) -> str:
    return _CTRL.sub("", b.decode("utf-8", "replace")).strip()


def shorten(text: str, tail: bool, n: int = MAX_OUT) -> str:
    if len(text) <= n:
        return text
    lines = text.splitlines()
    if tail:
        keep, size = [], 0
        for ln in reversed(lines):
            if size + len(ln) + 1 > n - 120:
                break
            keep.append(ln)
            size += len(ln) + 1
        keep.reverse()
        return (f"[truncated: last {len(keep)} lines of {len(lines)}]\n" + "\n".join(keep))
    keep, size = [], 0
    for ln in lines:
        if size + len(ln) + 1 > n - 120:
            break
        keep.append(ln)
        size += len(ln) + 1
    if not keep:   # a single huge line
        return text[: n - 120] + "\n[truncated]"
    return "\n".join(keep) + f"\n[truncated: first {len(keep)} lines of {len(lines)}]"


def _first_line(err: bytes) -> str:
    t = clean(err)
    return (t.splitlines() or [""])[0][:300]


def explain(rc: int, out: bytes, err: bytes, command: str, spec: Verb) -> Tuple[str, Optional[str]]:
    """(text for the model, error code for the log or None)."""
    from .. import owner
    head = f"stato_server «{command}»"
    body = shorten(clean(out), spec.tail)
    if rc == 0:
        return f"{head}:\n{body or '(no output)'}" + stopped_note(command, body), None
    if rc == 64:
        return (f"{head}: refused by the broker ({_first_line(err)}). Do not retry with variants: "
                f"tell {owner.name()}.", "ops.refused")
    if rc == 75:
        return (f"{head}: the broker cannot write its audit log and refuses everything for safety "
                f"(fail-closed). Tell {owner.name()}: it is a fault to look at.",
                "ops.audit_failclosed")
    if rc == 77:
        return (f"{head}: the broker asks for a confirmation, not expected for read-only. "
                "Nothing was done.", "ops.unexpected_confirm")
    if rc == 70:
        return (f"{head}: ran but FAILED on the host (code 70).\n{body}".rstrip()
                + stopped_note(command, body), "ops.failed")
    if rc == 255:
        return (f"{head}: SSH connection to the host failed ({_first_line(err) or 'no details'}). "
                "The server's state is unknown: say so, do not guess.", "ops.ssh")
    return (f"{head}: unexpected error (code {rc}). {_first_line(err)}".rstrip(), f"ops.rc{rc}")


def stopped_note(command: str, body: str) -> str:
    """SPEC §114: the line saying that a service named in the result is
    stopped by design ("" when none is)."""
    if _STOPPED_RX is None:
        return ""
    names = sorted(set(_STOPPED_RX.findall(command + "\n" + body)))
    return ("\n" + STOPPED_NOTE.format(names=", ".join(names))) if names else ""


# ── handler ─────────────────────────────────────────────────────────────────

async def _stato_server(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not allowed(ctx.principal, ctx.channel):
        report(err="role.denied")
        return DENIED
    try:
        command, spec = build_command(args or {})
    except OpsArgError as e:
        report(err="ops.bad_args")
        return f"{TOOL_NAME}: {e}"
    report(source="hermes-ops:" + command.split(" ", 1)[0])
    t0 = time.perf_counter()
    timeout = float(os.getenv("OPS_TIMEOUT_S", TIMEOUT_S) or TIMEOUT_S)
    try:
        rc, out, err = await RUNNER(ssh_argv(command), timeout)
    except asyncio.TimeoutError:
        report(err="ops.timeout")
        return f"{TOOL_NAME} «{command}»: timed out ({timeout:.0f} s). The state is unknown."
    except OSError as e:
        report(err="ops.ssh_missing")
        return f"{TOOL_NAME}: SSH client not available ({type(e).__name__})."
    ms = round((time.perf_counter() - t0) * 1000)
    # In the log only the command (already validated) and outcome: never the output.
    log.info("OPS %s rc=%s ms=%s", command, rc, ms)
    text, code = explain(rc, out, err, command, spec)
    if code:
        report(err=code)
    return text


DESCRIPTION = (
    "READ-ONLY state of the home server, through the host's broker. It cannot restart, load "
    "models or change anything. verbo: containers (every container and its state), "
    "status/container-logs <container>, health <service>, checks (Healthchecks, problems first), "
    "gpu, resources (load, RAM, processes), models (llama-swap), disk-status, restic-status (last "
    "backup), logs <syslog|restic|restic-drill|hermes-ops>, versions, ports, cron-list, "
    "compose-list, compose-show <project>, read-script <script>, help. righe: logs only. "
    "hermes is stopped by design (decommissioned): its being down is not a fault. Answer with the "
    "numbers returned, do not estimate; if the cause is unclear say so.")

TOOL = ServerTool(
    TOOL_NAME, DESCRIPTION,
    {"type": "object", "properties": {
        "verbo": {"type": "string", "enum": list(VERBS)},
        "argomento": {"type": "string",
                      "description": "container, service, log/script key or compose project"},
        "righe": {"type": "integer", "description": "logs/container-logs only"}},
     "required": ["verbo"]},
    _stato_server, timeout_s=TIMEOUT_S + 5, source="hermes-ops", allow=_visible,
    ability="home server status (read-only)", idempotency="natural")


def register_all() -> None:
    register(TOOL)


if configured():
    register_all()
