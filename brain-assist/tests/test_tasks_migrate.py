# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §36.7: Vikunja → CalDAV migration. Dry run writes nothing; apply copies
labels, subtasks, repeat, done; a second run adds nothing; Vikunja untouched."""
import asyncio

import pytest

from assist.tasks import migrate
from assist.tasks.caldav import CalDavBackend
from assist.tasks.vikunja import ZoneInfo

from test_tasks_caldav import dav  # noqa: F401  (fixture: alice's fake Nextcloud)
from test_tasks_vikunja import FakeVikunja


class Client:
    """FakeVikunja's data through the adapter's client interface (read only)."""
    full = True

    def __init__(self):
        self.v = FakeVikunja()
        self.v.projects.append({"id": 3, "title": "Casa", "hex_color": "", "is_archived": False})
        self.v.projects.append({"id": 4, "title": "Lavoro", "hex_color": "", "is_archived": False})
        self.v.tasks[20] = FakeVikunja._t(20, 3, "Imbiancare", done=True, done_at="2026-10-02T10:00:00Z")
        self.v.tasks[21] = FakeVikunja._t(21, 3, "Scegliere colore", related_tasks={"parenttask": [{"id": 20}]},
                                          repeat_after=7 * 86400)
        self.v.tasks[30] = FakeVikunja._t(30, 4, "Report trimestrale", labels=[{"id": 9, "title": "ufficio"}])

    async def projects(self):
        return self.v.projects

    async def all_tasks(self):
        return list(self.v.tasks.values())


@pytest.fixture
def target(dav):  # noqa: F811
    return CalDavBackend("http://dav", "alice", "pa", tz=ZoneInfo("Europe/Paris"))


def test_dry_run_then_apply_then_idempotent(dav, target, fake):  # noqa: F811
    c = Client()
    before = {n: len(x.objects) for n, x in ((x.uri, x) for x in dav.cals)}
    rep = asyncio.run(migrate.run("alice", apply=False, client=c, host="vk", mapping={"inbox": "Inbox"},
                                  target=target, log=lambda *_: None))
    assert rep["created"] == 4 and rep["lists_created"] == ["Lavoro"]
    assert {n: len(x.objects) for n, x in ((x.uri, x) for x in dav.cals)} == before   # nothing written
    assert len(dav.cals) == 4                       # no list created either

    rep = asyncio.run(migrate.run("alice", apply=True, client=c, host="vk", mapping={},
                                  target=target, log=lambda *_: None))
    assert rep["created"] == 4 and not rep["errors"]
    casa = [ics for _, ics in dav.cal("alice", "casa").objects.values()]
    parent = next(i for i in casa if "SUMMARY:Imbiancare" in i)
    child = next(i for i in casa if "SUMMARY:Scegliere colore" in i)
    assert "UID:vikunja-20@vk" in parent and "STATUS:COMPLETED" in parent
    assert "RELATED-TO;RELTYPE=PARENT:vikunja-20@vk" in child and "RRULE:FREQ=WEEKLY" in child
    lavoro = next(x for x in dav.cals if x.name == "Lavoro")
    assert "CATEGORIES:ufficio" in next(iter(lavoro.objects.values()))[1]

    again = asyncio.run(migrate.run("alice", apply=True, client=c, host="vk", mapping={},
                                    target=target, log=lambda *_: None))
    assert again["created"] == 0 and again["skipped_existing"] == 4 and again["lists_created"] == []


def test_map_project_to_existing_list(dav, target):  # noqa: F811
    c = Client()
    rep = asyncio.run(migrate.run("alice", apply=True, client=c, host="vk",
                                  mapping=migrate.parse_map(["Lavoro=Inbox"]), target=target,
                                  log=lambda *_: None))
    assert "Lavoro" not in rep["lists_created"]
    assert any("Report trimestrale" in ics for _, ics in dav.cal("alice", "inbox-tasks").objects.values())
