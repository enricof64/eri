# SPDX-License-Identifier: MPL-2.0
"""End to end, in one process: brain-assist `/v1/finance/view/*` -> the REAL finance-agent app (native mode, in-memory store), with the
broker's signed identity (Ed25519, single-use `jti`) verified against brain-assist's own JWKS. Two invented people (alice, bob) in one
household. What is checked: isolation of accounts and movements, the household privacy rules (a person who has not agreed never shows as
zero, and nothing personal of the other adult crosses), the allowlist and header checks on the way in, that a captured identity cannot
be replayed or forged, and that the finance side's read audit names the SIGNED person and never a value.

Nothing here reaches a network: the finance service is called through httpx's ASGI transport."""
# ruff: noqa: F811  (pytest fixtures imported by name are used as arguments)
import asyncio
import json
import os
import sys
from datetime import date, datetime, timezone

import httpx
import pytest
from conftest import bearer

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(HERE, "..", "..", "integrations", "portfolio-tracker", "server")
if SERVER not in sys.path:
    sys.path.append(SERVER)
pytest.importorskip("finance_agent.app", reason="the finance service is not importable here")

from test_finance_view import BASE, finance  # noqa: E402,F401  (the registered finance tool server + connectors)

A, B = (bearer(f"sbmcp_{u}") for u in ("alice", "bob"))
CANARY = "ZZ-CANARY-4412"
TODAY = date(2026, 10, 12)
SCOPES = {"households": {"home": ["alice", "bob"]}}


def run(c):
    return asyncio.run(c)


async def world():
    from finance_agent.native.model import StoredAccount, with_fingerprints
    from finance_agent.native.store import MemoryStore
    from finance_agent.native.model import FeedTransaction

    def tx(uid, day, amount, desc):
        return FeedTransaction(account_uid=uid, booked_at=day, amount=amount, description=desc)
    st = MemoryStore()
    for a in (StoredAccount(id="alice-main", person="alice", name="Alice current", kind="bank", titolari=("alice",), balance=2000.0,
                            balance_at=TODAY, manual=True),
              StoredAccount(id="alice-fund", person="alice", name="Alice fund", kind="investment", titolari=("alice",), balance=10500.0,
                            balance_at=TODAY, manual=True),
              StoredAccount(id="bob-main", person="bob", name="Bob private current", kind="bank", titolari=("bob",), balance=1500.0,
                            balance_at=TODAY, manual=True)):
        await st.save_account(a)
    await st.add_transactions("alice-main", "import:csv", with_fingerprints("alice-main", [
        tx("alice-main", date(2026, 10, 3), -41.0, "ALICE GROCERY"), tx("alice-main", date(2026, 10, 4), 900.0, "ALICE SALARY")]))
    await st.add_transactions("bob-main", "import:csv", with_fingerprints("bob-main", [
        tx("bob-main", date(2026, 10, 3), -61.0, "BOB HOBBY SHOP"), tx("bob-main", date(2026, 10, 4), -9.9, f"BOB CLINIC {CANARY}")]))
    return st


