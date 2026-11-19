"""Approvazioni dal telefono per le azioni di SCRITTURA sull'host (P9 ops, 2026-10-07).

Richiesta del proprietario: ERI puo' riavviare un container (e poco altro) SOLO dopo
che lui ha premuto «Approva» sulla notifica dell'app, come i permessi di
Claude. Il flusso:

1. il modello chiama `azione_server(verbo, argomento)` (tools/ops_azione.py);
   lo strumento NON esegue nulla: crea qui una *richiesta di approvazione*
   (id, nonce casuale da 128 bit, verbo, argomento, chi la chiede, canale,
   scadenza 15 minuti, stato `pending`) e manda una notifica `approval` al
   telefono del proprietario. Al modello torna «in attesa di approvazione».
2. l'app mostra «Approva» / «Nega». «Approva» chiede lo sblocco del telefono
   (biometria o PIN) e poi `POST /v1/app/approvals/{id}`
   `{decision: approve, nonce}` col token DELL'APP.
3. solo allora il server conia un gettone per il broker (HMAC con una chiave
   condivisa col broker, legata a id+verbo+argomento+scadenza, 60 s di vita,
   uso singolo anche lato broker) e chiama via SSH
   `approvato <id> <scadenza> <firma> <verbo> <argomento>`.
4. l'esito torna come notifica (e nella conversazione, se e' ancora aperta).

Perche' un prompt ostile non puo' autoapprovarsi:
- nessuno strumento decide: l'unico punto che passa una richiesta da
  `pending` ad `approved` e' l'endpoint HTTP qui sotto, che il modello non
  puo' chiamare (non ha client HTTP verso questo servizio ne' token);
- l'endpoint accetta solo i token elencati in `OPS_APPROVER_TOKENS` o scelti
  dalla persona nella dashboard (`ops_devices.py`: il token dell'app sul
  telefono), dello STESSO proprietario, mai `all`;
- il nonce viaggia solo nella notifica push (cifrata) e nelle risposte
  dell'endpoint all'app: non entra mai nel testo per il modello, nel prompt,
  nell'archivio delle notifiche o nei log;
- la chiave HMAC non esce mai da questo processo e il broker rifiuta
  `restart` & co. a `brain-assist` senza una firma valida;
- rispondere «sì» in chat NON approva niente (non si usa il campo `confirm`).

Dove arriva la richiesta (2026-10-08):
- **in linea**, se chi l'ha originata sta guardando quella conversazione
  (ERI Chat, chat web, pillola dell'Assist: una connessione WebSocket viva,
  `turns.viewers`). Il client riceve `approval_request` (scheda con cosa/perche'/
  parametri e, solo se il suo token puo' approvare, il nonce). Se almeno uno di
  quei client puo' approvare il push NON parte; se se ne va prima di decidere
  (socket chiuso, app in background, altra conversazione) il push parte allora;
- altrimenti **push all'app d'origine**: ERI Chat per le richieste nate in una
  chat (`client` `chat`) e per ERI Code, Second Brain per il resto e sempre per
  le azioni sul server (`ops`). Un'app senza un telefono registrato col token
  approvatore ripiega su Second Brain.

Archivio: sqlite in `/data/ops_approvals.sqlite` (`OPS_APPROVALS_STORE`).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import stat
import time
import uuid
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from . import notify, workers
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.approvals")

DEFAULT_KEY_FILE = "/config/ops/approval.key"
# Vita della richiesta (il telefono). Era 120 s (massimo 600): una conferma in
# due passi il cui gettone durava 10 minuti scadeva prima che la persona
# vedesse la notifica, e ogni scadenza ripartiva la chat (2026-10-24).
TTL_S = 900.0
TTL_MAX_S = 3600.0
# A two-step confirm expires this long before its preview token does.
TOKEN_MARGIN_S = 30.0
BROKER_TTL_S = 60             # vita della firma per il broker (max broker: 300)
MAX_PENDING = 3               # richieste in attesa per proprietario
# Richieste NUOVE per proprietario in una finestra (anche negate o scadute): un
# modello che richiede in ciclo dopo ogni «Nega» non deve riempire il telefono.
MAX_PER_WINDOW = 6
WINDOW_S = 600.0
# SPEC §171: a request the person APPROVED within FAST_APPROVAL_S (they were
# looking at it, e.g. the open ERI Code screen) does not count toward
# MAX_PER_WINDOW — spam is what goes unanswered or denied, not what the person
# keeps approving. Every request still counts toward HARD_MAX_PER_WINDOW.
FAST_APPROVAL_S = 60.0
HARD_MAX_PER_WINDOW = 20
MAX_BAD_NONCE = 3             # nonce sbagliati prima di annullare la richiesta
STATUSES = ("pending", "approved", "executed", "failed", "denied", "expired", "cancelled")
ID_RX = re.compile(r"^[0-9a-f]{32}$")
NONCE_RX = re.compile(r"^[0-9a-f]{32}$")

# Liste bianche COPIATE dal broker (RESTART_OK, MODELLO_SWAP al 2026-10-07).
# Il broker resta l'autorita' e rivalida tutto dopo la firma; queste servono a
# non mandare al telefono una richiesta che il broker rifiuterebbe comunque.
# Il container del RAG ha il nome dell'impianto (OPS_RAG_CONTAINER, default
# eri-rag-api): un impianto esistente lo fissa al nome che ha sul server.
RAG_CONTAINER = (os.getenv("OPS_RAG_CONTAINER") or "eri-rag-api").strip()
RESTARTABLE = ("llama-swap", "litellm", "mem0-api", "mem0-ingest", RAG_CONTAINER,
               "paperless-ngx")
MODELS = ("qwen38-27b", "gemma-4-31b", "qwen36-35b-a3b", "qwen3.6-27b", "gemma-26b-a4b",
          "paddleocr-vl-1.6", "paddleocr-vl-1.5", "unlimited-ocr", "bge-m3", "bge-m3-cpu")
PROJECT_RX = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")   # mai un'opzione


@dataclass(frozen=True)
class Approvable:
    arg: str
    choices: Tuple[str, ...]
    phrase: str           # «ERI chiede: <phrase> <arg>?»
    done: str             # «Fatto: <done> <arg>»
    timeout_s: float      # attesa massima dell'esecuzione sul broker


# SOLO livello 1 del broker, un argomento da lista bianca. Niente pi-session
# (root per delega), llama-test, prune-images, compose-down, confirm: lo
# stesso elenco APPROVABILI della patch del broker.
VERBS: Dict[str, Approvable] = {
    "restart": Approvable("container", RESTARTABLE, "riavviare", "riavviato", 90.0),
    "model-load": Approvable("modello", MODELS, "caricare il modello", "caricato il modello", 200.0),
    "model-unload": Approvable("modello", MODELS, "scaricare il modello", "scaricato il modello", 80.0),
    "compose-up": Approvable("progetto", (), "avviare il progetto compose", "avviato il progetto", 320.0),
}


class ApprovalArgError(ValueError):
    pass


def validate(verb: str, arg: str) -> Tuple[str, str]:
    verb = (verb or "").strip()
    arg = (arg or "").strip()
    spec = VERBS.get(verb)
    if spec is None:
        raise ApprovalArgError("verbo non ammesso. Verbi: " + ", ".join(VERBS))
    if not arg:
        hint = f" ({', '.join(spec.choices)})" if spec.choices else ""
        raise ApprovalArgError(f"'{verb}' vuole l'argomento {spec.arg}{hint}.")
    if spec.choices:
        if arg not in spec.choices:
            raise ApprovalArgError(f"{spec.arg} non ammesso. Ammessi: {', '.join(spec.choices)}.")
    elif not PROJECT_RX.match(arg) or arg in (".", ".."):
        raise ApprovalArgError(f"nome di {spec.arg} non valido (usa stato_server compose-list).")
    return verb, arg


def describe(verb: str, arg: str) -> str:
    spec = VERBS.get(verb)
    return f"{spec.phrase} {arg}" if spec else f"{verb} {arg}"


# ── configurazione ──────────────────────────────────────────────────────────

def _csv(name: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


def ttl_s() -> float:
    try:
        return max(30.0, min(float(os.getenv("OPS_APPROVAL_TTL_S", TTL_S)), TTL_MAX_S))
    except ValueError:
        return TTL_S


def key_file() -> str:
    return os.getenv("OPS_APPROVAL_KEY_FILE", "").strip() or DEFAULT_KEY_FILE


def load_key() -> Optional[bytes]:
    """La chiave HMAC condivisa col broker, o None (fail-closed).

    Stesse regole del broker: file vero (non un collegamento), non leggibile
    da gruppo/altri, esadecimale, almeno 32 byte."""
    path = key_file()
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077:
        log.error("chiave delle approvazioni rifiutata: deve essere un file 600 (non un collegamento)")
        return None
    try:
        with open(path, "rb") as f:
            key = bytes.fromhex(f.read().decode("ascii").strip())
    except (OSError, ValueError, UnicodeDecodeError):
        log.error("chiave delle approvazioni illeggibile")
        return None
    return key if len(key) >= 32 else None


def approver_tokens() -> Tuple[str, ...]:
    """OPS_APPROVER_TOKENS ∪ the phones chosen from the dashboard (ops_devices.py)."""
    from . import ops_devices
    return ops_devices.names("approve")


def configured() -> bool:
    """Senza chiave o senza token approvatori la funzione non esiste: lo
    strumento non si registra e l'endpoint risponde 503."""
    return bool(approver_tokens()) and load_key() is not None


def web_approver(p: Optional[Principal]) -> bool:
    """La web chat del proprietario con login VERO (SPEC §26.3): il principal
    `web:<owner>` con identity_source `oidc` (porta OIDC della dashboard,
    e-mail verificata da oauth2-proxy). MAI il percorso break-glass `lan`
    (porta 8769, nessun login): il suo token è `lan:<owner>` e il source è
    `lan`; anche un nome `web:` senza source `oidc` è rifiutato (fail-closed).
    """
    if p is None or p.unrestricted:
        return False
    if p.token_name != f"web:{p.user_id}":
        return False
    if getattr(p, "identity_source", "") != "oidc":
        return False
    from . import authz
    return authz.is_owner(p, "OPS_OWNERS")


def can_approve(p: Optional[Principal]) -> bool:
    """Solo il token dell'app del proprietario (nomi in OPS_APPROVER_TOKENS)
    o la web chat del proprietario con login vero (`web_approver`, SPEC §26.3).
    Mai un token `all`, mai un nome non elencato: anche un token del proprietario
    usato da un altro agente (Hermes, Open WebUI) NON approva."""
    if p is None or p.unrestricted:
        return False
    if web_approver(p):
        return True
    if not is_approver_token(p):
        return False
    from . import authz
    return authz.is_owner(p, "OPS_OWNERS")


