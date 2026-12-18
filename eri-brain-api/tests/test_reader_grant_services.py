# SPDX-License-Identifier: MPL-2.0
"""A `reader` grant opens memories and documents, never somebody's live personal services.

External audit of «Vertical 1», finding C3: bob holds a `reader` grant on alice. The grant is
in his actor's READ scope, and every route that checked only the read scope (the owner's
knowledge/wiki, the CRM, the agenda, finance, health, GPS, the `/v1/ask` live layers) served
alice's private Monica, CalDAV, Wealthfolio, Open-Wearables and Dawarich to him, WRITES included.

Rule (identity._guard_service, the one the task store already follows): the person, the groups
they belong to, the agents they own, administrators and service credentials: `Actor.can_write`.

Also here: H2 (`_guard_memory` failing open on a row without owner), C4 (SSRF on connector URLs),
the Dawarich token leak of `user_id=family`, the Open-Wearables id of the owner and the work-space
header of the RAG call of /v1/ask.
"""
from __future__ import annotations

import asyncio
import types

import httpx
import pytest

from conftest import CALLERS, FAKE_DB, T_SERVICE, bearer, srv
from brain_api import ask, calendar as cal, connector_guard as cg, crm, feeds

READERS = ["oidc-bob", "bob-token"]          # the same person, two kinds of credential
OWNERS = ["oidc-alice", "alice-token", "service-all", "admin-token"]


@pytest.fixture(autouse=True)
def bob_reads_alice():
    srv._REG_CACHE["grants"] = list(srv._REG_CACHE["grants"]) + [("bob", "alice", "reader", "t")]
    srv._scope_resolver.invalidate()


# ── the premise: the grant does open the data ───────────────────────────────────────────
@pytest.mark.parametrize("caller", READERS)
def test_reader_still_reads_the_grantors_memories(client, caller):
    srv.memory.seed("mem-alice", "alice", "a fact of alice")
    assert client.get("/v1/memories/?user_id=alice", headers=CALLERS[caller]).status_code == 200
    assert client.get("/v1/memories/mem-alice", headers=CALLERS[caller]).status_code == 200
    # ... and reading is all it does
    assert client.delete("/v1/memories/mem-alice", headers=CALLERS[caller]).status_code == 403


# ── C3(a): the owner's integrations (knowledge, projects, transformations) ─────────────────
OWNER_ROUTES = [("GET", "/v1/knowledge/tree", None), ("POST", "/v1/knowledge/search", {"query": "x"}),
                ("POST", "/v1/knowledge/note", {"path": "/x", "markdown": "y"}),
                ("GET", "/v1/projects/", None), ("POST", "/v1/projects/", {"slug": "x", "name": "x"}),
                ("GET", "/v1/transformations/", None), ("GET", "/v1/siyuan/notebooks", None),
                ("GET", "/v1/siyuan/status", None)]


@pytest.mark.parametrize("caller", READERS)
@pytest.mark.parametrize("method,path,body", OWNER_ROUTES, ids=[f"{m} {p}" for m, p, _ in OWNER_ROUTES])
def test_reader_cannot_use_the_owners_integrations(client, caller, method, path, body):
    r = client.request(method, path, json=body, headers=CALLERS[caller])
    assert r.status_code == 403 and r.headers.get("x-error-code") == "auth.owner_only", r.text[:200]


@pytest.mark.parametrize("caller", OWNERS)
def test_owner_still_uses_the_owners_integrations(client, caller):
    r = client.get("/v1/knowledge/tree", headers=CALLERS[caller])
    assert r.status_code not in (401, 403), r.text[:200]


# ── C3(b): the CRM, every route ─────────────────────────────────────────────────────────────
class _Resp:
    status_code = 200

    def __init__(self, data=None):
        self._d = data if data is not None else {"data": [], "meta": {"last_page": 1, "total": 0}}
        self.headers = {}

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


