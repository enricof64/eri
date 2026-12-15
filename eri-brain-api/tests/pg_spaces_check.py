#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""The spaces scenarios against REAL Postgres, through PgSpaceStore (SPEC §49).

Not a pytest module (the offline suite stubs psycopg2): it is run by the
migration rehearsal, on a throwaway copy of the production schema with 0006
applied, never against a live database:

    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" <image with fastapi+psycopg2> \\
        python eri-brain-api/tests/pg_spaces_check.py' \\
    scripts/db-migration-rehearsal.sh 0006_spaces

It refuses to run unless the database is called `rehearsal` (the name the
rehearsal script gives its throwaway database).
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
import spaces_harness as hx  # noqa: E402

DSN = os.environ["DSN"]


def conn():
    return psycopg2.connect(DSN)


def main() -> int:
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("SELECT current_database()")
        if cur.fetchone()[0] != "rehearsal":
            print("refusing: not the rehearsal database")
            return 2
        # fictional people on top of the rehearsal registry (alice admin, bob)
        cur.execute("INSERT INTO brain_users(user_id, display_name, kind) VALUES "
                    "('carol','Carol','human'), ('gus','Gus','human') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO mem0_memories(id, payload) VALUES "
                    "(gen_random_uuid(), '{\"user_id\": \"alice\", \"data\": \"x\"}')")
    c0.commit()
    c0.close()

    # The mirror path (`_ensure_spaces_tables`): roll 0006 back, let eri-brain-api
    # apply it at start, check it is recorded exactly as migrate.py would.
    from brain_core.db import migrate
    root = HERE.parent.parent
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute((root / "packages/brain_core/db/rollback/0006_spaces.sql").read_text())
        cur.execute("SELECT to_regclass('public.brain_spaces')")
        assert cur.fetchone()[0] is None
    c0.commit()
    c0.close()
    assert api.ensure_spaces_tables(conn, log=print) == "applied"
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("SELECT checksum FROM schema_migrations WHERE version='0006_spaces'")
        sql = api.migration_path().read_text(encoding="utf-8")
        assert cur.fetchone()[0] == migrate.compute_checksum(sql)
        cur.execute("SELECT count(*) FROM brain_spaces WHERE kind='personal'")
        assert cur.fetchone()[0] >= 2
    c0.close()
    assert api.ensure_spaces_tables(conn, log=print) == "present"
    print("ok: schema mirror applies 0006 once, records it, then only probes")
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("UPDATE brain_users SET account_type='guest' WHERE user_id='gus'")
    c0.commit()
    c0.close()
    store = api.PgSpaceStore(conn)
    for u in ("alice", "bob", "carol", "gus"):
        store.ensure_personal(u)

    def registry():
        c = conn()
        try:
            with c.cursor() as cur:
                cur.execute("SELECT user_id, display_name, kind, active, is_admin, is_primary, "
                            "owner_id, account_type FROM brain_users")
                users = {r[0]: {"display_name": r[1], "kind": r[2], "active": r[3],
                                "is_admin": r[4], "is_primary": r[5], "owner_id": r[6],
                                "account_type": r[7], "emails": []} for r in cur.fetchall()}
        finally:
            c.close()
        return {"users": users, "primary": "alice", "grants": [], "groups": {},
                **store.snapshot()}

    def add_project(sid, pid, slug):
        c = conn()
        with c.cursor() as cur:
            cur.execute("INSERT INTO brain_projects(id, space_id, slug, name) VALUES (%s,%s,%s,%s)",
                        (pid, sid, slug, slug.title()))
        c.commit()
        c.close()

    client = hx.build_client(store, registry)
    ws = hx.scenario_create_and_isolation(client, store, add_project, registry)
    print("ok: create + isolation", ws["id"])
    hx.scenario_members_and_projects(client, store, add_project, ws)
    print("ok: members + selected projects + roles")
    hx.scenario_admin_read(client, store, ws)
    print("ok: admin_read_all off/on + audit")
    hx.scenario_delete(client, store, registry)
    print("ok: create/patch/delete a second space")
    # Space-bound tokens: the very statements server.py runs (SPEC §50).
    c0 = conn()
    with c0.cursor() as cur:
        for name, days in (("bob-work-90", "90"), ("bob-work-forever", None)):
            cur.execute(api.TOKEN_INSERT_SPACE_SQL,
                        (name, "h-" + name, "sbmcp_x", "w-x+w-x-agents", "bob", days, days, ws["id"]))
            _tid, _created, expires = cur.fetchone()
            assert (expires is None) == (days is None), name
        cur.execute("INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by) "
                    "VALUES ('legacy','h-legacy','sbmcp_l','bob','bob') RETURNING id")
        cur.execute(api.TOKEN_VERIFY_SQL, ("h-bob-work-90",))
        assert cur.fetchone() == ("bob-work-90", "w-x+w-x-agents", ws["id"], "bob")
        cur.execute(api.TOKEN_VERIFY_SQL, ("h-legacy",))
        assert cur.fetchone() == ("legacy", "bob", None, "bob")
        cur.execute(api.TOKEN_VERIFY_LEGACY_SQL, ("h-legacy",))
        assert cur.fetchone() == ("legacy", "bob")
        cur.execute("DELETE FROM mcp_tokens WHERE token_hash LIKE 'h-%'")
    c0.commit()
    c0.close()
    print("ok: space-token SQL (insert with/without expiry, verify, legacy rows)")

    hx.scenario_projects(client, store, store.legacy_row)
    print("ok: projects API, links, legacy dual write, selected members (SPEC §51)")

    # The backfill script, for real, on fictional legacy rows.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "migrate_projects", HERE.parent.parent / "scripts" / "migrate-projects-to-spaces.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("INSERT INTO projects (slug, name, github_url, forgejo_url, siyuan_doc_id) VALUES "
                    "('pgcheck-a','A','https://github.com/o/a','https://forge.example/o/a','d1'), "
                    "('pgcheck-b','B',NULL,NULL,NULL) ON CONFLICT DO NOTHING")
    c0.commit()
    c0.close()
    assert mp.main(["--database-url", DSN]) == 0                       # dry run
    assert mp.main(["--database-url", DSN, "--commit"]) == 0
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("SELECT p.slug, count(l.*) FROM brain_projects p LEFT JOIN brain_project_links l "
                    "ON l.project_id = p.id WHERE p.legacy_slug LIKE 'pgcheck-%' "
                    "AND p.space_id = 'personal:alice' GROUP BY p.slug ORDER BY p.slug")
        assert cur.fetchall() == [("pgcheck-a", 4), ("pgcheck-b", 1)]
    c0.close()
    assert mp.main(["--database-url", DSN, "--commit"]) == 0           # idempotent
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("SELECT count(*) FROM brain_projects WHERE legacy_slug LIKE 'pgcheck-%'")
        assert cur.fetchone()[0] == 2
    c0.close()
    print("ok: migrate-projects-to-spaces.py (dry run, commit, idempotent)")

    # /v1/projects/* → brain_projects: the mirror functions server.py calls,
    # inside a legacy transaction, on real Postgres (SAVEPOINT included).
    import projects as papi
    c0 = conn()
    with c0.cursor() as cur:
        cur.execute("INSERT INTO projects (slug, name) VALUES ('pgcheck-c', 'C')")
        papi.legacy_mirror_create(cur, "alice", {"slug": "pgcheck-c", "name": "C",
                                                 "github_url": "https://github.com/o/c"})
        papi.legacy_mirror_update(cur, "alice", "pgcheck-c",
                                  {"name": "C2", "github_url": "https://github.com/o/c2"})
        cur.execute("SELECT p.name, l.ref FROM brain_projects p JOIN brain_project_links l "
                    "ON l.project_id = p.id AND l.kind = 'repo' WHERE p.legacy_slug = 'pgcheck-c'")
        assert cur.fetchall() == [("C2", "https://github.com/o/c2")]
        # a failing mirror never aborts the legacy transaction
        papi.legacy_mirror_create(cur, "alice", {"slug": "x" * 200, "name": None})
        cur.execute("SELECT 1 FROM projects WHERE slug = 'pgcheck-c'")
        assert cur.fetchone()
        papi.legacy_mirror_delete(cur, "alice", "pgcheck-c")
        cur.execute("SELECT count(*) FROM brain_projects WHERE legacy_slug = 'pgcheck-c'")
        assert cur.fetchone()[0] == 0
    c0.commit()
    c0.close()
    print("ok: legacy /v1/projects dual write (create, update, failure isolation, delete)")

    snap = store.snapshot()
    assert snap["projects"], "load_snapshot must read brain_projects"
    assert ws["id"] in snap["spaces"] and "bob" in snap["space_members"][ws["id"]]
    assert store.memory_count("alice") >= 1
    print("pg_spaces_check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
