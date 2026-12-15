# SPDX-License-Identifier: MPL-2.0
"""The home page's caches: stale-while-revalidate, the CRM birthday index and
the per-section cache of /v1/today. Fictional data."""
import asyncio
from datetime import date, timedelta

import httpx
import pytest

from conftest import CALLERS, patch_server, srv
from brain_api import crm as crm_mod
from brain_api import swr as swr_mod


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── the helper ────────────────────────────────────────────────────────────────
def test_concurrent_misses_share_one_producer():
    calls = []

    async def produce():
        calls.append(1)
        await asyncio.sleep(0.05)
        return "v"

    async def go():
        return await asyncio.gather(*[swr_mod.swr("k", 10, produce) for _ in range(8)])

    assert run(go()) == ["v"] * 8 and len(calls) == 1


def test_stale_is_served_at_once_and_refreshed_in_background():
    box = {"n": 0}

    async def produce():
        box["n"] += 1
        await asyncio.sleep(0.05)
        return box["n"]

    async def go():
        assert await swr_mod.swr("k", 0.0, produce) == 1         # cold: waits
        assert await swr_mod.swr("k", 0.0, produce) == 1         # stale: the OLD value, not 2
        assert box["n"] <= 2
        await asyncio.sleep(0.15)
        assert await swr_mod.swr("k", 100, produce) == 2         # the refresh landed

    run(go())


def test_failures_are_not_cached_and_stale_survives_a_failed_refresh():
    state = {"fail": True}

    async def produce():
        if state["fail"]:
            raise RuntimeError("down")
        return "ok"

    async def go():
        with pytest.raises(RuntimeError):
            await swr_mod.swr("k", 10, produce)
        assert "k" not in swr_mod.CACHE                           # not cached
        state["fail"] = False
        assert await swr_mod.swr("k", 0.0, produce) == "ok"
        state["fail"] = True
        assert await swr_mod.swr("k", 0.0, produce) == "ok"      # stale, refresh fails silently
        await asyncio.sleep(0.05)
        assert await swr_mod.swr("k", 0.0, produce) == "ok"

    run(go())


def test_invalidate_forgets_and_discards_a_run_that_started_before():
    async def slow():
        await asyncio.sleep(0.05)
        return "old"

    async def go():
        t = asyncio.ensure_future(swr_mod.swr("a:1", 10, slow))
        await asyncio.sleep(0.01)
        swr_mod.invalidate("a:")                                   # a write happened mid-run
        await t
        assert "a:1" not in swr_mod.CACHE                          # the old value was not stored

    run(go())


def test_invalidating_one_key_does_not_discard_another_keys_run():
    async def slow(v):
        await asyncio.sleep(0.05)
        return v

    async def go():
        a = asyncio.ensure_future(swr_mod.swr("stats:alice", 10, lambda: slow("A")))
        await asyncio.sleep(0.01)
        swr_mod.invalidate("crm:bob:")                            # unrelated write
        await a
        assert swr_mod.CACHE["stats:alice"][1] == "A"

    run(go())


def test_startup_hook_starts_the_warm_up(monkeypatch):
    from fastapi.testclient import TestClient
    import brain_api.warm as warm
    started = []
    monkeypatch.setattr(warm, "start", lambda: started.append(1))
    monkeypatch.setenv("BRAIN_WARMUP", "1")
    with TestClient(srv.app, raise_server_exceptions=False):
        pass
    assert started == [1]


# ── CRM: one crawl serves many reads, per person ─────────────────────────────
def _day(offset=0):
    d = date.today() + timedelta(days=offset)
    return d