class _Monica:
    calls: list = []

    def __init__(self, *a, **k): ...
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    async def _any(self, method, url, **kw):
        _Monica.calls.append((method, url, kw))
        return _Resp()

    async def get(self, url, **kw): return await self._any("GET", url, **kw)
    async def post(self, url, **kw): return await self._any("POST", url, **kw)
    async def put(self, url, **kw): return await self._any("PUT", url, **kw)
    async def delete(self, url, **kw): return await self._any("DELETE", url, **kw)


@pytest.fixture
def monica(monkeypatch):
    _Monica.calls = []
    monkeypatch.setattr(crm.httpx, "AsyncClient", _Monica)
    monkeypatch.setattr(crm, "_monica_token_for", lambda u: "tok")
    return _Monica


CRM_WRITES = [
    ("POST", "/v1/crm/notes", {"contact_id": 1, "body": "x", "user_id": "alice"}),
    ("PATCH", "/v1/crm/notes/3", {"text": "x", "user_id": "alice"}),
    ("DELETE", "/v1/crm/notes/3?user_id=alice", None),
    ("POST", "/v1/crm/activities", {"contact_id": 1, "summary": "x", "user_id": "alice"}),
    ("DELETE", "/v1/crm/activities/3?user_id=alice", None),
    ("POST", "/v1/crm/reminders", {"contact_id": 1, "title": "t", "initial_date": "2026-12-01", "user_id": "alice"}),
    ("POST", "/v1/crm/contacts", {"first_name": "x", "user_id": "alice"}),
    ("PATCH", "/v1/crm/contacts/5", {"first_name": "x", "user_id": "alice"}),
    ("POST", "/v1/crm/contacts/5/birthday-notify", {"enabled": True, "user_id": "alice"}),
]
CRM_READS = [("GET", "/v1/crm/contacts?user_id=alice", None),
             ("GET", "/v1/crm/contacts/5?user_id=alice", None),
             ("GET", "/v1/crm/phone-index?user_id=alice", None),
             ("GET", "/v1/crm/birthdays-today?user_id=alice", None),
             ("GET", "/v1/crm/reminders?user_id=alice", None)]
CRM_ALL = CRM_WRITES + CRM_READS


@pytest.mark.parametrize("caller", READERS)
@pytest.mark.parametrize("method,path,body", CRM_ALL, ids=[f"{m} {p.split('?')[0]}" for m, p, _ in CRM_ALL])
def test_reader_cannot_touch_the_grantors_crm(client, monica, caller, method, path, body):
    r = client.request(method, path, json=body, headers=CALLERS[caller])
    assert r.status_code == 403, (r.status_code, r.text[:200])
    assert r.headers.get("x-error-code") == "scope.services_not_shared"
    assert not monica.calls, "Monica was reached on behalf of a reader"


@pytest.mark.parametrize("caller", ["oidc-alice", "alice-token", "service-all", "admin-token"])
@pytest.mark.parametrize("method,path,body", CRM_ALL, ids=[f"{m} {p.split('?')[0]}" for m, p, _ in CRM_ALL])
def test_owner_admin_and_service_still_use_the_crm(client, monica, caller, method, path, body):
    r = client.request(method, path, json=body, headers=CALLERS[caller])
    assert r.status_code != 403, (r.status_code, r.text[:200])


def test_a_person_without_user_id_gets_their_own_crm(client, monica, monkeypatch):
    """(iii) an omitted user_id is the caller's, not an empty profile (was a 422/503)."""
    seen = []
    monkeypatch.setattr(crm, "_monica_token_for", lambda u: seen.append(u) or "tok")
    assert client.get("/v1/crm/contacts?limit=1", headers=CALLERS["oidc-bob"]).status_code == 200
    assert seen and set(seen) == {"bob"}


def test_crm_search_query_is_a_parameter_not_a_url_fragment(client, monica):
    client.get("/v1/crm/contacts?query=a%26limit%3D1%23x&user_id=alice", headers=CALLERS["oidc-alice"])
    method, url, kw = monica.calls[0]
    assert "?" not in url and kw["params"]["query"] == "a&limit=1#x"


# ── C3(c): the agenda ───────────────────────────────────────────────────────────────────────
class _Cal:
    def __init__(self, name):
        self.name, self.saved = name, []

    def save_event(self, **kw):
        self.saved.append(kw)
        raise RuntimeError("stop after the write was attempted")


