# SPDX-License-Identifier: MPL-2.0
"""CalDAV → CalDAV copy (assist.tasks.migrate_caldav): raw bytes, dry run first, idempotent,
counts only. Fictional server `dav` (the old one) and `pim` (a plain server that makes
calendars with MKCALENDAR only). No network."""
import asyncio

import httpx
import pytest

from assist.tasks import migrate_caldav as mc
from assist.tasks.caldav import CalDavBackend
from assist.tasks.vikunja import ZoneInfo

from fake_caldav import APPLE_REMINDER, TASKS_ORG_SUBTASK, FakeCalDav

TZ = ZoneInfo("Europe/Paris")
DONE = APPLE_REMINDER.replace("UID:6A9E0C2D-0B5A-4E7B-9A63-1F2E3D4C5B6A", "UID:done-1") \
    .replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED\r\nCOMPLETED:20261003T090000Z")


@pytest.fixture
def servers(fake):
    old = FakeCalDav({"alice": "pa"})
    new = FakeCalDav({"alice": "tok"}, host="pim", plain=True, mkcalendar_only=True)
    casa = old.add_calendar("alice", "casa", "Casa")
    old.add_calendar("alice", "vuota", "Vuota")                      # empty: not copied
    lavoro = old.add_calendar("alice", "lavoro", "Lavoro")
    old.put_object(casa, "a.ics", APPLE_REMINDER)
    old.put_object(casa, "b.ics", DONE)
    old.put_object(lavoro, "c.ics", TASKS_ORG_SUBTASK)
    new.add_calendar("alice", "tasks", "Tasks")
    new.add_calendar("alice", "casa", "casa")                        # same name as a source list
    orig = fake.handler

    def handler(req):
        if req.url.host == "dav":
            return old.httpx_handler(req)
        if req.url.host == "pim":
            return new.httpx_handler(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    src = CalDavBackend("http://dav", "alice", "pa", tz=TZ)
    tgt = CalDavBackend("http://pim/dav/calendars/alice", "alice", "tok", tz=TZ, flavor="generic")
    return old, new, src, tgt


def run(src, tgt, **kw):
    return asyncio.run(mc.run(source=src, target=tgt, log=lambda *_: None, **kw))


def test_dry_run_writes_nothing_and_prints_counts_only(servers):
    old, new, src, tgt = servers
    rep = run(src, tgt, apply=False)
    assert rep["created"] == 3 and rep["lists_created"] == 1 and not rep["errors"]
    assert [r["tasks"] for r in rep["lists"] if r["tasks"]] == [2, 1]
    assert sum(len(c.objects) for c in new.cals) == 0 and len(new.cals) == 2
    assert "Casa" not in str(rep) and "latte" not in str(rep)          # no names, no titles


def test_apply_copies_bytes_creates_the_list_and_verifies(servers):
    old, new, src, tgt = servers
    rep = run(src, tgt, apply=True)
    assert rep["created"] == 3 and rep["verified"] is True and not rep["errors"]
    casa = new.cal("alice", "casa")
    assert {ics for _, ics in casa.objects.values()} == {APPLE_REMINDER, DONE}     # byte for byte
    lavoro = next(c for c in new.cals if c.name == "Lavoro")                       # made with MKCALENDAR
    assert next(iter(lavoro.objects.values()))[1] == TASKS_ORG_SUBTASK
    first = rep["lists"][0]
    assert first["target"] == {"tasks": 2, "open": 1, "done": 1, "due": 2} and first["match"]
    # the source is only read
    assert not any(m in ("PUT", "DELETE", "MKCOL", "PROPPATCH") for m, _ in old.requests)


def test_second_run_adds_nothing(servers):
    old, new, src, tgt = servers
    run(src, tgt, apply=True)
    again = run(src, tgt, apply=True)
    assert again["created"] == 0 and again["skipped_existing"] == 3 and again["lists_created"] == 0
    assert sum(len(c.objects) for c in new.cals) == 3


def test_map_sends_a_list_to_an_existing_one(servers):
    old, new, src, tgt = servers
    rep = run(src, tgt, apply=True, mapping=mc.parse_map(["Lavoro=Tasks"]))
    assert rep["lists_created"] == 0 and len(new.cal("alice", "tasks").objects) == 1


def test_a_refused_task_is_reported_and_the_rest_goes_on(servers):
    old, new, src, tgt = servers
    new.cal("alice", "casa").shares["x"] = False
    real = tgt._req

    async def flaky(method, url, **kw):
        if method == "PUT" and "6A9E0C2D" in url:
            return httpx.Response(403)
        return await real(method, url, **kw)
    tgt._req = flaky
    rep = run(src, tgt, apply=True)
    assert rep["created"] == 2 and rep["errors"] == [{"list": 1, "error": "HTTP 403"}] and rep["verified"] is False
