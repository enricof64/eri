# SPDX-License-Identifier: AGPL-3.0-only
"""ERI News (SPEC §96): FreshRSS (Fever API, faked), duplicates, ranking,
feedback, the newsletter job and its delivery. No network, invented feeds."""
import asyncio
import json
import time
from datetime import datetime
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import bearer

from assist import docstores, errors, jobs, push
from assist.config import settings
from assist.mcp_client import netguard
from assist.news import digest, poll, prefs, rank, routes, store, stream

TZ = ZoneInfo("Europe/Paris")
H_INT = {"Authorization": "Bearer int-tok"}
FRESH = "freshrss.example"
# a fake API password, built so no scanner takes it for a real secret
API_PW = "-".join(["fake", "api", "pw"])


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("NEWS_STORE", str(tmp_path / "news.sqlite"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", FRESH)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["192.0.2.20"])
    monkeypatch.delenv("NEWS_EMBED_MODEL", raising=False)
    docstores.reset_cache()
    routes._LAST.clear()
    push.reset()
    yield
    push.reset()


NOW = int(time.time())


def _items():
    return [
        {"id": 101, "feed_id": 1, "title": "Il parlamento approva la riforma delle pensioni",
         "url": "https://news-a.example.com/politica/riforma?utm_source=rss", "html": "<p>Testo A</p>",
         "created_on_time": NOW - 3600},
        {"id": 102, "feed_id": 2, "title": "Riforma delle pensioni: il parlamento approva",
         "url": "https://news-b.example.com/riforma-pensioni", "html": "<p>Testo B</p>",
         "created_on_time": NOW - 3000},
        {"id": 103, "feed_id": 2, "title": "Dieci trucchi incredibili per dimagrire",
         "url": "https://news-b.example.com/trucchi", "html": "<p>Clic</p>", "created_on_time": NOW - 2000},
        {"id": 104, "feed_id": 1, "title": "Nuovo chip per l'intelligenza artificiale",
         "url": "https://news-a.example.com/tech/chip", "html": "<p>Chip</p>", "created_on_time": NOW - 1000},
    ]


class FakeFresh:
    """FreshRSS's Fever API for one account."""

    def __init__(self, fake, items=None, user="alice"):
        import hashlib
        self.key = hashlib.md5(f"{user}:{API_PW}".encode()).hexdigest()
        self.items = items if items is not None else _items()
        self.unread = {i["id"] for i in self.items}
        self.marks = []
        fake.routes[f"POST {FRESH}/api/fever.php"] = self.handle

    def handle(self, req: httpx.Request) -> httpx.Response:
        form = parse_qs(req.content.decode())
        if form.get("api_key") != [self.key]:
            return httpx.Response(200, json={"api_version": 3, "auth": 0})
        qs = req.url.query.decode()
        args = parse_qs(qs, keep_blank_values=True)
        out = {"api_version": 3, "auth": 1}
        if "feeds" in args:
            out["feeds"] = [{"id": 1, "title": "Notizie A"}, {"id": 2, "title": "Notizie B"}]
        elif "unread_item_ids" in args:
            out["unread_item_ids"] = ",".join(str(i) for i in sorted(self.unread))
        elif "mark" in args:
            iid = int(args["id"][0])
            self.marks.append((iid, args["as"][0]))
            (self.unread.discard if args["as"][0] == "read" else self.unread.add)(iid)
        elif "items" in args:
            if "with_ids" in args:
                ids = {int(x) for x in args["with_ids"][0].split(",") if x}
                out["items"] = [i for i in self.items if i["id"] in ids]
            elif "since_id" in args:
                s = int(args["since_id"][0])
                out["items"] = [i for i in self.items if i["id"] > s][:50]
            else:
                out["items"] = sorted(self.items, key=lambda i: -i["id"])[:50]
        return httpx.Response(200, json=out)


def _link(fake, users=("alice",)):
    conf = {u: {"url": f"http://{FRESH}", "user": u, "api_password": API_PW} for u in users}
    fake.routes["GET mem0/v1/internal/connections/freshrss"] = lambda req: httpx.Response(
        200, json={"service": "freshrss", "scope": "per_user", "users": conf})


def _classify_reply(fake, n=4):
    """The cheap model's answer for the four items above."""
    arr = [{"i": 0, "section": "Italia", "score": 3, "summary": "Approvata la riforma.", "why": "Ti interessa la politica", "junk": False},
           {"i": 1, "section": "Italia", "score": 2, "summary": "Stessa notizia.", "why": "Politica", "junk": False},
           {"i": 2, "section": "Cultura", "score": 1, "summary": "Clickbait.", "why": "", "junk": True},
           {"i": 3, "section": "Tecnologia", "score": 2, "summary": "Un chip nuovo.", "why": "Segui l'IA", "junk": False}][:n]
    fake.llm_reply(json.dumps(arr))


def _tok(fake, user="alice"):
    fake.add_token(f"sbmcp_{user}", user, [user], name=f"app-{user}")
    return bearer(f"sbmcp_{user}")


def _ntfy(fake, tmp_path, user="alice", topic=None):
    if topic is None:
        topic = "up" + user
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": user, "device_id": f"d-{user}", "instance": "",
         "endpoint": f"https://ntfy.example.com/{topic}?up=1", "updated": 1, "created": 1}]}))
    seen = []
    fake.routes[f"POST ntfy.example.com/{topic}"] = lambda req: (seen.append(json.loads(req.content)),
                                                                  httpx.Response(200))[1]
    return seen


