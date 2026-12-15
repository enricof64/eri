#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""The 30-day trash of tickets and comments (SPEC §74) against REAL Postgres,
through PgTicketStore and PgSyncStore. Run by the migration rehearsal on a
throwaway copy of the production schema with 0011 applied:

    MIGRATE_FLAGS=--allow-checksum-drift \\
    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" --entrypoint python \\
        <the eri-brain-api image> eri-brain-api/tests/pg_trash_check.py' \\
    scripts/db-migration-rehearsal.sh 0011_trash

What it proves beyond the offline suite: the start-up mirror of 0011, the SQL
of every hidden path (lists, search, feeds, notifications, «my work»,
attachments), the trash routes and the purge, and the tracker sync around a
trashed ticket (outbox paused, mapping kept, purge drops the mapping and never
deletes the remote issue). It refuses to run unless the database is called
`rehearsal`. Fictional people and repositories only.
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
import ticket_sync as sync_api  # noqa: E402
import tickets as api  # noqa: E402
import tickets_harness as hx  # noqa: E402

DSN = os.environ["DSN"]
REPO = "https://github.com/acme-care/app"
RK = "github.com/acme-care/app"
SHA = "ab" * 32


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


def age(item_id: str, days: int) -> None:
    table = "brain_tickets" if item_id.startswith("tk_") else "brain_ticket_comments"
    sql(f"UPDATE {table} SET deleted_at = deleted_at - make_interval(days => %s) WHERE id=%s",
        (int(days), item_id))


def outbox(tid):
    return sql("SELECT op, state, fields FROM brain_sync_outbox WHERE ticket_id=%s ORDER BY id", (tid,), fetch=True)


