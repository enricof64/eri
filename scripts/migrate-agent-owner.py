#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Make an existing scope an AGENT scope owned by a person.

    python scripts/migrate-agent-owner.py --agent assistant --owner alice           # dry run
    python scripts/migrate-agent-owner.py --agent assistant --owner alice --commit  # apply

What it does (only with --commit; the default prints the plan and writes
nothing):
  1. adds `brain_users.owner_id` if the schema does not have it yet (same DDL
     as packages/brain_core/db/migrations/0005_agent_owner.sql);
  2. sets `kind='agent'` and `owner_id=<owner>` on the agent row.

What it does NOT do: touch grants or memories. Existing `reader` grants on the
agent keep working (read-only) and are listed so the administrator can review
them on the «Accessi alle memorie» page; a `reader` grant of the owner on its
own agent becomes redundant and is reported as such (harmless, not removed).

Connection: --database-url, else DATABASE_URL, else POSTGRES_HOST/PORT/USER/
PASSWORD/DB (the variables of the rest of the stack). Nothing secret is
printed. Exit codes: 0 ok / nothing to do, 1 refused, 2 usage/connection.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

UID = re.compile(r"[a-z][a-z0-9_-]{1,30}")

DDL = (
    "ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS owner_id text",
    "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = "
    "'brain_users_owner_id_fkey') THEN ALTER TABLE brain_users ADD CONSTRAINT "
    "brain_users_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES brain_users (user_id) "
    "ON DELETE SET NULL; END IF; END $$",
)


def connect(url: str):
    import psycopg2
    if url:
        return psycopg2.connect(url)
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", "5432"),
        user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PASSWORD"),
        dbname=os.getenv("POSTGRES_DB"))


def plan(cur, agent: str, owner: str):
    """Return (problems, actions, notes) — pure reads."""
    problems, actions, notes = [], [], []
    cur.execute("SELECT 1 FROM information_schema.columns "
                "WHERE table_name='brain_users' AND column_name='owner_id'")
    has_col = cur.fetchone() is not None
    if not has_col:
        actions.append("add column brain_users.owner_id (+ FK, ON DELETE SET NULL)")
    cols = "user_id, kind, active" + (", owner_id" if has_col else ", NULL")
    cur.execute(f"SELECT {cols} FROM brain_users WHERE user_id IN (%s, %s)", (agent, owner))
    rows = {r[0]: r for r in cur.fetchall()}
    a, o = rows.get(agent), rows.get(owner)
    if not a:
        problems.append(f"agent scope '{agent}' does not exist")
    if not o:
        problems.append(f"owner '{owner}' does not exist")
    elif o[1] != "human" or not o[2]:
        problems.append(f"owner '{owner}' must be an active person (kind={o[1]}, active={o[2]})")
    if a and a[1] == "human":
        problems.append(f"'{agent}' is a person (kind=human): refusing to turn a person into an agent")
    if problems:
        return problems, actions, notes
    if a[1] != "agent":
        actions.append(f"kind of '{agent}': {a[1]} -> agent")
    if (a[3] or "") != owner:
        actions.append(f"owner of '{agent}': {a[3] or '(none)'} -> {owner}")
    cur.execute("SELECT subject, mode, coalesce(granted_by,'') FROM brain_scope_grants "
                "WHERE object=%s ORDER BY mode, subject", (agent,))
    for subj, mode, by in cur.fetchall():
        if subj == owner and mode == "reader":
            notes.append(f"grant {subj} -> {agent} (reader) is now redundant: the owner reads and "
                         "writes its agents anyway (kept; remove it from the page if you like)")
        else:
            notes.append(f"grant kept: {subj} -> {agent} ({mode}, by {by or '?'}) — read-only access")
    cur.execute("SELECT object, mode FROM brain_scope_grants WHERE subject=%s", (agent,))
    for obj, mode in cur.fetchall():
        notes.append(f"'{agent}' is {mode} of '{obj}': inert from now on (an agent scope "
                     "reads and writes only itself); kept")
    return problems, actions, notes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--agent", required=True, help="user_id of the agent scope (e.g. assistant)")
    ap.add_argument("--owner", required=True, help="user_id of the person who runs those agents")
    ap.add_argument("--commit", action="store_true", help="apply (default: dry run)")
    ap.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""))
    args = ap.parse_args(argv)
    agent, owner = args.agent.strip().lower(), args.owner.strip().lower()
    if not (UID.fullmatch(agent) and UID.fullmatch(owner)) or agent == owner:
        print("agent and owner must be distinct lowercase user_ids", file=sys.stderr)
        return 2
    try:
        conn = connect(args.database_url)
    except Exception as e:      # message only, never the URL (it may hold a password)
        print(f"cannot connect to Postgres: {type(e).__name__}", file=sys.stderr)
        return 2
    try:
        with conn.cursor() as cur:
            problems, actions, notes = plan(cur, agent, owner)
        mode = "COMMIT" if args.commit else "DRY RUN (nothing written; add --commit)"
        print(f"== {mode}: {agent} -> agent scope owned by {owner}")
        for p in problems:
            print(f"  ! {p}")
        for a in actions:
            print(f"  * {a}")
        for n in notes:
            print(f"  - {n}")
        if problems:
            return 1
        if not actions:
            print("  nothing to do")
            return 0
        if not args.commit:
            return 0
        with conn, conn.cursor() as cur:
            for stmt in DDL:
                cur.execute(stmt)
            cur.execute("UPDATE brain_users SET kind='agent', owner_id=%s WHERE user_id=%s",
                        (owner, agent))
        print("  applied. mem0-api picks it up within 60 s (registry cache).")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