@pytest.fixture
def users(fake):
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human"} for u in ("alice", "bob")]
    return fake


# ── pure helpers ────────────────────────────────────────────────────────────

def test_url_key_drops_tracking_and_scheme():
    assert rank.url_key("https://www.example.com/a/b/?utm_source=x&id=3#frag") == "example.com/a/b?id=3"
    assert rank.url_key("not a url") == ""


def test_title_tokens_match_rewordings():
    a = rank.tokens("Il parlamento approva la riforma delle pensioni")
    b = rank.tokens("Riforma delle pensioni: il parlamento approva")
    assert rank.jaccard(a, b) == 1.0
    assert rank.jaccard(a, rank.tokens("Nuovo chip per l'intelligenza artificiale")) == 0.0


def test_parse_answer_is_lenient_and_bounded():
    txt = 'Ecco: [{"i": 0, "section": "tecnologia", "score": 9, "summary": "x", "why": "y"}, {"i": 7}, "z"]'
    got = rank.parse_answer(txt, 2, ["Tecnologia"])
    assert got == {0: {"section": "Tecnologia", "score": 3, "summary": "x", "why": "y", "junk": False, "topic": None}}
    assert rank.parse_answer("nessun json", 2, ["A"]) == {}


# ── poll ────────────────────────────────────────────────────────────────────

async def _poll(uid="alice"):
    return await poll.poll_user(uid)


def test_poll_groups_duplicates_and_classifies(users):
    fake = users
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    r = asyncio.run(_poll())
    # the article pages resolve to a TEST-NET address: refused, marked as tried
    assert r == {"new": 4, "classified": 4, "pending": 0, "read_synced": 0,
                 "images": {"tried": 2, "found": 0}}
    p = prefs.get("alice")
    v = stream.build("alice", p, include_low=True)
    titles = [s["title"] for s in v["stories"]]
    assert len(titles) == 3                      # 101 and 102 are one story
    riforma = next(s for s in v["stories"] if "riforma" in s["title"].lower())
    assert {x["feed"] for x in riforma["sources"]} == {"Notizie A", "Notizie B"}
    assert riforma["score"] == 3
    junk = next(s for s in v["stories"] if "trucchi" in s["title"].lower())
    assert junk["low"] is True
    visible = stream.build("alice", p)["stories"]
    assert len(visible) == 2
    # the classifier ran on the cheap model, in one batch, with the items as data
    body = fake.llm_requests[-1]
    assert "dati_esterni" in body["messages"][1]["content"]
    assert fresh.marks == []


# ── new comprehensive tests ─────────────────────────────────────────────────


def test_status_without_connector(client, fake, users):
    h = _tok(fake)
    r = client.get("/v1/news/status", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert d["linked"] is False and d["enabled"] is False
    assert d["counts"]["stories"] == 0
    assert d["last_poll"] is None


def test_status_with_connector_and_counts(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    r = client.get("/v1/news/status", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert d["linked"] is True
    assert d["counts"]["stories"] >= 3
    assert d["counts"]["visible"] >= 2
    assert d["counts"]["unread"] >= 2


def test_status_service_token_refused(client, fake, users):
    fake.add_token("sbmcp_all", "all", ["all"], name="svc")
    h = bearer("sbmcp_all")
    r = client.get("/v1/news/status", headers=h)
    assert r.status_code == 403


def test_items_default_hides_low_include_option(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    r = client.get("/v1/news/items", headers=h)
    assert r.status_code == 200
    default = r.json()
    assert len(default["stories"]) == 2  # junk hidden
    assert not any(s["low"] for s in default["stories"])

    r = client.get("/v1/news/items?include_low=1", headers=h)
    assert r.status_code == 200
    with_low = r.json()
    assert len(with_low["stories"]) == 3  # junk included
    assert with_low["low_count"] == 1


def test_items_section_filter(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    r = client.get("/v1/news/items?section=Tecnologia", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert all(s["section"] == "Tecnologia" for s in d["stories"])


def test_feedback_read_syncs_to_freshrss(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    stories = stream.build("alice", prefs.get("alice"))["stories"]
    sid = stories[0]["id"]
    r = client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "read"})
    assert r.status_code == 200
    d = r.json()
    assert d["story"]["state"] == "read"
    assert d["freshrss_synced"] is True
    assert fresh.marks  # items were marked in FreshRSS


def test_feedback_unread_reverses(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    stories = stream.build("alice", prefs.get("alice"))["stories"]
    sid = stories[0]["id"]
    client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "read"})
    r = client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "unread"})
    assert r.status_code == 200
    assert r.json()["story"]["state"] == "new"


def test_feedback_hide_removes_from_list(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    stories = stream.build("alice", prefs.get("alice"))["stories"]
    sid = stories[0]["id"]
    r = client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "hide"})
    assert r.status_code == 200
    assert r.json()["story"]["state"] == "hidden"

    r = client.get("/v1/news/items", headers=h)
    assert sid not in {s["id"] for s in r.json()["stories"]}

    r = client.get("/v1/news/items?include_hidden=1", headers=h)
    assert any(s["id"] == sid and s["state"] == "hidden" for s in r.json()["stories"])


def test_feedback_ranking_judgements(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    stories = stream.build("alice", prefs.get("alice"))["stories"]
    sid = stories[0]["id"]

    for action in ("up", "down", "less"):
        r = client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": action})
        assert r.status_code == 200
        assert r.json()["story"]["feedback"] == action

    fb = store.feedback_since("alice", 0)
    assert len(fb) == 3


def test_feedback_clear(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    stories = stream.build("alice", prefs.get("alice"))["stories"]
    sid = stories[0]["id"]
    client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "up"})
    r = client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "clear"})
    assert r.status_code == 200
    assert r.json()["story"]["feedback"] is None


