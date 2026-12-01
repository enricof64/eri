# SPDX-License-Identifier: AGPL-3.0-only
"""Ownership of live data served by mem0-api (multi-user audit 2026-10-11,
findings 8, 9, 13, 22, 26) — server.py imported for real, outside world faked.

The rules themselves are unit-tested in packages/brain_core/scopes/test_labels.py;
here: that the routes and layers APPLY them to the actual caller.
"""
from __future__ import annotations

import pytest

from conftest import CALLERS, FAKE_DB, patch_server, srv

DENY_STATUS = {"oidc-unknown": 403, "no-token": 401, "empty-scope": 401}


# ── /v1/ask knowledge layer: SiYuan blocks filtered by notebook owner ───────

class _Resp:
    def __init__(self, body):
        self._b = body
        self.status_code = 200
        self.headers = {}

    def json(self):
        return self._b

    def raise_for_status(self):
        pass


BLOCKS = [
    {"id": "b1", "rootID": "d1", "box": "nb-casa", "content": "spesa casa mutuo"},
    {"id": "b2", "rootID": "d2", "box": "nb-projects", "content": "spesa progetto privato alice"},
    {"id": "b3", "rootID": "d3", "box": "nb-helper", "content": "spesa nota agente"},
    {"id": "b4", "rootID": "d4", "box": "nb-nuovo", "content": "spesa taccuino non mappato"},
]


class _FakeAsyncClient:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def post(self, url, *a, **k):
        if "fullTextSearchBlock" in url:
            return _Resp({"data": {"blocks": BLOCKS}})
        return _Resp({"results": []})

    async def get(self, url, *a, **k):
        return _Resp({"results": [], "sources": []})


@pytest.fixture
def siyuan(monkeypatch):
    monkeypatch.setattr(srv.httpx, "AsyncClient", _FakeAsyncClient)
    patch_server(monkeypatch, "_siyuan_notebook_owner_map",
                        lambda: {"nb-casa": "family", "nb-helper": "helper"})
    patch_server(monkeypatch, "_kuzu", lambda *a, **k: None)
    patch_server(monkeypatch, "_assist_internal_token", lambda: "")


def _knowledge(client, caller, user):
    r = client.post("/v1/ask", headers=CALLERS[caller],
                    json={"query": "spesa", "user_id": user, "include_shared": True,
                          "limit": 30})
    assert r.status_code == 200, r.text[:300]
    return {it["id"]: it["user_id"] for it in r.json()["results"]
            if it.get("layer") == "knowledge"}


def test_member_sees_only_family_notebooks(client, siyuan):
    """Bob: the family notebook yes; Alice's Projects, the unmapped notebook
    and Helper's notebook no."""
    got = _knowledge(client, "oidc-bob", "bob")
    assert got == {"d1": "family"}


def test_owner_sees_his_notebooks_labelled_as_his(client, siyuan):
    got = _knowledge(client, "oidc-alice", "alice")
    assert got.get("d2") == "alice" and got.get("d4") == "alice"
    assert got.get("d1") == "family"


def test_knowledge_fails_closed_without_the_map(client, siyuan, monkeypatch):
    def boom():
        raise RuntimeError("db down")
    patch_server(monkeypatch, "_siyuan_notebook_owner_map", boom)
    assert _knowledge(client, "oidc-bob", "bob") == {}


# ── calendar: the shared scope borrows only allowlisted collections ─────────

@pytest.fixture
def nc_env(monkeypatch):
    patch_server(monkeypatch, "NC_URL", "http://nc.example")
    patch_server(monkeypatch, "NC_USER", "admin")
    patch_server(monkeypatch, "NC_PASS", "pw")
    patch_server(monkeypatch, "CALDAV_OWNER", "alice")


def test_family_has_no_calendar_without_allowlist(nc_env, monkeypatch):
    patch_server(monkeypatch, "CALDAV_FAMILY_CALENDARS", frozenset())
    assert srv._caldav_creds_for("family") == ("", "", "")
    assert srv._caldav_creds_for("alice") == ("http://nc.example", "admin", "pw")
    assert srv._cal_only("family") is None


