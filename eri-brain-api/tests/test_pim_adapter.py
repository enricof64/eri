# SPDX-License-Identifier: MPL-2.0
"""/v1/crm and /v1/calendar as thin adapters to eri-pim (CRM_BACKEND=pim, CALENDAR_BACKEND=pim).

The 59 golden steps of shared/pim-golden are replayed through the REAL route functions with both flags on, and a stand-in
for eri-pim that answers each step with its expected.json answer (the Rust service is held to the same file over real HTTP by
`rust/bins/eri-pim/tests/golden_*.rs`; this is the other half of the chain). What is checked here:

* the answer the consumer reads is the expected one, byte for byte: body, status, `X-Error-Code`;
* every request carries a good signed actor (`brain_core.auth.actorsig`), for the right person, and nothing else;
* the request is the one the route should make (method, path, the fields the case sent);
* nothing is written to the external service (the fake of it is not even installed: any call would fail the step);
* the flag off (the default) leaves the old behaviour, and a service that is down says so instead of falling back.
"""
import importlib.util
import json
import time
import types
import urllib.parse
from pathlib import Path

import httpx
import pytest

import conftest  # noqa: F401  (puts the service on sys.path)
from brain_core.auth import actorsig
from brain_core.auth.actor import Actor

GOLDEN = Path(__file__).resolve().parents[2] / "shared" / "pim-golden"
SECRET = "adapter-test-secret-adapter-test-0123456789"
REAL_ASYNC, REAL_SYNC = httpx.AsyncClient, httpx.Client