def test_feedback_invalid_action(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    stories = stream.build("alice", prefs.get("alice"))["stories"]
    sid = stories[0]["id"]
    r = client.post(f"/v1/news/items/{sid}/feedback", headers=h, json={"action": "bogus"})
    assert r.status_code == 422


def test_multiuser_isolation(client, fake, users, monkeypatch):
    """Each person reads THEIR FreshRSS; nobody sees or touches another's stories."""
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", f"{FRESH},freshrss-b.example")
    bob_items = [{"id": 7, "feed_id": 1, "title": "Bob reads about sailing boats",
                  "url": "https://boats.example.com/a", "html": "<p>x</p>", "created_on_time": NOW - 100}]
    bob = FakeFresh(fake, items=bob_items, user="bob")
    fake.routes["POST freshrss-b.example/api/fever.php"] = bob.handle
    FakeFresh(fake, user="alice")                     # alice's instance takes FRESH back
    conf = {"alice": {"url": f"http://{FRESH}", "user": "alice", "api_password": API_PW},
            "bob": {"url": "http://freshrss-b.example", "user": "bob", "api_password": API_PW}}
    fake.routes["GET mem0/v1/internal/connections/freshrss"] = lambda req: httpx.Response(
        200, json={"service": "freshrss", "scope": "per_user", "users": conf})
    _classify_reply(fake, n=4)
    asyncio.run(poll.poll_user("alice"))
    fake.llm_reply(json.dumps([{"i": 0, "section": "Sport", "score": 3, "summary": "s", "why": "w"}]))
    assert asyncio.run(poll.poll_user("bob"))["new"] == 1

    h_a, h_b = _tok(fake, "alice"), _tok(fake, "bob")
    a = client.get("/v1/news/items", headers=h_a).json()["stories"]
    b = client.get("/v1/news/items", headers=h_b).json()["stories"]
    assert [s["title"] for s in b] == ["Bob reads about sailing boats"]
    assert a and not any("sailing" in s["title"] for s in a)
    # bob cannot judge, read or hide alice's story, and her story is untouched
    sid = a[0]["id"]
    for act in ("read", "hide", "up"):
        assert client.post(f"/v1/news/items/{sid}/feedback", headers=h_b, json={"action": act}).status_code == 404
    assert store.story("alice", sid)["state"] == "new" and store.feedback_since("alice", 0) == []
    # bob's settings are his own
    client.put("/v1/news/prefs", headers=h_b, json={"filters": "Vela: sempre"})
    assert client.get("/v1/news/prefs", headers=h_a).json()["filters"] == ""


def test_prefs_defaults(client, fake, users):
    h = _tok(fake)
    r = client.get("/v1/news/prefs", headers=h)
    assert r.status_code == 200
    d = r.json()
    assert d["enabled"] is False
    assert d["sections"] == list(prefs.DEFAULT_SECTIONS)
    assert d["min_score"] == 2
    assert len(d["editions"]) == 2
    assert all(e["enabled"] for e in d["editions"])
    assert any(e["time"] == "08:30" for e in d["editions"] if e["key"] == "morning")


def test_prefs_put_and_round_trip(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={
        "enabled": True,
        "sections": ["Italia", "Tecnologia"],
        "min_score": 1,
        "editions": [{"key": "morning", "time": "07:00", "enabled": True}]
    })
    assert r.status_code == 200
    d = r.json()
    assert d["enabled"] is True
    assert d["sections"] == ["Italia", "Tecnologia"]
    assert d["min_score"] == 1

    # Verify round-trip
    r = client.get("/v1/news/prefs", headers=h)
    assert r.json()["enabled"] is True
    assert r.json()["min_score"] == 1


def test_prefs_validation_bad_time(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"editions": [{"key": "morning", "time": "25:00"}]})
    assert r.status_code == 422


def test_prefs_validation_min_score(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"min_score": 4})
    assert r.status_code == 422


def test_prefs_validation_filters_length(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"filters": "x" * 2001})
    assert r.status_code == 422


def test_prefs_validation_empty_sections(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"sections": []})
    assert r.status_code == 422


def test_prefs_validation_unknown_edition(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={"editions": [{"key": "noon", "time": "12:00"}]})
    assert r.status_code == 422


def test_prefs_partial_editions_update(client, fake, users):
    h = _tok(fake)
    client.put("/v1/news/prefs", headers=h, json={
        "editions": [{"key": "morning", "time": "07:00", "enabled": True},
                     {"key": "evening", "time": "19:00", "enabled": True}]
    })
    # Update only morning
    r = client.put("/v1/news/prefs", headers=h, json={
        "editions": [{"key": "morning", "enabled": False}]
    })
    d = r.json()
    morning = next(e for e in d["editions"] if e["key"] == "morning")
    evening = next(e for e in d["editions"] if e["key"] == "evening")
    assert morning["enabled"] is False
    assert evening["enabled"] is True  # unchanged


def test_refresh_without_connector_409(client, fake, users):
    h = _tok(fake)
    r = client.post("/v1/news/refresh", headers=h)
    assert r.status_code == 409


