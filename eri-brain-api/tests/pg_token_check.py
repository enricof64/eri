#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""SPEC §65 on REAL Postgres: migration 0009's start-up mirror and the token
statements server.py runs (insert a narrowed space token, verify it, legacy
and plain space tokens unchanged). Run by the migration rehearsal on a
throwaway copy of the production schema:

    MIGRATE_FLAGS=--allow-checksum-drift \\
    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" --entrypoint python \\
        <the eri-brain-api image> eri-brain-api/tests/pg_token_check.py' \\
    scripts/db-migration-rehearsal.sh 0009_token_binding
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent, HERE.parent.parent / "packages"):
    sys.path.insert(0, str(p))

import psycopg2  # noqa: E402

import spaces as api  # noqa: E402

DSN = os.environ["DSN"]


def conn():
    return psycopg2.connect(DSN)


def run(sql, args=(), fetch=False):
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute(sql, args)
            out = cur.fetchall() if fetch else None
        c.commit()
        return out
    finally:
        c.close()


def main() -> int:
    if run("SELECT current_database()", fetch=True)[0][0] != "rehearsal":
        print("refusing: not the rehearsal database")
        return 2
    from brain_core.db import migrate
    root = HERE.parent.parent
    run((root / "packages/brain_core/db/rollback/0009_token_binding.sql").read_text())
    assert api.ensure_token_binding(conn, log=print) == "applied"
    sql = (root / "packages/brain_core/db/migrations/0009_token_binding.sql").read_text(encoding="utf-8")
    got = run("SELECT checksum FROM schema_migrations WHERE version='0009_token_binding'", fetch=True)
    assert got[0][0] == migrate.compute_checksum(sql)
    assert api.ensure_token_binding(conn, log=print) == "present"
    print("ok: schema mirror applies 0009 once, records it, then only probes")

    ws = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
    c = conn()
    with c.cursor() as cur:
        cur.execute(api.TOKEN_INSERT_BOUND_SQL, ("bob-acme", "h-bob-acme", "sbmcp_x", "w-x+w-x-agents", "bob",
                                                 "30", "30", ws, "pr_01JAAAAAAAAAAAAAAAAAAAAAAA",
                                                 ["memory.read", "tickets.read"]))
        _id, _created, expires = cur.fetchone()
        assert expires is not None
        cur.execute(api.TOKEN_INSERT_BOUND_SQL, ("bob-caps", "h-bob-caps", "sbmcp_y", "w-x+w-x-agents", "bob",
                                                 None, None, ws, None, ["tickets.read"]))
        cur.execute(api.TOKEN_INSERT_SPACE_SQL, ("bob-ws", "h-bob-ws", "sbmcp_z", "w-x+w-x-agents", "bob",
                                                 None, None, ws))
        cur.execute("INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by) "
                    "VALUES ('legacy','h-legacy','sbmcp_l','bob','bob')")
        cur.execute(api.TOKEN_VERIFY_BOUND_SQL, ("h-bob-acme",))
        assert cur.fetchone() == ("bob-acme", "w-x+w-x-agents", ws, "bob",
                                  "pr_01JAAAAAAAAAAAAAAAAAAAAAAA", ["memory.read", "tickets.read"])
        cur.execute(api.TOKEN_VERIFY_BOUND_SQL, ("h-bob-caps",))
        assert cur.fetchone()[4:] == (None, ["tickets.read"])
        cur.execute(api.TOKEN_VERIFY_BOUND_SQL, ("h-bob-ws",))
        assert cur.fetchone()[4:] == (None, None)
        cur.execute(api.TOKEN_VERIFY_BOUND_SQL, ("h-legacy",))
        assert cur.fetchone() == ("legacy", "bob", None, "bob", None, None)
        cur.execute(api.TOKEN_VERIFY_SQL, ("h-bob-acme",))           # the 0006 statement still works
        assert cur.fetchone() == ("bob-acme", "w-x+w-x-agents", ws, "bob")
        cur.execute("DELETE FROM mcp_tokens WHERE token_hash LIKE 'h-%'")
    c.commit()
    c.close()
    print("ok: narrowed / plain space / legacy tokens: insert and verify")
    print("pg_token_check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