@pytest.fixture
def agendas(monkeypatch):
    made = {}

    def creds(u):
        return ("https://nc.example.test", u, "pw") if u in ("alice", "bob", "family") else ("", "", "")

    def calendars(c, only=None):
        return [made.setdefault(c[1], _Cal(f"cal-{c[1]}"))]
    monkeypatch.setattr(cal, "_caldav_creds_for", creds)
    monkeypatch.setattr(cal, "_caldav_calendars", calendars)
    monkeypatch.setattr(cal, "_cal_only", lambda owner: None)
    return made


EVENT = {"summary": "x", "start": "2026-12-05T10:00"}


@pytest.mark.parametrize("caller", READERS)
def test_reader_cannot_write_the_grantors_agenda(client, agendas, caller):
    for r in (client.post("/v1/calendar/events", json={**EVENT, "user_id": "alice"}, headers=CALLERS[caller]),
              client.patch("/v1/calendar/events/abc", json={"summary": "y", "user_id": "alice"}, headers=CALLERS[caller]),
              client.delete("/v1/calendar/events/abc?user_id=alice", headers=CALLERS[caller]),
              client.get("/v1/calendar/events?user_id=alice", headers=CALLERS[caller]),
              client.get("/v1/calendar/calendars?user_id=alice", headers=CALLERS[caller])):
        assert r.status_code == 403, (r.request.method, r.request.url.path, r.status_code)
    assert not agendas, "alice's CalDAV was reached on behalf of a reader"


@pytest.mark.parametrize("caller", READERS)
def test_a_readers_own_agenda_never_folds_in_the_grantors(client, agendas, caller):
    """Asking for HIS OWN agenda must not merge the readable scopes: only his own and family's."""
    r = client.post("/v1/calendar/events", json={**EVENT, "user_id": "bob"}, headers=CALLERS[caller])
    assert r.status_code in (200, 502), r.text[:200]            # 502 = our fake refused to save
    assert set(agendas) == {"bob"}, f"reached {set(agendas)}"
    assert agendas["bob"].saved


def test_owner_writes_their_agenda(client, agendas):
    r = client.post("/v1/calendar/events", json={**EVENT, "user_id": "alice"}, headers=CALLERS["oidc-alice"])
    assert r.status_code in (200, 502) and agendas["alice"].saved


# ── C3(d): finance, health, location ─────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def legacy_feeds_on(monkeypatch):
    """These tests cover the legacy finance and health routes, which are served only with the switch on
    (see test_legacy_feeds.py for the switch itself)."""
    monkeypatch.setenv("ERI_LEGACY_FEEDS", "on")


@pytest.fixture
def feeds_ready(monkeypatch):
    seen = []

    class Boom:
        def __init__(self, *a, **k): seen.append("client")
    monkeypatch.setattr(feeds, "_wealthfolio_password_for", lambda u: "pw")
    monkeypatch.setattr(feeds, "_wealthfolio_url_for", lambda u: "http://wf.example.test")
    monkeypatch.setattr(feeds, "_wearables_conf", lambda u: ("http://ow.example.test", "tok", "uid1"))
    monkeypatch.setattr(feeds, "_dawarich_token", lambda u: "dtok")
    monkeypatch.setattr(feeds, "_dawarich_all_tokens", lambda: {"alice": "a", "bob": "b", "helper": "h"})
    monkeypatch.setattr(cg, "client", lambda *a, **k: (seen.append("client"), Boom())[1])
    monkeypatch.setattr(feeds.httpx, "AsyncClient", Boom)
    return seen


FEEDS = ["/v1/finance/overview", "/v1/health/wearables", "/v1/location/current", "/v1/location/points"]


@pytest.mark.parametrize("caller", READERS)
@pytest.mark.parametrize("path", FEEDS)
def test_reader_cannot_read_the_grantors_live_feeds(client, feeds_ready, caller, path):
    r = client.get(path + "?user_id=alice", headers=CALLERS[caller])
    assert r.status_code == 403 and r.headers.get("x-error-code") == "scope.services_not_shared", r.text[:200]
    assert not feeds_ready, "an upstream client was built on behalf of a reader"