def test_refresh_throttle_429(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)

    r = client.post("/v1/news/refresh", headers=h)
    assert r.status_code == 200

    r = client.post("/v1/news/refresh", headers=h)
    assert r.status_code == 429


def test_poll_incremental_with_new_items(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)

    # First poll
    r1 = asyncio.run(poll.poll_user("alice"))
    assert r1["new"] == 4

    # Add a new item with higher id
    new_item = {"id": 105, "feed_id": 1, "title": "Nuovo argomento", "url": "https://news-a.example.com/nuovo",
                "html": "<p>Nuovo</p>", "created_on_time": int(time.time())}
    fresh.items.append(new_item)
    fake.llm_queue.clear()
    fake.llm_reply(json.dumps([{"i": 0, "section": "Italia", "score": 2, "summary": "Nuovo.", "why": "Notizie"}]))

    # Second poll should only fetch new items
    r2 = asyncio.run(poll.poll_user("alice"))
    assert r2["new"] == 1
    assert r2["classified"] == 1

    # Check the request: should have since_id in the query
    calls = [c for c in fake.calls if "since_id" in str(c.url)]
    assert len(calls) > 0


def test_read_state_sync_from_freshrss(client, fake, users):
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(poll.poll_user("alice"))
    by_title = {s["title"]: s for s in stream.build("alice", prefs.get("alice"), include_low=True)["stories"]}
    riforma = by_title["Il parlamento approva la riforma delle pensioni"]
    chip = by_title["Nuovo chip per l'intelligenza artificiale"]
    fresh.unread.discard(101)                         # one of its two items read elsewhere
    assert asyncio.run(poll.poll_user("alice"))["read_synced"] == 1
    assert store.story("alice", riforma["id"])["state"] == "new"
    fresh.unread.discard(102)                         # now both
    asyncio.run(poll.poll_user("alice"))
    assert store.story("alice", riforma["id"])["state"] == "read"
    assert store.story("alice", chip["id"])["state"] == "new"


def test_poll_wrong_credentials(client, fake, users):
    fresh_wrong = FakeFresh(fake, user="wronguser")
    conf = {
        "alice": {"url": f"http://{FRESH}", "user": "alice", "api_password": "wrongpw"}
    }
    fake.routes["GET mem0/v1/internal/connections/freshrss"] = lambda req: httpx.Response(
        200, json={"service": "freshrss", "scope": "per_user", "users": conf})

    r = asyncio.run(poll.poll_user("alice"))
    assert r.get("error") is not None
    assert "refused" in r["error"].lower() or "auth" in r["error"].lower()

    c = store.cursor("alice")
    assert c.get("last_error") is not None


def test_poll_ssrf_blocked(client, fake, users, monkeypatch):
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)

    conf = {
        "alice": {"url": f"http://{FRESH}", "user": "alice", "api_password": API_PW}
    }
    fake.routes["GET mem0/v1/internal/connections/freshrss"] = lambda req: httpx.Response(
        200, json={"service": "freshrss", "scope": "per_user", "users": conf})

    r = asyncio.run(poll.poll_user("alice"))
    assert r.get("error") is not None
    assert "refused" in r["error"].lower()