def _gen():
    spec = importlib.util.spec_from_file_location("pim_golden_gen_adapter", GOLDEN / "gen.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Stand:
    """What eri-pim would be: it verifies the signed actor and answers with the recorded answer of the current step."""

    def __init__(self):
        self.step = None
        self.expected = None
        self.seen = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        h = request.headers
        raw_path = request.url.raw_path.split(b"?", 1)[0].decode("ascii")
        code, raw = actorsig.verify(SECRET, request.method, raw_path, h.get(actorsig.H_REQUEST_ID, ""), h.get(actorsig.H_ACTOR, ""),
                                    h.get(actorsig.H_TS, ""), h.get(actorsig.H_SIG, ""), int(time.time()))
        assert code == "ok", f"{self.step['name']}: the signed actor was refused ({code})"
        who = json.loads(raw)
        assert who["user_id"] == self.step["actor"]["user"]
        assert (who["space"] is not None) == self.step["actor"]["space"]
        self.seen.append((request.method, raw_path))
        want = self.step["request"]
        assert request.method == want["method"], self.step["name"]
        assert urllib.parse.unquote(raw_path) == want["path"], self.step["name"]
        # what the case sent is what arrives (the route may add the fields it resolved)
        query = dict(request.url.params)
        body = json.loads(request.content) if request.content else {}
        for k, v in (want.get("query") or {}).items():
            if k == "include_sensitive":
                # Python decides who may see sensitive notes and only ever narrows the request
                assert query.get(k) in (None, "true") and (query.get(k) is None or v is True)
                continue
            if v in ("", None, False):
                continue
            assert query.get(k) == ("true" if v is True else str(v)), f"{self.step['name']}: query {k}"
        for k, v in (want.get("body") or {}).items():
            if v is not None:
                assert body.get(k) == v, f"{self.step['name']}: body {k}"
        r = self.expected
        if "body" in r:
            return httpx.Response(r["status"], json=r["body"])
        return httpx.Response(r["status"], json={"detail": r["detail"]},
                              headers={"X-Error-Code": r["error_code"]} if r.get("error_code") else {})


def _actor_of(step):
    u = step["actor"]["user"]
    space = types.SimpleNamespace(id="work", kind="work", scope_id="space-work", role="member", bound=False,
                                  project_filter=None, project_slugs=None) if step["actor"]["space"] else None
    return Actor(user_id=u, scopes=[u], space=space)


@pytest.fixture
def adapter(monkeypatch):
    from brain_api import calendar as cal, pim_client
    stand = Stand()
    shim = types.SimpleNamespace(
        URL=httpx.URL, HTTPError=httpx.HTTPError, Response=httpx.Response,
        request=lambda method, url, headers=None, content=None, timeout=None:
            REAL_SYNC(transport=httpx.MockTransport(stand)).request(method, url, headers=headers, content=content),
        AsyncClient=lambda **kw: REAL_ASYNC(transport=httpx.MockTransport(stand), **kw))
    monkeypatch.setattr(pim_client, "httpx", shim)
    monkeypatch.setenv("CRM_BACKEND", "pim")
    monkeypatch.setenv("CALENDAR_BACKEND", "pim")
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", SECRET)
    monkeypatch.setenv("ERI_PIM_URL", "http://pim.test:8800")
    yield stand, cal


def test_every_golden_step_through_the_adapters_is_the_expected_answer(adapter, monkeypatch):
    stand, cal = adapter
    gen = _gen()
    expected = {s["name"]: s["response"] for s in json.loads((GOLDEN / "expected.json").read_text(encoding="utf-8"))["steps"]}
    gen.setup()
    try:
        # the external services are NOT installed: a step that reached them would fail
        # (the oracle's own patches are undone by gen.teardown(); these two by monkeypatch)
        def _external(*a, **k):
            raise AssertionError("the external CRM was called")
        monkeypatch.setattr(gen.Client, "_do", _external)
        monkeypatch.setattr(cal, "_actor", lambda: stand.actor)
        for st in gen.CASES["steps"]:
            stand.step, stand.expected, stand.actor = st, expected[st["name"]], _actor_of(st)
            r = st["request"]
            try:
                got = gen.dispatch(r["method"], r["path"], r.get("query") or {}, r.get("body") or {}, stand.actor)
            except gen.HTTPException as e:
                got = {"status": e.status_code, "error_code": (e.headers or {}).get("X-Error-Code"), "detail": e.detail}
            assert got == expected[st["name"]], st["name"]
        assert len(stand.seen) == len(gen.CASES["steps"]), "every step made exactly one request to eri-pim"
    finally:
        gen.teardown()


def test_a_uid_with_odd_characters_is_signed_as_sent(adapter, monkeypatch):
    from brain_api import calendar as cal
    stand, _ = adapter
    seen = []

    def handler(request):
        raw_path = request.url.raw_path.split(b"?", 1)[0].decode()
        h = request.headers
        code, _raw = actorsig.verify(SECRET, request.method, raw_path, h[actorsig.H_REQUEST_ID], h[actorsig.H_ACTOR],
                                     h[actorsig.H_TS], h[actorsig.H_SIG], int(time.time()))
        seen.append((raw_path, code))
        return httpx.Response(200, json={"deleted": "x", "calendar": "c"})

    from brain_api import pim_client
    monkeypatch.setattr(pim_client.httpx, "request", lambda method, url, headers=None, content=None, timeout=None:
                        REAL_SYNC(transport=httpx.MockTransport(handler)).request(method, url, headers=headers, content=content))
    monkeypatch.setattr(cal, "_actor", lambda: Actor(user_id="alice", scopes=["alice"]))
    monkeypatch.setattr(cal, "norm_user", lambda u: "alice")
    cal.calendar_delete_event("a b@c/d", user_id="alice")
    assert seen == [("/v1/calendar/events/a%20b%40c%2Fd", "ok")]


def test_the_flags_are_off_by_default_and_a_down_service_is_an_error_not_a_fallback(monkeypatch):
    from brain_api import pim_client
    monkeypatch.delenv("CRM_BACKEND", raising=False)
    monkeypatch.delenv("CALENDAR_BACKEND", raising=False)
    assert not pim_client.on("crm") and not pim_client.on("calendar")
    monkeypatch.setenv("CRM_BACKEND", " PIM ")
    assert pim_client.on("crm") and not pim_client.on("calendar")
    # no secret: nothing is sent
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET", raising=False)
    with pytest.raises(Exception) as e:
        pim_client.call_sync(Actor(user_id="alice", scopes=["alice"]), "GET", "/v1/calendar/calendars")
    assert getattr(e.value, "status_code", None) == 503
    # the service does not answer: 502, never a read of the old store
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", SECRET)
    monkeypatch.setenv("ERI_PIM_URL", "http://127.0.0.1:9")
    with pytest.raises(Exception) as e:
        pim_client.call_sync(Actor(user_id="alice", scopes=["alice"]), "GET", "/v1/calendar/calendars")
    assert getattr(e.value, "status_code", None) == 502


def test_a_setup_fault_of_eri_pim_is_not_read_as_no_rights(monkeypatch):
    from brain_api import pim_client
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", SECRET)
    for status, detail in ((403, "pim.actor_required"), (404, "pim.disabled")):
        def handler(request, status=status, detail=detail):
            return httpx.Response(status, json={"detail": detail})
        monkeypatch.setattr(pim_client.httpx, "request", lambda method, url, headers=None, content=None, timeout=None, h=handler:
                            REAL_SYNC(transport=httpx.MockTransport(h)).request(method, url, headers=headers, content=content),
                            raising=False)
        with pytest.raises(Exception) as e:
            pim_client.call_sync(Actor(user_id="alice", scopes=["alice"]), "GET", "/v1/crm/contacts")
        assert e.value.status_code == 503


def test_ask_and_today_with_the_native_backends_still_answer(adapter, monkeypatch):
    """a scope without an address book or calendar (503 from eri-pim) is an empty layer, not a failed question; an event comes through today"""
    import asyncio
    from brain_api import ask, today
    stand, cal = adapter
    actor = Actor(user_id="alice", scopes=["alice"])
    monkeypatch.setattr(ask, "_actor", lambda: actor)
    monkeypatch.setattr(cal, "_actor", lambda: actor)

    def answer(request):
        if request.url.path == "/v1/crm/contacts":
            return httpx.Response(503, json={"detail": "CRM not configured for profile 'alice'"})
        return httpx.Response(200, json={"start": "x", "end": "y", "count": 1, "users": ["alice"],
                                         "events": [{"uid": "e1", "summary": "Dentist", "start": "2026-12-23T10:00:00+01:00"}]})
    from brain_api import pim_client
    monkeypatch.setattr(pim_client.httpx, "request", lambda method, url, headers=None, content=None, timeout=None:
                        REAL_SYNC(transport=httpx.MockTransport(answer)).request(method, url, headers=headers, content=content))
    monkeypatch.setattr(pim_client.httpx, "AsyncClient", lambda **kw: REAL_ASYNC(transport=httpx.MockTransport(answer), **kw))
    layers = {"crm": []}
    asyncio.run(ask._collect_crm("anna", layers, "alice"))
    assert layers["crm"] == []
    r = cal._calendar_events_scoped("alice", start="2026-12-23", end="2026-12-24")
    assert [e["summary"] for e in r["events"]] == ["Dentist"]
