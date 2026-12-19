# SPDX-License-Identifier: MPL-2.0
"""The secret card: the model asks, the person types the key, the model never sees it.

Design: docs/design/2026-11-17-conversational-setup.md §9-§11. Flag `SECRET_CARD` (default OFF).

The pattern, in one paragraph. The model calls `request_connector_setup(connector_id, prefill)`. That stores a
card ROW (connector, non-secret prefill, state, a nonce) and ends the turn. The CLIENT draws a form from the
connector's field schema (secret fields masked) and, on Save, posts the values to `POST /v1/secret-cards/{id}/save`
(assist/secret_card_routes.py), a route OUTSIDE the agent loop. `save()` forwards them to eri-brain-api, which checks
the connection and seals them, and keeps only a closed outcome on the row. The model learns that outcome as the
next turn's server-built note (`note_text`). The value is never stored here, never logged, never in a tool result.

What is on the row: id, person, conversation, connector, instance, non-secret prefill, state, tries, outcome code
(+ an integer count), timestamps. What is NOT: any value the person typed.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from typing import Any, Dict, List, Optional

from . import authz, brain, project_local
from .errors import ApiError

log = logging.getLogger("brain-assist.secret_card")

CARD_TTL_S = 900.0                 # the person leaves to fetch the key: longer than the 2-minute identity token
MAX_TRIES = 3
MAX_VALUE = 2000
MAX_PREFILL = 500
STATES = ("open", "saving", "done", "failed", "expired", "cancelled", "readonly")
FINAL = ("done", "failed", "expired", "cancelled", "readonly")
OUTCOMES = ("connected", "auth_failed", "unreachable", "wrong_url", "blocked", "timeout", "failed",
            "saved_unverified", "stored", "shown")
KIND = "connector_setup"
SHARE_PASSWORD = "share_password"      # SPEC §863: the person types the password of a share link here
SHARE_RESULT = "share_result"          # SPEC §863: the finished link (and password) shown to the person, never to the model
SHARE_KINDS = (SHARE_PASSWORD, SHARE_RESULT)
_ID = re.compile(r"^sc_[0-9a-f]{32}$")


def enabled() -> bool:
    """Off unless the owner switches it on: with the flag off the tool is not offered and the routes answer 404."""
    return os.getenv("SECRET_CARD", "").strip().lower() in ("1", "true", "on", "yes")


# ── store (values are never written here) ───────────────────────────────────

MIGRATIONS = [
    (1, """
CREATE TABLE secret_cards (
  id TEXT PRIMARY KEY,
  person TEXT NOT NULL,
  conversation TEXT NOT NULL DEFAULT '',
  nonce TEXT NOT NULL,
  kind TEXT NOT NULL,
  connector TEXT NOT NULL,
  instance TEXT NOT NULL DEFAULT '',
  shared INTEGER NOT NULL DEFAULT 0,
  prefill TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL,
  tries INTEGER NOT NULL DEFAULT 0,
  outcome TEXT NOT NULL DEFAULT '',
  noted INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL,
  updated REAL NOT NULL,
  expires REAL NOT NULL
);
CREATE INDEX ix_secret_cards_person ON secret_cards(person)
"""),
]


def _store() -> str:
    return os.getenv("SECRET_CARD_STORE", "/data/secret_cards.sqlite")


class _MemDB:
    """The in-memory store of a TEMPORARY chat's cards: one connection for the process, `close()` does nothing,
    nothing ever reaches a disk. A card row there dies with the process or after its TTL."""

    def __init__(self) -> None:
        import threading
        self._lock = threading.RLock()
        self._c = _open(":memory:", check_same_thread=False)

    def execute(self, *a: Any):
        with self._lock:
            return self._c.execute(*a)

    def close(self) -> None:
        return None


_MEM: Optional[_MemDB] = None
_VOLATILE: set = set()


def reset_memory() -> None:
    """Test hook and shutdown: forget every temporary card."""
    global _MEM
    _MEM = None
    _VOLATILE.clear()


def _db(cid: str = "", volatile: bool = False):
    global _MEM
    if volatile or cid in _VOLATILE:
        if _MEM is None:
            _MEM = _MemDB()
        return _MEM
    return _open(_store())


def _open(path: str, check_same_thread: bool = True) -> sqlite3.Connection:
    if path != ":memory:":
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=check_same_thread)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    ver = c.execute("PRAGMA user_version").fetchone()[0]
    for v, sql in MIGRATIONS:
        if v > ver:
            try:
                c.execute("BEGIN IMMEDIATE")
                if v > c.execute("PRAGMA user_version").fetchone()[0]:
                    for stmt in [s for s in sql.split(";") if s.strip()]:
                        c.execute(stmt)
                    c.execute(f"PRAGMA user_version = {int(v)}")
                c.execute("COMMIT")
            except sqlite3.Error:
                c.execute("ROLLBACK")
                raise
    return c


# ── who may use the card routes ─────────────────────────────────────────────

def require_person(p: Any) -> str:
    """The PERSON behind the request, else 403: the same rule as the email card (SPEC §263). An agent's token,
    a service token, a work space, a shared chat, the LAN break-glass and `eri-cli` tokens are refused."""
    from . import mail_card
    try:
        return mail_card.require_person(p)
    except ApiError as e:
        raise ApiError(403, "secret_card.person_only", e.message if hasattr(e, "message") else "person only")


# ── prefill: non-secret fields only ─────────────────────────────────────────

class CardRefused(Exception):
    """The tool's answer to the model (a sentence; it never contains a value)."""