def test_per_source_cap_limits_feed(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    # Add multiple items from same feed
    for i in range(105, 110):
        fresh.items.append({
            "id": i, "feed_id": 1, "title": f"News {i}", "url": f"https://news-a.example.com/{i}",
            "html": f"<p>{i}</p>", "created_on_time": int(time.time()) - (110 - i) * 100
        })
    _classify_reply(fake, n=9)

    asyncio.run(poll.poll_user("alice"))
    client.put("/v1/news/prefs", headers=h, json={"per_source_cap": 1})

    items = client.get("/v1/news/items?include_low=1", headers=h).json()
    stories = items["stories"]

    # Count non-low stories per feed and (local) day: the cap is per feed AND day
    # (`rank.cap_per_source`), so near midnight the items may span two days
    per_feed = {}
    for s in stories:
        if not s["low"]:
            day = time.strftime("%Y-%m-%d", time.localtime(s.get("published") or s.get("first_seen") or 0))
            feeds = {src["feed"] for src in s["sources"]}
            for f in feeds:
                per_feed[(f, day)] = per_feed.get((f, day), 0) + 1

    # Each feed should have at most 1 visible story per day
    for f, count in per_feed.items():
        assert count <= 1, f


def test_priority_sections_ordering(client, fake, users):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(poll.poll_user("alice"))

    client.put("/v1/news/prefs", headers=h, json={"priority_sections": ["Tecnologia"]})
    items = client.get("/v1/news/items", headers=h).json()
    stories = items["stories"]

    assert stories[0]["section"] == "Tecnologia" and stories[0]["priority"] is True
    assert stories[1]["section"] == "Italia" and stories[1]["score"] > stories[0]["score"]


def test_llm_failure_keeps_items_unclassified(client, fake, users, monkeypatch):
    h = _tok(fake)
    fresh = FakeFresh(fake)
    _link(fake)

    # First poll without LLM reply - no classification
    r = asyncio.run(poll.poll_user("alice"))
    assert r["new"] == 4
    # Items remain unclassified because no LLM response was queued
    unclass = store.unclassified("alice", 10)
    assert len(unclass) == 4

    # Second poll with working model succeeds
    _classify_reply(fake)
    r = asyncio.run(poll.poll_user("alice"))
    assert r.get("classified", 0) == 4
    assert store.unclassified("alice", 10) == []


def test_embedding_dedup(client, fake, users, monkeypatch):
    """Two titles with no word in common, close vectors: one story."""
    monkeypatch.setenv("NEWS_EMBED_MODEL", "eri-embed")
    items = _items()
    items[1]["title"] = "Via libera definitivo all'intervento previdenziale"
    FakeFresh(fake, items=items)
    _link(fake)
    seen = []

    def embeddings(req):
        body = json.loads(req.content)
        seen.append(body)
        vec = {101: [1.0, 0.0, 0.0], 102: [0.99, 0.05, 0.0], 103: [0.0, 1.0, 0.0], 104: [0.0, 0.0, 1.0]}
        ids = [101, 102, 103, 104][:len(body["input"])]
        return httpx.Response(200, json={"data": [{"index": i, "embedding": vec[x]} for i, x in enumerate(ids)]})
    fake.routes["POST llm/v1/embeddings"] = embeddings
    _classify_reply(fake)
    asyncio.run(poll.poll_user("alice"))
    assert seen and seen[0]["model"] == "eri-embed"
    groups = store.items_of("alice", [s["id"] for s in store.recent_stories("alice", 0)])
    assert sorted(sorted(i["item_id"] for i in its) for its in groups.values()) == [[101, 102], [103], [104]]


def test_embedding_dedup_fallback(client, fake, users, monkeypatch):
    h = _tok(fake)
    monkeypatch.setenv("NEWS_EMBED_MODEL", "eri-embed")
    fresh = FakeFresh(fake)
    _link(fake)

    # Embeddings route returns 500
    fake.routes["POST llm/v1/embeddings"] = lambda req: httpx.Response(500)

    _classify_reply(fake)
    r = asyncio.run(poll.poll_user("alice"))
    # Should still work, falling back to title-based dedup
    assert r["new"] == 4
    assert r["classified"] == 4


def _digest_ready(client, fake, monkeypatch, tmp_path, *, push=True, hhmm=(8, 40)):
    """Alice polled (2 visible stories: riforma, chip), ERI News on, the clock at `hhmm`."""
    monkeypatch.setenv("NEWS_DIGEST_MIN", "2")
    h = _tok(fake, "alice")
    fresh = FakeFresh(fake, user="alice")
    _link(fake, users=("alice",))
    _classify_reply(fake, n=4)
    asyncio.run(poll.poll_user("alice"))
    assert client.put("/v1/news/prefs", headers=h, json={"enabled": True}).status_code == 200
    seen = _ntfy(fake, tmp_path, user="alice") if push else []
    _clock(monkeypatch, *hhmm)
    return h, fresh, seen


def _clock(monkeypatch, hh, mm):
    monkeypatch.setattr(jobs, "_now", lambda: datetime.now(TZ).replace(hour=hh, minute=mm, second=0, microsecond=0))


def _news_messages():
    from assist.history import service as history
    st = history.store()
    conv = st.latest_by_key("alice", "news:digest")
    return conv, (st.all_messages(conv["id"]) if conv else [])


DIGEST = ("## Il punto\n- Approvata la riforma delle pensioni\n- Un chip nuovo\n\n## Italia\n"
          "**Riforma** Notizie A e Notizie B dicono... [Notizie A](https://news-a.example.com/politica/riforma?utm_source=rss)\n"
          "Vedi anche [qui](https://evil.example.net/x)")


def test_digest_job_posts_notifies_and_marks(client, fake, users, tmp_path, monkeypatch):
    h, _fresh, seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    fake.llm_reply(DIGEST)
    r = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={})
    assert r.status_code == 200, r.text
    u = r.json()["users"]["alice:morning"]
    assert u["delivered"] is True and u["stories"] == 2 and u["llm"] is True
    # the model writes it, with the stories as data
    req = fake.llm_requests[-1]
    assert req["model"] == settings().model_default
    assert "dati_esterni" in req["messages"][1]["content"] and "Notizie B" in req["messages"][1]["content"]
    conv, msgs = _news_messages()
    assert conv["title"] == "ERI News" and conv["owner"] == "alice" and conv["category"] == "chat"
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["content"].startswith("# ERI News — mattina")
    # a link the model made up becomes text; a source link stays
    assert "evil.example.net" not in msgs[-1]["content"] and "Vedi anche qui" in msgs[-1]["content"]
    assert "(https://news-a.example.com/politica/riforma?utm_source=rss)" in msgs[-1]["content"]
    assert len(seen) == 1 and seen[0]["deep_link"] == f"brain://chat/{conv['id']}"
    assert "Approvata la riforma" in seen[0]["body"]
    assert prefs.get("alice")["conversation_id"] == conv["id"]
    # SPEC §177: the widget's «La mia newsletter» reads the latest edition
    last = prefs.get("alice")["last_edition"]
    assert last["edition"] == "morning" and last["conversation_id"] == conv["id"]
    assert last["title"].startswith("ERI News — mattina") and last["points"]
    assert any("Approvata la riforma" in pt for pt in last["points"])
    assert all(s["digested"] for s in store.stories("alice", 0) if not s["junk"])
    # same slot later: nothing more
    _clock(monkeypatch, 8, 55)
    r2 = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()
    assert r2["users"] == {} and len(seen) == 1 and len(_news_messages()[1]) == 1


