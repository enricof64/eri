# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /v1/app/offline-pack` (SPEC §898): the pocket pack. Fictional data."""
import httpx

from conftest import bearer
from assist import offline_pack


def _tok(fake, scope="erin", allowed=("erin",)):
    fake.add_token("sbmcp_e", scope, list(allowed), name="app-erin")
    return bearer("sbmcp_e")


def _wire(fake, mems=None):
    fake.routes["POST mem0/v1/memories/search/"] = lambda r: httpx.Response(
        200, json={"results": [{"memory": "Erin ama il tè"}]})
    fake.routes["GET mem0/v1/memories/"] = lambda r: httpx.Response(200, json={"results": mems if mems is not None else [
        {"id": "m1", "memory": "fissata", "metadata": {"tags": ["pinned"]}, "updated_at": "2026-12-01T10:00:00Z"},
        {"id": "m2", "memory": "recente", "metadata": {"tags": []}, "updated_at": "2026-12-10T10:00:00Z"},
        {"id": "m3", "memory": "vecchia", "metadata": {}, "updated_at": "2026-11-01T10:00:00Z"},
        {"id": "j1", "memory": "diario", "metadata": {"type": "journal"}, "updated_at": "2026-12-11T10:00:00Z"},
        {"id": "d1", "memory": "contratto casa", "metadata": {"tags": ["key-document"], "doc_id": "doc-9",
                                                              "title": "Contratto", "source": "paperless"},
         "updated_at": "2026-10-01T10:00:00Z"}]})
    fake.routes["GET mem0/v1/calendar/events"] = lambda r: httpx.Response(
        200, json={"events": [{"uid": "e1", "title": "Dentista"}]})
    fake.routes["GET mem0/v1/crm/contacts"] = lambda r: httpx.Response(
        200, json={"contacts": [{"id": 1, "name": "Bob Rossi"}]})


def test_pack_has_every_section(client, fake, mem_tasks):
    h = _tok(fake)
    mem_tasks([{"id": 7, "title": "Pagare il bollo"}, {"id": 8, "title": "Fatto", "done": True}])
    _wire(fake)
    d = client.get("/v1/app/offline-pack", headers=h).json()
    assert d["version"] == 1 and d["user_id"] == "erin" and d["cursor"] == d["generated_at"]
    assert d["incremental"] is False and d["truncated"] is False and d["errors"] == {}
    assert d["person"] == "Erin ama il tè"
    assert [m["id"] for m in d["memories"]["pinned"]] == ["m1"]
    assert "j1" not in [m["id"] for m in d["memories"]["recent"]]          # no diary entries
    assert [t["title"] for t in d["tasks"]] == ["Pagare il bollo"]          # open tasks only
    assert d["calendar"] == [{"uid": "e1", "title": "Dentista"}]
    assert d["contacts"] == [{"id": 1, "name": "Bob Rossi"}]
    assert d["documents"] == [{"doc_id": "doc-9", "title": "Contratto", "source": "paperless",
                               "note": "contratto casa"}]


def test_since_keeps_only_recent_changes(client, fake, mem_tasks):
    h = _tok(fake)
    mem_tasks([])
    _wire(fake)
    d = client.get("/v1/app/offline-pack?since=2026-12-05T00:00:00Z", headers=h).json()
    assert d["incremental"] is True
    assert [m["id"] for m in d["memories"]["recent"]] == ["m2"]
    assert [m["id"] for m in d["memories"]["pinned"]] == ["m1"]            # always complete


def test_bad_cursor_is_422(client, fake, mem_tasks):
    h = _tok(fake)
    mem_tasks([])
    _wire(fake)
    r = client.get("/v1/app/offline-pack?since=ieri", headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "offline_pack.bad_cursor"


def test_a_failing_section_is_empty_and_named(client, fake, mem_tasks):
    h = _tok(fake)
    mem_tasks([])
    _wire(fake)
    fake.routes["GET mem0/v1/calendar/events"] = lambda r: httpx.Response(503)
    d = client.get("/v1/app/offline-pack", headers=h).json()
    assert d["calendar"] == [] and "calendar" in d["errors"]
    assert d["contacts"] == [{"id": 1, "name": "Bob Rossi"}]


def test_read_grant_never_brings_the_grantors_own_services(client, fake, mem_tasks):
    # the pack is the caller's own: with a token scoped to another user's data only,
    # the user is still the profile's own, never the grantor's
    h = _tok(fake, scope="erin+family", allowed=("erin", "family"))
    mem_tasks([])
    seen = []
    _wire(fake)
    fake.routes["GET mem0/v1/crm/contacts"] = lambda r: (seen.append(dict(r.url.params)),
                                                         httpx.Response(200, json={"contacts": []}))[1]
    d = client.get("/v1/app/offline-pack", headers=h).json()
    assert d["user_id"] == "erin" and seen[0]["user_id"] == "erin"


def test_over_the_cap_drops_oldest_and_says_so():
    pack = {"memories": {"pinned": [{"t": "p" * 50}], "recent": [{"t": "a" * 500}, {"t": "b" * 500}]}}
    offline_pack._fit(pack, 700)
    assert pack["truncated"] is True and len(pack["memories"]["recent"]) < 2
    assert pack["memories"]["pinned"]                                      # pinned go last