def _clean_prefill(meta: Dict[str, Any], prefill: Any) -> Dict[str, str]:
    if prefill in (None, ""):
        return {}
    if not isinstance(prefill, dict) or len(prefill) > 20:
        raise CardRefused("prefill must be an object of non-secret fields")
    fields = {f["key"]: f for f in meta.get("fields", [])}
    out: Dict[str, str] = {}
    for k, v in prefill.items():
        f = fields.get(k)
        if f is None:
            raise CardRefused(f"unknown field '{str(k)[:40]}' for this connector")
        if f.get("secret"):
            raise CardRefused(f"field '{k}' is secret: never put it in prefill; the person types it in the card")
        if not isinstance(v, str) or len(v) > MAX_PREFILL or re.search(r"[\r\n\x00]", v):
            raise CardRefused(f"field '{k}': invalid value")
        if v and project_local.redact(v) != v:
            raise CardRefused(f"field '{k}' looks like a secret: not shown, not stored")
        out[k] = v
    return out


# ── create (the tool) ───────────────────────────────────────────────────────

async def create(person: str, conversation: str, connector_id: str, prefill: Any,
                 volatile: bool = False, personal_only: bool = False) -> Dict[str, Any]:
    """Store an open card and return what the CLIENT gets (id + nonce). Raises CardRefused with a sentence for the model."""
    cid = str(connector_id or "").strip().lower()
    catalog = await brain.connectors_catalog()
    meta = catalog.get(cid)
    if not meta or meta.get("derived"):
        names = ", ".join(sorted(catalog)[:40])
        raise CardRefused(f"unknown connector '{cid[:40]}'. Known: {names}")
    pre = _clean_prefill(meta, prefill)
    shared = meta.get("scope") == "shared"
    if shared and personal_only:
        raise CardRefused(f"'{cid}' is shared with the household: only the administrator sets it up, in the dashboard")
    reg = await brain.registry()
    readonly = shared and not authz.is_admin_user(person, reg)
    now = time.time()
    card_id, nonce = "sc_" + secrets.token_hex(16), secrets.token_hex(16)
    c = _db(volatile=volatile)
    try:
        c.execute("DELETE FROM secret_cards WHERE expires<?", (now - 86400,))
        c.execute("INSERT INTO secret_cards(id, person, conversation, nonce, kind, connector, instance, shared,"
                  " prefill, state, created, updated, expires) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (card_id, person, conversation or "", nonce, KIND, cid, pre.pop("instance", "") if meta.get("multi") else "",
                   1 if shared else 0, json.dumps(pre), "readonly" if readonly else "open",
                   now, now, now + CARD_TTL_S))
        if volatile:
            _VOLATILE.add(card_id)          # a TEMPORARY chat's card: memory only, never on disk
    finally:
        c.close()
    return {"id": card_id, "nonce": nonce, "kind": KIND, "connector": cid}


async def create_share(person: str, conversation: str, kind: str, ref: str, volatile: bool = False) -> Dict[str, Any]:
    """A card of the share-link flow (SPEC §863). `ref` is the draft id (password card) or "" (result card). The row
    never holds a value: the password goes into the in-memory draft, the link and password of a result into
    `share_card`'s one-shot reveal store."""
    if kind not in SHARE_KINDS:
        raise CardRefused("unknown card")
    now = time.time()
    card_id, nonce = "sc_" + secrets.token_hex(16), secrets.token_hex(16)
    done = kind == SHARE_RESULT
    c = _db(volatile=volatile)
    try:
        c.execute("DELETE FROM secret_cards WHERE expires<?", (now - 86400,))
        c.execute("INSERT INTO secret_cards(id, person, conversation, nonce, kind, connector, instance, shared,"
                  " prefill, state, outcome, noted, created, updated, expires) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (card_id, person, conversation or "", "" if done else nonce, kind, "share", "", 0,
                   json.dumps({"draft": ref}) if ref else "{}", "done" if done else "open",
                   json.dumps({"status": "shown"}) if done else "", 1 if done else 0, now, now,
                   now + (CARD_TTL_S if not done else 86400)))
        if volatile:
            _VOLATILE.add(card_id)
    finally:
        c.close()
    return {"id": card_id, "nonce": nonce, "kind": kind, "connector": "share"}