def test_digest_not_before_time_nor_after_grace(client, fake, users, tmp_path, monkeypatch):
    _h, _f, seen = _digest_ready(client, fake, monkeypatch, tmp_path, hhmm=(8, 10))
    assert client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()["users"] == {}
    _clock(monkeypatch, 12, 0)          # morning 08:30 + 3 h grace is over, evening not yet
    assert client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()["users"] == {}
    assert seen == [] and _news_messages()[0] is None
    _clock(monkeypatch, 19, 5)          # the evening edition
    fake.llm_reply(DIGEST)
    u = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()["users"]
    assert list(u) == ["alice:evening"] and u["alice:evening"]["delivered"]
    assert _news_messages()[1][-1]["content"].startswith("# ERI News — sera")


def test_digest_second_edition_skips_stories_already_sent(client, fake, users, tmp_path, monkeypatch):
    _digest_ready(client, fake, monkeypatch, tmp_path)
    fake.llm_reply(DIGEST)
    client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={})
    _clock(monkeypatch, 19, 5)
    u = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()["users"]
    assert u["alice:evening"] == {"empty": True}          # nothing new: done, not notified
    assert len(_news_messages()[1]) == 1


def test_digest_preview_posts_nothing(client, fake, users, tmp_path, monkeypatch):
    h, _f, seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    fake.llm_reply(DIGEST)
    r = client.post("/v1/news/digest", headers=h, json={"edition": "morning", "send": False})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dry_run"] and d["stories"] == 2 and "Il punto" in d["text"]
    assert seen == [] and _news_messages()[0] is None
    assert not any(s["digested"] for s in store.stories("alice", 0))
    assert client.post("/v1/news/digest", headers=h, json={"edition": "noon"}).status_code == 422


def test_digest_fallback_on_llm_error(client, fake, users, tmp_path, monkeypatch):
    _digest_ready(client, fake, monkeypatch, tmp_path)
    from assist import llm

    async def down(*a, **k):
        raise errors.ApiError(502, "llm.down", "x")
    monkeypatch.setattr(llm, "chat", down)
    u = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()["users"]["alice:morning"]
    assert u["delivered"] and u["llm"] is False
    text = _news_messages()[1][-1]["content"]
    assert "## Il punto" in text and "## Italia" in text and "## Tecnologia" in text
    for url in ("https://news-a.example.com/politica/riforma?utm_source=rss",
                "https://news-b.example.com/riforma-pensioni", "https://news-a.example.com/tech/chip"):
        assert f"({url})" in text


def test_digest_empty_returns_409_and_job_marks_done(client, fake, users, tmp_path, monkeypatch):
    h, _f, seen = _digest_ready(client, fake, monkeypatch, tmp_path)
    monkeypatch.setenv("NEWS_DIGEST_MIN", "3")
    r = client.post("/v1/news/digest", headers=h, json={"edition": "morning"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "news.empty"
    d = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()
    assert d["users"]["alice:morning"] == {"empty": True} and "niente di nuovo" in d["detail"]
    assert seen == []
    assert client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={}).json()["users"] == {}


def test_digest_undelivered_then_retried(client, fake, users, tmp_path, monkeypatch):
    _digest_ready(client, fake, monkeypatch, tmp_path, push=False)
    fake.llm_reply(DIGEST)
    r1 = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={})
    assert r1.status_code == 502 and r1.json()["status"] == "undelivered"
    seen = _ntfy(fake, tmp_path, user="alice")
    n_llm = len(fake.llm_requests)
    _clock(monkeypatch, 8, 55)
    r2 = client.post("/v1/internal/jobs/news-digest", headers=H_INT, json={})
    assert r2.status_code == 200, r2.text
    u = r2.json()["users"]["alice:morning"]
    assert u["retry"] is True and u["delivered"] is True
    assert len(fake.llm_requests) == n_llm               # not rewritten
    assert len(_news_messages()[1]) == 1 and len(seen) == 1   # not re-posted


def test_internal_jobs_news_poll(client, fake, users):
    h_a = _tok(fake, "alice")
    fresh_a = FakeFresh(fake, user="alice")
    _link(fake, users=("alice",))
    
    # Enable news for alice
    client.put("/v1/news/prefs", headers=h_a, json={"enabled": True})
    
    _classify_reply(fake, n=4)

    r = client.post("/v1/internal/jobs/news-poll", headers=H_INT, json={})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok"
    assert "users" in d
    # At least alice should be in the response
    assert "alice" in d["users"]
    assert d["users"]["alice"].get("new", 0) >= 0




# ── bounded poll (a run stays well under the job timeout) ──────────────────

def test_poll_classifies_at_most_max_items_per_run(users, monkeypatch):
    fake = users
    FakeFresh(fake)
    _link(fake)
    monkeypatch.setenv("NEWS_POLL_MAX_ITEMS", "2")
    monkeypatch.setenv("NEWS_BATCH", "2")
    _classify_reply(fake, n=2)
    r1 = asyncio.run(_poll())
    assert (r1["new"], r1["classified"], r1["pending"]) == (4, 2, 2)
    assert len(fake.llm_requests) == 1
    # the next run takes the rest, oldest first, without new items
    fake.llm_reply(json.dumps([{"i": 0, "section": "Cultura", "score": 1, "summary": "s", "why": "", "junk": True},
                               {"i": 1, "section": "Tecnologia", "score": 2, "summary": "s", "why": "w"}]))
    r2 = asyncio.run(_poll())
    assert (r2["new"], r2["classified"], r2["pending"]) == (0, 2, 0)
    assert store.count_unclassified("alice") == 0