@pytest.mark.parametrize("path", FEEDS)
def test_owner_reaches_their_feeds(client, feeds_ready, path):
    r = client.get(path + "?user_id=alice", headers=CALLERS["oidc-alice"])
    assert r.status_code != 403, r.text[:200]
    assert feeds_ready                                          # got as far as the upstream


@pytest.mark.parametrize("caller", READERS)
def test_ask_leaves_the_live_layers_out_for_a_reader(client, monkeypatch, caller):
    launched = []

    async def spy(name, *a, **k):
        launched.append(name)
    monkeypatch.setattr(ask, "_monica_token_for", lambda u: "tok")
    monkeypatch.setattr(ask, "_wealthfolio_password_for", lambda u: "pw")
    monkeypatch.setattr(ask, "_collect_crm", lambda *a: spy("crm"))
    monkeypatch.setattr(ask, "_collect_finance", lambda *a: spy("finance"))
    monkeypatch.setattr(ask, "_collect_rag", lambda *a: spy("rag"))
    monkeypatch.setattr(ask, "_caldav_creds_for", lambda u: ("https://nc.example.test", u, "pw"))
    monkeypatch.setattr(ask, "calendar_window", lambda q: types.SimpleNamespace(
        start=ask.datetime(2026, 12, 1), end=ask.datetime(2026, 12, 2), label="x", explicit=False, retrospective=False))
    async def cal_spy(win, raw, owner, creds, w): launched.append(f"calendar:{owner}")
    monkeypatch.setattr(ask, "_collect_calendar", cal_spy)
    r = client.post("/v1/ask", json={"query": "patrimonio conti domani", "user_id": "alice", "include_shared": False},
                    headers=CALLERS[caller])
    assert r.status_code == 200, r.text[:200]
    assert "rag" in launched                                    # the documents of a readable scope stay
    assert not {"crm", "finance"} & set(launched) and not [x for x in launched if x.startswith("calendar")]


def test_ask_keeps_the_live_layers_for_the_owner(client, monkeypatch):
    launched = []

    async def spy(name, *a, **k):
        launched.append(name)
    monkeypatch.setattr(ask, "_monica_token_for", lambda u: "tok")
    monkeypatch.setattr(ask, "_wealthfolio_password_for", lambda u: "pw")
    monkeypatch.setattr(ask, "_collect_crm", lambda *a: spy("crm"))
    monkeypatch.setattr(ask, "_collect_finance", lambda *a: spy("finance"))
    monkeypatch.setattr(ask, "_collect_rag", lambda *a: spy("rag"))
    client.post("/v1/ask", json={"query": "patrimonio", "user_id": "alice", "include_shared": False},
                headers=CALLERS["oidc-alice"])
    assert {"crm", "finance", "rag"} <= set(launched)


