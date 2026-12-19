# SPDX-License-Identifier: MPL-2.0
"""«From core to full» (SPEC §245): the list of features and what each lacks."""
import pytest

from assist import features
from assist.tasks import registry
from assist.features import Facts, MISSING, PARTIAL, READY, UNKNOWN
from conftest import bearer

A = bearer("sbmcp_alice")


def by_id(f):
    return {r["id"]: r for r in features.rows(f)}


def test_a_bare_core_gives_chat_and_memory_and_names_what_the_rest_needs():
    r = by_id(Facts(flags={"weather": True}))
    for k in ("chat", "memories", "mcp", "weather"):
        assert r[k]["state"] == READY and r[k]["action"] is None and r[k]["needs"] == ""
    assert r["documents"]["state"] == PARTIAL
    # each missing row carries exactly one enabling action
    assert r["web_search"] == {"id": "web_search", "state": MISSING, "needs": "search_service", "full": True,
                               "action": {"kind": "profile", "profile": "search",
                                          "env": {"SEARXNG_URL": "http://searxng:8080"}}}
    assert r["calendar"]["action"] == {"kind": "profile", "profile": "calendar", "env": {}}
    assert r["tasks"]["state"] == MISSING and r["tasks"]["full"] is True
    assert r["files"]["action"] == {"kind": "settings", "section": "collegamenti", "focus": "nextcloud"}
    assert r["voice"]["state"] == UNKNOWN and r["rerank"]["state"] == UNKNOWN


def test_without_nextcloud_the_calendar_comes_from_the_bundled_server():
    r = by_id(Facts(connected=frozenset({"caldav"}), task_backend="caldav"))
    assert r["calendar"]["state"] == READY and r["tasks"]["state"] == READY
    assert r["files"]["state"] == MISSING                      # files are still Nextcloud-only
    assert r["notes"]["state"] == MISSING                      # ... and notes only when the store is known


def test_nextcloud_unlocks_files_notes_and_calendar():
    r = by_id(Facts(connected=frozenset({"nextcloud"}), task_backend="caldav"))
    assert all(r[k]["state"] == READY for k in ("files", "notes", "calendar", "tasks"))


def test_an_ingest_status_row_alone_is_not_proof():
    # eri-brain-ingest writes a «complete» row for every source, also a skipped one
    r = by_id(Facts(maybe=frozenset({"caldav", "nextcloud", "paperless"})))
    assert r["calendar"]["state"] == UNKNOWN and r["files"]["state"] == UNKNOWN
    assert r["scans"]["state"] == UNKNOWN and r["photos"]["state"] == MISSING
    assert r["calendar"]["action"] is not None          # still says what to do
    # with real proof the row is ready
    assert by_id(Facts(connected=frozenset({"caldav"}), maybe=frozenset({"caldav"})))["calendar"]["state"] == READY


def test_tool_servers_and_flags():
    r = by_id(Facts(tools=frozenset({"chef"}), flags={"searxng": True, "home": True, "oidc": True,
                                                       "whatsapp": True, "code": True}))
    assert r["chef"]["state"] == READY and r["finance"]["state"] == MISSING
    for k in ("web_search", "home", "login", "whatsapp", "code"):
        assert r[k]["state"] == READY


def test_summary_counts_and_what_full_would_add():
    items = features.rows(Facts(flags={"weather": True}))
    s = features.summary(items)
    assert s["total"] == len(items) == sum(s[k] for k in (READY, PARTIAL, MISSING, UNKNOWN))
    assert s["full_would_add"] == 4          # web search, tasks, calendar, convert
    full = features.summary(features.rows(Facts(connected=frozenset({"caldav"}), task_backend="caldav",
                                                flags={"searxng": True, "convert": True})))
    assert full["full_would_add"] == 0
    assert set(features.FULL_PROFILES) == {"search", "calendar", "convert"}


def test_ids_are_unique_and_every_missing_row_has_an_action():
    items = features.rows(Facts())
    assert len({r["id"] for r in items}) == len(items)
    for r in items:
        if r["state"] != READY:
            assert r["action"] and r["needs"], r["id"]


def test_route_needs_auth_and_returns_the_list(client, fake, monkeypatch):
    assert client.get("/v1/app/features").status_code == 401
    fake.add_token("sbmcp_alice", "alice", ["alice"])

    async def gather(p):
        return Facts(connected=frozenset({"caldav"}), task_backend="caldav", flags={"searxng": True})
    monkeypatch.setattr(features, "gather", gather)
    d = client.get("/v1/app/features", headers=A).json()
    assert d["user_id"] == "alice" and d["full_profiles"] == ["search", "calendar", "convert"]
    ids = {r["id"]: r["state"] for r in d["rows"]}
    assert ids["calendar"] == READY and ids["web_search"] == READY
    assert d["summary"]["total"] == len(d["rows"])
    assert "http" not in str([r["needs"] for r in d["rows"]])      # no URL or host leaks as a «need»


def test_gather_survives_a_dead_registry(fake, monkeypatch):
    from assist.auth import Principal
    import asyncio
    p = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice", display_name="A")
    monkeypatch.setenv("SEARXNG_URL", "")
    from assist import config
    config.reset()
    f = asyncio.run(features.gather(p))
    assert isinstance(f, Facts) and f.flags["searxng"] is False
    assert f.task_backend in ("", *registry.slugs())


def test_notes_are_ready_on_the_internal_store_without_nextcloud():
    r = by_id(Facts(flags={"notes_internal": True}))
    assert r["notes"]["state"] == READY and r["files"]["state"] == MISSING


def test_gather_reads_the_notes_backend(fake, monkeypatch):
    import asyncio
    from assist import notes_backend
    from assist.auth import Principal
    p = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice", display_name="A")

    async def internal(uid, fresh=False):
        return {"backend": "internal", "personal": True}

    async def nextcloud(uid, fresh=False):
        return {"backend": "nextcloud", "personal": True}

    async def none(uid, fresh=False):
        return None
    for fn, want in ((internal, True), (nextcloud, False), (none, False)):
        monkeypatch.setattr(notes_backend, "choice", fn)
        assert asyncio.run(features.gather(p)).flags["notes_internal"] is want


def test_a_generic_webdav_server_unlocks_files_without_nextcloud():
    r = by_id(Facts(connected=frozenset({"webdav"})))
    assert r["files"]["state"] == READY and r["notes"]["state"] != READY


def test_a_plain_server_folder_only_feeds_the_index():
    r = by_id(Facts(connected=frozenset({"local_folder"})))
    assert r["files"]["state"] == PARTIAL