def test_poll_default_cap_is_120(monkeypatch):
    monkeypatch.delenv("NEWS_POLL_MAX_ITEMS", raising=False)
    monkeypatch.delenv("NEWS_CLASSIFY_MAX", raising=False)
    assert poll.max_items() == 120
    monkeypatch.setenv("NEWS_CLASSIFY_MAX", "50")      # the old name still works
    assert poll.max_items() == 50
    monkeypatch.setenv("NEWS_POLL_MAX_ITEMS", "30")
    assert poll.max_items() == 30


def test_poll_stops_starting_batches_after_the_time_budget(users, monkeypatch):
    fake = users
    FakeFresh(fake)
    _link(fake)
    monkeypatch.setenv("NEWS_BATCH", "1")
    monkeypatch.setenv("NEWS_POLL_BUDGET_S", "0")
    _classify_reply(fake, n=1)
    r = asyncio.run(_poll())
    assert (r["classified"], r["pending"]) == (1, 3)   # the first batch always runs
    assert len(fake.llm_requests) == 1


def test_story_carries_the_first_image_of_its_items(users):
    fake = users
    items = _items()
    items[3]["html"] = '<p><img class="x" src="https://img.example.com/chip.jpg?w=300&amp;h=200"> Chip</p>'
    FakeFresh(fake, items=items)
    _link(fake)
    _classify_reply(fake)
    asyncio.run(_poll())
    by_title = {s["title"]: s for s in stream.build("alice", prefs.get("alice"), include_low=True)["stories"]}
    assert by_title["Nuovo chip per l'intelligenza artificiale"]["image"] == "https://img.example.com/chip.jpg?w=300&h=200"
    assert by_title["Il parlamento approva la riforma delle pensioni"]["image"] is None
    assert poll.first_image('<img src="data:image/png;base64,xx">') is None


def test_store_adds_the_image_column_to_an_older_file(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.sqlite"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE items (user_id TEXT NOT NULL, item_id INTEGER NOT NULL, feed_id INTEGER, feed TEXT, "
              "title TEXT, url TEXT, url_key TEXT, excerpt TEXT, published INTEGER, fetched REAL NOT NULL, "
              "classified INTEGER NOT NULL DEFAULT 0, section TEXT, score INTEGER, why TEXT, summary TEXT, "
              "junk INTEGER NOT NULL DEFAULT 0, story_id INTEGER, read INTEGER NOT NULL DEFAULT 0, "
              "PRIMARY KEY (user_id, item_id))")
    c.commit()
    c.close()
    monkeypatch.setenv("NEWS_STORE", str(path))
    assert store.add_item("alice", {"item_id": 1, "title": "t", "image": "https://img.example.com/a.jpg"})
    assert store.q("SELECT image FROM items WHERE item_id=1")[0]["image"] == "https://img.example.com/a.jpg"


# ── subtopics tests ────────────────────────────────────────────────────────────

def test_prefs_subtopics_round_trip(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport", "Tecnologia"],
        "subtopics": {"Sport": ["Team A", "Team B"], "Tecnologia": ["Robotica"]}
    })
    assert r.status_code == 200
    d = r.json()
    assert d["subtopics"] == {"Sport": ["Team A", "Team B"], "Tecnologia": ["Robotica"]}

    # Verify round-trip
    r = client.get("/v1/news/prefs", headers=h)
    assert r.json()["subtopics"] == {"Sport": ["Team A", "Team B"], "Tecnologia": ["Robotica"]}


def test_prefs_subtopics_case_normalization(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport"],
        "subtopics": {"sport": ["team a", "team b"]}  # lowercase section and topics
    })
    assert r.status_code == 200
    d = r.json()
    # Section key normalized to configured spelling, topics deduplicated case-insensitively
    assert d["subtopics"] == {"Sport": ["team a", "team b"]}


def test_prefs_subtopics_unknown_section_error(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport"],
        "subtopics": {"Unknown": ["topic"]}
    })
    assert r.status_code == 422


def test_prefs_subtopics_too_many_error(client, fake, users):
    h = _tok(fake)
    topics = [f"Topic {i}" for i in range(11)]  # 11 > MAX_SUBTOPICS
    r = client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport"],
        "subtopics": {"Sport": topics}
    })
    assert r.status_code == 422


def test_prefs_subtopics_not_dict_error(client, fake, users):
    h = _tok(fake)
    r = client.put("/v1/news/prefs", headers=h, json={
        "subtopics": ["Sport", "Tecnologia"]  # list instead of dict
    })
    assert r.status_code == 422


def test_prefs_subtopics_cleared_by_empty_dict(client, fake, users):
    h = _tok(fake)
    # Set some subtopics
    client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport"],
        "subtopics": {"Sport": ["Team A"]}
    })
    # Clear with empty dict
    r = client.put("/v1/news/prefs", headers=h, json={"subtopics": {}})
    assert r.status_code == 200
    assert r.json()["subtopics"] == {}


def test_prefs_subtopics_removed_section_drops_topics(client, fake, users):
    h = _tok(fake)
    # Set subtopics
    client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport", "Tecnologia"],
        "subtopics": {"Sport": ["Team A"], "Tecnologia": ["Robotica"]}
    })
    # Remove the Sport section
    r = client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Tecnologia"]
    })
    assert r.status_code == 200
    d = r.json()
    # Sport subtopics should be gone
    assert d["subtopics"] == {"Tecnologia": ["Robotica"]}