# ── firma per il broker ─────────────────────────────────────────────────────

def sign(key: bytes, aid: str, verb: str, arg: str, exp: int) -> str:
    """Stesso messaggio della patch del broker (hermes-ops-approvazione.patch)."""
    msg = f"v1|brain-assist|{aid}|{verb}|{arg}|{exp}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def broker_command(key: bytes, aid: str, verb: str, arg: str, now: Optional[float] = None) -> str:
    exp = int(now if now is not None else time.time()) + BROKER_TTL_S
    return f"approvato {aid} {exp} {sign(key, aid, verb, arg, exp)} {verb} {arg}"


# ── archivio ────────────────────────────────────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, token_name TEXT, requester TEXT NOT NULL,
  channel TEXT NOT NULL, session_id TEXT, verb TEXT NOT NULL, arg TEXT NOT NULL,
  nonce TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL,
  decided_at REAL, decided_by TEXT, bad_nonce INTEGER NOT NULL DEFAULT 0,
  finished REAL, rc INTEGER, result TEXT, notification_id TEXT)"""


# One row per item of a batch decision (counts-only: no argument, no result text).
_AUDIT_SCHEMA = """CREATE TABLE IF NOT EXISTS approval_audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, batch_id TEXT NOT NULL, group_id TEXT,
  approval_id TEXT NOT NULL, person TEXT NOT NULL, token_name TEXT, decision TEXT NOT NULL,
  result TEXT NOT NULL, code TEXT, kind TEXT, class TEXT)"""


def _store() -> str:
    return os.getenv("OPS_APPROVALS_STORE", "/data/ops_approvals.sqlite")


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute(_SCHEMA)
    # Approvals of other kinds (MCP write tools, SPEC §19): `kind`, the
    # human-readable `label` and the JSON `payload` the executor needs.
    c.execute(_AUDIT_SCHEMA)
    cols = {r[1] for r in c.execute("PRAGMA table_info(approvals)")}
    # Routing and in-chat display (2026-10-08): the app it belongs to, where it
    # was asked (conversation), who asked (agent), the parameters to show, the
    # push texts (sent later if the in-chat viewer leaves), and whether it was
    # shown in the chat (`inline`) / pushed (`pushed`).
    for col, ddl in (("kind", "TEXT NOT NULL DEFAULT 'ops'"), ("label", "TEXT"), ("payload", "TEXT"),
                     ("app", "TEXT"), ("conversation_id", "TEXT"), ("agent", "TEXT"),
                     ("params", "TEXT"), ("title", "TEXT"), ("body", "TEXT"), ("summary", "TEXT"),
                     ("inline", "INTEGER NOT NULL DEFAULT 0"), ("pushed", "INTEGER NOT NULL DEFAULT 0"),
                     # 2026-10-10: the outcome was dispatched (cards, conversation,
                     # auto-resume) — at most once. Rows older than the column
                     # count as dispatched (DEFAULT 1); new rows are inserted with 0.
                     ("settled", "INTEGER NOT NULL DEFAULT 1"),
                     # SPEC §54.5: the WORK space of a request (NULL = personal)
                     # and the member who asked (its `owner` is the work scope)
                     ("space_id", "TEXT"), ("requested_by", "TEXT"),
                     # batch approvals: the group a request belongs to (NULL = never
                     # grouped), the key it was grouped under, its risk flag, the
                     # short fingerprint of the frozen action, and the client's
                     # batch decision id that decided it
                     ("group_id", "TEXT"), ("batch_key", "TEXT"), ("risk", "TEXT"),
                     ("fp", "TEXT"), ("batch_id", "TEXT")):
        if col not in cols:
            c.execute(f"ALTER TABLE approvals ADD COLUMN {col} {ddl}")
    return c


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _db() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def _write(sql: str, args: tuple = ()) -> int:
    with _db() as c:
        return c.execute(sql, args).rowcount


def get(aid: str) -> Optional[Dict[str, Any]]:
    if not ID_RX.match(aid or ""):
        return None
    r = _rows("SELECT * FROM approvals WHERE id=?", (aid,))
    return r[0] if r else None


def expire_old(now: Optional[float] = None) -> int:
    return _write("UPDATE approvals SET status='expired' WHERE status='pending' AND expires<?",
                  (now if now is not None else time.time(),))


def _text(r: Dict[str, Any]) -> str:
    return r.get("label") or describe(r["verb"], r["arg"])


# ── spaces (SPEC §54.5) ─────────────────────────────────────────────────────

def _as_person(p: Optional[Principal]) -> Optional[Principal]:
    """The person behind a work-space principal, for the per-token checks
    (approver devices are registered by the person, not by the work scope)."""
    if p is None or getattr(p, "space", None) is None:
        return p
    from . import spaces
    who = spaces.person(p)
    return replace(p, user_id=who, scopes=(who,), declared_scope=who, writable=None, speaker="",
                   space=None)


def target(row: Dict[str, Any]) -> str:
    """Whose phone a request (and its outcome) goes to: the owner, or the
    member who asked in a work space."""
    return (row.get("requested_by") or row["owner"]) if row.get("space_id") else row["owner"]


def _sp_kw(row: Dict[str, Any]) -> Dict[str, Any]:
    """`notify(..., **_sp_kw(row))`: the space of a work request (nothing for a
    personal one, so the call is exactly as before)."""
    return {"space": {"id": row["space_id"]}} if row.get("space_id") else {}


def mine(row: Optional[Dict[str, Any]], p: Optional[Principal]) -> bool:
    """`p` asked for this request. A work request belongs to the member who
    asked — from that space, or from their personal profile (the phone that
    gets the push) — never to the other members of the space."""
    if row is None or p is None:
        return False
    from . import spaces
    if row.get("space_id"):
        sid = spaces.space_id(p)
        return sid in (None, row["space_id"]) and spaces.person(p) == row.get("requested_by")
    return p.user_id == row.get("owner") and spaces.space_id(p) is None


def _mine_sql(p: Principal, all_spaces: bool = False) -> Tuple[str, tuple]:
    from . import spaces
    sid = spaces.space_id(p)
    if sid is not None:
        return "owner=? AND space_id=? AND requested_by=?", (p.user_id, sid, spaces.person(p))
    if all_spaces:
        return ("((owner=? AND space_id IS NULL) OR (space_id IS NOT NULL AND requested_by=?))",
                (p.user_id, p.user_id))
    return "owner=? AND space_id IS NULL", (p.user_id,)


def public(r: Dict[str, Any], with_nonce: bool = False) -> Dict[str, Any]:
    now = time.time()
    d = {"id": r["id"], "kind": r.get("kind") or "ops", "verb": r["verb"], "arg": r["arg"],
         "text": _text(r),
         "requester": r["requester"], "channel": r["channel"], "status": r["status"],
         "created": r["created"], "expires": r["expires"],
         "expires_in": max(0, int(r["expires"] - now)) if r["status"] == "pending" else 0,
         "decided_at": r.get("decided_at"), "finished": r.get("finished"),
         "rc": r.get("rc"), "result": r.get("result")}
    if r.get("result"):
        # human outcome; the raw `result` stays for «Dettagli tecnici»
        d["summary"] = r.get("summary") or summarize(r.get("result"))
        if r["status"] in ("executed", "failed"):
            # compact outcome row (SPEC «batch approvals»): status, one sentence, readable fields
            from . import approval_batch
            d["display"] = approval_batch.display_of(r.get("result"), r["status"] == "executed", d["summary"])
    if r.get("group_id"):
        d["group_id"] = r["group_id"]
        d["risk"] = r.get("risk") or "normal"
    if str(r.get("decided_by") or "").startswith("policy:"):
        d["auto_rule"] = str(r["decided_by"])[7:]      # SPEC §225: approved by the policy, not by a person
    if with_nonce and r["status"] == "pending":
        d["nonce"] = r["nonce"]
        if r.get("fp"):
            d["fingerprint"] = r["fp"]
    return d


# ── human outcome (2026-10-08) ──────────────────────────────────────────────

_NAME_KEYS = ("title", "titolo", "name", "nome", "label", "path", "id")
_SUMMARY_KEYS = ("summary", "riepilogo", "message", "messaggio")
_HEADER_RX = re.compile(r"^\[[^\]\n]{1,120}\]\s*\n")


def _names(items: list, n: int = 4) -> List[str]:
    out = []
    for it in items:
        if isinstance(it, str):
            name = it
        elif isinstance(it, dict):
            name = next((str(it[k]) for k in _NAME_KEYS if isinstance(it.get(k), (str, int)) and it.get(k) != ""), "")
        else:
            name = str(it) if isinstance(it, (int, float)) else ""
        name = " ".join(name.split())
        if name:
            out.append(name[:60])
        if len(out) >= n:
            break
    return out


def _label(key: str) -> str:
    k = str(key).replace("_", " ").strip()
    return k[:1].upper() + k[1:]


def summarize(result: Any, limit: int = 300) -> str:
    """A short human outcome of a tool result: its own `summary` if it has
    one, else counts and a few names from JSON; plain text as is (clipped).
    Never raw JSON."""
    if result is None:
        return ""
    text = str(result).strip()
    text = _HEADER_RX.sub("", text, count=1).strip()
    data: Any = None
    if text[:1] in "{[":
        try:
            data = json.loads(text)
        except ValueError:
            data = None
            if text[:1] in "{[":
                return ""            # truncated JSON: nothing readable to say
    if data is None:
        line = " ".join(text.split())
        return line if len(line) <= limit else line[:limit - 1] + "…"
    parts: List[str] = []
    if isinstance(data, dict):
        for k in _SUMMARY_KEYS:
            if isinstance(data.get(k), str) and data[k].strip():
                v = " ".join(data[k].split())
                return v if len(v) <= limit else v[:limit - 1] + "…"
        for k, v in data.items():
            if isinstance(v, bool):
                if str(k).lower() in ("ok", "success") and v is False:
                    parts.append("non riuscito")
                continue
            if isinstance(v, (int, float)):
                parts.append(f"{_label(k)}: {v:g}" if isinstance(v, float) else f"{_label(k)}: {v}")
            elif isinstance(v, list):
                if not v:
                    continue
                names = _names(v)
                more = "…" if len(v) > len(names) and names else ""
                parts.append(f"{_label(k)}: {len(v)}" + (f" ({', '.join(names)}{more})" if names else ""))
            elif isinstance(v, str) and k in ("status", "stato", "error", "errore") and v:
                parts.append(f"{_label(k)}: {' '.join(v.split())[:80]}")
    elif isinstance(data, list):
        names = _names(data)
        parts.append(f"{len(data)} elementi" + (f": {', '.join(names)}{'…' if len(data) > len(names) else ''}"
                                                 if names else ""))
    out = " · ".join(parts)
    return out if len(out) <= limit else out[:limit - 1] + "…"


def assistant_name() -> str:
    from .config import assistant_name as _name
    return _name()


def origin(ctx: Any) -> Dict[str, Any]:
    """Where a tool call asking for an approval comes from (merged into the
    `channel` dict given to `create`/`create_custom`): the conversation, the
    declared client (`chat`, `assist`...) and the agent of the turn."""
    sess = getattr(ctx, "session", None)
    conv = getattr(ctx, "conversation", None) or {}
    out = {"conversation_id": conv.get("id") or getattr(sess, "conversation_id", None),
           "client": getattr(sess, "client", "") or "",
           "agent": getattr(ctx, "agent_name", "") or ""}
    if (getattr(ctx, "channel", None) or {}).get("auto_resume"):
        out["auto_resume"] = True
    return out


def origin_app(kind: str, channel: Dict[str, Any]) -> str:
    """The app the request belongs to: server actions -> Second Brain; ERI
    Code and anything asked from a chat -> ERI Chat; the rest -> Second Brain."""
    if kind == "ops":
        return "brain"
    ch = str((channel or {}).get("channel") or "").lower()
    client = str((channel or {}).get("client") or "").lower()
    if kind == "code" or ch == "code" or client == "chat":
        return "chat"
    return "brain"


# Parameter names that carry a confirmation token, a code or a secret: they
# never reach an approval text, a notification or a card (2026-10-24: the
# fallback label printed a preview's «gettone»).
SECRET_KEY_RX = re.compile(r"(^|_)(token|tokens|gettone|gettoni|codice|code|nonce|secret|segreto|"
                           r"password|passwd|api_?key|otp|"
                           # §394: «codice_conferma» (media server) ended in «conferma», not in a
                           # secret word: its preview was never stored and the confirm was
                           # labelled by the model. Only the compounds, never a bare «confirm» flag.
                           r"(codice|code|token|gettone)_(conferma|confirm|confirmation)|"
                           r"(conferma|confirm|confirmation)_(codice|code|token|gettone))$", re.I)


def is_secret_key(key: Any) -> bool:
    return bool(SECRET_KEY_RX.search(str(key or "").strip()))


def _fingerprint(kind: str, verb: str, arg: str, payload_json: Optional[str]) -> str:
    """Fingerprint for duplicate/recently-refused checks: verb, arg, and payload hash.

    For MCP (kind='mcp'): parses payload to extract server, tool, redacted args.
    For others: verb + arg + payload."""
    if kind == "mcp" and payload_json:
        try:
            payload = json.loads(payload_json)
            server_id = payload.get("server_id") or ""
            tool = payload.get("tool") or ""
            args = payload.get("args") or {}
            args_redacted = redact_params(args)
            preview = payload.get("preview") or {}
            preview_redacted = {k: v for k, v in preview.items()
                               if k != "args"}
            if "args" in preview:
                preview_redacted["args"] = redact_params(preview.get("args", {}))
            key = [server_id, tool, args_redacted, preview_redacted]
        except (ValueError, TypeError, AttributeError):
            key = [verb, arg, payload_json]
    else:
        key = [verb, arg, payload_json or ""]
    return json.dumps(key, sort_keys=True, ensure_ascii=False)


# Time window for recently_refused check (2026-10-25): 30 minutes
RECENT_REFUSED_S = 1800.0


def redact_params(params: Any) -> Dict[str, Any]:
    """`params` without the token/code/secret keys (top level), for any text
    a person or a model reads. The frozen payload keeps them."""
    if not isinstance(params, dict):
        return {}
    return {k: v for k, v in params.items() if not is_secret_key(k)}


def params_text(params: Any, limit: int = 6) -> str:
    """Human lines for the parameters: `name: value`, nothing when empty
    (never a raw `{}`). Token, code and secret keys are left out."""
    params = redact_params(params)
    if not params:
        return ""
    out = []
    for k, v in list(params.items())[:limit]:
        if v in (None, "", [], {}):
            continue
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        v = " ".join(str(v).split())
        out.append(f"{str(k).replace('_', ' ')}: {v[:80] + '…' if len(v) > 80 else v}")
    if len(params) > limit:
        out.append(f"(+{len(params) - limit})")
    return "\n".join(out)


def _requester(p: Principal, channel: Dict[str, Any]) -> Tuple[str, str]:
    ch = str((channel or {}).get("channel") or "app")[:20]
    who = p.display_name or p.user_id.capitalize()
    return f"ERI per {who} ({ch})", ch


async def create(p: Principal, channel: Dict[str, Any], session_id: Optional[str],
                 verb: str, arg: str, *, title: str = "", body: str = "") -> Dict[str, Any]:
    """Crea la richiesta e manda la notifica. Restituisce `{status, row?, error?}`:
    `created` | `duplicate` (identica gia' in attesa: nessuna notifica nuova) |
    `too_many` | `undelivered` (la notifica non e' arrivata: richiesta annullata)."""
    verb, arg = validate(verb, arg)
    text = describe(verb, arg)
    mins = max(1, round(ttl_s() / 60))
    who = str((channel or {}).get("agent") or "").strip() or assistant_name()
    tail = (f"Sul server: «{verb} {arg}». "
            f"Scade fra {mins} minut{'o' if mins == 1 else 'i'}. "
            + ("Proposta da ERI dopo un avviso: approva solo se la diagnosi ti torna." if body.strip()
               else "Se non l'hai chiesto tu, nega."))
    # SPEC §164: proactive ERI's diagnosis is the card's text (one notification)
    return await _create(p, channel, session_id, verb, arg, "ops", None, None,
                         title or f"{who} vuole {text}",
                         (f"{body.strip()[:780]}\n\n{tail}" if body.strip() else tail),
                         "proactive" if body else "azione_server")


# Executors of the other kinds: kind -> async fn(row) -> (ok, title, body).
# Registered by the modules that create those approvals (mcp_client).
EXECUTORS: Dict[str, Any] = {}


def register_executor(kind: str, fn) -> None:
    EXECUTORS[kind] = fn


def cancel(aid: str, reason: str) -> bool:
    """Withdraw a request still pending (its requester no longer waits)."""
    return _write("UPDATE approvals SET status='cancelled', result=? WHERE id=? AND status='pending'",
                  (reason[:200], aid)) == 1


# Optional: kind -> async fn(row) called right after a «Deny» (the requester
# is told at once instead of waiting for its own timeout, e.g. ERI Code).
DENY_HANDLERS: Dict[str, Any] = {}


def register_deny_handler(kind: str, fn) -> None:
    DENY_HANDLERS[kind] = fn


# Optional: kind -> async fn(row) called once a request of that kind is settled
# (executed, failed, denied, expired), after the cards update: the requester
# learns any outcome, the expiry included (SPEC §144, `code_task`).
OUTCOME_HANDLERS: Dict[str, Any] = {}


def register_outcome_handler(kind: str, fn) -> None:
    OUTCOME_HANDLERS[kind] = fn


# SPEC §157.3: kind -> fn(row) recording «allow this for the rest of the
# session» when a request offering it (`remember`) is approved with it.
REMEMBER_HANDLERS: Dict[str, Any] = {}


def register_remember_handler(kind: str, fn) -> None:
    REMEMBER_HANDLERS[kind] = fn


# ── an image on the card (SPEC §157.3) ──────────────────────────────────────
# A JPEG next to the store, one per request, readable only by whoever may see
# the request (`mine`); removed by the sweeper after IMAGE_TTL_S.
IMAGE_TTL_S = 86400.0
IMAGE_MAX_BYTES = 2 * 1024 * 1024


def image_dir() -> str:
    return os.getenv("OPS_APPROVAL_IMAGES") or os.path.join(os.path.dirname(_store()) or ".",
                                                            "approval_images")


def image_path(aid: str) -> Optional[str]:
    if not ID_RX.match(aid or ""):
        return None
    return os.path.join(image_dir(), f"{aid}.jpg")


def _save_image(aid: str, raw: bytes) -> None:
    path = image_path(aid)
    if path is None or not raw or len(raw) > IMAGE_MAX_BYTES or raw[:3] != b"\xff\xd8\xff":
        return
    os.makedirs(os.path.dirname(path), exist_ok=True, mode=0o700)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.replace(path + ".tmp", path)


def _prune_images(now: Optional[float] = None) -> int:
    d = image_dir()
    if not os.path.isdir(d):
        return 0
    now = now if now is not None else time.time()
    n = 0
    for name in os.listdir(d):
        p = os.path.join(d, name)
        try:
            if now - os.path.getmtime(p) > IMAGE_TTL_S:
                os.unlink(p)
                n += 1
        except OSError:
            continue
    return n


def _extras(row: Dict[str, Any], meta: Dict[str, Any]) -> Dict[str, Any]:
    """`image` (the path of the card's picture) and `remember` (the label of
    the «allow for this session» choice, while pending) when the request has them."""
    out: Dict[str, Any] = {}
    p = image_path(row.get("id") or "")
    if meta.get("image") and p and os.path.isfile(p):
        out["image"] = f"/v1/app/approvals/{row['id']}/image"
    if meta.get("remember") and row.get("status") == "pending":
        out["remember"] = str(meta["remember"])
    if row.get("kind") == "mcp" and row.get("status") in ("executed", "failed"):
        from . import outcome_check          # SPEC §420: only with the flag `on`
        v = outcome_check.visible(row)
        if v:
            out["outcome_check"] = v
    return out


def store_outcome_check(aid: str, verdict: Dict[str, Any]) -> None:
    """SPEC §420: keep the outcome-check verdict in the row's JSON payload (not in `result`, which is
    the raw tool text). Never raises."""
    try:
        r = get(aid)
        d = _payload_dict((r or {}).get("payload"))
        if r is None or not d:
            return
        d["outcome_check"] = verdict
        _write("UPDATE approvals SET payload=? WHERE id=?", (json.dumps(d, ensure_ascii=False, sort_keys=True), aid))
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONE %s: outcome check not stored", aid)


async def create_custom(p: Principal, channel: Dict[str, Any], session_id: Optional[str], kind: str,
                        verb: str, arg: str, label: str, payload: Dict[str, Any], title: str,
                        body: str, source: str, open_link: Optional[str] = None,
                        params: Optional[Dict[str, Any]] = None,
                        expires_in: Optional[float] = None, image: Optional[bytes] = None,
                        remember: str = "", batch: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """An approval of another kind (e.g. an MCP write tool): same store,
    nonce, phone flow, limits and endpoint as the server actions; on
    approval `EXECUTORS[kind](row)` runs instead of the broker. `payload` is
    what will be executed, frozen now: approving cannot change it.
    `expires_in` (s), when given, shortens the request's life below `ttl_s()`
    (a two-step confirm whose preview token expires sooner).
    SPEC §157.3: `image` (JPEG bytes, e.g. the browser page with the element
    to click outlined) is shown on the card (`image`, GET …/{id}/image);
    `remember` (a label such as «Consenti su example.org per questa
    sessione») offers a second «Approve» that also calls
    `REMEMBER_HANDLERS[kind](row)` — only for kinds that registered one."""
    if kind == "ops" or kind not in EXECUTORS:
        raise ValueError(f"unknown approval kind {kind!r}")
    if kind == "credential":
        remember = ""                                     # never rememberable (SPEC §232)
    if remember and kind not in REMEMBER_HANDLERS:
        remember = ""
    return await _create(p, channel, session_id, verb[:40], arg[:120], kind, label[:200],
                         json.dumps(payload, ensure_ascii=False, sort_keys=True), title, body, source,
                         open_link=open_link, params=params, expires_in=expires_in, image=image,
                         remember=remember[:120], batch=batch)


def _fast_approved(r: Dict[str, Any]) -> bool:
    return (r.get("status") in ("approved", "executed", "failed") and r.get("decided_at") is not None
            and float(r["decided_at"]) - float(r["created"]) <= FAST_APPROVAL_S)


def window_limit(who_w: str, who_a: tuple, now: float) -> Optional[Dict[str, Any]]:
    """None when one more request fits the window, else the `too_many` result
    with `limit: "window"`, `max`, `window_s` and `retry_after_s` (when the
    oldest request that counts leaves the window). SPEC §171."""
    # approved by the policy (SPEC §225) = not a question: never counts
    rows = _rows(f"SELECT created, status, decided_at, group_id FROM approvals WHERE {who_w} AND created>? "
                 "AND COALESCE(decided_by,'') NOT LIKE 'policy:%' ORDER BY created", (*who_a, now - WINDOW_S))
    seen_groups: set = set()
    kept = []
    for r in rows:                         # a group is one question: its first row only
        g = r.get("group_id")
        if g:
            if g in seen_groups:
                continue
            seen_groups.add(g)
        kept.append(r)
    rows = kept
    counted = [r for r in rows if not _fast_approved(r)]
    if len(counted) >= MAX_PER_WINDOW:
        oldest = float(counted[len(counted) - MAX_PER_WINDOW]["created"])
    elif len(rows) >= HARD_MAX_PER_WINDOW:
        oldest = float(rows[len(rows) - HARD_MAX_PER_WINDOW]["created"])
    else:
        return None
    return {"status": "too_many", "limit": "window", "max": MAX_PER_WINDOW, "window_s": WINDOW_S,
            "retry_after_s": max(1.0, oldest + WINDOW_S - now)}


def _fp(kind: str, verb: str, arg: str, payload: Optional[str], label: Optional[str]) -> str:
    from . import approval_batch
    return approval_batch.fingerprint(kind, verb, arg, payload, label or "")


def _payload_dict(payload: Optional[str]) -> Dict[str, Any]:
    try:
        d = json.loads(payload or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def batchable_row(r: Dict[str, Any]) -> bool:
    """True when this request may be decided inside a batch (SPEC «batch approvals»)."""
    from . import approval_batch
    pl = _payload_dict(r.get("payload"))
    return not approval_batch.no_batch_reason(r.get("kind") or "ops", r["verb"], r["arg"],
                                              bool(_meta(r).get("destructive")), pl)


def _grouping(p: Principal, channel: Dict[str, Any], session_id: Optional[str], kind: str, verb: str,
              arg: str, payload: Optional[str], label: Optional[str], params: Optional[Dict[str, Any]],
              batch: Optional[Dict[str, Any]], who_w: str, who_a: tuple, now: float) -> Optional[Dict[str, Any]]:
    """The group a new request belongs to: `{group_id, batch_key, risk, joined}`,
    None when it is never grouped (`no_batch` kinds/classes, no conversation or
    session to scope it), or a `too_many` result when the group is full."""
    from . import approval_batch as ab, spaces
    batch = batch or {}
    pl = _payload_dict(payload)
    if ab.no_batch_reason(kind, verb, arg, bool(batch.get("destructive")), pl):
        return None
    channel = channel or {}
    scope = (str(channel.get("conversation_id") or "")[:64] or str(session_id or "")
             or str(pl.get("session_id") or ""))
    if not scope:
        return None
    agent = str(channel.get("agent") or "").strip()[:60]
    bkey = str(batch.get("key") or arg)[:120]
    key = ab.group_key(p.user_id, spaces.space_id(p) or "", scope, agent, kind, bkey)
    open_rows = _rows("SELECT id, group_id, arg FROM approvals WHERE batch_key=? AND status='pending' "
                      "AND expires>? AND created>? ORDER BY created",
                      (key, now, now - ab.GROUP_JOIN_WINDOW_S))
    if open_rows:
        if len(open_rows) >= ab.BATCH_MAX:
            return {"status": "too_many", "limit": "batch", "max": ab.BATCH_MAX}
        used = _rows(f"SELECT COUNT(*) AS n FROM approvals WHERE {who_w} AND created>? AND group_id IS NOT NULL",
                     (*who_a, now - WINDOW_S))
        if used and used[0]["n"] >= ab.GROUP_ROWS_PER_WINDOW:
            return {"status": "too_many", "limit": "window", "max": ab.GROUP_ROWS_PER_WINDOW,
                    "window_s": WINDOW_S, "retry_after_s": WINDOW_S}
        return {"group_id": open_rows[0]["group_id"], "batch_key": key, "joined": True,
                "risk": ab.risk_of(params, arg, open_rows[0]["arg"])}
    return {"group_id": uuid.uuid4().hex, "batch_key": key, "joined": False,
            "risk": ab.risk_of(params, arg, None)}


async def _create(p: Principal, channel: Dict[str, Any], session_id: Optional[str], verb: str,
                  arg: str, kind: str, label: Optional[str], payload: Optional[str], title: str,
                  body: str, source: str, open_link: Optional[str] = None,
                  params: Optional[Dict[str, Any]] = None,
                  expires_in: Optional[float] = None, image: Optional[bytes] = None,
                  remember: str = "", batch: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    now = time.time()
    expire_old(now)
    from . import spaces
    sid = spaces.space_id(p)
    who_w, who_a = _mine_sql(p)
    # Fingerprint for duplicate and recently-refused checks (2026-10-25)
    fp = _fingerprint(kind, verb, arg, payload)
    # «Same request» = same action, whatever its confirmation token (a new
    # preview of the same item gives a new token)
    same = [r for r in _rows(f"SELECT * FROM approvals WHERE {who_w} AND verb=? AND arg=? "
                             "AND status='pending' AND kind=?", (*who_a, verb, arg, kind))
            if _fingerprint(r["kind"], r["verb"], r["arg"], r.get("payload")) == fp]
    if not same and kind == "mcp" and (channel or {}).get("auto_resume"):
        # SPEC §225: an automatic turn asking for the same TOOL while one such
        # request is still waiting (other arguments): one question is enough
        same = _rows(f"SELECT * FROM approvals WHERE {who_w} AND verb=? AND arg=? AND status='pending' "
                     "AND kind=?", (*who_a, verb, arg, kind))
    if same:
        return {"status": "duplicate", "row": same[0]}

    # Recently refused check (2026-10-25): auto_resume=True channel only
    if (channel or {}).get("auto_resume"):
        recent_refused = _rows(f"SELECT * FROM approvals WHERE {who_w} AND verb=? AND arg=? "
                               "AND kind=? AND status IN ('expired', 'denied') AND created>?",
                               (*who_a, verb, arg, kind, now - RECENT_REFUSED_S))
        for row in recent_refused:
            # SPEC §225: an automatic turn does not re-ask the same TOOL after a
            # denial/expiry (22 of 26 MCP expiries in 30 days were such repeats
            # with other arguments); ops/code keep the exact-fingerprint match
            if kind == "mcp" or _fingerprint(row["kind"], row["verb"], row["arg"], row.get("payload")) == fp:
                log.warning("APPROVAZIONI: richiesta simile negata/scaduta 30 min fa, rifiutata")
                return {"status": "recently_refused", "row": row}
    grp = _grouping(p, channel, session_id, kind, verb, arg, payload, label, params, batch, who_w, who_a, now)
    if grp and grp.get("status"):
        return grp                       # the group is full / the grouped-rows window is used up
    joined = bool(grp and grp.get("joined"))
    # a group is ONE question: it counts once toward the pending and window limits
    n = _rows(f"SELECT COUNT(DISTINCT COALESCE(group_id, id)) AS n FROM approvals WHERE {who_w} "
              "AND status='pending'", who_a)
    if not joined and n and n[0]["n"] >= MAX_PENDING:
        return {"status": "too_many", "limit": "pending", "max": MAX_PENDING}
    lim = None if joined else window_limit(who_w, who_a, now)
    if lim is not None:
        log.warning("APPROVAZIONI: troppe richieste per %s in %d s", p.user_id, int(WINDOW_S))
        return lim
    aid = uuid.uuid4().hex
    nonce = secrets.token_hex(16)          # 128 bit
    requester, ch = _requester(p, channel)
    life = ttl_s()
    if expires_in is not None:
        life = max(30.0, min(life, float(expires_in)))
    exp = now + life
    channel = channel or {}
    app = origin_app(kind, channel)
    conv = str(channel.get("conversation_id") or "")[:64] or None
    agent = str(channel.get("agent") or "").strip()[:60] or None
    meta: Dict[str, Any] = {"open_link": open_link} if open_link and open_link.startswith("brain://") else {}
    if not meta and conv and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", conv):
        # «Apri» on the phone: the conversation, where the card shows every
        # frozen parameter (2026-10-14; ERI Code passes its session instead)
        meta["open_link"] = f"brain://chat/{conv}"
    if channel.get("auto_resume"):
        # asked by a turn that continued by itself (§26.5): its expiry does not
        # start another automatic turn (no loop without a human in it)
        meta["auto"] = True
    if image:
        meta["image"] = True
    if remember:
        meta["remember"] = remember
    if grp and batch and batch.get("title"):
        meta["batch_title"] = str(batch["title"])[:120]
    _write("INSERT INTO approvals (id, owner, token_name, requester, channel, session_id, verb, arg,"
           " nonce, created, expires, status, kind, label, payload, app, conversation_id, agent,"
           " params, title, body, settled, group_id, batch_key, risk, fp)"
           " VALUES (?,?,?,?,?,?,?,?,?,?,?, 'pending',?,?,?,?,?,?,?,?,?, 0,?,?,?,?)",
           (aid, p.user_id, p.token_name, requester, ch, session_id, verb, arg, nonce, now, exp,
            kind, label, payload, app, conv, agent,
            json.dumps({"params": redact_params(params or {}), **meta}, ensure_ascii=False),
            title[:200], body[:1000],
            (grp or {}).get("group_id"), (grp or {}).get("batch_key"), (grp or {}).get("risk"),
            _fp(kind, verb, arg, payload, label)))
    if sid is not None:
        _write("UPDATE approvals SET space_id=?, requested_by=? WHERE id=?",
               (sid, spaces.person(p), aid))
    if image:
        # written BEFORE the card goes out: a client fetches it at once
        _save_image(aid, image)
    row = get(aid) or {}
    # In the chat the user is looking at: a card there, and no push if that
    # client can approve (SPEC §26.3).
    if await show_inline(row):
        _write("UPDATE approvals SET inline=1 WHERE id=?", (aid,))
        log.info("APPROVAZIONE %s creata in linea: %s %s per %s", aid, verb, arg, p.user_id)
        return {"status": "created", "row": get(aid), "inline": True}
    if joined and _rows("SELECT 1 FROM approvals WHERE group_id=? AND pushed=1 AND status='pending' LIMIT 1",
                        ((grp or {}).get("group_id"),)):
        # a member of a group whose push already went out: no push of its own (one per group)
        _write("UPDATE approvals SET pushed=1 WHERE id=?", (aid,))
        log.info("APPROVAZIONE %s creata nel gruppo %s: %s %s per %s", aid, (grp or {}).get("group_id"), verb, arg, p.user_id)
        return {"status": "created", "row": get(aid), "inline": False, "grouped": True,
                "in_conversation": bool(conv)}
    res = await _push_request(row, source)
    if not res.delivered:
        _write("UPDATE approvals SET status='cancelled', result=? WHERE id=?",
               ("notifica non consegnata", aid))
        log.error("APPROVAZIONE %s annullata: notifica non consegnata (%s)", aid, res.error)
        return {"status": "undelivered", "error": res.error}
    log.info("APPROVAZIONE %s creata: %s %s per %s (app %s)", aid, verb, arg, p.user_id, res.app)
    # The tool text tells the model the truth (§26.3): pushed to which app, and
    # whether the card will also be in the conversation when it is opened.
    ch = (getattr(res, "channels", None) or {}).get("push") or {}
    return {"status": "created", "row": get(aid), "inline": False, "pushed": True,
            "app": ch.get("app") or res.app or "brain", "app_fallback": bool(ch.get("app_fallback")),
            "in_conversation": bool(conv)}


async def record_auto(p: Principal, channel: Dict[str, Any], session_id: Optional[str], kind: str,
                      verb: str, arg: str, label: str, payload: Dict[str, Any], rule: str,
                      params: Optional[Dict[str, Any]] = None) -> Tuple[bool, str, str]:
    """SPEC §225: an action the policy approved. Same table, so the audit trail,
    the digest and the card list show it: `decided_by = policy:<rule>`. Runs the
    kind's executor right away and returns (ok, title, body) to the caller (the
    tool result), with NO outcome push and no automatic turn: nothing was asked."""
    fn = EXECUTORS.get(kind)
    if kind in ("ops", "credential") or fn is None:      # a credential is NEVER automatic (SPEC §232)
        raise ValueError(f"no automatic approval for kind {kind!r}")
    now = time.time()
    aid = uuid.uuid4().hex
    requester, ch = _requester(p, channel)
    channel = channel or {}
    _write("INSERT INTO approvals (id, owner, token_name, requester, channel, session_id, verb, arg,"
           " nonce, created, expires, status, decided_at, decided_by, kind, label, payload, app,"
           " conversation_id, agent, params, title, body, settled)"
           " VALUES (?,?,?,?,?,?,?,?,?,?,?, 'approved', ?, ?, ?,?,?,?,?,?,?,?,?, 1)",
           (aid, p.user_id, p.token_name, requester, ch, session_id, verb[:40], arg[:120],
            secrets.token_hex(16), now, now + 60, now, f"policy:{rule}"[:200], kind, label[:200],
            json.dumps(payload, ensure_ascii=False, sort_keys=True), origin_app(kind, channel),
            str(channel.get("conversation_id") or "")[:64] or None,
            str(channel.get("agent") or "").strip()[:60] or None,
            json.dumps({"params": redact_params(params or {})}, ensure_ascii=False),
            f"auto: {label}"[:200], f"policy {rule}"[:1000]))
    ok, title, body = False, f"Non riuscito: {label}", "executor failed: nothing known"
    row = get(aid) or {}
    try:
        ok, title, body = await fn(row)
    except Exception as e:  # noqa: BLE001 - the audit row must record the failure
        log.exception("APPROVAZIONE %s: esecuzione automatica %s fallita", aid, kind)
        body = f"error ({type(e).__name__})"
    _write("UPDATE approvals SET status=?, finished=?, rc=?, result=?, summary=? WHERE id=?",
           ("executed" if ok else "failed", time.time(), 0 if ok else 1, str(body)[:4000],
            summarize(body), aid))
    log.info("APPROVAZIONE %s automatica (%s): %s %s ok=%s", aid, rule, kind, arg, ok)
    return ok, title, str(body)


REMIND_AFTER_S = 300.0        # a pending push nobody answered gets ONE reminder (SPEC §225)
REMIND_MIN_LEFT_S = 120.0


async def remind(now: Optional[float] = None) -> int:
    """One reminder push for a request that is still pending after
    REMIND_AFTER_S, was pushed (not shown in a chat) and has time left."""
    now = now if now is not None else time.time()
    n = 0
    for r in _rows("SELECT * FROM approvals WHERE status='pending' AND pushed=1 AND inline=0 "
                   "AND created<=? AND expires>?", (now - REMIND_AFTER_S, now + REMIND_MIN_LEFT_S)):
        meta = _meta(r)
        if meta.get("reminded") or (r.get("kind") == "code" and _code_viewers(r)):
            continue
        meta["reminded"] = True
        if _write("UPDATE approvals SET params=? WHERE id=? AND status='pending'",
                  (json.dumps(meta, ensure_ascii=False), r["id"])) != 1:
            continue
        r = {**r, "title": "Ancora in attesa: " + str(r.get("title") or _text(r))}
        try:
            res = await _push_request(r, "reminder")
            n += 1 if res.delivered else 0
        except Exception:  # noqa: BLE001 - a reminder never breaks the sweeper
            log.exception("APPROVAZIONE %s: reminder failed", r["id"])
    return n


def _meta(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        d = json.loads(r.get("params") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _approver_app(owner: str, app: str) -> str:
    """`app` if a phone of that app is registered with an approver token
    (else its Approva would get a 403), otherwise Second Brain."""
    if app == "brain":
        return app
    from . import ops_devices, push
    try:
        regs = [r for r in push.store().load() if r.get("user_id") == owner
                and push.app_of(r) == app and not r.get("stale")]
    except Exception:  # noqa: BLE001
        return "brain"
    for r in regs:
        pr = Principal(user_id=owner, scopes=(owner,), token_name=r.get("token_name") or "",
                       declared_scope=owner)
        if ops_devices.has(pr, "approve"):
            return app
    return "brain"


async def _push_request(row: Dict[str, Any], source: str) -> "notify.DeliveryResult":
    """The push with Approva/Nega, to the request's app."""
    aid = row["id"]
    meta = _meta(row)
    push = {
        "type": "approval",
        "title": row.get("title") or f"{assistant_name()} vuole {_text(row)}",
        "body": row.get("body") or "",
        "deep_link": f"brain://approvals/{aid}",
        # Dati per i tasti Approva/Nega. NON finiscono nell'archivio delle
        # notifiche (inbox registra solo titolo/corpo/link) ne' su WhatsApp.
        "approval": {"id": aid, "nonce": row["nonce"], "verb": row["verb"], "arg": row["arg"],
                     "text": _text(row), "requester": row["requester"], "expires": int(row["expires"])},
    }
    if meta.get("open_link"):
        # where «Apri» leads (e.g. the ERI Code session asking): the phone adds
        # it next to Approva/Nega (SPEC §25.14)
        push["approval"]["open_link"] = meta["open_link"]
    push["approval"].update(_extras(row, meta))
    app = _approver_app(target(row), row.get("app") or "brain")
    res = await notify.notify(target(row), push, channel="push", category="approval",
                              source=source, app=app, **_sp_kw(row))
    if res.delivered:
        _write("UPDATE approvals SET notification_id=?, pushed=1 WHERE id=?", (res.notification_id, aid))
        if row.get("group_id"):
            # one push for the whole group (also for the members that join later)
            _write("UPDATE approvals SET pushed=1 WHERE group_id=? AND status='pending'", (row["group_id"],))
    return res


# ── in-chat display (SPEC §26.3) ────────────────────────────────────────────

def viewer_can_approve(row: Dict[str, Any], p: Optional[Principal]) -> bool:
    if not mine(row, p):
        return False
    pp = _as_person(p)
    if (row.get("kind") or "ops") == "ops":
        return can_approve(pp)
    if (row.get("kind") or "") == "credential":
        # SPEC §232: only the owner's phone; the web login never (the key is on the phone)
        return can_approve(pp) and not web_approver(pp)
    return is_approver_token(pp) or web_approver(pp)


def card(row: Dict[str, Any], p: Optional[Principal] = None) -> Dict[str, Any]:
    """What a chat client shows: the request, texts, parameters, and — only
    for a client whose token can approve — the nonce."""
    meta = _meta(row)
    d = public(row)
    d.update({"title": row.get("title") or "", "body": row.get("body") or "",
              "agent": row.get("agent") or assistant_name(), "params": meta.get("params") or {},
              "params_text": params_text(meta.get("params") or {}),
              "conversation_id": row.get("conversation_id"), "can_approve": False})
    if meta.get("open_link"):
        d["open_link"] = meta["open_link"]
    d.update(_extras(row, meta))
    if row["status"] == "pending" and viewer_can_approve(row, p):
        d["can_approve"] = True
        d["nonce"] = row["nonce"]
        if row.get("fp"):
            d["fingerprint"] = row["fp"]
    if row.get("group_id"):
        d["group_title"] = str(meta.get("batch_title") or "")[:120]
    return d


def _viewers(row: Dict[str, Any]) -> list:
    from . import turns
    return turns.viewers(row["owner"], row.get("conversation_id"), row.get("session_id"))


def _code_session(row: Dict[str, Any]) -> Optional[str]:
    """The ERI Code session a `code` request belongs to (None otherwise, or gc)."""
    if (row.get("kind") or "") != "code":
        return None
    try:
        d = json.loads(row.get("payload") or "{}")
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("action") == "gc":
        return None
    sid = d.get("session_id")
    return str(sid) if sid else None


def _code_viewers(row: Dict[str, Any]) -> list:
    """Principals with the request's Code session on screen (SSE view=1):
    that screen shows the card itself (SPEC §26.3)."""
    sid = _code_session(row)
    if not sid:
        return []
    from .code import service as code_svc
    return code_svc.viewers_of(sid)


async def show_inline(row: Dict[str, Any]) -> bool:
    """Send the card to the clients viewing the conversation the request
    comes from. True if at least one of them can approve (push not needed)."""
    if not row or row.get("status") != "pending":
        return False
    approver = False
    for conn in _viewers(row):
        c = card(row, getattr(conn, "p", None))
        try:
            await conn.send({"type": "approval_request", "conversation_id": row.get("conversation_id"),
                             "approval": c})
        except Exception:  # noqa: BLE001 — a dead socket is not a viewer
            continue
        if c["can_approve"]:
            approver = True
            shown = getattr(conn, "shown_approvals", None)
            if isinstance(shown, set):
                shown.add(row["id"])
    if not approver and any(viewer_can_approve(row, p) for p in _code_viewers(row)):
        approver = True        # the Code screen shows the card (it reads it on `approval_pending`)
    return approver


async def replay_pending(conn: Any, cid: Optional[str] = None) -> None:
    """A client (re)opened a conversation: show its requests still pending."""
    p = getattr(conn, "p", None)
    cid = cid or getattr(conn, "conversation_id", None)
    if p is None or not cid or not available():
        return
    expire_old()
    rows = _rows("SELECT * FROM approvals WHERE owner=? AND conversation_id=? AND status='pending'",
                 (p.user_id, cid))
    for r in rows:
        c = card(r, p)
        try:
            await conn.send({"type": "approval_request", "conversation_id": cid, "approval": c,
                             "replay": True})
        except Exception:  # noqa: BLE001
            return
        if c["can_approve"] and cid == getattr(conn, "conversation_id", None):
            conn.shown_approvals.add(r["id"])


async def viewer_changed(conn: Any) -> None:
    """A client closed, went to background or left the conversation: the
    requests it was showing (and nobody else who can approve is showing) now
    go to the phone as a push."""
    shown = getattr(conn, "shown_approvals", None)
    if not shown:
        return
    from . import turns
    for aid in list(shown):
        r = get(aid)
        if r is None or r["status"] != "pending" or r.get("pushed"):
            shown.discard(aid)
            continue
        if conn in _viewers(r) and turns.is_live(conn):
            continue                                   # still looking at it
        shown.discard(aid)
        if any(viewer_can_approve(r, getattr(v, "p", None)) for v in _viewers(r) if v is not conn):
            continue
        if any(viewer_can_approve(r, q) for q in _code_viewers(r)):
            continue
        res = await _push_request(r, "approval_deferred")
        log.info("APPROVAZIONE %s: chi la vedeva in chat se n'e' andato, push %s", aid,
                 "inviato" if res.delivered else "NON consegnato")


async def code_viewer_gone(sid: str) -> int:
    """The Code screen of session `sid` closed or went to background: its
    requests shown only there (inline, never pushed) go to the phone now,
    once, unless another approving viewer still shows them. Returns how
    many were pushed."""
    if not available():
        return 0
    expire_old()
    n = 0
    for r in _rows("SELECT * FROM approvals WHERE kind='code' AND status='pending' AND inline=1 "
                   "AND pushed=0", ()):
        if _code_session(r) != sid:
            continue
        if any(viewer_can_approve(r, q) for q in _code_viewers(r)):
            continue
        if any(viewer_can_approve(r, getattr(v, "p", None)) for v in _viewers(r)):
            continue
        res = await _push_request(r, "approval_deferred")
        n += 1 if res.delivered else 0
        log.info("APPROVAZIONE %s: la schermata Code non e' piu' aperta, push %s", r["id"],
                 "inviato" if res.delivered else "NON consegnato")
    return n


# ── esecuzione dopo l'approvazione ──────────────────────────────────────────

_TASKS: set = set()


async def drain() -> None:
    """Attende le esecuzioni in corso (test e arresto ordinato)."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)


def _session_note(r: Dict[str, Any], text: str) -> None:
    """The outcome reaches the model's context of the sessions bound to the
    request's conversation (or the session that asked): queued in their
    `inbox`, read at their next turn (also when a turn is running now)."""
    from . import orchestrator
    orchestrator.note_to_sessions(r["owner"], r.get("conversation_id"), r.get("session_id"),
                                  f"(Aggiornamento: {text})")


# Kinds whose outcome goes into the conversation and may continue it (§26.5).
# ERI Code follows its own session: its approvals never start a chat turn; a
# code task started from the chat writes its own notes there (SPEC §144).
NO_RESUME_KINDS = ("code", "code_task")
_BATCH_HELD: Dict[str, List[Tuple[float, Dict[str, Any], str, str, str]]] = {}
_BATCH_OPEN: set = set()          # batch ids whose decision call is still being applied
HOLD_MAX_S = 330.0                # longest an outcome is held (a little over the longest executor timeout)
SETTLE_WINDOW_S = 1800.0      # an expiry found later than this is just recorded


def _claim(aid: str) -> bool:
    """At most one settlement per request (and so at most one auto-resume)."""
    return _write("UPDATE approvals SET settled=1 WHERE id=? AND settled=0", (aid,)) == 1


async def _outcome(r: Dict[str, Any], title: str, body: str, *, push: bool = True) -> None:
    """A request was decided, executed, failed or expired (§26.4, §26.5):
    1. the cards in the chats update (clients move them out of the pinned
       area into the timeline);
    2. a push with the outcome, unless the chat that showed it is still open
       (and never for an expiry: the request's notification times out by itself);
    3. the conversation it came from gets the outcome as a compact entry and,
       when nothing else is running there, the agent continues by itself. Expired
       and cancelled get a silent note only, no continuation (2026-10-25)."""
    if not _claim(r["id"]):
        return
    summary = r.get("summary") or summarize(body)
    if not summary and str(body).lstrip()[:1] in "{[":
        summary = "Dettagli nell'app."          # never raw JSON in a notification
    shown = False
    for conn in _viewers(r):
        try:
            await conn.send({"type": "approval_update", "conversation_id": r.get("conversation_id"),
                             "approval": {**card(r, getattr(conn, "p", None)), "outcome_title": title,
                                          "summary": summary}})
            shown = True
        except Exception:  # noqa: BLE001
            continue
    if _code_viewers(r):
        shown = True               # the Code screen on view updates its card itself
    # Asked and seen in the chat, never pushed, and the chat is still open:
    # the outcome shows there, no push.
    # A batch decision (one call from a screen the person is using) never sends
    # one push per item: the cards update in place and the continuation is one.
    from . import outcome_check
    force = outcome_check.should_push(r)         # SPEC §420: a wrong target is never noise (once: after `_claim`)
    if force or (push and not r.get("batch_id") and not (shown and r.get("inline") and not r.get("pushed"))):
        payload = {"type": "approval_result", "title": title, "body": summary or body,
                   "deep_link": f"brain://approvals/{r['id']}",
                   "approval": {"id": r["id"], "status": r["status"]}}
        try:
            await notify.notify(target(r), payload, channel="push", category="approval",
                                source="azione_server" if (r.get("kind") or "ops") == "ops" else str(r["kind"]),
                                app=_approver_app(target(r), r.get("app") or "brain"), **_sp_kw(r))
        except Exception:  # noqa: BLE001 - a lost push must not lose the outcome below
            log.exception("APPROVAZIONE %s: outcome push failed", r["id"])
    handler = OUTCOME_HANDLERS.get(r.get("kind") or "ops")
    if handler is not None:
        try:
            await handler(r)
        except Exception:  # noqa: BLE001 - the outcome below still reaches the model
            log.exception("APPROVAZIONE %s: outcome handler %s", r["id"], r.get("kind"))
    if (r.get("kind") or "ops") in NO_RESUME_KINDS:
        _session_note(r, f"{title}. {summary or body}".strip())
        return
    # Expired or cancelled: silent note only, no continuation (2026-10-25)
    if r.get("status") in ("expired", "cancelled"):
        from . import autoresume
        try:
            await autoresume.note_only(r, title, summary or body)
        except Exception:  # noqa: BLE001 - never lose the outcome for the model
            log.exception("APPROVAZIONE %s: note_only failed", r["id"])
            _session_note(r, f"{title}. {summary or body}".strip())
        log.info("APPROVAZIONE %s: esito %s (silent note)", r["id"], r["status"])
        return
    # executed/failed/denied: enqueue for debounced turn
    from . import autoresume
    batch_rows = [(r, title, summary, body)]
    bid = r.get("batch_id")
    if bid:
        # A batch: its outcomes are held until the whole decision call is applied AND the last
        # item has finished, then released together, so ONE continuation answers all of them
        # (the 3 s debounce alone would split a batch whose items take longer than that).
        if bid in _BATCH_OPEN or any(x["id"] != r["id"] for x in _rows(
                "SELECT id FROM approvals WHERE batch_id=? AND status='approved'", (bid,))):
            _BATCH_HELD.setdefault(bid, []).append((time.time(), r, title, summary, body))
            log.info("APPROVAZIONE %s: esito trattenuto (batch %s ancora in corso)", r["id"], bid)
            return
        batch_rows = [(x[1], x[2], x[3], x[4]) for x in _BATCH_HELD.pop(bid, [])] + batch_rows
    how = await _resume_all(batch_rows, r)
    if how in ("skipped", "error"):
        _session_note(r, f"{title}. {summary or body}".strip())
    log.info("APPROVAZIONE %s: esito %s nella conversazione: %s", r["id"], r["status"], how)


async def _resume_all(batch_rows: list, r: Optional[Dict[str, Any]] = None) -> str:
    """Hand the outcomes to the auto-resume together (one debounce -> one continuation)."""
    from . import autoresume
    how = "error"
    for br, bt, bs, bb in batch_rows:
        try:
            how = await autoresume.after_approval(br, bt, bs, bb)
        except Exception:  # noqa: BLE001 - never lose the outcome for the model
            log.exception("APPROVAZIONE %s: automatic continuation failed", br["id"])
            how = "error"
        if br is not r and how in ("skipped", "error"):
            _session_note(br, f"{bt}. {bs or bb}".strip())
    return how


async def release_held(now: Optional[float] = None, force_batch: str = "") -> int:
    """Release the held outcomes of batches that are done (no item still `approved`, decision
    call over) or held longer than HOLD_MAX_S (a hung executor must not swallow them)."""
    now = time.time() if now is None else now
    n = 0
    for bid in list(_BATCH_HELD):
        if bid in _BATCH_OPEN and bid != force_batch:
            continue
        held = _BATCH_HELD.get(bid) or []
        running = _rows("SELECT id FROM approvals WHERE batch_id=? AND status='approved'", (bid,))
        if running and held and now - min(h[0] for h in held) < HOLD_MAX_S:
            continue
        _BATCH_HELD.pop(bid, None)
        n += len(held)
        await _resume_all([(h[1], h[2], h[3], h[4]) for h in held])
    return n


async def sweep(now: Optional[float] = None) -> int:
    """Expired requests get their outcome like the others: the card leaves the
    chat and the conversation continues («è scaduta», §26.5). Run every few
    seconds by `start_sweeper`; returns how many were settled."""
    now = now if now is not None else time.time()
    expire_old(now)
    try:
        await release_held(now)
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONI: release of held batch outcomes failed")
    try:
        await remind(now)
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONI: reminder pass failed")
    try:
        _prune_images(now)
    except OSError:
        pass
    rows = _rows("SELECT * FROM approvals WHERE status IN ('expired','cancelled') AND settled=0 "
                 "AND created>?", (now - SETTLE_WINDOW_S,))
    n = 0
    for r in rows:
        if r["status"] == "cancelled":
            # withdrawn (requester gone, push undelivered, wrong nonces): the
            # turn that asked already said so — only the cards update
            if _claim(r["id"]):
                for conn in _viewers(r):
                    try:
                        await conn.send({"type": "approval_update", "conversation_id": r.get("conversation_id"),
                                         "approval": card(r, getattr(conn, "p", None))})
                    except Exception:  # noqa: BLE001
                        continue
            continue
        await _outcome(r, f"Scaduta: {_text(r)}",
                       "Nessuna risposta in tempo: non è stato eseguito nulla.", push=False)
        n += 1
    return n


async def recover(now: Optional[float] = None) -> int:
    """At startup (B6): a request still `approved` was being executed, or was
    about to be, when the process stopped. Whether the action ran is unknown,
    so it is NOT run again (at most once, like the scheduled runs §20): it
    becomes `failed` and the outcome reaches the owner and the chat as for any
    other failure. Older than SETTLE_WINDOW_S: only recorded."""
    now = time.time() if now is None else now
    text = ("Interrotta da un riavvio del server: esito sconosciuto, non è stata rieseguita. "
            "Controlla lo stato e, se serve, chiedila di nuovo.")
    n = 0
    for r in _rows("SELECT * FROM approvals WHERE status='approved'"):
        if _write("UPDATE approvals SET status='failed', finished=?, rc=?, result=?, summary=? "
                  "WHERE id=? AND status='approved'", (now, -1, text, summarize(text), r["id"])) != 1:
            continue
        n += 1
        log.warning("APPROVAZIONE %s interrotta da un riavvio: segnata come fallita", r["id"])
        r = get(r["id"]) or r
        if now - float(r.get("decided_at") or r.get("created") or 0) > SETTLE_WINDOW_S:
            _claim(r["id"])
            continue
        try:
            await _outcome(r, f"Non riuscito: {_text(r)}", text)
        except Exception:  # noqa: BLE001 - recorded anyway
            log.exception("APPROVAZIONE %s: esito dopo il riavvio non consegnato", r["id"])
    return n


_SWEEPER: Optional[asyncio.Task] = None
SWEEP_S = 5.0


async def _sweeper() -> None:
    while True:
        await asyncio.sleep(SWEEP_S)
        workers.beat("approvals")
        try:
            await sweep()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("approvals: sweep failed")


def start_sweeper() -> None:
    """Started in the lifespan (`APPROVALS_SWEEP=0` turns it off, tests drive `sweep`)."""
    global _SWEEPER
    if os.getenv("APPROVALS_SWEEP", "1") in ("0", "false", "no"):
        return
    if _SWEEPER is not None and not _SWEEPER.done():
        return
    try:
        _SWEEPER = workers.supervise("approvals", _sweeper, stale_after=120, critical=True)
    except RuntimeError:
        return


async def stop_sweeper() -> None:
    global _SWEEPER
    if _SWEEPER is not None:
        _SWEEPER.cancel()
        try:
            await _SWEEPER
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _SWEEPER = None


def _explain(rc: int, out: bytes, err: bytes) -> Tuple[bool, str]:
    from .tools import ops
    body = ops.shorten(ops.clean(out), tail=True, n=600)
    first = ops._first_line(err)
    if rc == 0:
        return True, body or "eseguito"
    if rc == 64:
        return False, f"rifiutato dal broker ({first or 'nessun dettaglio'})"
    if rc == 70:
        return False, f"eseguito ma fallito sull'host. {body}".strip()
    if rc == 75:
        return False, "il broker non riesce a scrivere l'audit e rifiuta tutto (fail-closed)"
    if rc == 255:
        return False, f"connessione SSH non riuscita ({first or 'nessun dettaglio'})"
    return False, f"errore inatteso (codice {rc}) {first}".strip()


async def execute(aid: str) -> Dict[str, Any]:
    """Esegue sul broker una richiesta GIA' approvata (stato `approved`)."""
    from .tools import ops
    r = get(aid)
    if r is None or r["status"] != "approved":
        return r or {}
    if (r.get("kind") or "ops") != "ops":
        return await _execute_custom(r)
    spec = VERBS[r["verb"]]
    key = load_key()
    rc, ok, text = -1, False, ""
    if key is None:
        text = "chiave delle approvazioni non disponibile: nulla eseguito"
    else:
        cmd = broker_command(key, aid, r["verb"], r["arg"])
        try:
            rc, out, err = await ops.RUNNER(ops.ssh_argv(cmd), spec.timeout_s)
            ok, text = _explain(rc, out, err)
        except asyncio.TimeoutError:
            text = f"nessuna risposta dal broker in {spec.timeout_s:.0f} s: esito sconosciuto"
        except OSError as e:
            text = f"client SSH non disponibile ({type(e).__name__})"
        # Nel log: id, verbo, argomento, esito. Mai il comando (contiene la firma).
        log.info("APPROVAZIONE %s eseguita: %s %s rc=%s", aid, r["verb"], r["arg"], rc)
    status = "executed" if ok else "failed"
    _write("UPDATE approvals SET status=?, finished=?, rc=?, result=?, summary=? WHERE id=?",
           (status, time.time(), rc, text[:1000], summarize(text), aid))
    r = get(aid) or r
    what = describe(r["verb"], r["arg"])
    if ok:
        await _outcome(r, f"Fatto: {spec.done} {r['arg']}", text[:600])
    else:
        await _outcome(r, f"Non riuscito: {what}", text[:600])
    return r


async def _execute_custom(r: Dict[str, Any]) -> Dict[str, Any]:
    fn = EXECUTORS.get(r["kind"])
    ok, title, body = False, f"Non riuscito: {_text(r)}", "executor not available: nothing executed"
    if fn is not None:
        try:
            ok, title, body = await fn(r)
        except Exception as e:  # noqa: BLE001 - the outcome must reach the phone
            log.exception("APPROVAZIONE %s: esecuzione %s fallita", r["id"], r["kind"])
            body = f"error ({type(e).__name__})"
    _write("UPDATE approvals SET status=?, finished=?, rc=?, result=?, summary=? WHERE id=?",
           ("executed" if ok else "failed", time.time(), 0 if ok else 1, str(body)[:4000],
            summarize(body), r["id"]))
    log.info("APPROVAZIONE %s eseguita: %s %s ok=%s", r["id"], r["kind"], r["arg"], ok)
    if r["kind"] == "mcp":
        # SPEC §235: an approved MCP write is an effect too (same counts-only row, flag-gated);
        # one place for the single and the batch path
        try:
            from . import undo_log
            undo_log.record_approved(r, ok)
        except Exception:  # noqa: BLE001 - the log never fails an execution
            log.exception("APPROVAZIONE %s: undo log not recorded", r["id"])
    r = get(r["id"]) or r
    await _outcome(r, title, str(body)[:600])
    return r


# ── decisione (SOLO dall'endpoint dell'app) ─────────────────────────────────

def available() -> bool:
    """Approvals can be decided at all: approver tokens set, and either the
    server actions are configured or another kind registered an executor."""
    return bool(approver_tokens()) and (load_key() is not None or bool(EXECUTORS))


def is_approver_token(p: Optional[Principal]) -> bool:
    """The app token of a person (names in OPS_APPROVER_TOKENS), never `all`.
    Enough for the approvals of the OTHER kinds, which belong to whoever
    asked; server actions also need `can_approve` (OPS_OWNERS)."""
    from . import ops_devices
    return p is not None and not p.unrestricted and ops_devices.has(p, "approve")


async def decide(p: Principal, aid: str, decision: str, nonce: str, remember: bool = False,
                 batch_id: str = "") -> Dict[str, Any]:
    _guard(p)
    r = get(aid)
    # Richiesta di un altro proprietario = inesistente (nessun indizio).
    if r is None or not mine(r, p):
        raise ApiError(404, "approvals.not_found", "approval request not found")
    if (r.get("kind") or "") == "credential" and decision == "approve":
        # SPEC §232: the approval IS the sealed envelope (POST /v1/app/credentials/{id}/envelope)
        raise ApiError(409, "approvals.credential_relay", "a credential request is approved only with its sealed envelope")
    if (r.get("kind") or "ops") == "ops":
        if not configured():
            raise ApiError(503, "approvals.not_configured", "approvals are not configured on this server")
        if not can_approve(_as_person(p)):
            raise ApiError(403, "approvals.forbidden", "this token cannot approve server actions")
    if r.get("space_id") and decision == "approve":
        # SPEC §54.5: still a member NOW (space.member_gone otherwise)
        from . import spaces
        await spaces.for_person(r.get("requested_by") or "", r["space_id"], p.token_name)
    if not hmac.compare_digest(str(r["nonce"]), str(nonce or "")):
        bad = int(r.get("bad_nonce") or 0) + 1
        if bad >= MAX_BAD_NONCE and r["status"] == "pending":
            _write("UPDATE approvals SET bad_nonce=?, status='cancelled', result=? WHERE id=?",
                   (bad, "troppi nonce errati", aid))
            log.warning("APPROVAZIONE %s annullata: %d nonce errati", aid, bad)
        else:
            _write("UPDATE approvals SET bad_nonce=? WHERE id=?", (bad, aid))
        raise ApiError(403, "approvals.nonce", "wrong nonce for this approval request")
    now = time.time()
    if r["status"] == "pending" and now > r["expires"]:
        _write("UPDATE approvals SET status='expired' WHERE id=? AND status='pending'", (aid,))
        raise ApiError(410, "approvals.expired", "approval request expired")
    if r["status"] != "pending":
        if r["status"] == "expired":
            raise ApiError(410, "approvals.expired", "approval request expired")
        raise ApiError(409, "approvals.decided", f"approval request already {r['status']}")
    new = "approved" if decision == "approve" else "denied"
    # Transizione ATOMICA: due «Approva» in parallelo (notifica + app aperta),
    # uno solo passa. Uso singolo anche qui, prima della firma del broker.
    n = _write("UPDATE approvals SET status=?, decided_at=?, decided_by=?, batch_id=? "
               "WHERE id=? AND status='pending' AND expires>=?",
               (new, now, p.token_name, batch_id or None, aid, now))
    if n != 1:
        cur = get(aid) or r
        if cur["status"] == "expired" or now > cur["expires"]:
            raise ApiError(410, "approvals.expired", "approval request expired")
        raise ApiError(409, "approvals.decided", f"approval request already {cur['status']}")
    log.info("APPROVAZIONE %s %s da %s", aid, new, p.token_name)
    r = get(aid) or r
    if new == "approved" and remember and _meta(r).get("remember"):
        # SPEC §157.3: «allow for this session/site» — recorded BEFORE the
        # execution, which may lead to the next request of the same kind
        fn = REMEMBER_HANDLERS.get(r.get("kind") or "ops")
        if fn is not None:
            try:
                fn(r)
            except Exception:  # noqa: BLE001 - the approval itself stands
                log.exception("APPROVAZIONE %s: remember handler %s", aid, r.get("kind"))
    if new == "approved":
        t = asyncio.create_task(execute(aid))
        _TASKS.add(t)
        t.add_done_callback(_TASKS.discard)
    else:
        handler = DENY_HANDLERS.get(r.get("kind") or "ops")
        if handler is not None:
            try:
                await handler(r)
            except Exception:  # noqa: BLE001 - the denial itself already stands
                log.exception("APPROVAZIONE %s: deny handler %s", aid, r.get("kind"))
        await _outcome(r, f"Negato: {_text(r)}",
                       "Non è stato eseguito nulla.")
    return public(r)


# ── API dell'app ────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/approvals")


class DecisionIn(BaseModel):
    decision: Literal["approve", "deny"]
    nonce: str = Field(min_length=1, max_length=64)
    # SPEC §157.3: approve AND allow the same kind of step for the rest of the
    # session (only when the card offers it: `remember`)
    remember: bool = False


def _guard(p: Principal) -> None:
    if not available():
        raise ApiError(503, "approvals.not_configured", "approvals are not configured on this server")
    p = _as_person(p)  # type: ignore[assignment]
    if not (can_approve(p) or web_approver(p) or (EXECUTORS and is_approver_token(p))):
        raise ApiError(403, "approvals.forbidden", "this token cannot see server approvals")


@router.get("")
async def list_approvals(status: Optional[str] = Query(None), limit: int = Query(20, ge=1, le=100),
                         all_spaces: bool = False, p: Principal = Depends(require_principal)):
    _guard(p)
    if status is not None and status not in STATUSES:
        raise ApiError(422, "approvals.status", f"unknown status (use {', '.join(STATUSES)})")
    expire_old()
    w, a = _mine_sql(p, all_spaces)
    if status:
        rows = _rows(f"SELECT * FROM approvals WHERE {w} AND status=? ORDER BY created DESC LIMIT ?",
                     (*a, status, limit))
    else:
        rows = _rows(f"SELECT * FROM approvals WHERE {w} ORDER BY created DESC LIMIT ?", (*a, limit))
    return {"results": [_public_row(r) for r in rows]}


def _public_row(r: Dict[str, Any]) -> Dict[str, Any]:
    out = public(r, with_nonce=True)
    out.update(_extras(r, _meta(r)))
    if r.get("space_id"):              # SPEC §54.5 (personal rows: shape unchanged)
        out["space_id"] = r["space_id"]
    return out



# ── batch decision (SPEC «batch approvals») ─────────────────────────────────

class BatchItemIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    nonce: str = Field(min_length=1, max_length=64)
    decision: Literal["approve", "deny"]
    # echo of the card's `fingerprint`: required to approve (what the person saw is what runs)
    fingerprint: str = Field(default="", max_length=32)
    # explicit yes for an item flagged `risk: higher` (it is never approved by «select all»)
    confirm_higher: bool = False


class BatchIn(BaseModel):
    group_id: str = Field(min_length=1, max_length=64)
    # client-generated id of THIS decision: a retry with the same id never executes twice
    batch_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    items: List[BatchItemIn] = Field(min_length=1)


_BATCH_CALLS: Dict[str, List[float]] = {}
_ERR_RESULT = {"approvals.expired": "expired", "approvals.decided": "already_decided"}


def _batch_rate(who: str, now: float) -> None:
    from . import approval_batch as ab
    calls = [t for t in _BATCH_CALLS.get(who, []) if t > now - 60.0]
    if len(calls) >= ab.BATCH_CALLS_PER_MIN:
        _BATCH_CALLS[who] = calls
        raise ApiError(429, "approvals.batch_rate", "too many batch decisions: wait a minute")
    calls.append(now)
    _BATCH_CALLS[who] = calls


def _audit(batch_id: str, group_id: str, aid: str, p: Principal, decision: str, result: str,
           code: str, row: Optional[Dict[str, Any]]) -> None:
    _write("INSERT INTO approval_audit (ts, batch_id, group_id, approval_id, person, token_name, decision,"
           " result, code, kind, class) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
           (time.time(), batch_id, group_id, aid, p.user_id, p.token_name, decision, result, code or None,
            (row or {}).get("kind"), ((row or {}).get("arg") or "")[:120] if row else None))


async def decide_batch(p: Principal, req: BatchIn) -> Dict[str, Any]:
    """Decide the items of ONE group in one call. Every item is verified and applied on
    its own (`decide`: owner, nonce, expiry, atomic pending->decided); the result says what
    happened to each, never a single yes/no for the batch."""
    from . import approval_batch as ab
    _guard(p)
    if len(req.items) > ab.BATCH_MAX:
        raise ApiError(422, "approvals.batch_too_big", f"at most {ab.BATCH_MAX} items per batch")
    ids = [i.id for i in req.items]
    if len(set(ids)) != len(ids):
        raise ApiError(422, "approvals.batch_duplicate", "an item is listed twice")
    _batch_rate(p.user_id, time.time())
    expire_old()
    results: List[Dict[str, Any]] = []
    _BATCH_OPEN.add(req.batch_id)
    try:
        await _apply_batch(p, req, results)
    finally:
        _BATCH_OPEN.discard(req.batch_id)
    await release_held()        # everything already finished: one continuation now
    counts: Dict[str, int] = {}
    for x in results:
        counts[x["result"]] = counts.get(x["result"], 0) + 1
    log.info("APPROVAZIONI batch %s: %s", req.batch_id, counts)
    return {"batch_id": req.batch_id, "group_id": req.group_id, "results": results, "counts": counts}


async def _apply_batch(p: Principal, req: BatchIn, results: List[Dict[str, Any]]) -> None:
    for it in req.items:
        r = get(it.id)
        res: Dict[str, Any] = {"id": it.id}
        code = ""
        if r is None or not mine(r, p):
            res.update(result="error", code="not_found")
        elif r.get("group_id") != req.group_id or not r.get("group_id"):
            res.update(result="error", code="not_in_group")
        elif r["status"] != "pending" and r.get("batch_id") == req.batch_id:
            # a retry of the same decision: report what it did, execute nothing
            res.update(result="approved" if r["status"] in ("approved", "executed", "failed") else
                       "denied" if r["status"] == "denied" else "already_decided",
                       status=r["status"], replayed=True)
        elif not batchable_row(r):
            res.update(result="error", code="no_batch")
        elif it.decision == "approve" and r["status"] == "pending" and (
                not it.fingerprint or not r.get("fp")
                or not hmac.compare_digest(str(r["fp"]), it.fingerprint)
                or _fp(r.get("kind") or "ops", r["verb"], r["arg"], r.get("payload"), r.get("label")) != r["fp"]):
            res.update(result="error", code="changed")
        elif it.decision == "approve" and (r.get("risk") or "normal") == "higher" and not it.confirm_higher:
            res.update(result="error", code="individual_confirmation_required")
        else:
            try:
                out = await decide(p, it.id, it.decision, it.nonce, batch_id=req.batch_id)
                res.update(result="approved" if it.decision == "approve" else "denied", status=out["status"])
            except ApiError as e:
                kind = _ERR_RESULT.get(e.code)
                if kind:
                    cur = get(it.id) or {}
                    res.update(result=kind, status=cur.get("status"))
                else:
                    res.update(result="error", code=e.code.split(".")[-1])
            except Exception:  # noqa: BLE001 - reported per item, never swallowed
                log.exception("APPROVAZIONE %s: batch item failed", it.id)
                res.update(result="error", code="internal")
        _audit(req.batch_id, req.group_id, it.id, p, it.decision, res["result"], res.get("code", ""), r)
        results.append(res)


@router.post("/batch")
async def post_batch(req: BatchIn, p: Principal = Depends(require_principal)):
    return await decide_batch(p, req)


@router.get("/{aid}")
async def get_approval(aid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    expire_old()
    r = get(aid)
    if r is None or not mine(r, p):
        raise ApiError(404, "approvals.not_found", "approval request not found")
    return _public_row(r)


@router.get("/{aid}/outcome-check")
async def approval_outcome_check(aid: str, p: Principal = Depends(require_principal)):
    """SPEC §420: the stored outcome-check verdict (404 when none or the flag is not `on`)."""
    _guard(p)
    from . import outcome_check
    r = get(aid)
    v = outcome_check.visible(r) if r is not None and mine(r, p) else None
    if v is None:
        raise ApiError(404, "approvals.not_found", "no outcome check for this request")
    return v


@router.get("/{aid}/image")
async def approval_image(aid: str, p: Principal = Depends(require_principal)):
    """The card's picture (SPEC §157.3): to whoever may see the request — the
    web chat too, whose token cannot approve."""
    from fastapi.responses import FileResponse
    r = get(aid)
    path = image_path(aid)
    if r is None or not mine(r, p) or path is None or not os.path.isfile(path):
        raise ApiError(404, "approvals.not_found", "approval image not found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/{aid}")
async def post_decision(aid: str, req: DecisionIn, p: Principal = Depends(require_principal)):
    return await decide(p, aid, req.decision, req.nonce, remember=req.remember)


# The pending requests of one conversation as chat cards (SPEC §47.2): what
# `replay_pending` sends on the socket, for a client that opens a conversation
# WITHOUT one. ERI Chat opens a chat from a notification («Apri») or after a
# turn that finished in the background with REST only, so the card of a
# request asked meanwhile never showed there (2026-10-14).
conversation_router = APIRouter(prefix="/v1/history")


@conversation_router.get("/conversations/{cid}/approvals")
async def conversation_approvals(cid: str, p: Principal = Depends(require_principal)):
    if not available():
        return {"results": []}
    if getattr(p, "space", None) is not None:
        # SPEC §54.5: the cards of a work chat to whoever may read that chat
        from .history import service as history
        await history.readable(cid, p)
    expire_old()
    rows = _rows("SELECT * FROM approvals WHERE owner=? AND conversation_id=? AND status='pending' "
                 "ORDER BY created", (p.user_id, cid[:64]))
    return {"results": [card(r, p) for r in rows]}
