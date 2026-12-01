# SPDX-License-Identifier: AGPL-3.0-only
"""The 30-day trash of tickets and comments (SPEC §74).

* the scenario on the in-memory stores (the same one runs on real Postgres in
  pg_trash_check.py): soft delete hides a ticket / comment from lists, search,
  feeds, notifications and «my work»; restore and delete forever by the
  deleter or an owner/admin only; «Svuota cestino»; the daily purge;
* leaks: another space's URL, a non-member, the server administrator, a token
  bound to another space, a personal space;
* without migration 0011 deletes stay permanent and the trash answers 503;
* the start-up mirror of 0011 and the retention setting.
"""
from __future__ import annotations

from datetime import timedelta

import spaces_harness as shx
import tickets as api
import tickets_harness as hx


def _world(env=None, trash=True):
    reg = shx.base_registry()
    for u, n in (("erin", "Erin"), ("frank", "Frank")):
        reg["users"][u] = shx.U(name=n)
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol", "erin", "frank"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, env=env, trash=trash)
    return reg, store, tickets, c


def _ager(tickets):
    def age(item_id, days):
        row = tickets.tickets.get(item_id) or tickets.comments_[item_id]
        row["deleted_at"] -= timedelta(days=days)
    return age


def test_trash_scenario():
    _reg, _store, tickets, c = _world()
    w = hx.setup_world(c)
    hx.scenario_trash(c, w, _ager(tickets))


def test_trash_after_the_other_scenarios():
    """The CRUD scenario (with its delete → trash → purge) leaves the world
    as the trash scenario expects; the trash scenario leaves it usable."""
    _reg, _store, tickets, c = _world()
    w = hx.setup_world(c)
    hx.scenario_crud(c, w)
    hx.scenario_trash(c, w, _ager(tickets))
    hx.scenario_isolation(c, w)


def test_flag_off_trash_routes_are_404():
    reg, store, tickets, c = _world()
    w = hx.setup_world(c)
    off = hx.build_client(store, tickets, lambda: reg, env={})
    hx.scenario_trash_flag_off(off, w)


def test_without_0011_deletes_stay_permanent():
    """A database without the trash columns: the old behaviour, exactly."""
    _reg, _store, _tickets, c = _world(trash=False)
    try:
        w = hx.setup_world(c)
        hx.scenario_crud(c, w)                    # takes the `ticket.delete` branch
        sid = w["ws"]
        r = c.get(f"/v1/spaces/{sid}/trash", headers=hx.H("bob"))
        assert r.status_code == 503 and hx.code(r) == "trash.unavailable"
        r = c.post("/v1/internal/trash/purge", headers=hx.SVC, json={})
        assert r.status_code == 200 and r.json()["available"] is False
    finally:
        api.TRASH["on"] = True


def test_retention_setting():
    assert api.trash_retention_days({}) == 30
    assert api.trash_retention_days({"TRASH_RETENTION_DAYS": "7"}) == 7
    for bad in ("0", "-3", "abc", "99999"):
        assert api.trash_retention_days({"TRASH_RETENTION_DAYS": bad}) == 30, bad
    assert api._purge_after("2026-10-01T10:00:00+00:00", {}) == "2026-10-31T10:00:00+00:00"
    assert api._purge_after(None) is None


def test_listing_uses_the_configured_retention():
    reg, store, tickets, c = _world(env={"SPACES_ENABLED": "1", "TRASH_RETENTION_DAYS": "7"})
    w = hx.setup_world(c)
    t = hx._new(c, w["ws"], w["Acme Care"])
    r = c.delete(f"/v1/spaces/{w['ws']}/tickets/{t['id']}", headers=hx.H("bob")).json()
    assert r["purge_after"][:10] == "2026-10-22"
    assert c.get(f"/v1/spaces/{w['ws']}/trash", headers=hx.H("bob")).json()["retention_days"] == 7
    tickets.tickets[t["id"]]["deleted_at"] -= timedelta(days=8)
    assert c.post("/v1/internal/trash/purge", headers=hx.SVC, json={}).json()["tickets"] == 1


# ── the start-up mirror of 0011 ──────────────────────────────────────────────

class _Cur:
    def __init__(self, answers, log):
        self.answers, self.log, self._last = answers, log, None

    def execute(self, sql, params=None):
        self.log.append(" ".join(sql.split())[:120])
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


def test_trash_mirror_present_waiting_applied():
    log = []
    present = _Conn([("information_schema.columns", (True,)), ("brain_ticket_comments", (True,))], log)
    assert api.ensure_trash_columns(lambda: present, log=lambda *_: None) == "present"
    assert not any("ALTER TABLE" in x for x in log)

    log = []
    waiting = _Conn([("information_schema.columns", (False,)), ("brain_ticket_comments", (False,))], log)
    assert api.ensure_trash_columns(lambda: waiting, log=lambda *_: None) == "waiting"
    assert not any("ALTER TABLE" in x for x in log)

    log = []
    fresh = _Conn([("information_schema.columns", (False,)), ("public.brain_ticket_comments", (True,)),
                   ("schema_migrations') IS NOT NULL", (True,))], log)
    assert api.ensure_trash_columns(lambda: fresh, log=lambda *_: None) == "applied"
    assert any("0011_trash" in x for x in log)
    assert any("INSERT INTO schema_migrations" in x for x in log) and fresh.commits == 1