# bonus leak: user_id=family listed and used the GPS token of everybody
def test_family_location_uses_only_the_members_tokens(client, feeds_ready, monkeypatch):
    fetched = []

    async def fake_fetch(c, token, start, end):
        fetched.append(token)
        return []
    monkeypatch.setattr(feeds, "_fetch_dawarich_points", fake_fetch)
    monkeypatch.setattr(feeds.httpx, "AsyncClient", lambda **k: _Monica())
    r = client.get("/v1/location/points?user_id=family", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200, r.text[:200]
    assert sorted(fetched) == ["a", "b"]                        # `helper` is not in the family
    assert r.json()["users"] == ["alice", "bob"]


# (iv) the owner's Open-Wearables id is the owner's
def test_wearables_env_id_goes_to_the_owner_only(monkeypatch):
    monkeypatch.setenv("WEARABLES_USER_ID", "owner-id")
    monkeypatch.setattr(feeds, "service_config", lambda u, s: {"token": "t"})
    assert feeds._wearables_conf(feeds.WEARABLES_OWNER)[2] == "owner-id"
    assert feeds._wearables_conf("bob")[2] == ""
    monkeypatch.setattr(feeds, "service_config", lambda u, s: {"token": "t", "user_id": "bobs"})
    assert feeds._wearables_conf("bob")[2] == "bobs"


def test_wearables_id_is_a_single_path_segment(client, monkeypatch):
    got = []

    class C:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            got.append(url)
            return _Resp({"data": []})
    monkeypatch.setattr(feeds, "_wearables_conf", lambda u: ("http://ow.example.test", "tok", "../../admin?x=1"))
    monkeypatch.setattr(cg, "client", lambda *a, **k: C())
    assert client.get("/v1/health/wearables?user_id=alice", headers=CALLERS["oidc-alice"]).status_code == 200
    assert got == ["http://ow.example.test/api/v1/users/..%2F..%2Fadmin%3Fx%3D1/health-scores"]


# ── (i) work space: the RAG call names the space ─────────────────────────────────────────
def test_ask_documents_name_the_work_space(monkeypatch):
    sent = {}

    class C:
        def __init__(self, **k): sent["headers"] = k.get("headers")
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, **kw): return _Resp({"results": []})
    monkeypatch.setattr(ask.httpx, "AsyncClient", C)
    monkeypatch.setattr(ask, "_actor", lambda: types.SimpleNamespace(space=types.SimpleNamespace(id="ws_01ABC")))
    asyncio.run(ask._collect_rag("q", {"document": []}, ["w-abc"], "bob"))
    assert sent["headers"]["X-Brain-Space"] == "ws_01ABC"
    monkeypatch.setattr(ask, "_actor", lambda: types.SimpleNamespace(space=None))
    asyncio.run(ask._collect_rag("q", {"document": []}, ["bob"], "bob"))
    assert "X-Brain-Space" not in sent["headers"]


# ── H2: a memory without owner / missing ───────────────────────────────────────────────
@pytest.mark.parametrize("caller", ["oidc-bob", "bob-token", "oidc-alice"])
@pytest.mark.parametrize("method,body", [("PATCH", {"memory": "x"}), ("DELETE", None)])
def test_unknown_memory_is_404_not_a_silent_success(client, caller, method, body):
    r = client.request(method, "/v1/memories/does-not-exist", json=body, headers=CALLERS[caller])
    assert r.status_code == 404, r.text[:200]
    assert not [c for c in srv.memory.calls if c[0] in ("update", "delete")]


def test_a_row_without_owner_fails_closed():
    from brain_api.identity import _guard_memory
    from fastapi import HTTPException
    member = types.SimpleNamespace(is_admin=False, unrestricted=False, space=None)
    for mem in ({}, {"id": "m", "memory": "x"}, {"id": "m", "user_id": "", "metadata": {}}):
        with pytest.raises(HTTPException) as e:
            _guard_memory(member, mem, write=True)
        assert e.value.status_code == 403
    _guard_memory(types.SimpleNamespace(is_admin=True, unrestricted=False, space=None), {"id": "m"}, write=True)


# ── C4: SSRF on the URLs people save ─────────────────────────────────────────────────────
@pytest.fixture
def netguard_on(monkeypatch):
    from brain_core import netguard
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    for k in ("OUTBOUND_ALLOWED_NETWORKS", "OUTBOUND_ALLOWED_HOSTS", "MCP_ALLOWED_NETWORKS", "MCP_ALLOWED_HOSTS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: {
        "public.example.test": ["93.184.216.34"], "rebind.example.test": ["10.1.2.3"]}.get(host, []))
    reached = []

    async def fake(self, request):
        reached.append(request)
        return httpx.Response(200, json={"message": "API running."})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    return reached


def _ha(client, caller, user, url):
    srv._REG_CACHE["services"] = {(user, "home_assistant"): {"url": url, "token": "secret"}}
    return client.post(f"/v1/users/{user}/services/home_assistant/test", headers=CALLERS[caller])


@pytest.mark.parametrize("url", ["http://169.254.169.254", "http://brain-assist:8000", "http://127.0.0.1:8083",
                                 "http://192.0.2.11:9292", "http://rebind.example.test", "http://nowhere.example.test",
                                 "http://[::1]/", "ftp://public.example.test"])
