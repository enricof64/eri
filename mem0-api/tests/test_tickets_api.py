# SPDX-License-Identifier: AGPL-3.0-only
"""Native tickets (SPEC §58, design work-phase2 §2–§5, Phase 2 PR 1).

* the API scenarios on the in-memory stores (the same scenarios run on real
  Postgres in pg_tickets_check.py): CRUD, workflow, labels, comments, links,
  events, idempotency, optimistic concurrency;
* leak tests in both directions: another space, a non-member (the server
  administrator too), a personal space, a token bound to another space;
* a project-scoped member sees and touches only their projects;
* SPACES_ENABLED off: every ticket route is 404 `spaces.disabled`, on the
  minimal app and on the real server; nothing else changes (the golden test
  of test_spaces_api.py keeps running unchanged);
* the start-up schema mirror of migration 0007.
"""
from __future__ import annotations

import pytest

import spaces_harness as shx
import tickets as api
import tickets_harness as hx
from conftest import CALLERS, FAKE_DB, srv


def _world(env=None):
    reg = shx.base_registry()
    reg["users"]["erin"] = shx.U(name="Erin")
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol", "erin"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, env=env)
    return reg, store, tickets, c


def test_tickets_crud_scenario():
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    hx.scenario_crud(c, w)


def test_tickets_isolation_both_ways():
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    hx.scenario_isolation(c, w)


def test_tickets_project_scoped_member():
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    hx.scenario_crud(c, w)            # leaves tickets in every project, Beta archived
    hx.scenario_project_scoped(c, w)


def test_feed_my_work_internal_door_and_bound_tokens():
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    hx.scenario_feed_work_internal(c, w)


def test_flag_off_every_ticket_route_is_404():
    reg, store, tickets, c = _world()
    w = hx.setup_world(c)
    hx.scenario_crud(c, w)
    off = hx.build_client(store, tickets, lambda: reg, env={})
    hx.scenario_flag_off(off, w)


def test_flag_off_the_projects_api_is_unchanged_without_tickets():
    """A personal project is still deleted as before (no ticket can exist)."""
    _reg, _store, _t, c = _world(env={})
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"), json={"name": "Note"})
    assert r.status_code == 201
    assert c.delete(f"/v1/spaces/personal:alice/projects/{r.json()['id']}",
                    headers=hx.H("alice")).status_code == 200


def test_moving_a_project_carries_its_tickets():
    """The space of a ticket is its project's: no copy to re-key (SPEC §57)."""
    _reg, store, _t, c = _world()
    w = hx.setup_world(c)
    t = hx._new(c, w["ws"], w["Gamma"], title="Viaggia col progetto")
    store.projects[w["Gamma"]]["space_id"] = w["ws2"]      # what the move does to the row
    r = c.get(f"/v1/spaces/{w['ws']}/tickets/{t['id']}", headers=hx.H("bob"))
    assert r.status_code == 404
    r = c.get(f"/v1/spaces/{w['ws2']}/tickets/{t['id']}", headers=hx.H("bob"))
    assert r.status_code == 200 and r.json()["space_id"] == w["ws2"]
    r = c.get(f"/v1/spaces/{w['ws2']}/tickets/{t['id']}", headers=hx.H("carol"))
    assert r.status_code == 200


def test_memory_store_matches_pg_store_interface():
    pg = {n for n in dir(api.PgTicketStore) if not n.startswith("_")}
    mem = {n for n in dir(hx.MemoryTicketStore) if not n.startswith("_")}
    assert pg <= mem, sorted(pg - mem)


# ── the real server: wiring and the flag ─────────────────────────────────────

@pytest.mark.parametrize("who", ["oidc-bob", "oidc-alice", "bob-token", "service-all",
                                 "admin-token", "personal-all"])
def test_server_flag_off_answers_spaces_disabled(client, monkeypatch, who):
    monkeypatch.delenv("SPACES_ENABLED", raising=False)
    for method, url in (("get", "/v1/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/tickets"),
                        ("get", "/v1/spaces/personal:bob/tickets"),
                        ("get", "/v1/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/tickets/ACME-1"),
                        ("post", "/v1/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/projects/pr_x/tickets")):
        kw = {"json": {"title": "x"}} if method == "post" else {}
        r = getattr(client, method)(url, headers=CALLERS[who], **kw)
        assert r.status_code == 404, (who, url, r.status_code)
        assert r.headers.get("X-Error-Code") == "spaces.disabled", (who, url)
    # the routes are mounted (their own error code) and touched no table
    assert not [s for s, _ in FAKE_DB.executed if "brain_ticket" in s]