@pytest.fixture
def monica(monkeypatch):
    """A fake Monica with 3 pages of contacts; the bearer token names the owner."""
    seen = []
    today = _day()

    def contact(i, owner, bd, tags=()):
        return {"id": i, "complete_name": f"{owner} person {i}", "first_name": f"P{i}",
                "nickname": None, "description": None,
                "tags": [{"name": t} for t in tags],
                "information": {"dates": {"birthdate": {"date": f"1990-{bd.month:02d}-{bd.day:02d}T00:00:00Z"}}}}

    def handler(request: httpx.Request):
        seen.append(request)
        owner = request.headers["authorization"].removeprefix("Bearer tok-")
        page = int(request.url.params.get("page", "1"))
        if request.url.path == "/api/reminders":
            rows = [{"id": 1, "title": f"{owner} reminder", "next_expected_date": today.isoformat(),
                     "frequency_type": "one_time", "contact": {"id": 1, "complete_name": "X"}}]
            return httpx.Response(200, json={"data": rows, "meta": {"last_page": 1}})
        pages = {1: [contact(1, owner, today, ["notifica-compleanno"])],
                 2: [contact(2, owner, _day(5))],
                 3: [contact(3, owner, today)]}
        return httpx.Response(200, json={"data": pages[page], "meta": {"last_page": 3}})

    real = httpx.AsyncClient
    monkeypatch.setattr(srv.httpx, "AsyncClient",
                        lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    patch_server(monkeypatch, "_monica_token_for", lambda u: f"tok-{(u or '').strip().lower()}")
    return seen


def test_birthdays_crawl_once_and_filter_by_tag_at_read_time(client, monica):
    h = CALLERS["oidc-bob"]
    a = client.get("/v1/crm/birthdays-today?user_id=bob&tag=", headers=h).json()
    assert a["count"] == 2 and len(monica) == 3                    # 3 pages, fetched once
    b = client.get("/v1/crm/birthdays-today?user_id=bob", headers=h).json()
    assert [x["id"] for x in b["birthdays"]] == [1]                # default tag, same crawl
    assert len(monica) == 3


def test_birthday_cache_is_per_person(client, monica):
    bob = client.get("/v1/crm/birthdays-today?user_id=bob&tag=", headers=CALLERS["oidc-bob"]).json()
    alice = client.get("/v1/crm/birthdays-today?user_id=alice&tag=", headers=CALLERS["oidc-alice"]).json()
    assert all(x["name"].startswith("bob") for x in bob["birthdays"])
    assert all(x["name"].startswith("alice") for x in alice["birthdays"])
    assert len(monica) == 6                                         # one crawl each


def test_a_crm_write_drops_that_persons_cache(client, monica):
    h = CALLERS["oidc-bob"]
    client.get("/v1/crm/birthdays-today?user_id=bob&tag=", headers=h)
    client.get("/v1/crm/birthdays-today?user_id=alice&tag=", headers=CALLERS["oidc-alice"])
    swr_mod.invalidate("crm:alice:")
    crm_mod.crm_invalidate("bob")
    n = len(monica)
    client.get("/v1/crm/birthdays-today?user_id=bob&tag=", headers=h)
    assert len(monica) == n + 3                                     # bob refetched
    client.get("/v1/crm/birthdays-today?user_id=alice&tag=", headers=CALLERS["oidc-alice"])
    assert len(monica) == n + 6                                     # alice too (dropped above)


def test_reminders_are_cached(client, monica):
    h = CALLERS["oidc-bob"]
    for _ in range(3):
        r = client.get("/v1/crm/reminders?user_id=bob&days=7", headers=h).json()
        assert r["count"] == 1
    assert len([q for q in monica if q.url.path == "/api/reminders"]) == 1


# ── /v1/today: sections are cached, tasks drop on a write ────────────────────
def test_today_events_are_cached_per_person_and_task_writes_invalidate(client, monica, monkeypatch):
    import brain_api.today as today_mod
    calls = []

    def fake_events(user, start=None, end=None, calendar=None):
        calls.append(user)
        return {"events": [{"summary": f"{user} meeting", "start": start}]}

    monkeypatch.setattr(today_mod, "_calendar_events_scoped", fake_events)
    h = CALLERS["oidc-bob"]
    for _ in range(3):
        d = client.get("/v1/today?user_id=bob", headers=h).json()
    assert d["events"][0]["summary"] == "bob meeting" and calls == ["bob"]
    client.get("/v1/today?user_id=alice", headers=CALLERS["oidc-alice"])
    assert calls == ["bob", "alice"]                                # separate entry per person

    swr_mod.invalidate("today:bob:events")                          # what a calendar write does
    client.get("/v1/today?user_id=bob", headers=h)
    assert calls == ["bob", "alice", "bob"]


def test_task_write_through_us_refreshes_the_home_tasks(client, monica, monkeypatch):
    import brain_api.tasks as tasks_mod
    seen = []

    class FakeResp:
        status_code = 200

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def request(self, method, url, **kw):
            seen.append(method)
            return FakeResp({"configured": True, "tasks": [], "id": "x"})

    monkeypatch.setattr(tasks_mod.httpx, "AsyncClient", FakeClient)
    patch_server(monkeypatch, "_assist_internal_token", lambda: "t")
    h = CALLERS["oidc-bob"]
    client.get("/v1/today?user_id=bob", headers=h)
    client.get("/v1/today?user_id=bob", headers=h)
    assert seen.count("GET") == 1                                   # cached
    client.post("/v1/tasks/", headers=h, json={"title": "x"})
    client.get("/v1/today?user_id=bob", headers=h)
    assert seen.count("GET") == 2                                   # the write dropped it


# ── no cache may hand one person's data to another ───────────────────────────
def test_reminders_are_never_shared_between_people(client, monica):
    bob = client.get("/v1/crm/reminders?user_id=bob&days=7", headers=CALLERS["oidc-bob"]).json()
    alice = client.get("/v1/crm/reminders?user_id=alice&days=7", headers=CALLERS["oidc-alice"]).json()
    assert [r["title"] for r in bob["reminders"]] == ["bob reminder"]
    assert [r["title"] for r in alice["reminders"]] == ["alice reminder"]


def test_stats_are_never_shared_between_people(client, monkeypatch):
    import brain_api.overview as ov

    async def fake(user, scopes):
        return {"user_id": user, "scopes": scopes}

    monkeypatch.setattr(ov, "_stats_compute", fake)
    bob = client.get("/v1/stats?user_id=bob", headers=CALLERS["oidc-bob"]).json()
    alice = client.get("/v1/stats?user_id=alice", headers=CALLERS["oidc-alice"]).json()
    assert bob["user_id"] == "bob" and alice["user_id"] == "alice"
    assert ov._stats_key("bob", ["bob", "family"]) != ov._stats_key("alice", ["alice", "family"])


def test_today_tasks_and_events_are_never_shared_between_people(client, monica, monkeypatch):
    import brain_api.today as today_mod
    import brain_api.tasks as tasks_mod

    async def own_tasks(user, done="false", timeout=15.0):
        return [{"id": f"{user}-1", "title": f"{user} task", "done": False, "due": None,
                 "priority": 1, "list_id": "L", "list": "L", "mine": True}]

    monkeypatch.setattr(today_mod, "_own_tasks", own_tasks)
    monkeypatch.setattr(today_mod, "_calendar_events_scoped",
                        lambda user, start=None, end=None, calendar=None:
                        {"events": [{"summary": f"{user} event", "start": start}]})
    patch_server(monkeypatch, "_assist_internal_token", lambda: "t")
    monkeypatch.setattr(tasks_mod, "_assist_internal_token", lambda: "t", raising=False)
    monkeypatch.setattr(today_mod, "_assist_internal_token", lambda: "t")
    b = client.get("/v1/today?user_id=bob", headers=CALLERS["oidc-bob"]).json()
    a = client.get("/v1/today?user_id=alice", headers=CALLERS["oidc-alice"]).json()
    assert b["tasks"]["top"][0]["title"] == "bob task" and a["tasks"]["top"][0]["title"] == "alice task"
    assert b["events"][0]["summary"] == "bob event" and a["events"][0]["summary"] == "alice event"
    # a caller who is not allowed into alice's archive must not read her cached day
    other = client.get("/v1/today?user_id=alice", headers=CALLERS["oidc-bob"])
    text = other.text
    assert "alice task" not in text and "alice event" not in text