def main() -> int:
    if sql("SELECT current_database()", fetch=True)[0][0] != "rehearsal":
        print("refusing: not the rehearsal database")
        return 2
    root = HERE.parent.parent
    from brain_core.db import migrate

    # The mirror path: roll 0011 back, let eri-brain-api apply it at start.
    sql((root / "packages/brain_core/db/rollback/0011_trash.sql").read_text())
    assert api.ensure_trash_columns(conn, log=print) == "applied"
    up = (root / "packages/brain_core/db/migrations/0011_trash.sql").read_text(encoding="utf-8")
    assert sql("SELECT checksum FROM schema_migrations WHERE version='0011_trash'",
               fetch=True)[0][0] == migrate.compute_checksum(up)
    assert api.ensure_trash_columns(conn, log=print) == "present"
    idx = {r[0] for r in sql("SELECT indexname FROM pg_indexes WHERE indexname LIKE '%%trash_idx'", fetch=True)}
    assert idx == {"brain_tickets_trash_idx", "brain_ticket_comments_trash_idx"}, idx
    print("ok: schema mirror applies 0011 once, records it, then only probes; partial indexes")

    assert sync_api.ensure_sync_tables(conn, log=print) in ("present", "applied")
    api.OUTBOX["on"] = True
    sql("INSERT INTO brain_users(user_id, display_name, kind) VALUES ('carol','Carol','human'), "
        "('erin','Erin','human'), ('frank','Frank','human') ON CONFLICT DO NOTHING")
    space_store = spaces_api.PgSpaceStore(conn)
    ticket_store = api.PgTicketStore(conn)
    sync_store = sync_api.PgSyncStore(conn)
    for u in ("alice", "bob", "carol", "erin", "frank"):
        space_store.ensure_personal(u)

    def registry():
        rows = sql("SELECT user_id, display_name, kind, active, is_admin, is_primary, owner_id, "
                   "account_type FROM brain_users", fetch=True)
        users = {r[0]: {"display_name": r[1], "kind": r[2], "active": r[3], "is_admin": r[4],
                        "is_primary": r[5], "owner_id": r[6], "account_type": r[7], "emails": []}
                 for r in rows}
        return {"users": users, "primary": "alice", "grants": [], "groups": {},
                **space_store.snapshot()}

    c = hx.build_client(space_store, ticket_store, registry, sync_store=sync_store, trash=True)
    assert api.TRASH["on"]
    w = hx.setup_world(c)
    hx.scenario_crud(c, w)
    print("ok: CRUD with deletes into the trash (trash → purge of ACME-1, audited by key)")
    hx.scenario_isolation(c, w)
    hx.scenario_project_scoped(c, w)
    hx.scenario_feed_work_internal(c, w)
    print("ok: isolation, project-scoped member, feed / my work / internal door unchanged")
    hx.scenario_trash(c, w, age)
    print("ok: trash scenario — hidden everywhere, restore / forever by the deleter or owner/admin, "
          "«Svuota cestino», daily purge, leaks refused")
    off = hx.build_client(space_store, ticket_store, registry, sync_store=sync_store, env={}, trash=True)
    hx.scenario_trash_flag_off(off, w)
    print("ok: flag off")

    H, SVC, ws, pid = hx.H, hx.SVC, w["ws"], w["Acme Care"]
    base = f"/v1/spaces/{ws}"

    # attachments: the files stay known while in the trash, go with the purge
    t = hx._new(c, ws, pid, title="Con allegati")
    cm = c.post(f"{base}/tickets/{t['id']}/comments", headers=H("bob"), json={"body": "con file"}).json()
    a1, a2 = "ta_01JAAAAAAAAAAAAAAAAAAAAAA1", "ta_01JAAAAAAAAAAAAAAAAAAAAAA2"
    for aid, extra in ((a1, {}), (a2, {"comment_id": cm["id"]})):
        r = c.post(f"/v1/internal/spaces/{ws}/tickets/{t['id']}/attachments", headers=SVC,
                   params={"as_user": "bob"},
                   json={"id": aid, "name": "x.png", "mime": "image/png", "size": 10, "sha256": SHA, **extra})
        assert r.status_code == 201, r.text
    known = "/v1/internal/tickets/attachments/known"
    assert c.delete(f"{base}/tickets/{t['id']}/comments/{cm['id']}", headers=H("bob")).status_code == 200
    assert [x["id"] for x in c.get(f"{base}/tickets/{t['id']}", headers=H("bob")).json()["attachments"]] == [a1]
    assert c.get(f"{base}/attachments/{a2}", headers=H("bob")).status_code == 404
    assert c.delete(f"{base}/tickets/{t['id']}", headers=H("bob")).status_code == 200
    assert c.get(f"{base}/attachments/{a1}", headers=H("bob")).status_code == 404
    assert c.post(known, headers=SVC, json={"ids": [a1, a2]}).json() == {"known": [a1, a2]}
    assert c.delete(f"{base}/trash/{t['id']}", headers=H("bob")).status_code == 200
    assert c.post(known, headers=SVC, json={"ids": [a1, a2]}).json() == {"known": []}
    print("ok: attachments hidden with their ticket / comment, kept while in the trash, gone with the purge")

    # tracker sync around the trash
    links = f"{base}/projects/{pid}/links"
    assert c.post(links, headers=H("bob"), json={"kind": "repo", "ref": REPO, "role": "primary"}).status_code == 201
    assert c.post(links, headers=H("bob"), json={"kind": "tracker", "ref": REPO, "meta": {
        "provider": "github", "connection_id": "c1", "export": "ask"}}).status_code == 201
    iss = {"remote_id": "I_77", "number": 77, "url": f"{REPO}/issues/77", "title": "Sincronizzato",
           "body": "Corpo", "state": "open", "labels": [], "assignees": [], "author": "outsider",
           "updated_at": "2026-10-01T10:00:00Z"}
    apply = "/v1/internal/tickets/sync/apply"
    tid = c.post(apply, headers=SVC, json={"project_id": pid, "provider": "github", "repo_key": RK,
                                           "issue": iss}).json()["ticket_id"]
    claim = "/v1/internal/tickets/sync/outbox/claim"
    tk_ = c.get(f"{base}/tickets/{tid}", headers=H("bob")).json()
    assert c.patch(f"{base}/tickets/{tid}", headers=H("bob"),
                   json={"version": tk_["version"], "title": "Sincronizzato (locale)"}).status_code == 200
    c1 = c.post(f"{base}/tickets/{tid}/comments", headers=H("bob"), json={"body": "Pubblicato"}).json()
    agent = c.post(f"{base}/tickets/{tid}/comments", headers=H("bob", ws), json={"body": "Dall'agente"}).json()
    assert [(o[0], o[1]) for o in outbox(tid)] == [("update_issue", "pending"), ("create_comment", "pending"),
                                                   ("create_comment", "held")]
    # trashed: the queue waits, nothing is deleted remotely, the mapping stays
    assert c.delete(f"{base}/tickets/{tid}", headers=H("bob")).status_code == 200
    assert c.post(claim, headers=SVC, json={"limit": 50}).json()["rows"] == []
    assert [o[0] for o in outbox(tid)] == ["update_issue", "create_comment", "create_comment"]
    assert sql("SELECT remote_number FROM brain_ticket_remote WHERE ticket_id=%s", (tid,), fetch=True) == [(77,)]
    assert c.get(f"{base}/sync/held", headers=H("bob")).json()["held"] == []
    assert c.post(f"{base}/sync/comments/{agent['id']}/publish", headers=H("bob")).status_code == 404
    # the issue changes on GitHub meanwhile: applied to the trashed ticket, never re-imported
    n = sql("SELECT count(*) FROM brain_tickets WHERE project_id=%s", (pid,), fetch=True)[0][0]
    out = c.post(apply, headers=SVC, json={"project_id": pid, "provider": "github", "repo_key": RK,
                                           "issue": {**iss, "body": "Corpo nuovo",
                                                     "updated_at": "2026-10-02T10:00:00Z"}}).json()
    assert out["ticket_id"] == tid and out["created"] is False, out
    assert sql("SELECT count(*) FROM brain_tickets WHERE project_id=%s", (pid,), fetch=True)[0][0] == n
    assert sql("SELECT deleted_at IS NOT NULL, body FROM brain_tickets WHERE id=%s", (tid,),
               fetch=True) == [(True, "Corpo nuovo")]
    # restored: the sync resumes where it was
    assert c.post(f"{base}/trash/{tid}/restore", headers=H("bob")).status_code == 200
    rows = c.post(claim, headers=SVC, json={"limit": 50}).json()["rows"]
    assert [x["op"] for x in rows] == ["update_issue", "create_comment"], rows
    assert [h["comment_id"] for h in c.get(f"{base}/sync/held", headers=H("bob")).json()["held"]] == [agent["id"]]
    rc = {"remote_id": "9077", "author": "acme-bot", "body": "Pubblicato", "updated_at": "2026-10-02T11:00:00Z"}
    assert c.post(f"/v1/internal/tickets/sync/outbox/{rows[1]['id']}/done", headers=SVC,
                  json={"provider": "github", "repo_key": RK, "space_id": ws, "comment": rc}).status_code == 200
    print("ok: a trashed synced ticket pauses its outbox and held comments, keeps its mapping, "
          "takes inbound changes silently; a restore resumes the queue")

    # a published comment: trashed → stays on GitHub; purged → deleted there, as a delete always did
    assert c.delete(f"{base}/tickets/{tid}/comments/{c1['id']}", headers=H("bob")).status_code == 200
    assert "delete_comment" not in [o[0] for o in outbox(tid)]
    assert c.delete(f"{base}/trash/{c1['id']}", headers=H("bob")).status_code == 200
    dels = [o[2].get("remote_id") for o in outbox(tid) if o[0] == "delete_comment"]
    assert dels == ["9077"], outbox(tid)
    # a trashed agent comment waiting for a person: its queued write waits too
    assert c.delete(f"{base}/tickets/{tid}/comments/{agent['id']}", headers=H("bob")).status_code == 200
    sql("UPDATE brain_sync_outbox SET state='pending' WHERE ticket_id=%s AND state='held'", (tid,))
    got = [x["op"] for x in c.post(claim, headers=SVC, json={"limit": 50}).json()["rows"]]
    assert got == ["delete_comment"], got
    print("ok: comment trash keeps the published copy; delete forever removes it remotely")

    # purge of a synced ticket: the mapping and the queue go, the issue is never touched
    sql("DELETE FROM brain_sync_outbox WHERE ticket_id=%s", (tid,))
    assert c.delete(f"{base}/tickets/{tid}", headers=H("bob")).status_code == 200
    assert c.delete(f"{base}/trash/{tid}", headers=H("bob")).status_code == 200
    assert sql("SELECT count(*) FROM brain_ticket_remote WHERE ticket_id=%s", (tid,), fetch=True)[0][0] == 0
    assert sql("SELECT count(*) FROM brain_sync_outbox WHERE ticket_id=%s", (tid,), fetch=True)[0][0] == 0
    # documented: after the purge the issue is unknown; a later change imports it again
    out = c.post(apply, headers=SVC, json={"project_id": pid, "provider": "github", "repo_key": RK,
                                           "issue": {**iss, "updated_at": "2026-10-03T10:00:00Z"}}).json()
    assert out["created"] is True and out["ticket_id"] != tid
    print("ok: purge drops the mapping and the queue; the remote issue is untouched (a later change re-imports it)")

    # the daily purge with the store's own SQL
    t9 = hx._new(c, ws, pid, title="Vecchio di 40 giorni")
    assert c.delete(f"{base}/tickets/{t9['id']}", headers=H("bob")).status_code == 200
    age(t9["id"], 40)
    assert ticket_store.purge_expired(30)["tickets"] == 1
    assert sql("SELECT count(*) FROM brain_tickets WHERE id=%s", (t9["id"],), fetch=True)[0][0] == 0
    print("ok: purge_expired")

    api.OUTBOX["on"] = False
    sql("DELETE FROM brain_projects WHERE space_id LIKE 'personal:%%'")
    print("pg_trash_check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