def test_server_without_credentials_is_refused(client, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    r = client.get("/v1/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/tickets", headers=CALLERS["no-token"])
    assert r.status_code == 401


# ── schema mirror (ensure_tickets_tables) ────────────────────────────────────

class _Cur:
    def __init__(self, answers, log):
        self.answers, self.log, self._last = answers, log, None

    def execute(self, sql, params=None):
        self.log.append(" ".join(sql.split())[:80])
        self._last = sql

    def fetchone(self):
        for needle, value in self.answers:
            if needle in self._last:
                return value
        return None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Conn:
    def __init__(self, answers, log):
        self.answers, self.log, self.commits = answers, log, 0

    def cursor(self):
        return _Cur(self.answers, self.log)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        pass


def test_schema_mirror_present_waiting_applied():
    log = []
    present = _Conn([("brain_ticket_counters", (True,)), ("brain_projects", (True,))], log)
    assert api.ensure_tickets_tables(lambda: present, log=lambda *_: None) == "present"
    assert not any("CREATE TABLE" in x for x in log)

    log = []
    waiting = _Conn([("brain_ticket_counters", (False,)), ("brain_projects", (False,))], log)
    assert api.ensure_tickets_tables(lambda: waiting, log=lambda *_: None) == "waiting"
    assert not any("CREATE TABLE" in x for x in log)

    log = []
    fresh = _Conn([("brain_ticket_counters", (False,)), ("public.brain_projects", (True,)),
                   ("schema_migrations') IS NOT NULL", (True,))], log)
    assert api.ensure_tickets_tables(lambda: fresh, log=lambda *_: None) == "applied"
    assert any("0007_tickets" in x for x in log)
    assert any("INSERT INTO schema_migrations" in x for x in log) and fresh.commits == 1


def test_migration_file_is_the_one_the_mirror_runs():
    assert api.migration_path().name == "0007_tickets.sql" and api.migration_path().exists()
    sql = api.migration_path().read_text(encoding="utf-8")
    for t in api.TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {t} (" in sql, t


# ── SPEC §59 on the real server: brain-assist's door is the service's only ────

@pytest.mark.parametrize("who", ["bob-token", "oidc-bob", "alice-token", "personal-all"])
def test_server_internal_ticket_routes_need_the_service_credential(client, monkeypatch, who):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    for url, params in (("/v1/internal/tickets/events", {}),
                        ("/v1/internal/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/tickets", {"as_user": "bob"}),
                        ("/v1/internal/me/work", {"as_user": "bob"})):
        r = client.get(url, params=params, headers=CALLERS[who])
        assert r.status_code in (401, 403), (who, url, r.status_code)
    assert not [s for s, _ in FAKE_DB.executed if "brain_ticket" in s]


def test_server_internal_events_with_the_service_credential(client, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    r = client.get("/v1/internal/tickets/events", headers=CALLERS["service-all"])
    assert r.status_code == 200 and r.json() == {"events": [], "next": 0}
    monkeypatch.delenv("SPACES_ENABLED", raising=False)
    r = client.get("/v1/internal/tickets/events", headers=CALLERS["service-all"])
    assert r.status_code == 404 and r.headers.get("X-Error-Code") == "spaces.disabled"


def test_tracker_sync_never_touches_attachments():
    """SPEC §84.4: a tracker sync (inbound apply, outbox, purge of the mapping)
    never removes a ticket or its attachments — only the trash purge does.
    A guard on the sources, so a later change has to come through here."""
    from pathlib import Path
    here = Path(__file__).resolve().parent
    for src in (here.parent / "ticket_sync.py",
                here.parent.parent / "brain-assist" / "assist" / "tickets" / "sync" / "engine.py"):
        if not src.exists():                           # the image holds mem0-api only
            continue
        text = src.read_text(encoding="utf-8")
        assert "brain_ticket_attachments" not in text, src
        assert "/attachments" not in text, src
        for line in text.splitlines():
            assert not ("DELETE FROM brain_tickets " in line or "DELETE FROM brain_tickets\"" in line), (src, line)


def test_eri_assignee_and_replies_only_through_brain_assist():
    """SPEC §85: ERI is assigned and writes its replies through the internal
    door only, with the person's rights; nobody else writes as ERI."""
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    hx.scenario_eri(c, w)