@pytest.fixture
def e2e(client, fake, finance, monkeypatch):
    """brain-assist's HTTP client now sends everything for host `finance` to the real finance-agent app."""
    from assist import http
    from finance_agent import app as appmod
    from finance_agent import identity, scopes
    from finance_agent.readaudit import MemoryReadAudit
    jwks = client.get("/v1/broker/jwks").json()
    for k, v in (("FINANCE_BROKER_JWKS", json.dumps(jwks)), ("FINANCE_BROKER_AUDIENCE", BASE), ("FINANCE_API_KEY", "svc-key"),
                 ("FINANCE_VIEW_ENABLED", "1"), ("FINANCE_NATIVE_ENABLED", "1"), ("FINANCE_NATIVE_USERS", "alice,bob"),
                 ("FINANCE_SCOPES", json.dumps(SCOPES)), ("WEALTHFOLIO_ALLOWED_URLS", "http://wf-alice:8088"), ("FINANCE_TODAY", TODAY.isoformat())):
        monkeypatch.setenv(k, v)
    for k in ("FINANCE_ALLOW_UNSIGNED_IDENTITY", "FINANCE_SCOPES_FILE", "FINANCE_PRIMARY_USER", "WEALTHFOLIO_URL"):
        monkeypatch.delenv(k, raising=False)
    identity.reset()
    appmod.reset_caches()
    store = run(world())
    audit = MemoryReadAudit()
    appmod.app.state.native_store, appmod.app.state.read_audit = store, audit
    asgi = httpx.ASGITransport(app=appmod.app)
    sent = []                                                  # what brain-assist really sent to the finance service

    async def route(req: httpx.Request) -> httpx.Response:
        if req.url.host == "finance":
            sent.append(req)
            return await asgi.handle_async_request(req)
        return fake.handler(req)
    http.reset(httpx.MockTransport(route))
    yield client, sent, audit, store
    appmod.app.state.native_store = appmod.app.state.read_audit = None
    scopes.bind({})
    identity.reset()
    http.reset(httpx.MockTransport(fake.handler))


def get(c, path, who):
    return c.get("/v1/finance/view/" + path, headers=who)


def names(d):
    return {a["name"] for a in d["accounts"]}


def test_each_person_sees_only_their_own_accounts(e2e):
    c, sent, *_ = e2e
    a, b = get(c, "accounts", A), get(c, "accounts", B)
    assert a.status_code == b.status_code == 200, (a.text[:200], b.text[:200])
    assert "Alice current" in json.dumps(a.json()) and "Bob" not in json.dumps(a.json())
    assert "Bob private current" in json.dumps(b.json()) and "Alice" not in json.dumps(b.json())
    assert [r.headers["x-brain-user"] for r in sent] == ["alice", "bob"]


def test_somebody_elses_account_is_just_as_unknown_as_a_missing_one(e2e):
    c, *_ = e2e
    mine = get(c, "accounts/alice-main/bank", A)
    other = get(c, "accounts/alice-main/bank", B)
    missing = get(c, "accounts/does-not-exist/bank", B)
    assert mine.status_code == 200
    assert other.status_code == missing.status_code and other.status_code >= 400
    assert other.json()["error"]["code"] == missing.json()["error"]["code"]
    assert "ALICE" not in other.text.upper().replace("ALICE-MAIN", "")


def test_movements_of_one_person_never_reach_the_other(e2e):
    c, *_ = e2e
    bob = json.dumps([get(c, p, B).json() for p in ("cashflow?dal=2026-10-01&al=2026-10-31", "categories?dal=2026-10-01&al=2026-10-31",
                                                    "sankey?dal=2026-10-01&al=2026-10-31", "overview")]).upper()
    assert "ALICE" not in bob and "GROCERY" not in bob
    alice = json.dumps([get(c, p, A).json() for p in ("cashflow?dal=2026-10-01&al=2026-10-31", "overview")]).upper()
    assert "BOB" not in alice and "HOBBY" not in alice and "CLINIC" not in alice


def test_the_household_never_shows_somebody_who_did_not_agree_as_zero(e2e):
    c, *_ = e2e
    d = get(c, "household", A).json()
    assert d["my_sharing"] is False
    assert all(m["shared"] is False and m["total"] is None and m["net"] is None for m in d["members"])
    r = c.put("/v1/finance/view/household/consent", headers=A, json={"include": True})
    assert r.status_code == 200 and r.json()["my_sharing"] is True
    seen_by_bob = get(c, "household", B).json()
    alice = next(m for m in seen_by_bob["members"] if m["person"] == "alice")
    me = next(m for m in seen_by_bob["members"] if m["person"] == "bob")
    assert alice["shared"] is True and alice["total"] == 12500 and me["shared"] is False and me["total"] is None and me["net"] is None
    raw = json.dumps(seen_by_bob).upper()
    for secret in ("ALICE CURRENT", "ALICE GROCERY", "SALARY", "-41"):
        assert secret not in raw, secret                                  # totals only: no account, movement or merchant of hers
    c.put("/v1/finance/view/household/consent", headers=A, json={"include": False})
    gone = next(m for m in get(c, "household", B).json()["members"] if m["person"] == "alice")
    assert gone["shared"] is False and gone["total"] is None             # switching off removes the figures, not "0"


