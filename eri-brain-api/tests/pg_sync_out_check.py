#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Tracker sync OUTBOUND (SPEC §69) against REAL Postgres: the outbox rows a
local change writes in its own transaction (coalesced), agents' comments held
until a person publishes them, export of new tickets by the tracker setting,
claim with a lease, done (mapping, merge base, echo suppression) and fail.
Run by the migration rehearsal on a throwaway copy of the production schema:

    MIGRATE_FLAGS=--allow-checksum-drift \\
    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" --entrypoint python \\
        <the eri-brain-api image> eri-brain-api/tests/pg_sync_out_check.py' \\
    scripts/db-migration-rehearsal.sh 0010_ticket_sync

It refuses to run unless the database is called `rehearsal`. Fictional
people and repositories only.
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
import ticket_sync as api  # noqa: E402
import tickets as tickets_api  # noqa: E402
import tickets_harness as hx  # noqa: E402
from brain_core.scopes import ticket_sync as ts  # noqa: E402

DSN = os.environ["DSN"]
REPO = "https://github.com/acme-care/app"
RK = "github.com/acme-care/app"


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


def outbox(tid=None):
    return sql("SELECT op, state, fields, attempts FROM brain_sync_outbox "
               + ("WHERE ticket_id=%s " if tid else "") + "ORDER BY id", (tid,) if tid else (), fetch=True)