# ── read ────────────────────────────────────────────────────────────────────

def _get(card_id: str, person: str) -> sqlite3.Row:
    if not _ID.match(card_id or ""):
        raise ApiError(404, "secret_card.not_found", "no such card")
    c = _db(card_id)
    try:
        r = c.execute("SELECT * FROM secret_cards WHERE id=? AND person=?", (card_id, person)).fetchone()
    finally:
        c.close()
    if r is None:
        raise ApiError(404, "secret_card.not_found", "no such card")    # another person's card: the same answer
    return r


def _outcome(r: sqlite3.Row) -> Optional[Dict[str, Any]]:
    try:
        o = json.loads(r["outcome"]) if r["outcome"] else None
    except ValueError:
        return None
    return o if isinstance(o, dict) else None


def _expire_if_due(r: sqlite3.Row) -> sqlite3.Row:
    if r["state"] in ("open",) and r["expires"] < time.time():
        c = _db(r["id"])
        try:
            c.execute("UPDATE secret_cards SET state='expired', nonce='', updated=? WHERE id=? AND state='open'",
                      (time.time(), r["id"]))
            r = c.execute("SELECT * FROM secret_cards WHERE id=?", (r["id"],)).fetchone()
        finally:
            c.close()
    return r


async def view(card_id: str, person: str) -> Dict[str, Any]:
    """What the client draws. The fields come from the connector (secret ones are masked by the client);
    a secret already stored is reported only as `is_set`. NEVER the nonce, NEVER a value."""
    r = _expire_if_due(_get(card_id, person))
    if r["kind"] in SHARE_KINDS:
        from . import share_card
        return share_card.card_view(r, person, _outcome(r))
    meta = (await brain.connectors_catalog()).get(r["connector"]) or {}
    prefill = json.loads(r["prefill"] or "{}")
    is_set = await brain.connector_is_set(person, r["connector"], bool(r["shared"])) if not r["instance"] else {}
    fields: List[Dict[str, Any]] = []
    if meta.get("multi"):
        fields.append({"key": "instance", "label": "Account name", "type": "text", "required": True,
                       "secret": False, "placeholder": "personal", "help": "", "value": r["instance"] or ""})
    for f in meta.get("fields", []):
        item = {k: f.get(k) for k in ("key", "label", "type", "required", "secret", "placeholder", "help")}
        if f.get("secret"):
            item["is_set"] = bool(is_set.get(f["key"]))
        else:
            item["value"] = prefill.get(f["key"], f.get("default", ""))
        fields.append(item)
    return {"id": r["id"], "kind": r["kind"], "connector": r["connector"], "label": meta.get("label", r["connector"]),
            "docs": meta.get("docs", ""), "unlocks": meta.get("unlocks", ""),
            "scope": "shared" if r["shared"] else "person", "state": r["state"], "tries": r["tries"],
            "max_tries": MAX_TRIES, "fields": fields, "outcome": _outcome(r),
            "expires_in_s": max(0, int(r["expires"] - time.time())) if r["state"] == "open" else 0}


# ── save (the person's Save, outside the agent loop) ────────────────────────

def _clean_values(meta: Dict[str, Any], values: Any) -> Dict[str, str]:
    if not isinstance(values, dict) or not values or len(values) > 40:
        raise ApiError(422, "secret_card.values", "nothing to save")
    allowed = {f["key"] for f in meta.get("fields", [])} | ({"instance"} if meta.get("multi") else set())
    out: Dict[str, str] = {}
    for k, v in values.items():
        if k not in allowed or not isinstance(v, str) or len(v) > MAX_VALUE:
            raise ApiError(422, "secret_card.values", "invalid field")      # never says which value or why
        if v != "":
            out[k] = v
    if not out:
        raise ApiError(422, "secret_card.values", "nothing to save")
    return out


def _set(card_id: str, state: str, **kw: Any) -> None:
    cols = {"state": state, "updated": time.time(), **kw}
    c = _db(card_id)
    try:
        c.execute(f"UPDATE secret_cards SET {', '.join(k + '=?' for k in cols)} WHERE id=?",
                  (*cols.values(), card_id))
    finally:
        c.close()