def test_a_member_cannot_aim_the_test_button_at_internal_services(client, netguard_on, url):
    r = _ha(client, "oidc-bob", "bob", url)
    assert r.status_code == 200 and r.json() == {"ok": False, "status": None, "reason": "blocked"} \
        or r.json().get("reason") in ("bad_url",), r.text
    assert not netguard_on, "a request left for an internal address"
    assert "10.1.2.3" not in r.text and "private" not in r.text      # no resolver / address text


def test_a_public_url_is_pinned_to_the_vetted_address(client, netguard_on):
    r = _ha(client, "oidc-bob", "bob", "https://public.example.test/x")
    assert r.json()["ok"] is True
    (req,) = netguard_on
    assert req.url.host == "93.184.216.34" and req.headers["host"] == "public.example.test"
    assert req.extensions.get("sni_hostname") == "public.example.test"


def test_the_administrators_own_lan_url_is_not_vetted(client, netguard_on):
    """No operator action for the owner's instance: Wealthfolio, Monica, Open-Wearables stay as they are."""
    r = _ha(client, "oidc-alice", "alice", "http://192.0.2.11:8123")
    assert r.json()["ok"] is True and netguard_on


def test_a_lan_host_can_be_allowlisted_for_members(client, netguard_on, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOWED_NETWORKS", "10.0.0.0/8")
    assert _ha(client, "oidc-bob", "bob", "http://rebind.example.test").json()["ok"] is True
    assert _ha(client, "oidc-bob", "bob", "http://169.254.169.254").json()["reason"] == "blocked"   # metadata, always


def test_feeds_refuse_a_members_internal_address(client, netguard_on):
    srv._REG_CACHE["services"] = {("bob", "wearables"): {"url": "http://169.254.169.254", "token": "t", "user_id": "u"}}
    r = client.get("/v1/health/wearables", headers=CALLERS["oidc-bob"])
    assert r.status_code == 403 and r.headers.get("x-error-code") == "connector.url_blocked"
    assert not netguard_on


def test_upstream_errors_are_not_reflected(client, netguard_on, monkeypatch):
    async def boom(self, request):
        raise httpx.ConnectError("internal-host.lan:9999 refused, secret-detail")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    srv._REG_CACHE["services"] = {("bob", "wearables"): {"url": "https://public.example.test", "token": "t", "user_id": "u"}}
    r = client.get("/v1/health/wearables", headers=CALLERS["oidc-bob"])
    assert r.status_code == 502 and "secret-detail" not in r.text and "internal-host" not in r.text


def test_the_owners_own_wearables_url_is_reached_through_the_real_guard(client, netguard_on):
    """Regression for the review: the administrator's registry URL on the LAN must not need an allowlist."""
    srv._REG_CACHE["services"] = {("alice", "wearables"): {"url": "http://192.0.2.50:8000", "token": "t", "user_id": "u1"}}
    r = client.get("/v1/health/wearables", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200, r.text[:200]
    assert netguard_on and netguard_on[0].url.host == "192.0.2.50"


def test_a_members_env_fallback_url_is_trusted_but_their_own_is_not(client, netguard_on, monkeypatch):
    monkeypatch.setattr(feeds, "WEARABLES_URL", "http://192.0.2.60:8000")
    srv._REG_CACHE["services"] = {("bob", "wearables"): {"token": "t", "user_id": "u2"}}
    assert client.get("/v1/health/wearables", headers=CALLERS["oidc-bob"]).status_code == 200
    srv._REG_CACHE["services"] = {("bob", "wearables"): {"url": "http://192.0.2.60:8000", "token": "t", "user_id": "u2"}}
    assert client.get("/v1/health/wearables", headers=CALLERS["oidc-bob"]).status_code == 403


# the aggregates: the live sections of /v1/today are gated like the routes behind them
@pytest.mark.parametrize("caller", READERS)
def test_today_does_not_reach_the_grantors_agenda_or_tasks(client, agendas, caller):
    r = client.get("/v1/today?user_id=alice", headers=CALLERS[caller])
    assert r.status_code in (200, 403), r.status_code
    assert "alice" not in agendas, "alice's CalDAV was reached on behalf of a reader"
