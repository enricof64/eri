# SPDX-License-Identifier: MPL-2.0
"""SPEC §933: a bank provider per connection (Enable Banking and Powens side by side), the provider on `link/start`, the
callback shapes of Powens and the adoption route. Fake transports and invented data only: nothing here reaches a bank."""
import asyncio
import json
import sys
from datetime import timedelta

import httpx
import pytest
import test_native_powens as tp
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent import scopes
from finance_agent.native import service
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import Connection, ConsentStart, FeedAccount, FeedTransaction, Institution, StoredAccount
from finance_agent.native.powens import MemoryVault, PowensProvider
from finance_agent.native.providers import BankFeedProvider, ProviderError
from finance_agent.native.store import MemoryStore
from finance_agent.native.sync import sync_all

P = "/app/view/v1/native"
DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
SECRETS = ("tok-secret", "csecret-1")


def run(c):
    return asyncio.run(c)


class Eb(BankFeedProvider):
    """Stands for Enable Banking: `state` + `code` come back, one session per link."""
    id = "enable_banking"
    asked = []

    async def institutions(self, country):
        return [Institution(id="XX:Bank A", name="Bank A", country=country, provider=self.id)]

    async def start_consent(self, institution_id, country, redirect_url, state, valid_days):
        return ConsentStart(url="https://bank-a.example/consent?s=" + state, state=state, valid_until=NOW + timedelta(days=90))

    async def complete_consent(self, code, person):
        c = Connection(id="eb-" + code, provider=self.id, institution_id="XX:Bank A", institution_name="Bank A",
                       person=person, consent_expires_at=NOW + timedelta(days=90))
        return c, [FeedAccount(uid="eb-u1", name="Current A", mask="1111")]

    async def balances(self, connection, account_uid):
        return []

    async def transactions(self, connection, account_uid, since, until):
        Eb.asked.append(account_uid)
        return [FeedTransaction(account_uid=account_uid, booked_at=TODAY, amount=-1.0, description="from eb")]


def powens_factory(vault, fake):
    def make():
        c = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
        return PowensProvider("demo", "cid-1", "csecret-1", vault, client=c)
    return make