async def save(person: str, card_id: str, nonce: str, values: Any) -> Dict[str, Any]:
    r = _expire_if_due(_get(card_id, person))
    if r["state"] == "readonly":
        raise ApiError(403, "secret_card.readonly", "only the administrator can set this up")
    if not r["nonce"] or not hmac.compare_digest(str(nonce or "").encode(), str(r["nonce"]).encode()):
        raise ApiError(403, "secret_card.nonce", "this card cannot be saved")
    if r["state"] != "open":
        raise ApiError(409, "secret_card.state", f"the card is {r['state']}")
    if r["kind"] == SHARE_PASSWORD:
        from . import share_card
        status = share_card.set_password(person, json.loads(r["prefill"] or "{}").get("draft", ""), values)
        _set(card_id, "done" if status == "stored" else "failed", outcome=json.dumps({"status": status}),
             tries=r["tries"] + 1, nonce="")
        return await view(card_id, person)
    if r["kind"] != KIND:
        raise ApiError(404, "secret_card.not_found", "no such card")
    meta = (await brain.connectors_catalog()).get(r["connector"]) or {}
    if not meta:
        raise ApiError(404, "secret_card.not_found", "connector no longer available")
    cfg = _clean_values(meta, values)
    shared = bool(r["shared"])
    if shared and not authz.is_admin_user(person, await brain.registry()):
        raise ApiError(403, "secret_card.readonly", "only the administrator can set this up")
    instance = cfg.pop("instance", "") if meta.get("multi") else ""
    if meta.get("multi") and not instance:
        raise ApiError(422, "secret_card.values", "give the account a name")
    c = _db(card_id)
    try:                                   # one atomic claim: a double click or a replay loses here
        n = c.execute("UPDATE secret_cards SET state='saving', updated=? WHERE id=? AND state='open'",
                      (time.time(), card_id)).rowcount
    finally:
        c.close()
    if n != 1:
        raise ApiError(409, "secret_card.state", "the card is already being saved")
    status, count = "failed", None
    try:
        out = await brain.connect_service(person, r["connector"], shared, cfg, instance)
        st = out.get("status") if isinstance(out, dict) else None
        status = st if st in OUTCOMES else "failed"
        n_ = out.get("count") if isinstance(out, dict) else None
        count = n_ if isinstance(n_, int) and not isinstance(n_, bool) and 0 <= n_ <= 10 ** 9 else None
    except ApiError:
        status = "failed"
    except Exception:  # noqa: BLE001 - nothing from the exception (it may carry the request) is kept
        status = "failed"
    finally:
        cfg.clear()
    outcome = json.dumps({"status": status, **({"count": count} if count is not None else {})})
    tries = r["tries"] + 1
    if status in ("connected", "saved_unverified"):
        _set(card_id, "done", outcome=outcome, tries=tries, nonce="")
    elif tries >= MAX_TRIES:
        _set(card_id, "failed", outcome=outcome, tries=tries, nonce="")
    else:
        _set(card_id, "open", outcome=outcome, tries=tries)         # the card stays open for another try
    return await view(card_id, person)


async def cancel(person: str, card_id: str, nonce: str) -> Dict[str, Any]:
    r = _get(card_id, person)
    if not r["nonce"] or not hmac.compare_digest(str(nonce or "").encode(), str(r["nonce"]).encode()):
        raise ApiError(403, "secret_card.nonce", "this card cannot be changed")
    if r["state"] in ("open", "readonly"):
        _set(card_id, "cancelled", nonce="", outcome=json.dumps({"status": "cancelled"}))
    return await view(card_id, person)


# ── the note the model reads next (server-built, from the row) ──────────────

_WORDS = {"connected": "connected", "auth_failed": "the service refused the credentials",
          "unreachable": "could not be reached", "wrong_url": "the address looks wrong",
          "blocked": "the address is not allowed", "timeout": "did not answer in time",
          "failed": "the check failed", "saved_unverified": "saved, but this connector cannot be tested"}