def test_the_consent_acts_only_on_the_signed_caller(e2e):
    c, sent, _, store = e2e
    r = c.put("/v1/finance/view/household/consent", headers=B, json={"include": True, "person": "alice"})
    assert r.status_code == 422
    assert c.put("/v1/finance/view/household/consent", headers=B, json={"include": True}).status_code == 200
    assert [s.person for s in run(store.household_shares(["alice", "bob"]))] == ["bob"]


def test_what_brain_assist_forwards_is_allowlisted_and_carries_the_signed_identity(e2e):
    c, sent, *_ = e2e
    n = len(sent)
    for bad in ("../../openapi.json", "operazioni/registra", "accounts/a1/delete", "native/sync", "audit/reads", "accounts/a b/bank"):
        assert get(c, bad, A).status_code == 404, bad
    assert c.post("/v1/finance/view/net-worth", headers=A).status_code in (404, 405)
    assert len(sent) == n                                                 # nothing outside the contract left brain-assist
    assert get(c, f"accounts?junk={CANARY}&x=1", A).status_code == 200
    req = sent[-1]
    assert dict(req.url.params) == {} and CANARY not in str(req.url)       # only the contract's own query keys pass
    assert req.headers["authorization"] == "Bearer svc-key" and req.headers["x-brain-user"] == "alice"
    assert req.headers["x-brain-identity"].count(".") == 2                # a signed token, not a bare user header
    assert req.url.path == "/app/view/v1/accounts"


def test_a_captured_identity_cannot_be_replayed_and_an_unsigned_user_header_is_refused(e2e):
    c, sent, *_ = e2e
    from finance_agent import app as appmod
    get(c, "accounts", A)
    captured = {k: v for k, v in sent[-1].headers.items()}
    from starlette.testclient import TestClient
    d = TestClient(appmod.app)
    assert d.get("/app/view/v1/accounts", headers=captured).status_code == 401      # the jti was spent by brain-assist's own call
    forged = d.get("/app/view/v1/accounts", headers={"X-Brain-User": "alice", "Authorization": "Bearer svc-key"})
    assert forged.status_code == 401
    wrong_key = d.get("/app/view/v1/accounts", headers={**captured, "Authorization": "Bearer nope"})
    assert wrong_key.status_code == 401


def test_a_signed_identity_for_another_audience_is_refused(e2e, monkeypatch):
    c, *_ = e2e
    monkeypatch.setenv("FINANCE_BROKER_AUDIENCE", "http://some-other-service:8000")
    r = get(c, "accounts", A)
    assert r.status_code >= 400 and "Alice" not in r.text


def test_the_read_audit_names_the_signed_person_and_never_a_value(e2e):
    c, sent, audit, _ = e2e
    get(c, f"cashflow?dal=2026-10-01&al=2026-10-31&conto={CANARY}", A)
    get(c, "accounts", B)
    get(c, "accounts/alice-main/bank", B)
    people = {(r["person"], r["route"]) for r in audit.rows}
    assert ("alice", "/app/view/v1/cashflow") in people and ("bob", "/app/view/v1/accounts") in people
    assert all(r["person"] in ("alice", "bob") for r in audit.rows)
    assert ("alice", "/app/view/v1/accounts/{account_id}/bank") not in people     # bob's attempt is bob's record, not alice's
    assert CANARY not in json.dumps(audit.rows, default=str) and "alice-main" not in json.dumps(audit.rows, default=str)
