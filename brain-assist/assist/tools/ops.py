"""stato_server: operazioni sull'host in SOLA LETTURA (P9 «ops», 2026-10-07).

Richiesta del proprietario: «Fai comandi operativi in sola lettura». Progetto in
P9-harness-unico.md §4.5. Niente shell, mai: brain-assist non esegue nulla
sull'host, chiede al broker `hermes-ops` (lo stesso di Hermes, elenco chiuso
di verbi, audit fail-closed) via SSH con una chiave DEDICATA.

Strati di difesa, ognuno sufficiente da solo per i verbi che modificano:

1. **Chi lo vede**: solo il proprietario (`OPS_OWNERS`, default: l'utente primario, vedi assist/owner.py),
   mai partner, gruppo di coppia, segretario, token `all` o chiavi OpenAI di
   altri. Con `OPS_TOKENS` impostata, solo quei nomi di token. Agli altri lo
   strumento non viene nemmeno offerto (`ServerTool.allow`) e lo handler
   ricontrolla comunque (anche il ruolo del canale).
2. **Cosa chiede**: `verbo` e' un enum dei soli verbi di lettura; l'argomento
   e' validato qui contro le STESSE liste bianche del broker (container,
   chiavi di log/script/salute) o, per `compose-show`, contro
   `^[A-Za-z0-9._-]{1,64}$`. Nessun testo libero arriva all'host.
3. **Come lo chiede**: `create_subprocess_exec` (mai `shell=True`), chiave
   dedicata, `BatchMode`, `StrictHostKeyChecking=yes` con known_hosts fissato,
   `-F /dev/null` (nessuna config ssh ereditata), timeout.
4. **Il broker**: la riga di authorized_keys forza
   `hermes-ops --caller=brain-assist`; il broker concede a quel chiamante
   SOLO la sola lettura (anche se qualcuno forzasse a mano un `restart`) e
   scrive `caller=brain-assist` nell'audit. Se l'audit non e' scrivibile
   rifiuta (exit 75, fail-closed).

L'output e' troncato (4.000 caratteri; per i log si tengono le righe PIU'
RECENTI) e ripulito dai byte di controllo. Si registra solo se la chiave c'e':
senza, lo strumento non compare nel prompt.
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
# Nessun default: l'host e il suo indirizzo sono dell'installazione
# (`OPS_SSH_TARGET`, es. root@192.0.2.10). Senza, lo strumento non si registra.
DEFAULT_TARGET = ""

# Liste bianche COPIATE dal broker (/usr/local/bin/hermes-ops, 2026-10-07).
# Il broker resta l'autorita' (rivalida tutto); queste servono a rifiutare
# PRIMA, senza un giro SSH e senza una riga RIFIUTATO nell'audit, e a dire al
# modello quali valori esistono. Se il broker ne aggiunge, vanno aggiunte qui.
# Il container del RAG ha il nome dell'impianto: OPS_RAG_CONTAINER (come approvals.py).
RAG_CONTAINER = (os.getenv("OPS_RAG_CONTAINER") or "eri-rag-api").strip()
CONTAINERS = ("llama-swap", "litellm", "mem0-api", RAG_CONTAINER, "mem0-ingest",
              "paperless-ngx", "immich_server", "hermes")
LOG_KEYS = ("syslog", "restic", "restic-drill", "hermes-ops")
SCRIPT_KEYS = ("backup-hetzner", "backup-check", "backup-drill", "hermes-config-check",
               "graph-update", "second-brain-cron")
HEALTH_KEYS = ("litellm", "llama-swap", "mem0-api", "rag", "healthchecks", "hermes")
# SPEC §114: still in the broker's lists (and so still checkable), but stopped
# on purpose (Hermes, decommissioned 2026-10-08: brain-assist replaced it). A
# result that names one says so, so "exited"/"down" is not reported as a fault.
STOPPED_BY_DESIGN = ("hermes",)
STOPPED_NOTE = ("Note: {names} is stopped by design (decommissioned, replaced by ERI): its "
                "stopped/down state is expected, not a fault; mention it only if asked.")
_STOPPED_RX = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, STOPPED_BY_DESIGN)) + r")(?![\w-])")
PROJECT_RX = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TOKEN_RX = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class Verb:
    arg: str = ""            # "" = nessun argomento; altrimenti il tipo
    choices: Tuple[str, ...] = ()
    lines_default: int = 0   # > 0: accetta `righe` (log)
    lines_max: int = 0
    tail: bool = False       # troncando, tieni la FINE (righe recenti)


# SOLO verbi di livello 0 del broker. pi-list escluso (non serve all'agente).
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
    "compose-show": Verb("progetto"),
    "read-script": Verb("script", SCRIPT_KEYS),
}

# Verbi che il broker conosce ma che qui NON esistono, per un rifiuto parlante
# (il modello che chiede `restart` deve capire che non e' un errore di nome).
WRITE_VERBS = ("restart", "llama-test", "llama-test-stop", "model-load", "model-unload",
               "compose-up", "compose-down", "prune-images", "confirm", "pi-session")

DENIED = f"{TOOL_NAME}: not available in this conversation."


# ── chi puo' usarlo ─────────────────────────────────────────────────────────

def _csv(name: str, default: str = "") -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, default).split(",") if x.strip())


def allowed(p: Optional[Principal], channel: Optional[Dict[str, Any]] = None) -> bool:
    """Solo il proprietario. Fail-closed su tutto cio' che non e' chiaramente lui."""
    if p is None:
        return False
    role = (channel or {}).get("role") or ""
    if role not in ("", "owner"):
        return False                       # partner, couple_group, secretary
    from .. import ops_devices
    if ops_devices.names("request"):
        # Lista bianca esplicita dei nomi di token (OPS_TOKENS ∪ i telefoni
        # scelti dalla dashboard, ops_devices.py): vince su tutto il resto
        # (anche un token `all` passa solo se nominato in OPS_TOKENS).
        if not ops_devices.has(p, "request"):
            return False
    elif p.unrestricted:
        return False                       # token `all`: non e' "del proprietario"
    from .. import authz
    return authz.is_owner(p.user_id, "OPS_OWNERS")


def _visible(p: Principal) -> bool:
    return allowed(p, None)


# ── validazione ─────────────────────────────────────────────────────────────

class OpsArgError(ValueError):
    pass


def build_command(args: Dict[str, Any]) -> Tuple[str, Verb]:
    """Dalla chiamata del modello alla riga per il broker, o OpsArgError.
    Ogni pezzo della riga finale passa TOKEN_RX: niente spazi, metacaratteri,
    a capo, '/', opzioni."""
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
    for p in parts:   # cintura e bretelle: nessun pezzo esce dalla forma ammessa
        if not TOKEN_RX.match(p) or p.startswith("-"):
            raise OpsArgError("invalid argument.")
    return " ".join(parts), spec


# ── trasporto ───────────────────────────────────────────────────────────────

Runner = Callable[[list, float], Awaitable[Tuple[int, bytes, bytes]]]


def key_path() -> str:
    return os.getenv("OPS_SSH_KEY", "").strip() or DEFAULT_KEY


def ssh_argv(command: str) -> list:
    """argv di ssh. `-F /dev/null`: nessuna config ereditata (ProxyCommand,
    LocalCommand...). La riga va come UN solo elemento dopo la destinazione;
    sull'host diventa SSH_ORIGINAL_COMMAND e la forced command la ignora come
    comando: la passa al broker come dato."""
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


# Sostituibile nei test (SSH finto): nessun test apre una connessione vera.
RUNNER: Runner = _ssh_runner


def target() -> str:
    return os.getenv("OPS_SSH_TARGET", "").strip() or DEFAULT_TARGET


def configured() -> bool:
    k = key_path()
    return bool(target()) and os.path.isfile(k) and bool(shutil.which(os.getenv("OPS_SSH_BIN", "").strip() or "ssh"))


# ── output per il modello ───────────────────────────────────────────────────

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
    if not keep:   # una riga sola enorme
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
    # Nel log solo il comando (gia' validato) ed esito: mai l'output.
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