def note_text(person: str, card_id: str) -> Optional[str]:
    """`[setup] paperless: connected, 412 documents found.` Built from the row; the client only names the card.
    Once per card (a second call returns None)."""
    r = _expire_if_due(_get(card_id, person))
    if r["noted"]:
        return None
    if r["kind"] in SHARE_KINDS:
        from . import share_card
        line = share_card.note_line(r, _outcome(r) or {})
        if line is None:
            return None
        c = _db(card_id)
        try:
            c.execute("UPDATE secret_cards SET noted=1 WHERE id=?", (card_id,))
        finally:
            c.close()
        return line
    o = _outcome(r) or {}
    st = o.get("status")
    if r["state"] == "open" and not st:
        return None                                  # nothing happened yet
    if r["state"] == "cancelled":
        line = f"{r['connector']}: the person cancelled the card."
    elif r["state"] == "expired":
        line = f"{r['connector']}: the card expired before it was saved."
    elif r["state"] == "readonly":
        line = f"{r['connector']}: only the administrator can set this up; the person asked."
    elif st in _WORDS:
        line = f"{r['connector']}: {_WORDS[st]}"
        if st == "connected" and isinstance(o.get("count"), int):
            line += f", {o['count']} items found"
        line += "."
        if r["state"] == "open":
            line += " The card is still open for another try."
    else:
        return None
    c = _db(card_id)
    try:
        c.execute("UPDATE secret_cards SET noted=1 WHERE id=?", (card_id,))
    finally:
        c.close()
    return "[setup] " + line


def ends_turn(card: Optional[Dict[str, Any]]) -> bool:
    """A card that asks the person for something ends the turn (the outcome is the next message). The finished-link
    card of SPEC §863 only SHOWS something: the model still writes its closing line."""
    return bool(card) and card.get("kind") != SHARE_RESULT


# ── the tool's gate ─────────────────────────────────────────────────────────

def offer(names: List[str], session: Any) -> List[str]:
    """`request_connector_setup` is offered only with the flag on and to a client that DECLARED it can draw the
    card (`cards: ["secret"]`): it is added last, constant per client (prompt cache)."""
    from .tools.secret_card_tool import NAME
    names = [n for n in names if n != NAME]
    if enabled() and "secret" in (getattr(session, "cards", None) or ()):
        names.append(NAME)
    return names


# ── the Settings chat: a closed toolset (SPEC §838) ─────────────────────────

SETUP_BLOCK = ("[This is the SETUP chat: nothing in it is saved. You configure ERI and nothing else. Your only tools are "
               "setup_status (what can be connected, and what is) and request_connector_setup (shows the person a secure "
               "card); when ERI Finance is on also setup_finance_status and setup_finance_guide (read-only: bank providers use "
               "files on the server, never a card). Never ask the person to type a key, password or token into the chat: say in ONE line where to get it, "
               "then call request_connector_setup, once per connector, and stop; the outcome arrives as the next message. "
               "You cannot see, read or set any key, and you have no access to files, the network or the server.]")


def setup_tools(session: Any = None) -> List[str]:
    """The whole toolset of the Settings chat. With the flag off there is no tool at all (the chat only talks)."""
    if not enabled():
        return []
    out = ["setup_status"]
    from . import finance_view
    if finance_view.enabled():
        out += ["setup_finance_status", "setup_finance_guide"]      # SPEC §937: read-only ERI Finance checklist and guide
    from . import discovery
    if discovery.get(getattr(session, "user_id", "") or "") is not None:
        out.append("setup_discovery")          # Level 2: only once the person loaded a discovery file
    from . import setup_host
    if setup_host.available(getattr(session, "user_id", "") or ""):
        out.append("propose_host_change")           # Level 3: administrator, flag, and a loaded discovery file
    if "secret" in (getattr(session, "cards", None) or ()):
        out.append("request_connector_setup")
    return out


async def status_text(person: str, connector_id: str = "") -> str:
    """One line per connector, or the fields of one: names, labels and where to read more. No value, no secret."""
    catalog = await brain.connectors_catalog()
    cid = (connector_id or "").strip().lower()
    if not cid:
        return "\n".join(f"{k}: {m.get('label', k)} ({'shared, administrator' if m.get('scope') == 'shared' else 'personal'})"
                         f" - {str(m.get('unlocks') or m.get('summary') or '')[:100]}"
                         for k, m in sorted(catalog.items()) if not m.get("derived")) or "No connectors available."
    m = catalog.get(cid)
    if not m:
        return f"Unknown connector '{cid[:40]}'."
    is_set = await brain.connector_is_set(person, cid, m.get("scope") == "shared")
    fields = "; ".join(f"{f['key']} ({'secret' if f.get('secret') else f.get('type', 'text')}"
                       f"{', required' if f.get('required') else ''}{', already set' if is_set.get(f['key']) else ''})"
                       for f in m.get("fields", []))
    return (f"{cid}: {m.get('label', cid)}. {str(m.get('unlocks') or '')[:200]} Fields: {fields}. "
            f"Docs: {str(m.get('docs') or 'none')[:200]}")