def main() -> int:
    if sql("SELECT current_database()", fetch=True)[0][0] != "rehearsal":
        print("refusing: not the rehearsal database")
        return 2
    assert api.ensure_sync_tables(conn, log=print) in ("present", "applied")
    tickets_api.OUTBOX["on"] = True
    sql("INSERT INTO brain_users(user_id, display_name, kind) VALUES "
        "('carol','Carol','human'), ('erin','Erin','human') ON CONFLICT DO NOTHING")
    space_store = spaces_api.PgSpaceStore(conn)
    ticket_store = tickets_api.PgTicketStore(conn)
    sync_store = api.PgSyncStore(conn)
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

    # rehearsed before 0011 (SPEC §74): deletes as before 0011, the trash has its own check
    c = hx.build_client(space_store, ticket_store, registry, sync_store=sync_store,
                        trash=False,
                        env={"SPACES_ENABLED": "1", "TICKETS_SYNC_EXTERNAL": "accept"})  # rehearsed before 0043
    w = hx.setup_world(c)
    H, SVC, ws, pid = hx.H, hx.SVC, w["ws"], w["Acme Care"]
    links = f"/v1/spaces/{ws}/projects/{pid}/links"
    assert c.post(links, headers=H("bob"), json={"kind": "repo", "ref": REPO, "role": "primary"}).status_code == 201
    assert c.post(links, headers=H("bob"), json={"kind": "tracker", "ref": REPO, "meta": {
        "provider": "github", "connection_id": "c1", "export": "ask"}}).status_code == 201
    assert c.put(f"/v1/spaces/{ws}/sync/identities/github/octobob", headers=H("bob"),
                 json={"user_id": "bob"}).status_code == 200

    # an imported issue (inbound): never queued
    iss = {"remote_id": "I_1", "number": 1, "url": f"{REPO}/issues/1", "title": "Crash al login",
           "body": "Corpo", "state": "open", "labels": ["bug"], "assignees": [], "author": "outsider",
           "updated_at": "2026-10-01T10:00:00Z"}
    r = c.post("/v1/internal/tickets/sync/apply", headers=SVC,
               json={"project_id": pid, "provider": "github", "repo_key": RK, "issue": iss})
    tid = r.json()["ticket_id"]
    assert outbox() == []

    # local edits of a synced ticket: one update_issue, coalesced
    t = c.get(f"/v1/spaces/{ws}/tickets/{tid}", headers=H("bob")).json()
    r = c.patch(f"/v1/spaces/{ws}/tickets/{tid}", headers=H("bob"), json={"version": t["version"], "title": "Crash al login (Android)"})
    assert r.status_code == 200, r.text
    c.patch(f"/v1/spaces/{ws}/tickets/{tid}", headers=H("bob"), json={"version": r.json()["version"], "priority": "high"})
    assert [(o[0], o[1]) for o in outbox(tid)] == [("update_issue", "pending")], outbox(tid)
    # comments: a person's is queued, an agent's (space-bound token) waits for a person
    c1 = c.post(f"/v1/spaces/{ws}/tickets/{tid}/comments", headers=H("bob"), json={"body": "Riproduco."}).json()
    c2 = c.post(f"/v1/spaces/{ws}/tickets/{tid}/comments", headers=H("bob", ws), json={"body": "Analisi dell'agente."}).json()
    ob = outbox(tid)
    assert [(o[0], o[1], o[2].get("comment_id")) for o in ob[1:]] == [
        ("create_comment", "pending", c1["id"]), ("create_comment", "held", c2["id"])], ob
    held = c.get(f"/v1/spaces/{ws}/sync/held", headers=H("bob")).json()["held"]
    assert [h["comment_id"] for h in held] == [c2["id"]]
    pub = f"/v1/spaces/{ws}/sync/comments/{c2['id']}/publish"
    r = c.post(pub, headers=H("bob", ws))
    assert r.status_code == 403 and hx.code(r) == "sync.person_only"
    assert c.post(pub, headers=H("carol")).status_code == 404            # not a member
    assert c.post(pub, headers=H("bob")).status_code == 200
    assert c.post(pub, headers=H("bob")).status_code == 409
    assert outbox(tid)[-1][1] == "pending"
    print("ok: local edits queue one update_issue; comments queued, agents' held until a person publishes")

    # claim: leased, enriched, oldest first
    rows = c.post("/v1/internal/tickets/sync/outbox/claim", headers=SVC, json={"limit": 10}).json()["rows"]
    assert [x["op"] for x in rows] == ["update_issue", "create_comment", "create_comment"]
    u = rows[0]
    assert u["ticket"]["title"] == "Crash al login (Android)" and u["remote"]["number"] == 1
    assert u["remote"]["synced"]["title"] == "Crash al login" and u["trackers"][0]["ref"] == REPO
    assert rows[1]["comment"]["author_name"] == "Bob" and rows[1]["comment"]["author_logins"] == {"github": "octobob"}
    assert c.post("/v1/internal/tickets/sync/outbox/claim", headers=SVC, json={}).json()["rows"] == []
    assert c.post("/v1/internal/tickets/sync/outbox/claim", headers=H("bob"), json={}).status_code == 403
    # done: the tracker's answer becomes the merge base and the echo hash
    pushed = {**iss, "title": "Crash al login (Android)", "updated_at": "2026-10-02T10:00:00Z"}
    r = c.post(f"/v1/internal/tickets/sync/outbox/{u['id']}/done", headers=SVC,
               json={"provider": "github", "repo_key": RK, "space_id": ws, "issue": pushed, "fields": ["title"]})
    assert r.status_code == 200, r.text
    base, h = sql("SELECT synced, last_pushed_hash FROM brain_ticket_remote WHERE ticket_id=%s", (tid,), fetch=True)[0]
    assert base["title"] == "Crash al login (Android)" and h
    ev = sql("SELECT count(*) FROM brain_ticket_events WHERE ticket_id=%s", (tid,), fetch=True)[0][0]
    out = c.post("/v1/internal/tickets/sync/apply", headers=SVC,
                 json={"project_id": pid, "provider": "github", "repo_key": RK, "issue": pushed}).json()
    assert out["changed"] == [] and out["conflicts"] == []                  # our own write coming back
    assert sql("SELECT count(*) FROM brain_ticket_events WHERE ticket_id=%s", (tid,), fetch=True)[0][0] == ev
    # a comment pushed: mapped with the hash of what the tracker holds (with attribution)
    rc = {"remote_id": "9001", "author": "acme-bot", "body": "**Bob** (via ERI Brain):\n\nRiproduco.",
          "updated_at": "2026-10-02T10:01:00Z"}
    assert c.post(f"/v1/internal/tickets/sync/outbox/{rows[1]['id']}/done", headers=SVC,
                  json={"provider": "github", "repo_key": RK, "space_id": ws, "comment": rc}).status_code == 200
    out = c.post("/v1/internal/tickets/sync/apply", headers=SVC,
                 json={"project_id": pid, "provider": "github", "repo_key": RK, "issue": pushed,
                       "comments": [rc]}).json()
    assert out["comments"] == 0                                             # not imported back
    print("ok: claim (lease, enrichment, service only), done → merge base + echo suppressed, comment mapped")

    # fail: counted retries, a final failure, an uncounted wait
    r = c.post(f"/v1/internal/tickets/sync/outbox/{rows[2]['id']}/fail", headers=SVC,
               json={"code": "upstream", "retry_in": 1, "count": False})
    assert r.json()["state"] == "pending"
    a = sql("SELECT attempts FROM brain_sync_outbox WHERE id=%s", (rows[2]["id"],), fetch=True)[0][0]
    assert a == 0
    sql("UPDATE brain_sync_outbox SET next_at=now() WHERE id=%s", (rows[2]["id"],))
    again = c.post("/v1/internal/tickets/sync/outbox/claim", headers=SVC, json={}).json()["rows"]
    assert [x["id"] for x in again] == [rows[2]["id"]] and again[0]["attempts"] == 1
    r = c.post(f"/v1/internal/tickets/sync/outbox/{rows[2]['id']}/fail", headers=SVC,
               json={"code": "rejected", "final": True})
    assert r.json()["state"] == "failed"

    # edit / delete of a comment we published
    r = c.patch(f"/v1/spaces/{ws}/tickets/{tid}/comments/{c1['id']}", headers=H("bob"), json={"body": "Riproduco su tablet."})
    assert r.status_code == 200
    assert [o[0] for o in outbox(tid) if o[1] == "pending"] == ["update_comment"]
    assert c.delete(f"/v1/spaces/{ws}/tickets/{tid}/comments/{c1['id']}", headers=H("bob")).status_code == 200
    pend = [(o[0], o[2].get("remote_id")) for o in outbox(tid) if o[1] == "pending"]
    assert pend == [("delete_comment", "9001")], pend
    print("ok: fail (counted / uncounted / final); edit and delete of a published comment")

    # new native tickets: export by the tracker setting
    new = f"/v1/spaces/{ws}/projects/{pid}/tickets"
    t1 = c.post(new, headers=H("bob"), json={"title": "Solo interno"}).json()
    t2 = c.post(new, headers=H("bob"), json={"title": "Da pubblicare", "export": True}).json()
    assert outbox(t1["id"]) == [] and [o[0] for o in outbox(t2["id"])] == ["create_issue"]
    assert outbox(t2["id"])[0][2] == {"link_ref": REPO, "explicit": True}
    # a comment on a ticket whose issue is still being created is queued after it
    c.post(f"/v1/spaces/{ws}/tickets/{t2['id']}/comments", headers=H("bob"), json={"body": "Primo."})
    assert [o[0] for o in outbox(t2["id"])] == ["create_issue", "create_comment"]
    for meta, expect in (({"export": "all"}, ["create_issue"]), ({"export": "none"}, []),
                         ({"export": "all", "direction": "inbound_only"}, [])):
        assert c.post(links, headers=H("bob"), json={"kind": "tracker", "ref": REPO, "meta": {
            "provider": "github", "connection_id": "c1", **meta}}).status_code == 201
        tx = c.post(new, headers=H("bob"), json={"title": "Prova", "export": True}).json()
        assert [o[0] for o in outbox(tx["id"])] == expect, (meta, outbox(tx["id"]))
    # inbound_only: local edits of synced tickets stay local too
    n = len(outbox(tid))
    t = c.get(f"/v1/spaces/{ws}/tickets/{tid}", headers=H("bob")).json()
    c.patch(f"/v1/spaces/{ws}/tickets/{tid}", headers=H("bob"), json={"version": t["version"], "title": "Locale"})
    assert len(outbox(tid)) == n
    print("ok: export ask/all/none, inbound_only, comment after a pending create")

    # our marker never comes in
    body = ts.with_marker("Corpo remoto", t2["id"])
    r = c.post("/v1/internal/tickets/sync/apply", headers=SVC, json={
        "project_id": pid, "provider": "github", "repo_key": RK,
        "issue": {**iss, "remote_id": "I_2", "number": 2, "body": body}})
    nb = sql("SELECT body FROM brain_tickets WHERE id=%s", (r.json()["ticket_id"],), fetch=True)[0][0]
    assert nb == "Corpo remoto", nb
    # the outbox goes with its ticket
    sql("DELETE FROM brain_tickets WHERE id=%s", (t2["id"],))
    assert outbox(t2["id"]) == []
    print("ok: marker stripped inbound; outbox cascades with the ticket")

    # webhook deliveries (SPEC §70): first time new, a replay not, old ones pruned
    sql("INSERT INTO brain_sync_deliveries (provider, delivery_id, received_at) VALUES "
        "('github', 'old', now() - interval '8 days')")
    dl = "/v1/internal/tickets/sync/deliveries"
    assert c.post(dl, headers=SVC, json={"provider": "github", "delivery_id": "d-1"}).json() == {"new": True}
    assert c.post(dl, headers=SVC, json={"provider": "github", "delivery_id": "d-1"}).json() == {"new": False}
    assert c.post(dl, headers=H("bob"), json={"provider": "github", "delivery_id": "d-2"}).status_code == 403
    assert sql("SELECT delivery_id FROM brain_sync_deliveries ORDER BY 1", fetch=True) == [("d-1",)]
    print("ok: webhook deliveries deduplicated (service only), pruned after 7 days")

    tickets_api.OUTBOX["on"] = False
    sql("DELETE FROM brain_projects WHERE space_id LIKE 'personal:%%'")
    print("pg_sync_out_check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
