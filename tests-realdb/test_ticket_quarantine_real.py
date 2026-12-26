# SPDX-License-Identifier: MPL-2.0
"""The tracker sync's trust gate and the quarantine hide-predicates on a REAL Postgres (migration 0043).

A fictional repository and fictional people only. What it proves, with the SQL the services run:

* an issue or comment from anyone who is not OWNER/MEMBER/COLLABORATOR (and not mapped) is stored
  quarantined, and the agent-facing routes (internal router acting AS the owner) never return it;
* trusted authors, and a stranger whose login is mapped to a member, are stored visible;
* a dismissed item is not resurrected by a re-sync; an approved issue whose author edits it is held again;
* `drop` stores nothing, `accept` is the old behaviour;
* outbound: nothing is queued for a quarantined ticket, an external-origin ticket never gets an
  update_issue, its comments wait `held`;
* 0043's start-up mirror applies once, and its rollback removes the columns.
"""
from __future__ import annotations

import sys

import pytest

from conftest import ROOT

for _p in (ROOT / "eri-brain-api", ROOT / "eri-brain-api" / "tests", ROOT / "packages"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

psycopg2 = pytest.importorskip("psycopg2")

import spaces as spaces_api  # noqa: E402
import ticket_sync as sync  # noqa: E402
import tickets as tickets_api  # noqa: E402
import tickets_harness as hx  # noqa: E402

REPO = "https://github.com/acme-care/app"
KEY = "github.com/acme-care/app"
AS_BOB = {"as_user": "bob", "via": "eri"}


class W:
    pass


@pytest.fixture
def world(migrated_db):
    dsn = migrated_db

    def conn():
        return psycopg2.connect(dsn)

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

    sql("INSERT INTO brain_users(user_id, display_name, kind) VALUES ('alice','Alice','human'), "
        "('bob','Bob','human'), ('carol','Carol','human'), ('erin','Erin','human') ON CONFLICT DO NOTHING")
    sql("UPDATE brain_users SET is_admin = true, is_primary = true WHERE user_id = 'alice'")
    space_store, ticket_store, sync_store = (spaces_api.PgSpaceStore(conn), tickets_api.PgTicketStore(conn),
                                             sync.PgSyncStore(conn))
    for u in ("alice", "bob", "carol", "erin"):
        space_store.ensure_personal(u)

    def registry():
        rows = sql("SELECT user_id, display_name, kind, active, is_admin, is_primary, owner_id, account_type "
                   "FROM brain_users", fetch=True)
        users = {r[0]: {"display_name": r[1], "kind": r[2], "active": r[3], "is_admin": r[4],
                        "is_primary": r[5], "owner_id": r[6], "account_type": r[7], "emails": []}
                 for r in rows}
        return {"users": users, "primary": "alice", "grants": [], "groups": {}, **space_store.snapshot()}

    def client(policy=None, **extra):
        env = {"SPACES_ENABLED": "1", **({"TICKETS_SYNC_EXTERNAL": policy} if policy else {}), **extra}
        c = hx.build_client(space_store, ticket_store, registry, sync_store=sync_store, env=env,
                            quarantine=True)
        tickets_api.OUTBOX["on"] = True
        return c

    w = W()
    w.sql, w.client, w.dsn = sql, client, dsn
    w.c = client()
    w.world = hx.setup_world(w.c)
    w.ws, w.pid = w.world["ws"], w.world["Acme Care"]
    base = f"/v1/spaces/{w.ws}/projects/{w.pid}/links"
    assert w.c.post(base, headers=hx.H("bob"), json={"kind": "repo", "ref": REPO, "role": "primary"}).status_code == 201
    assert w.c.post(base, headers=hx.H("bob"), json={"kind": "tracker", "ref": REPO, "meta": {
        "provider": "github", "connection_id": "c1"}}).status_code == 201
    idp = f"/v1/spaces/{w.ws}/sync/identities"
    assert w.c.put(f"{idp}/github/octobob", headers=hx.H("bob"), json={"user_id": "bob"}).status_code == 200
    yield w
    tickets_api.OUTBOX["on"] = False
    tickets_api.QUARANTINE["on"] = False


_N = [0]


def issue(**kw):
    _N[0] += 1
    n = _N[0]
    d = {"remote_id": f"I_{n}", "number": n, "url": f"{REPO}/issues/{n}", "title": f"Segnalazione {n}",
         "body": "Testo del problema.", "state": "open", "labels": [], "assignees": [], "author": "stranger",
         "updated_at": "2026-12-01T10:00:00Z", "author_association": "NONE", "author_type": "User"}
    d.update(kw)
    return d


def apply(w, iss, comments=(), c=None):
    r = (c or w.c).post("/v1/internal/tickets/sync/apply", headers=hx.SVC,
                        json={"project_id": w.pid, "provider": "github", "repo_key": KEY,
                              "issue": iss, "comments": list(comments)})
    assert r.status_code == 200, r.text
    return r.json()


def agent_ids(w):
    r = w.c.get(f"/v1/internal/spaces/{w.ws}/tickets", headers=hx.SVC, params={**AS_BOB, "limit": 200})
    assert r.status_code == 200, r.text
    return {t["id"] for t in r.json()["tickets"]}


def q_of(w, tid):
    return w.sql("SELECT quarantine, trust FROM brain_tickets WHERE id=%s", (tid,), fetch=True)[0]


@pytest.mark.parametrize("assoc,typ,author,hidden", [
    ("OWNER", "User", "maint", False), ("MEMBER", "User", "maint", False), ("COLLABORATOR", "User", "maint", False),
    ("CONTRIBUTOR", "User", "someone", True), ("FIRST_TIME_CONTRIBUTOR", "User", "someone", True),
    ("FIRST_TIMER", "User", "someone", True), ("MANNEQUIN", "User", "someone", True),
    ("NONE", "User", "stranger", True), (None, None, "stranger", True),
    ("NONE", "Bot", "ci-bot[bot]", True), ("OWNER", "Bot", "ci-bot[bot]", True),
    ("NONE", "User", "OctoBob", False),                       # a stranger by association, mapped to bob
])
def test_the_gate_on_issues(world, assoc, typ, author, hidden):
    out = apply(world, issue(author=author, author_association=assoc, author_type=typ))
    tid = out["ticket_id"]
    quarantine, trust = q_of(world, tid)
    assert (quarantine == "pending") is hidden, (assoc, typ, author, quarantine)
    assert out.get("quarantined", False) is hidden
    assert (tid in agent_ids(world)) is (not hidden)
    if not hidden and author != "OctoBob":
        assert trust == "external"                             # a collaborator is not a member: still data
    # the owner at the web door always finds it, flagged or not
    got = world.c.get(f"/v1/spaces/{world.ws}/tickets/{tid}", headers=hx.H("bob"))
    assert got.status_code == 200 and got.json()["quarantine"] == ("pending" if hidden else None)
    stub = world.c.get(f"/v1/internal/spaces/{world.ws}/tickets/{tid}", headers=hx.SVC, params=AS_BOB).json()
    assert stub.get("quarantined", False) is hidden


def test_comments_by_a_stranger_on_a_trusted_ticket(world):
    cm = [{"remote_id": "C1", "author": "maint", "body": "Lo guardo io.", "author_association": "MEMBER",
           "author_type": "User"},
          {"remote_id": "C2", "author": "stranger", "body": "Testo scritto da uno sconosciuto.",
           "author_association": "NONE", "author_type": "User"},
          {"remote_id": "C3", "author": "OctoBob", "body": "Riproduco.", "author_association": "NONE",
           "author_type": "User"}]
    out = apply(world, issue(author="maint", author_association="OWNER"), cm)
    tid = out["ticket_id"]
    assert out["comments"] == 3
    rows = dict(world.sql("SELECT body, quarantine FROM brain_ticket_comments WHERE ticket_id=%s", (tid,), fetch=True))
    assert rows == {"Lo guardo io.": None, "Testo scritto da uno sconosciuto.": "pending", "Riproduco.": None}
    assert tid in agent_ids(world)                                          # the ticket stays usable
    t = world.c.get(f"/v1/internal/spaces/{world.ws}/tickets/{tid}", headers=hx.SVC, params=AS_BOB).json()
    assert sorted(x["body"] for x in t["comments"]) == ["Lo guardo io.", "Riproduco."]
    assert "sconosciuto" not in world.c.get(f"/v1/internal/spaces/{world.ws}/tickets/{tid}/comments",
                                       headers=hx.SVC, params=AS_BOB).text
    mine = world.c.get(f"/v1/spaces/{world.ws}/tickets/{tid}", headers=hx.H("bob")).json()["comments"]
    assert len(mine) == 3
    # review lists the comment (not the ticket), approving shows it to the agents, still as external data
    q = world.c.get(f"/v1/spaces/{world.ws}/quarantine", headers=hx.H("bob")).json()
    assert q["count"] == 1 and q["tickets"] == [] and q["comments"][0]["ticket_id"] == tid
    cid = q["comments"][0]["id"]
    assert world.c.post(f"/v1/spaces/{world.ws}/quarantine/{cid}/approve", headers=hx.H("bob")).status_code == 200
    t = world.c.get(f"/v1/internal/spaces/{world.ws}/tickets/{tid}", headers=hx.SVC, params=AS_BOB).json()
    shown = {x["body"]: x for x in t["comments"]}
    assert shown["Testo scritto da uno sconosciuto."]["trust"] == "external"
    # the stranger edits the approved comment: held again
    apply(world, issue(remote_id=out_remote(world, tid), author="maint", author_association="OWNER"),
          [{"remote_id": "C2", "author": "stranger", "body": "Altro testo.", "author_association": "NONE",
            "author_type": "User"}])
    assert dict(world.sql("SELECT id, quarantine FROM brain_ticket_comments WHERE ticket_id=%s", (tid,),
                          fetch=True))[cid] == "pending"


def out_remote(w, tid):
    return w.sql("SELECT remote_id FROM brain_ticket_remote WHERE ticket_id=%s", (tid,), fetch=True)[0][0]


def test_dismiss_survives_a_resync_and_an_approved_edit_is_held_again(world):
    iss = issue()
    tid = apply(world, iss)["ticket_id"]
    assert world.c.post(f"/v1/spaces/{world.ws}/quarantine/{tid}/dismiss", headers=hx.H("bob")).status_code == 200
    again = apply(world, iss)
    assert not again["created"] and q_of(world, tid)[0] == "dismissed"
    apply(world, {**iss, "body": "Il testo è cambiato.", "updated_at": "2026-12-02T10:00:00Z"})
    assert q_of(world, tid)[0] == "dismissed"                              # never moves back by itself
    assert world.sql("SELECT count(*) FROM brain_tickets WHERE project_id=%s", (world.pid,), fetch=True)[0][0] == 1
    assert world.c.get(f"/v1/spaces/{world.ws}/quarantine", headers=hx.H("bob")).json()["count"] == 0

    iss2 = issue()
    tid2 = apply(world, iss2)["ticket_id"]
    assert world.c.post(f"/v1/spaces/{world.ws}/quarantine/{tid2}/approve", headers=hx.H("bob")).status_code == 200
    assert q_of(world, tid2) == (None, "external") and tid2 in agent_ids(world)
    apply(world, {**iss2, "labels": ["bug"], "updated_at": "2026-12-02T10:00:00Z"})          # a label: stays
    assert q_of(world, tid2)[0] is None
    apply(world, {**iss2, "body": "Adesso dice altro.", "updated_at": "2026-12-03T10:00:00Z"})
    assert q_of(world, tid2)[0] == "pending" and tid2 not in agent_ids(world)


def test_events_feed_and_my_work_carry_nothing_of_it(world):
    out = apply(world, issue(title="Titolo ostile"))
    tid = out["ticket_id"]
    evs = world.c.get("/v1/internal/tickets/events", headers=hx.SVC, params={"after": -1, "limit": 500}).json()["events"]
    assert tid not in {e["ticket_id"] for e in evs}
    feed = world.c.get(f"/v1/internal/spaces/{world.ws}/tickets/feed", headers=hx.SVC,
                       params={**AS_BOB, "after": 0, "limit": 500}).json()
    assert all(e["ticket_id"] != tid for e in feed["events"])
    me = world.c.get("/v1/internal/me/work", headers=hx.SVC, params=AS_BOB)
    assert "Titolo ostile" not in me.text
    assert [s["quarantined"] for s in me.json()["spaces"] if s["space"]["id"] == world.ws] == [1]


def test_policies_drop_and_accept(world):
    drop = world.client("drop")
    out = apply(world, issue(), c=drop)
    assert out.get("dropped") and not out["created"]
    assert world.sql("SELECT count(*) FROM brain_tickets WHERE project_id=%s", (world.pid,), fetch=True)[0][0] == 0
    # a trusted issue still comes in, and a stranger's comment on it is dropped
    ok = apply(world, issue(author="maint", author_association="OWNER"),
               [{"remote_id": "C9", "author": "stranger", "body": "x", "author_association": "NONE"}], c=drop)
    assert ok["created"] and ok["comments"] == 0

    acc = world.client("accept")
    out = apply(world, issue(), c=acc)
    assert out["created"] and q_of(world, out["ticket_id"]) == (None, "external")
    assert out["ticket_id"] in agent_ids(world)

    bad = world.client("nonsense")                                          # garbage = the safe default
    out = apply(world, issue(), c=bad)
    assert q_of(world, out["ticket_id"])[0] == "pending"


def test_outbound_never_auto_sends_for_external_origin(world):
    ob = lambda tid: world.sql("SELECT op, state FROM brain_sync_outbox WHERE ticket_id=%s ORDER BY id",  # noqa: E731
                               (tid,), fetch=True)
    # a quarantined ticket: nothing queued, whoever writes
    held = apply(world, issue())["ticket_id"]
    world.sql("UPDATE brain_tickets SET title = title WHERE id=%s", (held,))
    r = world.c.post(f"/v1/spaces/{world.ws}/tickets/{held}/comments", headers=hx.H("bob"), json={"body": "ciao"})
    assert r.status_code == 201 and ob(held) == []
    # an approved external-origin ticket: a field edit sends nothing; a comment is queued HELD
    assert world.c.post(f"/v1/spaces/{world.ws}/quarantine/{held}/approve", headers=hx.H("bob")).status_code == 200
    t = world.c.get(f"/v1/spaces/{world.ws}/tickets/{held}", headers=hx.H("bob")).json()
    r = world.c.patch(f"/v1/spaces/{world.ws}/tickets/{held}", headers=hx.H("bob"),
                      json={"version": t["version"], "title": "Titolo mio"})
    assert r.status_code == 200 and ob(held) == []
    r = world.c.post(f"/v1/spaces/{world.ws}/tickets/{held}/comments", headers=hx.H("bob"), json={"body": "grazie"})
    assert r.status_code == 201 and ob(held) == [("create_comment", "held")]
    # an unmapped COLLABORATOR is trusted by the gate: its ticket syncs both ways as before, whatever `trust` says
    collab = apply(world, issue(author="maint", author_association="COLLABORATOR"))["ticket_id"]
    assert world.sql("SELECT sync_gate, trust FROM brain_tickets WHERE id=%s", (collab,), fetch=True) == [("trusted", "external")]
    t = world.c.get(f"/v1/spaces/{world.ws}/tickets/{collab}", headers=hx.H("bob")).json()
    world.c.patch(f"/v1/spaces/{world.ws}/tickets/{collab}", headers=hx.H("bob"),
                  json={"version": t["version"], "title": "Altro"})
    assert ob(collab) == [("update_issue", "pending")]
    world.c.post(f"/v1/spaces/{world.ws}/tickets/{collab}/comments", headers=hx.H("bob"), json={"body": "ok"})
    assert ob(collab)[-1] == ("create_comment", "pending")
    # a ticket synced before 0043 (no sync_gate): the old rule, trust=external from a tracker = a stranger
    world.sql("UPDATE brain_tickets SET sync_gate = NULL WHERE id=%s", (held,))
    t = world.c.get(f"/v1/spaces/{world.ws}/tickets/{held}", headers=hx.H("bob")).json()
    world.c.patch(f"/v1/spaces/{world.ws}/tickets/{held}", headers=hx.H("bob"),
                  json={"version": t["version"], "title": "Ancora mio"})
    assert ob(held) == [("create_comment", "held")]
    # a native ticket synced out keeps working: its updates queue as before
    mapped = apply(world, issue(author="OctoBob", author_association="NONE"))["ticket_id"]
    assert q_of(world, mapped) == (None, "member")
    t = world.c.get(f"/v1/spaces/{world.ws}/tickets/{mapped}", headers=hx.H("bob")).json()
    world.c.patch(f"/v1/spaces/{world.ws}/tickets/{mapped}", headers=hx.H("bob"),
                  json={"version": t["version"], "title": "Titolo del team"})
    assert ob(mapped) == [("update_issue", "pending")]


def test_a_requarantined_ticket_leaves_the_agents_board(world):
    """Real SQL for the hand-off lists: an approved ticket handed to an agent, then held again."""
    agent = {"as_user": "bob", "via": "mcp:seo"}
    c = world.client(AGENT_HANDOFF_RECORD="1")
    iss = issue(title="Titolo ostile")
    tid = apply(world, iss, c=c)["ticket_id"]
    assert c.post(f"/v1/spaces/{world.ws}/quarantine/{tid}/approve", headers=hx.H("bob")).status_code == 200
    key = c.get(f"/v1/spaces/{world.ws}/tickets/{tid}", headers=hx.H("bob")).json()["key"]
    r = c.post(f"/v1/internal/spaces/{world.ws}/tickets/{key}/assignments", headers=hx.SVC, params=agent,
               json={"to": "writer"})
    assert r.status_code == 201, r.text
    aid = r.json()["assignment"]["id"]
    board = lambda: c.get(f"/v1/internal/spaces/{world.ws}/agents/writer/board", headers=hx.SVC, params=agent)  # noqa: E731
    assert key in board().text
    apply(world, {**iss, "body": "Cambiato dopo l'approvazione.", "updated_at": "2026-12-09T10:00:00Z"}, c=c)
    assert q_of(world, tid)[0] == "pending"
    assert key not in board().text and "Titolo ostile" not in board().text
    assert key not in c.get(f"/v1/internal/spaces/{world.ws}/assignments", headers=hx.SVC, params=agent).text
    assert c.get(f"/v1/internal/spaces/{world.ws}/assignments/{aid}", headers=hx.SVC, params=agent).status_code == 404
    running = c.get("/v1/internal/assignments/running", headers=hx.SVC).json()
    assert aid not in {a["id"] for a in running.get("assignments", [])}


def test_the_mirror_applies_once_and_the_rollback_removes_the_columns(world):
    down = (ROOT / "packages" / "brain_core" / "db" / "rollback" / "0043_ticket_quarantine.sql").read_text()
    world.sql(down)
    assert world.sql("SELECT count(*) FROM information_schema.columns WHERE column_name='quarantine'",
                     fetch=True)[0][0] == 0
    conn = lambda: psycopg2.connect(world.dsn)  # noqa: E731
    assert tickets_api.ensure_quarantine_columns(conn, log=lambda *_: None) == "applied"
    assert tickets_api.ensure_quarantine_columns(conn, log=lambda *_: None) == "present"
    assert world.sql("SELECT version FROM schema_migrations WHERE version='0043_ticket_quarantine'", fetch=True)
    # the CHECK refuses a made-up state
    apply(world, issue())                                                    # a row to hold the bad value
    with pytest.raises(psycopg2.Error):
        world.sql("UPDATE brain_tickets SET quarantine='whatever'")

