# SPDX-License-Identifier: MPL-2.0
"""«Configure as <person>»: the administrator's session on somebody else's profile.

Pure policy, no I/O. The session itself (table, tokens, audit) lives in
eri-brain-api; the resolver (actor.py) turns a valid session into an Actor whose
`user_id` is the person and whose `impersonator` is the administrator.

Two rules shape everything here:

* The impersonated Actor is NEVER an administrator and never has the admin
  token's scope: it sees what the person sees, nothing more.
* The HARD LIMITS below are enforced server-side on every route, by path and
  method, default-deny for mutations. Several existing owner-only checks
  compare `act.user_id` with the owner, and under impersonation the actor IS
  the owner: they cannot be trusted to stop the administrator, so this gate
  does. What the administrator needs beyond it she does herself, signed in as
  herself ("sit with her in her own session").
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

#: Sliding idle window and absolute cap of a session (seconds).
IDLE_TTL_S = 60 * 60
HARD_CAP_S = 4 * 60 * 60

COOKIE_NAME = "eri_imp"

#: Where a request must never go while impersonating, whatever the method:
#: minting or listing tokens, pairing apps, sign-in methods, devices,
#: stored secrets, exports, approvals.
_ALWAYS_DENIED = re.compile(
    r"^/(?:api/)?v1/(?:mcp-tokens|app-pairing|auth|passkeys?|devices|secrets?|approvals|export|exports)(?:/|$)"
    r"|/(?:secrets?|passkeys?|devices|approvals|export|credentials|erase)(?:/|$)")

#: POST routes that only read (search, ask): allowed.
_SAFE_POST = re.compile(
    r"^/v1/(?:ask(?:/answer)?|knowledge/search|memories/search/?|graph/query|"
    r"graph/memory-entities|search|documents/query)/?$")

#: Connectors whose credentials or OAuth are the owner's alone (SPEC 311).
_SERVICE_PATH = re.compile(r"^/v1/users/([^/]+)/services/([^/]+)/?$")
_TASK_PATH = re.compile(r"^/v1/tasks(?:/|$)")

#: code -> (English, Italian). The same words the dashboard shows.
MESSAGES = {
    "impersonation.hard_limit.mail": (
        "Mailboxes can only be connected, edited or tested by their owner. Sit with her and do it in her own session.",
        "Le caselle di posta le collega, modifica e prova solo la proprietaria. Siediti con lei e fatelo nella sua sessione."),
    "impersonation.hard_limit.oauth": (
        "External accounts (Google, GitHub...) are connected by the person herself. Sit with her and do it in her own session.",
        "Gli account esterni (Google, GitHub...) li collega la persona stessa. Siediti con lei e fatelo nella sua sessione."),
    "impersonation.hard_limit.secrets": (
        "Tokens, passwords, sign-in methods, devices and exports are not available while you act as her. Sit with her and do it in her own session.",
        "Token, password, metodi di accesso, dispositivi ed esportazioni non sono disponibili mentre agisci come lei. Siediti con lei e fatelo nella sua sessione."),
    "impersonation.read_only": (
        "While you act as her this is read-only: sending, approving, deleting and editing her data are not allowed. Sit with her and do it in her own session.",
        "Mentre agisci come lei questo è in sola lettura: inviare, approvare, cancellare e modificare i suoi dati non è consentito. Siediti con lei e fatelo nella sua sessione."),
    "impersonation.nested": (
        "Exit the current session before entering as somebody else.",
        "Esci dalla sessione in corso prima di entrare come un'altra persona."),
    "impersonation.expired": (
        "The session has expired or was ended. Sign in again from Manage users.",
        "La sessione è scaduta o è stata chiusa. Rientra da Gestisci utenti."),
}


def _service_root(key: str) -> str:
    return (key or "").strip().lower().split(":")[0]


def service_kind(key: str) -> Optional[str]:
    """'mail' / 'oauth' for the connectors reserved to their owner, else None.

    The match is by PREFIX on purpose (`mailchimp`, `gmail2`, `outlook365`, `githubx` count as mail/oauth). The only
    use is to REFUSE an impersonating administrator access to a person's connector, so an over-match costs one
    refused edit, while an exact match would let a mail/OAuth-like connector under a new spelling be edited
    inside a session. Fail closed: do not "fix" it to equality."""
    k = _service_root(key)
    if any(k == m or k.startswith(m) for m in ("email", "mail", "gmail", "imap", "smtp", "icloud", "outlook")):
        return "mail"
    if any(k == m or k.startswith(m) for m in ("google", "github", "oauth")):
        return "oauth"
    return None


def check(method: str, path: str, target: str) -> Optional[str]:
    """None = allowed; otherwise the error code (a key of MESSAGES).

    `target` is the person being impersonated. Fail-closed: a mutation is
    refused unless it is explicitly allowed here (connectors other than mail
    and OAuth, tasks, read-only searches, exiting the session)."""
    m = (method or "GET").upper()
    p = (path or "").split("?")[0].lower()
    if p.startswith("/api/"):
        p = p[4:]
    if p.rstrip("/") in ("/v1/impersonation/end", "/v1/impersonation/status"):
        return None
    if p.startswith("/v1/impersonation/"):
        return "impersonation.nested"
    sm = _SERVICE_PATH.match(p)
    if sm and service_kind(sm.group(2)) == "mail":
        return "impersonation.hard_limit.mail"
    if sm and service_kind(sm.group(2)) == "oauth":
        return "impersonation.hard_limit.oauth"
    if _ALWAYS_DENIED.search(p):
        return "impersonation.hard_limit.secrets"
    if m in ("GET", "HEAD", "OPTIONS"):
        return None
    if m == "POST" and _SAFE_POST.match(p):
        return None
    if m in ("PUT", "PATCH") and sm and sm.group(1) == (target or "").lower():
        return None            # connectors other than mail/OAuth, never DELETE
    if _TASK_PATH.match(p) and m in ("POST", "PATCH", "PUT"):
        return None
    return "impersonation.read_only"


def refusal(code: str, lang: str = "en") -> str:
    en, it = MESSAGES.get(code, MESSAGES["impersonation.read_only"])
    return it if lang == "it" else en


def is_sensitive(method: str, path: str) -> bool:
    """Requests worth an audit row of their own: every mutation (not a search)."""
    m = (method or "GET").upper()
    if m in ("GET", "HEAD", "OPTIONS"):
        return False
    return not (m == "POST" and _SAFE_POST.match((path or "").split("?")[0].lower()))


Verdict = Tuple[str, str]   # (target, session_id)


# ── Session store (shared by eri-brain-api and eri-rag-api; DB-API connection) ─────

import hashlib
import json
import secrets as _secrets
import time

DDL = """
CREATE TABLE IF NOT EXISTS brain_impersonation (
    id              TEXT PRIMARY KEY,
    token_hash      TEXT NOT NULL UNIQUE,
    admin           TEXT NOT NULL,
    target          TEXT NOT NULL,
    started_at      DOUBLE PRECISION NOT NULL,
    last_seen       DOUBLE PRECISION NOT NULL,
    hard_expires_at DOUBLE PRECISION NOT NULL,
    ended_at        DOUBLE PRECISION,
    end_reason      TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS brain_impersonation_admin ON brain_impersonation(admin) WHERE ended_at IS NULL;
"""

_TOUCH_EVERY_S = 30.0
_touched: dict = {}
_TOUCHED_MAX = 2048          # bounded: one entry per session id ever seen, oldest first out


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def new_token() -> str:
    return "imp_" + _secrets.token_urlsafe(32)


def _audit_insert(cur, actor: str, target: str, action: str, detail: dict) -> None:
    cur.execute("INSERT INTO brain_admin_audit(actor,via,target,action,detail) VALUES(%s,%s,%s,%s,%s)",
                (actor, "impersonation", target, action, json.dumps(detail, default=str)))


def verify_session(conn, token: str, admin: str, now: float = None) -> Optional[dict]:
    """The live session of `admin` for `token`, or None.

    Expiry is enforced here, lazily: an idle or capped session is closed and its
    END row written the first time somebody looks at it (a closed browser never
    sends an exit). The sliding window is refreshed at most every 30 s."""
    now = time.time() if now is None else now
    h = hash_token(token)
    with conn.cursor() as cur:
        cur.execute("SELECT id, admin, target, last_seen, hard_expires_at, ended_at, started_at "
                    "FROM brain_impersonation WHERE token_hash=%s", (h,))
        row = cur.fetchone()
        if not row or row[5] is not None or (row[1] or "") != (admin or ""):
            return None
        sid, adm, target, last_seen, hard, _ended, started = row
        if now >= hard or now - last_seen >= IDLE_TTL_S:
            reason = "hard_cap" if now >= hard else "idle"
            cur.execute("UPDATE brain_impersonation SET ended_at=%s, end_reason=%s "
                        "WHERE id=%s AND ended_at IS NULL RETURNING id", (now, reason, sid))
            if cur.fetchone():
                _audit_insert(cur, adm, target, "impersonation.end",
                              {"session": sid, "reason": reason, "seconds": int(now - started)})
            conn.commit()
            return None
        if now - _touched.get(sid, 0) >= _TOUCH_EVERY_S:
            _touched[sid] = now
            while len(_touched) > _TOUCHED_MAX:
                _touched.pop(next(iter(_touched)), None)
            cur.execute("UPDATE brain_impersonation SET last_seen=%s WHERE id=%s", (now, sid))
            conn.commit()
    return {"session_id": sid, "target": target, "admin": adm,
            "idle_expires_at": last_seen + IDLE_TTL_S,
            "hard_expires_at": hard, "started_at": started}
