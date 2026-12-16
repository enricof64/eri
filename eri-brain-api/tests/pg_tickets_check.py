#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""The ticket scenarios against REAL Postgres, through PgTicketStore and
PgSpaceStore (SPEC §58).

Not a pytest module (the offline suite stubs psycopg2): it is run by the
migration rehearsal, on a throwaway copy of the production schema with 0007
applied, never against a live database:

    MIGRATE_FLAGS=--allow-checksum-drift \\
    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" --entrypoint python \\
        <the eri-brain-api image> eri-brain-api/tests/pg_tickets_check.py' \\
    scripts/db-migration-rehearsal.sh 0007_tickets

It refuses to run unless the database is called `rehearsal`. Everything it
creates is fictional and goes with the throwaway database.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent, HERE.parent.parent / "packages"):
    sys.path.insert(0, str(p))

import psycopg2  # noqa: E402

import spaces as spaces_api  # noqa: E402
import tickets as api  # noqa: E402
import tickets_harness as hx  # noqa: E402

DSN = os.environ["DSN"]


def conn():
    return psycopg2.connect(DSN)


def sql(statement, args=(), fetch=False):
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute(statement, args)
            rows = cur.fetchall() if fetch else None
        c.commit()
        return rows
    finally:
        c.close()


def main() -> int:
    if sql("SELECT current_database()", fetch=True)[0][0] != "rehearsal":
        print("refusing: not the rehearsal database")
        return 2

    # The mirror path (`ensure_tickets_tables`): roll 0007 back, let eri-brain-api
    # apply it at start, check it is recorded exactly as migrate.py would.
    from brain_core.db import migrate
    root = HERE.parent.parent
    # 0008 (SPEC §61) references the ticket tables: it goes first, and comes back
    sql((root / "packages/brain_core/db/rollback/0008_project_docs.sql").read_text())
    sql((root / "packages/brain_core/db/rollback/0007_tickets.sql").read_text())
    assert sql("SELECT to_regclass('public.brain_tickets')", fetch=True)[0][0] is None
    assert api.ensure_tickets_tables(conn, log=print) == "applied"
    checksum = sql("SELECT checksum FROM schema_migrations WHERE version='0007_tickets'", fetch=True)
    assert checksum[0][0] == migrate.compute_checksum(api.migration_path().read_text(encoding="utf-8"))
    assert api.ensure_tickets_tables(conn, log=print) == "present"
    import project_docs as docs_api
    assert docs_api.ensure_docs_tables(conn, log=print) == "applied"
    checksum = sql("SELECT checksum FROM schema_migrations WHERE version='0008_project_docs'", fetch=True)
    assert checksum[0][0] == migrate.compute_checksum(docs_api.migration_path().read_text(encoding="utf-8"))
    assert docs_api.ensure_docs_tables(conn, log=print) == "present"
    print("ok: schema mirror applies 0007 once, records it, then only probes")

    # fictional people on top of the rehearsal registry (alice admin, bob)
    sql("INSERT INTO brain_users(user_id, display_name, kind) VALUES "
        "('carol','Carol','human'), ('erin','Erin','human') ON CONFLICT DO NOTHING")
    space_store = spaces_api.PgSpaceStore(conn)
    ticket_store = api.PgTicketStore(conn)
    for u in ("alice", "bob", "carol", "erin"):
        space_store.ensure_personal(u)

    def registry():
        rows = sql("SELECT user_id, display_name, kind, active, is_admin, is_primary, owner_id, "
                   "account_type FROM brain_users", fetch=True)
        users = {r[0]: {"display_name": r[1], "kind": r[2], "active": r[3], "is_admin": r[4],
                        "is_primary": r[5], "owner_id": r[6], "account_type": r[7], "emails": []}
                 for r in rows}
        return {"users": users, "primary": "alice", "grants": [], "groups": {},
                **space_store.snapshot()}

    import docs_harness as dh
    doc_store = docs_api.PgDocStore(conn)
    mems: dict = {}
    # rehearsed before 0011 (SPEC §74): deletes as before 0011, the trash has its own check
    # 0022 (SPEC §778) is present on a copy that already has it (its own rehearsal, and later ones)
    board_on = bool(sql("SELECT count(*) = 2 FROM information_schema.columns WHERE "
                        "table_name='brain_tickets' AND column_name IN ('rank','agent_prompt')",
                        fetch=True)[0][0])
    c = hx.build_client(space_store, ticket_store, registry, doc_store=doc_store, memories=mems,
                        trash=False, board=board_on)
    w = hx.setup_world(c)
    hx.scenario_crud(c, w)
    print("ok: CRUD, keys, idempotency, If-Match, workflow, labels, comments, links, events")
    hx.scenario_isolation(c, w)
    print("ok: isolation both ways (other space, non-member, admin, personal, bound token)")
    hx.scenario_project_scoped(c, w)
    print("ok: project-scoped member")
    hx.scenario_feed_work_internal(c, w)
    print("ok: feed, /v1/me/work, internal door as a person, service-wide events, bound tokens (SPEC §59)")
    dh.scenario_docs(c, w)
    dh.scenario_docs_project_scoped(c, w)
    dh.scenario_attachments(c, w)
    mems.update(dh.project_memories(space_store.get_space(w["ws"])["scope_id"]))
    dh.scenario_hub_reads(c, w, "")
    print("ok: decisions/documents, attachments' metadata, project memories, latest activity (SPEC §61)")
    if board_on:
        hx.scenario_board(c, w)
        print("ok: project board — lazy rank, move across columns, conflict, delta, agent prompt (SPEC §778)")
    off = hx.build_client(space_store, ticket_store, registry, env={}, trash=False, board=board_on)
    hx.scenario_flag_off(off, w)
    print("ok: flag off")

    # What only the database can prove.
    # 1. No cascade from projects: deleting a project with tickets fails.
    try:
        sql("DELETE FROM brain_projects WHERE id=%s", (w["Acme Care"],))
        raise AssertionError("a project with tickets was deleted")
    except psycopg2.errors.ForeignKeyViolation:
        pass
    # 2. The space is the project's: moving the row moves the tickets.
    t = hx._new(c, w["ws"], w["Gamma"], title="Viaggia col progetto")
    sql("UPDATE brain_projects SET space_id=%s WHERE id=%s", (w["ws2"], w["Gamma"]))
    assert ticket_store.get_ticket(w["ws"], t["id"]) is None
    assert ticket_store.get_ticket(w["ws2"], t["id"])["space_id"] == w["ws2"]
    sql("UPDATE brain_projects SET space_id=%s WHERE id=%s", (w["ws"], w["Gamma"]))
    # 3. CHECKs hold even for a writer that skips the API.
    for bad in ("UPDATE brain_tickets SET status_category='doing' WHERE id=%s",
                "UPDATE brain_tickets SET title='' WHERE id=%s",
                "UPDATE brain_tickets SET estimate=5000 WHERE id=%s"):
        try:
            sql(bad, (t["id"],))
            raise AssertionError(bad)
        except psycopg2.errors.CheckViolation:
            pass
    # 4. Racing creates with one idempotency key: one ticket.
    row = {"id": "tk_01JZZZZZZZZZZZZZZZZZZZZZZZ", "project_id": w["Gamma"], "type": "task",
           "title": "Gara", "body": "", "status": "todo", "status_category": "unstarted",
           "priority": "none", "reporter": "bob", "labels": [], "idempotency_key": "race-1"}
    first = ticket_store.create_ticket(row, {"actor": "bob", "via": "check", "kind": "created"})
    again = ticket_store.create_ticket({**row, "id": "tk_01JYYYYYYYYYYYYYYYYYYYYYYY"},
                                       {"actor": "bob", "via": "check", "kind": "created"})
    assert first == (row["id"], True) and again == (row["id"], False)
    n = sql("SELECT count(*) FROM brain_tickets WHERE idempotency_key='race-1'", fetch=True)[0][0]
    assert n == 1
    # …and a true race: another transaction holds the key, uncommitted, while
    # the store inserts; the unique index makes it wait, then it returns the
    # winner instead of failing.
    import threading
    import time
    held = conn()
    with held.cursor() as cur:
        cur.execute("INSERT INTO brain_tickets (id, project_id, number, title, status, "
                    "status_category, reporter, idempotency_key) VALUES (%s,%s,999,'Gara 2',"
                    "'todo','unstarted','bob','race-2')", ("tk_01JXXXXXXXXXXXXXXXXXXXXXXX", w["Gamma"]))
    out = {}
    th = threading.Thread(target=lambda: out.update(r=ticket_store.create_ticket(
        {**row, "id": "tk_01JWWWWWWWWWWWWWWWWWWWWWWW", "idempotency_key": "race-2"},
        {"actor": "bob", "via": "check", "kind": "created"})))
    th.start()
    time.sleep(1.0)
    held.commit()
    held.close()
    th.join(15)
    assert out.get("r") == ("tk_01JXXXXXXXXXXXXXXXXXXXXXXX", False), out
    # 5. Full-text search uses the GIN index's configuration.
    hits = ticket_store.list_tickets(w["ws"], None, {"q": "progetto viaggia"}, 10)
    assert [x["id"] for x in hits] == [t["id"]]
    print("ok: no cascade, space through the project, CHECKs, idempotency race, search")

    # Leave the copy as the rehearsal expects it: its next step deletes `bob`,
    # which a personal project of his would block (brain_projects.space_id has
    # no cascade — a Phase 1 rule, not a ticket one).
    sql("DELETE FROM brain_projects WHERE space_id LIKE 'personal:%%'")
    print("pg_tickets_check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