def test_family_borrows_owner_calendar_restricted_to_allowlist(nc_env, monkeypatch):
    patch_server(monkeypatch, "CALDAV_FAMILY_CALENDARS", frozenset({"famiglia"}))
    assert srv._caldav_creds_for("family") == ("http://nc.example", "admin", "pw")
    assert srv._cal_only("family") == frozenset({"famiglia"})
    assert srv._cal_only("alice") is None
    # bob: her (absent) calendar, then family's borrowed, filtered
    patch_server(monkeypatch, "merge_scopes", lambda u: [u, "family"])
    assert srv._caldav_sources("bob") == [("family", ("http://nc.example", "admin", "pw"))]
    # alice: the same credentials dedupe onto him, unfiltered
    assert srv._caldav_sources("alice") == [("alice", ("http://nc.example", "admin", "pw"))]


# ── Wealthfolio: per-user instance and cookie ────────────────────────────────

def test_wealthfolio_target_per_user(monkeypatch):
    patch_server(monkeypatch, "WEALTHFOLIO_URL", "http://wf_alice:8088")
    patch_server(monkeypatch, "WEALTHFOLIO_OWNER", "alice")
    monkeypatch.setenv("WEALTHFOLIO_PASSWORD", "pw-env")
    cfg = {"bob": {"password": "pw-c"}}
    patch_server(monkeypatch, "service_config",
                        lambda u, s: cfg.get(u, {}) if s == "wealthfolio" else {})
    assert srv._wealthfolio_target("alice") == ("http://wf_alice:8088", "pw-env")
    assert srv._wealthfolio_target("bob") == ("", "")
    cfg["bob"]["url"] = "http://wf_bob:8088"
    assert srv._wealthfolio_target("bob") == ("http://wf_bob:8088", "pw-c")


def test_wealthfolio_cookie_is_cached_per_user(monkeypatch):
    import asyncio
    patch_server(monkeypatch, "_wf_auth", {})
    targets = {"alice": ("http://wf_e", "a"), "bob": ("http://wf_c", "b")}
    patch_server(monkeypatch, "_wealthfolio_target", lambda u: targets[u])
    logins = []

    class C:
        async def post(self, url, json=None):
            logins.append(url)

            class R:
                headers = {"set-cookie": f"wf_session={url.split('/')[2][-1]}; Path=/"}

                def raise_for_status(self):
                    pass
            return R()
    e = asyncio.run(srv._wealthfolio_cookie(C(), "alice"))
    c = asyncio.run(srv._wealthfolio_cookie(C(), "bob"))
    e2 = asyncio.run(srv._wealthfolio_cookie(C(), "alice"))
    assert e == e2 == "wf_session=e" and c == "wf_session=c"
    assert logins == ["http://wf_e/api/v1/auth/login", "http://wf_c/api/v1/auth/login"]


# ── distilled facts purge: service only, distilled rows only ─────────────────

@pytest.mark.parametrize("caller", list(CALLERS))
def test_purge_distilled_is_service_only(client, caller):
    body = {"user_id": "family", "source": "siyuan", "doc_id": "siyuan:d2"}
    r = client.post("/v1/internal/distilled/purge", json=body, headers=CALLERS[caller])
    if caller in DENY_STATUS:
        assert r.status_code == DENY_STATUS[caller]
    elif caller == "service-all":
        assert r.status_code == 200, r.text[:200]
        sql, params = [e for e in FAKE_DB.executed if "DELETE FROM mem0_memories" in e[0]][-1]
        assert "payload->>'distilled' = 'true'" in sql
        assert params == ("family", "siyuan", "siyuan:d2")
    else:
        assert r.status_code == 403, (caller, r.status_code)
        assert not [e for e in FAKE_DB.executed if "DELETE FROM mem0_memories" in e[0]]


# ── SPEC §121: the partial-result notice of /v1/ask ─────────────────────────

@pytest.mark.parametrize("query,kind", [
    ("quante fatture di acme ho?", "count"),
    ("quanto ho speso in carburante a marzo", "money"),
    ("elencami tutti i contratti", "all"),
    ("trova il contratto con acme", None),
])
def test_ask_notice_on_counts_and_totals(client, siyuan, query, kind):
    r = client.post("/v1/ask", headers=CALLERS["oidc-alice"],
                    json={"query": query, "user_id": "alice", "limit": 12})
    assert r.status_code == 200, r.text[:300]
    notice = r.json().get("notice")
    if kind is None:
        assert notice is None
    else:
        assert notice["kind"] == kind and notice["partial"] is True and notice["text"]