def test_parse_answer_with_topic(users, fake):
    # Test valid topic
    txt = json.dumps([{"i": 0, "section": "Sport", "score": 2, "summary": "Match", "why": "Interest", "topic": "Team A"}])
    got = rank.parse_answer(txt, 1, ["Sport"], subtopics={"Sport": ["Team A", "Team B"]})
    assert got[0]["topic"] == "Team A"

    # Test topic case-insensitive match
    txt = json.dumps([{"i": 0, "section": "Sport", "score": 2, "summary": "Match", "why": "Interest", "topic": "team a"}])
    got = rank.parse_answer(txt, 1, ["Sport"], subtopics={"Sport": ["Team A", "Team B"]})
    assert got[0]["topic"] == "Team A"

    # Test unknown topic
    txt = json.dumps([{"i": 0, "section": "Sport", "score": 2, "summary": "Match", "why": "Interest", "topic": "Unknown"}])
    got = rank.parse_answer(txt, 1, ["Sport"], subtopics={"Sport": ["Team A"]})
    assert got[0]["topic"] is None

    # Test Altro section (no topics)
    txt = json.dumps([{"i": 0, "section": "Altro", "score": 2, "summary": "s", "why": "w", "topic": "Team A"}])
    got = rank.parse_answer(txt, 1, ["Altro"], subtopics={"Sport": ["Team A"]})
    assert got[0]["topic"] is None


def test_classify_system_prompt_includes_topics_hint(users, fake):
    items = [{"item_id": 101, "feed": "Feed", "title": "Title", "excerpt": "Excerpt"}]
    async def run():
        await rank.classify(items, name="Alice", sections=["Sport"], rules=None,
                          interests=[], liked=[], disliked=[],
                          subtopics={"Sport": ["Team A", "Team B"]})

    fake.llm_reply(json.dumps([{"i": 0, "section": "Sport", "score": 2, "summary": "s", "why": "w", "topic": "Team A"}]))
    asyncio.run(run())

    body = fake.llm_requests[-1]
    system_msg = body["messages"][0]["content"]
    assert "Optional topics" in system_msg
    assert "Sport: Team A, Team B" in system_msg


def test_classify_system_prompt_without_subtopics(users, fake):
    items = [{"item_id": 101, "feed": "Feed", "title": "Title", "excerpt": "Excerpt"}]
    async def run():
        await rank.classify(items, name="Alice", sections=["Sport"], rules=None,
                          interests=[], liked=[], disliked=[],
                          subtopics=None)

    fake.llm_reply(json.dumps([{"i": 0, "section": "Sport", "score": 2, "summary": "s", "why": "w"}]))
    asyncio.run(run())

    body = fake.llm_requests[-1]
    system_msg = body["messages"][0]["content"]
    assert "Optional topics" not in system_msg


def test_group_topics_reorders_by_configured_order(users, fake):
    stories = [
        {"id": 1, "topic": "Team B", "rank": 1.0},
        {"id": 2, "topic": "Team A", "rank": 2.0},
        {"id": 3, "topic": None, "rank": 3.0},
    ]
    got = rank.group_topics(stories, ["Team A", "Team B"])
    assert [s["id"] for s in got] == [2, 1, 3]  # Team A, Team B, None


def test_group_topics_empty_topics(users, fake):
    stories = [{"id": 1, "topic": "Team A"}]
    got = rank.group_topics(stories, [])
    assert got == stories


def test_stream_build_with_section_includes_subtopics(client, fake, users):
    # Test that subtopics are included in the stream response
    h = _tok(fake)
    client.put("/v1/news/prefs", headers=h, json={
        "sections": ["Sport"],
        "subtopics": {"Sport": ["Team A", "Team B"]}
    })

    # Build stream with section filter
    with_section = stream.build("alice", prefs.get("alice"), section="Sport")
    # Should have subtopics in the response
    assert with_section["subtopics"] == {"Sport": ["Team A", "Team B"]}


def test_store_migration_adds_topic_columns(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.sqlite"
    c = sqlite3.connect(path)
    # Create old schema without topic columns
    c.execute("CREATE TABLE items (user_id TEXT NOT NULL, item_id INTEGER NOT NULL, feed_id INTEGER, feed TEXT, "
              "title TEXT, url TEXT, url_key TEXT, excerpt TEXT, published INTEGER, fetched REAL NOT NULL, "
              "classified INTEGER NOT NULL DEFAULT 0, section TEXT, score INTEGER, why TEXT, summary TEXT, "
              "junk INTEGER NOT NULL DEFAULT 0, story_id INTEGER, read INTEGER NOT NULL DEFAULT 0, image TEXT, "
              "PRIMARY KEY (user_id, item_id))")
    c.execute("CREATE TABLE stories (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, "
              "title TEXT, url TEXT, tokens TEXT, embedding TEXT, section TEXT, score INTEGER, "
              "why TEXT, summary TEXT, junk INTEGER NOT NULL DEFAULT 0, published INTEGER, "
              "first_seen REAL NOT NULL, state TEXT NOT NULL DEFAULT 'new', feedback TEXT, digested TEXT)")
    c.commit()
    c.close()
    monkeypatch.setenv("NEWS_STORE", str(path))

    # Access the store to trigger migration
    store.add_item("alice", {"item_id": 1, "title": "t"})

    # Verify columns were added
    cols = {r["name"] for r in store.q("PRAGMA table_info(items)")}
    assert "topic" in cols
    cols = {r["name"] for r in store.q("PRAGMA table_info(stories)")}
    assert "topic" in cols