@pytest.fixture
def w(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_LINK_REDIRECT_URL", "https://eri.example/finance/return")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    monkeypatch.delenv("FINANCE_BANK_PROVIDER", raising=False)
    vault, fake = MemoryVault(), tp.Fake()
    appmod.app.state.native_store = store
    appmod.app.state.call_ledger = MemoryLedger()
    appmod.app.state.bank_providers = {"enable_banking": Eb, "powens": powens_factory(vault, fake)}
    Eb.asked = []
    yield client, store, vault, fake
    appmod.app.state.native_store = None
    appmod.app.state.call_ledger = None
    appmod.app.state.bank_providers = None
    appmod.app.state.session_adopter = None
    scopes.bind({})


def post(c, path, who=CAROL, **kw):
    return c.post(P + path, headers=who, **kw)


def start(c, pid=None, who=CAROL):
    body = {"institution_id": "FR:c-1", "country": "FR"}
    if pid:
        body["provider"] = pid
    r = post(c, "/link/start", who=who, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_providers_listing_says_what_is_usable_and_never_a_secret(w, monkeypatch):
    c, *_ = w
    monkeypatch.setenv("FINANCE_BANK_PROVIDER", "powens")
    d = c.get(P + "/providers", headers=CAROL).json()["providers"]
    by = {p["id"]: p for p in d}
    assert by["enable_banking"]["configured"] and by["powens"]["configured"] and by["powens"]["default"]
    assert not by["enable_banking"]["default"] and by["powens"]["caps"]["logos"] is True
    assert not any(s in json.dumps(d) for s in SECRETS) and "biapi" not in json.dumps(d)


def test_an_unconfigured_provider_is_listed_as_such(client, monkeypatch):
    from finance_agent import app as appmod
    appmod.app.state.native_store = MemoryStore()
    appmod.app.state.bank_providers = None
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    for n in ("FINANCE_POWENS_DOMAIN", "FINANCE_POWENS_CLIENT_ID", "FINANCE_POWENS_CLIENT_SECRET", "FINANCE_POWENS_TOKEN_FILE",
              "FINANCE_EB_APP_ID", "FINANCE_EB_KEY_FILE"):
        monkeypatch.delenv(n, raising=False)
    try:
        d = {p["id"]: p for p in client.get(P + "/providers", headers=CAROL).json()["providers"]}
        assert d["powens"]["configured"] is False and d["enable_banking"]["configured"] is False
        assert d["powens"]["caps"] == {}
    finally:
        appmod.app.state.native_store = None
        scopes.bind({})


def test_one_person_links_enable_banking_then_powens_and_sync_follows_each_connection(w):
    c, st, vault, fake = w
    s1 = start(c, "enable_banking")
    assert s1["provider"] == "enable_banking"
    r1 = post(c, "/link/complete", json={"state": s1["state"], "code": "k1"})
    assert r1.status_code == 200 and r1.json()["provider"] == "enable_banking"
    s2 = start(c, "powens")
    assert s2["provider"] == "powens" and "webview.powens.com" in s2["url"]
    r2 = post(c, "/link/complete", json={"state": s2["state"], "connection_id": "5"})
    assert r2.status_code == 200, r2.text
    conns = {x.id: x.provider for x in run(st.connections("carol")) if not x.id.startswith("pending:")}
    assert conns["eb-k1"] == "enable_banking" and conns["77:5"] == "powens"
    seen = []

    def provider_for(pid):                         # what the cron job does: the provider of the CONNECTION, not a global one
        seen.append(pid)
        return {"enable_banking": Eb(), "fake": Eb(), "powens": powens_factory(vault, fake)()}[pid]

    rep = run(sync_all(st, provider_for, TODAY, person="carol"))
    assert {"enable_banking", "powens"} <= set(seen)
    assert "eb-u1" in Eb.asked and not any("unknown bank feed provider" in e for e in rep.errors)      # the fake bank only serves account 11
    powens_accounts = [a.id for a in run(st.accounts("carol")) if a.connection_id == "77:5"]
    assert powens_accounts and run(st.freshness(powens_accounts))        # the Powens rows arrived through the Powens adapter
    assert not any(s in r1.text + r2.text for s in SECRETS)


def test_the_operators_default_applies_without_a_provider_and_an_explicit_one_wins(w, monkeypatch):
    c, *_ = w
    monkeypatch.setenv("FINANCE_BANK_PROVIDER", "enable_banking")
    assert start(c)["provider"] == "enable_banking"
    assert start(c, "powens")["provider"] == "powens"
    monkeypatch.delenv("FINANCE_BANK_PROVIDER")
    r = post(c, "/link/start", json={"institution_id": "FR:c-1", "country": "FR"})
    assert r.status_code == 404 and "provider" in r.json()["detail"]                     # two usable, none chosen: say so


def test_unknown_or_unconfigured_provider_is_a_clear_404_and_a_bad_id_a_422(w):
    c, *_ = w
    r = post(c, "/link/start", json={"institution_id": "FR:c-1", "country": "FR", "provider": "nope"})
    assert r.status_code == 404 and "nope" in r.json()["detail"] and "not configured" in r.json()["detail"]
    for bad in ("Po wens", "../x", "x" * 41):
        assert post(c, "/link/start", json={"institution_id": "FR:c-1", "country": "FR", "provider": bad}).status_code in (404, 422)
    assert c.get(P + "/institutions?country=FR&provider=nope", headers=CAROL).status_code == 404
    assert c.get(P + "/institutions?country=FR&provider=enable_banking", headers=CAROL).json()["provider"] == "enable_banking"


def test_complete_uses_the_provider_the_request_started_with_not_the_default(w, monkeypatch):
    c, *_ = w
    s = start(c, "powens")
    monkeypatch.setenv("FINANCE_BANK_PROVIDER", "enable_banking")          # the operator changes the default meanwhile
    r = post(c, "/link/complete", json={"state": s["state"], "connection_id": "5"})
    assert r.status_code == 200 and r.json()["provider"] == "powens"


def test_a_provider_cannot_finish_a_request_started_with_another():
    st = MemoryStore()
    run(service.start_link(st, Eb(), "carol", "XX:Bank A", "XX", "https://eri.example/cb", ledger=MemoryLedger()))
    other = tp.PowensProvider("demo", "cid-1", "csecret-1", MemoryVault(),
                              client=httpx.AsyncClient(transport=httpx.MockTransport(tp.Fake().handler)))
    state = run(st.connections("carol"))[0].id.split(":", 1)[1]
    with pytest.raises(ProviderError, match="another bank provider"):
        run(service.complete_link(st, other, "carol", state, "x"))


# ── the Powens callback: never run live, so every plausible shape is pinned ────────────────────────────────────

def test_powens_callback_connection_id_only_no_state(w):
    c, st, vault, _ = w
    start(c, "powens")
    r = post(c, "/link/complete", json={"connection_id": "5"})
    assert r.status_code == 200, r.text
    assert [a["name"] for a in r.json()["accounts"]][:1] == ["Current"]
    assert not [x for x in run(st.connections("carol")) if x.id.startswith("pending:")]
    assert not any(s in r.text for s in SECRETS)


def test_powens_callback_connection_id_with_the_state_echoed(w):
    c, st, *_ = w
    s = start(c, "powens")
    r = post(c, "/link/complete", json={"state": s["state"], "connection_id": "5"})
    assert r.status_code == 200 and r.json()["institution"] == "Example Bank"


def test_powens_callback_with_a_code_and_the_state(w):
    c, *_ = w
    s = start(c, "powens")
    r = post(c, "/link/complete", json={"state": s["state"], "code": "whatever-powens-sent", "connection_id": "5"})
    assert r.status_code == 200, r.text


def test_a_state_less_callback_is_refused_when_two_links_wait_and_is_never_somebody_elses(w):
    c, *_ = w
    s1, s2 = start(c, "powens"), start(c, "powens")
    r = post(c, "/link/complete", json={"connection_id": "5"})
    assert r.status_code == 422 and "several" in r.json()["detail"]
    assert post(c, "/link/complete", who=DAVE, json={"connection_id": "5"}).status_code == 422       # dave has none waiting
    assert post(c, "/link/complete", who=DAVE, json={"state": s1["state"], "connection_id": "5"}).status_code == 422
    assert post(c, "/link/complete", json={"state": s2["state"], "connection_id": "5"}).status_code == 200      # with the state it works


def test_a_powens_connection_the_user_does_not_have_is_refused_and_the_link_stays_open(w):
    c, *_ = w
    s = start(c, "powens")
    assert post(c, "/link/complete", json={"state": s["state"], "connection_id": "999"}).status_code == 422
    assert post(c, "/link/complete", json={"state": s["state"], "connection_id": "5"}).status_code == 200


def test_complete_needs_a_code_or_a_connection_and_checks_its_inputs(w):
    c, *_ = w
    s = start(c, "powens")
    assert post(c, "/link/complete", json={"state": s["state"]}).status_code == 422
    assert post(c, "/link/complete", json={}).status_code == 422
    assert post(c, "/link/complete", json={"state": s["state"], "connection_id": "5;rm"}).status_code == 422
    assert post(c, "/link/complete", json={"state": "short", "connection_id": "5"}).status_code == 422
    assert post(c, "/link/complete", json={"connection_id": "5", "provider": "x"}).status_code == 422


def test_a_used_state_cannot_be_replayed_and_no_consent_address_leaves_in_a_complete(w):
    c, *_ = w
    s = start(c, "powens")
    ok = post(c, "/link/complete", json={"state": s["state"], "connection_id": "5"})
    assert ok.status_code == 200 and "webview" not in ok.text and "consent" not in ok.text.lower().replace("consent_expires_at", "")
    assert post(c, "/link/complete", json={"state": s["state"], "connection_id": "5"}).status_code == 422


# ── adoption: the route; the operation is SPEC §932's ────────────────────────────────────────────────────────

def test_adopt_route_is_a_clean_501_while_the_operation_is_not_in_the_build(w, monkeypatch):
    c, *_ = w
    import finance_agent.native as native_pkg
    monkeypatch.setitem(sys.modules, "finance_agent.native.adopt", None)
    # `from . import adopt` finds the submodule as an attribute of the package once it was imported
    # elsewhere in the same process: remove it too, or the test depends on the order of the files.
    monkeypatch.delattr(native_pkg, "adopt", raising=False)
    r = post(c, "/connections/sess-1/adopt", json={})
    assert r.status_code == 501 and "not available" in r.json()["detail"]


def test_adopt_route_calls_the_operation_for_the_caller_only_and_maps_its_errors(w):
    from finance_agent import app as appmod
    c, *_ = w
    calls = []

    async def adopter(store, provider, person, session_id, institution_id):
        calls.append((provider.id, person, session_id, institution_id))
        if session_id == "refused":
            raise ProviderError("the session belongs to another application: a new consent is needed")
        conn = Connection(id=session_id, provider=provider.id, institution_id=institution_id or "XX:Bank A",
                          institution_name="Bank A", person=person, consent_expires_at=NOW + timedelta(days=30))
        return conn, [StoredAccount(id="acc-adopted", person=person, name="Adopted", kind="bank", connection_id=session_id, mask="9999")]

    appmod.app.state.session_adopter = adopter
    r = post(c, "/connections/sess-new/adopt", json={"institution_id": "XX:Bank A"})
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "enable_banking" and r.json()["accounts"][0]["name"] == "Adopted"
    assert calls == [("enable_banking", "carol", "sess-new", "XX:Bank A")]
    bad = post(c, "/connections/refused/adopt", json={})
    assert bad.status_code == 422 and "new consent" in bad.json()["detail"]
    assert post(c, "/connections/x;y/adopt", json={}).status_code in (404, 422)
    assert post(c, "/connections/sess-new/adopt", json={"provider": "nope"}).status_code == 404
    assert post(c, "/connections/sess-new/adopt", json={"who": "dave"}).status_code == 422


def test_status_offers_linking_when_any_provider_is_usable(w):
    c, *_ = w
    d = c.get("/app/view/v1/status", headers=CAROL).json()["capabilities"]
    assert d["bank_link"] is True
