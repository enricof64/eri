# SPDX-License-Identifier: AGPL-3.0-only
"""READ-ONLY access to mautrix-whatsapp's own Postgres (`user_portal`,
`portal`) — same defence-in-depth shape as finance-agent's `txsource.py`,
because the risk is the same shape: this database is not ours, it belongs to
the bridge:

1. the role: a dedicated login role with SELECT on `user_portal` and `portal`
   only, nothing else — not `message`, not `user_login` (sql/readonly-role.sql).
   `PgSource` refuses to run the real query if the role it is connected as is
   a superuser or may INSERT/UPDATE/DELETE/TRUNCATE either table, i.e. if the
   operator pointed it at the bridge's own owner role by mistake — a mistake
   that would otherwise be invisible until someone noticed this proxy could
   also write;
2. the session: `default_transaction_read_only=on` and a statement timeout in
   the connection options, plus `read_only` on the connection itself;
3. the code: the only statements are the constants below (SELECT, bound
   parameters only — no string building), checked by the tests.

`user_portal.preferred` is mautrix-whatsapp's bridgev2 answer to "which login
sends for this portal", one row per (bridge_id, user_mxid, login_id,
portal_id, portal_receiver). A portal can have more than one login mapped to
it (a WhatsApp group both of the owner's numbers are members of): normally
zero of those rows carry `preferred=true` (nobody has run
`!wa set-preferred-login` for that room yet) and the caller must not guess;
after the command exactly one does. More than one `preferred=true` row for
the same portal would mean the bridge's own invariant broke — treated as
`ambiguous`, never resolved by picking one.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

SQL_PREFERRED_LOGIN = (
    "SELECT up.login_id, up.preferred "
    "FROM portal p "
    "JOIN user_portal up ON up.bridge_id = p.bridge_id "
    "AND up.portal_id = p.id AND up.portal_receiver = p.receiver "
    "WHERE p.mxid = %(room_id)s AND up.user_mxid = %(owner_mxid)s"
)
SQL_ROLE_CHECK = (
    "SELECT r.rolsuper, "
    "has_table_privilege(current_user, 'user_portal', 'INSERT') OR "
    "has_table_privilege(current_user, 'user_portal', 'UPDATE') OR "
    "has_table_privilege(current_user, 'user_portal', 'DELETE') OR "
    "has_table_privilege(current_user, 'user_portal', 'TRUNCATE') OR "
    "has_table_privilege(current_user, 'portal', 'INSERT') OR "
    "has_table_privilege(current_user, 'portal', 'UPDATE') OR "
    "has_table_privilege(current_user, 'portal', 'DELETE') OR "
    "has_table_privilege(current_user, 'portal', 'TRUNCATE') AS can_write "
    "FROM pg_roles r WHERE r.rolname = current_user"
)
STATEMENTS = (SQL_PREFERRED_LOGIN, SQL_ROLE_CHECK)
CONN_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=5000"


class SourceError(Exception):
    """The fact cannot be read (not configured, unreachable, unsafe role)."""


def dsn_from_env(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    path = (env.get("MATRIX_LOGIN_PROXY_PG_DSN_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return (env.get("MATRIX_LOGIN_PROXY_PG_DSN") or "").strip()


def resolve(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Pure: the rows the SQL above returned -> one of four outcomes. Unit
    tested without a database. `unknown_room` means the room is not a
    WhatsApp portal this proxy knows about for this owner at all (wrong
    room_id, or a portal that belongs to someone else) — a different fact
    from `not_set` (a real portal with more than one login and nobody has
    picked a sender yet, the common case for a freshly-bridged shared group)."""
    if not rows:
        return {"status": "unknown_room", "login_id": None}
    preferred = [r["login_id"] for r in rows if r.get("preferred")]
    if len(preferred) == 1:
        return {"status": "set", "login_id": preferred[0]}
    if not preferred:
        return {"status": "not_set", "login_id": None}
    return {"status": "ambiguous", "login_id": None}   # bridge invariant broken: never pick one


class PgSource:
    """Postgres via psycopg 3 (imported lazily: the tests never need it)."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._checked = False

    async def _rows(self, sql: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        if sql not in STATEMENTS:                       # nothing but the vetted statements
            raise SourceError("statement not allowed")
        if not self.dsn:
            raise SourceError("MATRIX_LOGIN_PROXY_PG_DSN non configurato")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise SourceError("psycopg mancante") from e
        try:
            conn = await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=5,
                                                         row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise SourceError(f"database del bridge non raggiungibile ({type(e).__name__})") from None
        try:
            await conn.set_read_only(True)
            async with conn.cursor() as cur:
                if not self._checked:
                    await cur.execute(SQL_ROLE_CHECK)
                    row = await cur.fetchone() or {}
                    if row.get("rolsuper") or row.get("can_write"):
                        raise SourceError("il ruolo Postgres configurato può scrivere su user_portal/portal: "
                                          "uso rifiutato (serve il ruolo di sola lettura, sql/readonly-role.sql)")
                    self._checked = True
                await cur.execute(sql, params)
                return list(await cur.fetchall())
        except SourceError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SourceError(f"query del bridge falsa ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def preferred_login(self, room_id: str, owner_mxid: str) -> Dict[str, Any]:
        if not room_id or not owner_mxid:
            return {"status": "unknown_room", "login_id": None}
        rows = await self._rows(SQL_PREFERRED_LOGIN, {"room_id": room_id, "owner_mxid": owner_mxid})
        return resolve(rows)
