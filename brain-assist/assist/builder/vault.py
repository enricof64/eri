# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's secret vault for the builder (SPEC §814.3).

A secret pasted in a conversation never stays there. It is stored here, encrypted (Fernet, the same key as the MCP
server secrets: `MCP_SECRET_KEY` / `MCP_SECRET_KEY_FILE`), under a short name, and the conversation only ever carries
the REFERENCE `{{secret:name}}`. The model sees names, labels and states, never a value; a value is read back only by
server code that applies an approved change set (`resolve`), and the API never returns one.

Fail closed: without a key nothing is stored (`put` raises) and `capture` drops the text instead.
Store: `BUILDER_STORE` (default `/data/builder.sqlite`), shared with the change journal. One audit line per
create / rotate / delete / use on `brain-assist.builder.audit`, never a value.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

from ..errors import ApiError
from ..mcp_client import crypto

audit = logging.getLogger("brain-assist.builder.audit")

NAME_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
REF_RX = re.compile(r"\{\{\s*secret:([a-z0-9][a-z0-9_-]{0,47})\s*\}\}")
MAX_VALUE = 8192
MAX_SECRETS = 100

_SCHEMA = """
CREATE TABLE IF NOT EXISTS builder_secrets (
  owner TEXT NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', enc TEXT NOT NULL,
  created REAL NOT NULL, rotated REAL, last_used REAL, used_by TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'ui', PRIMARY KEY (owner, name))"""


def path() -> str:
    return os.getenv("BUILDER_STORE", "/data/builder.sqlite")


def db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute(_SCHEMA)
    from . import changeset
    changeset.ensure_schema(c)
    return c


def _aad(owner: str, name: str) -> str:
    return f"vault:{owner}:{name}"


def ref(name: str) -> str:
    return "{{secret:%s}}" % name


def refs_in(text: Any) -> List[str]:
    return REF_RX.findall(str(text or ""))


def _name(raw: Any) -> str:
    n = str(raw or "").strip().lower()
    if not NAME_RX.match(n):
        raise ApiError(422, "builder.secret_name", "a secret name is 1-48 characters: a-z, 0-9, - and _")
    return n


def _public(r: sqlite3.Row) -> Dict[str, Any]:
    return {"name": r["name"], "ref": ref(r["name"]), "label": r["label"], "created": r["created"],
            "rotated": r["rotated"], "last_used": r["last_used"], "source": r["source"],
            "used_by": [x for x in (r["used_by"] or "").split(",") if x]}


def put(owner: str, name: str, value: str, label: str = "", source: str = "ui", replace: bool = False) -> Dict[str, Any]:
    """Store (or, with `replace`, rotate) a secret. The value is encrypted before it touches the database."""
    n = _name(name)
    value = str(value or "")
    if not value.strip() or len(value) > MAX_VALUE:
        raise ApiError(422, "builder.secret_value", f"a secret is 1 to {MAX_VALUE} characters")
    if "\n" in value.strip() and "PRIVATE KEY" not in value:
        raise ApiError(422, "builder.secret_value", "a secret is a single line")
    try:
        enc = crypto.encrypt_bound(value.strip(), _aad(owner, n))
    except crypto.SecretError as e:
        raise ApiError(503, "builder.no_vault_key", str(e))
    c = db()
    try:
        with c:
            old = c.execute("SELECT 1 FROM builder_secrets WHERE owner=? AND name=?", (owner, n)).fetchone()
            if old and not replace:
                raise ApiError(409, "builder.secret_exists", f"a secret named «{n}» already exists: rotate it instead")
            if not old and c.execute("SELECT COUNT(*) FROM builder_secrets WHERE owner=?", (owner,)).fetchone()[0] >= MAX_SECRETS:
                raise ApiError(409, "builder.secret_limit", "too many secrets: delete one first")
            now = time.time()
            if old:
                c.execute("UPDATE builder_secrets SET enc=?, rotated=?, label=COALESCE(NULLIF(?, ''), label) "
                          "WHERE owner=? AND name=?", (enc, now, label[:80], owner, n))
            else:
                c.execute("INSERT INTO builder_secrets (owner, name, label, enc, created, source) VALUES (?,?,?,?,?,?)",
                          (owner, n, label[:80], enc, now, source[:16]))
        audit.info("VAULT %s owner=%s name=%s source=%s", "rotate" if old else "create", owner, n, source)
        return get(owner, n) or {}
    finally:
        c.close()


def get(owner: str, name: str) -> Optional[Dict[str, Any]]:
    c = db()
    try:
        r = c.execute("SELECT * FROM builder_secrets WHERE owner=? AND name=?", (owner, str(name).lower())).fetchone()
        return _public(r) if r else None
    finally:
        c.close()


def listing(owner: str) -> List[Dict[str, Any]]:
    c = db()
    try:
        return [_public(r) for r in c.execute("SELECT * FROM builder_secrets WHERE owner=? ORDER BY name", (owner,))]
    finally:
        c.close()


def exists(owner: str, name: str) -> bool:
    return get(owner, name) is not None


def delete(owner: str, name: str) -> bool:
    c = db()
    try:
        with c:
            n = c.execute("DELETE FROM builder_secrets WHERE owner=? AND name=?", (owner, str(name).lower())).rowcount
        if n:
            audit.info("VAULT delete owner=%s name=%s", owner, name)
        return bool(n)
    finally:
        c.close()


def resolve(owner: str, name: str, used_by: str = "") -> str:
    """The plaintext, for server code that applies an approved change set. Never returned by an API or a tool."""
    c = db()
    try:
        r = c.execute("SELECT * FROM builder_secrets WHERE owner=? AND name=?", (owner, str(name).lower())).fetchone()
        if r is None:
            raise ApiError(404, "builder.secret_missing", f"no secret named «{name}»")
        try:
            value = crypto.decrypt_bound(r["enc"], _aad(owner, r["name"])) or ""
        except crypto.SecretError:
            raise ApiError(503, "builder.no_vault_key", "the vault key is missing or changed")
        if not value:
            raise ApiError(503, "builder.no_vault_key", "the vault key is missing or changed")
        users = [x for x in (r["used_by"] or "").split(",") if x]
        if used_by and used_by not in users:
            users.append(used_by)
        with c:
            c.execute("UPDATE builder_secrets SET last_used=?, used_by=? WHERE owner=? AND name=?",
                      (time.time(), ",".join(users[-20:]), owner, r["name"]))
        audit.info("VAULT use owner=%s name=%s by=%s", owner, r["name"], used_by[:60])
        return value
    finally:
        c.close()
