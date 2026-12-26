# SPDX-License-Identifier: MPL-2.0
"""SPEC §919: the native writes for the apps (link a bank, upload a statement, add an account). People and money are invented."""
import asyncio
import hashlib
import json
from datetime import timedelta

import pytest
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent import scopes
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import Connection, ConsentStart, FeedAccount, Institution
from finance_agent.native.providers import BankFeedProvider, ProviderError
from finance_agent.native.store import MemoryStore

P = "/app/view/v1/native"
DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
CSV = "Date;Description;Amount\n2026-10-01;COFFEE SHOP;-3,50\n2026-10-02;SALARY;2000,00\n"


def run(c):
    return asyncio.run(c)


class Fake(BankFeedProvider):
    id = "fake"
    closed = 0

    async def institutions(self, country):
        return [Institution(id="XX:Example Bank", name="Example Bank", country=country, provider="fake",
                            logo_url="https://cdn.example/logo.png", max_consent_days=90)]

    async def start_consent(self, institution_id, country, redirect_url, state, valid_days):
        self.redirect = redirect_url
        return ConsentStart(url="https://bank.example/consent?s=" + state, state=state, valid_until=NOW + timedelta(days=valid_days))

    async def complete_consent(self, code, person):
        if code == "bad":
            raise ProviderError("the bank refused the code")
        c = Connection(id="sess-" + code, provider="fake", institution_id="XX:Example Bank", institution_name="Example Bank",
                       person=person, consent_expires_at=NOW + timedelta(days=90))
        return c, [FeedAccount(uid="u1", name="Current", mask="1234")]

    async def balances(self, connection, account_uid):
        return []

    async def transactions(self, connection, account_uid, since, until):
        return []

    async def aclose(self):
        Fake.closed += 1


@pytest.fixture
def w(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_LINK_REDIRECT_URL", "https://eri.example/finance/return")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    appmod.app.state.native_store = store
    appmod.app.state.call_ledger = MemoryLedger()
    appmod.app.state.bank_provider = Fake
    yield client, store
    appmod.app.state.call_ledger = None
    appmod.app.state.native_store = None
    appmod.app.state.bank_provider = None
    scopes.bind({})


def post(c, path, who=CAROL, **kw):
    return c.post(P + path, headers=who, **kw)


def test_off_unless_the_view_and_the_native_store_are_on(w, monkeypatch):
    c, _ = w
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED")
    assert post(c, "/accounts", json={"name": "x"}).status_code == 404
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert post(c, "/accounts", json={"name": "x"}).status_code == 404


def test_the_provider_and_the_return_page_are_the_operators(w, monkeypatch):
    from finance_agent import app as appmod
    c, _ = w
    appmod.app.state.bank_provider = None
    monkeypatch.delenv("FINANCE_BANK_PROVIDER", raising=False)
    assert c.get(P + "/institutions?country=FR", headers=CAROL).status_code == 404
    monkeypatch.setenv("FINANCE_BANK_PROVIDER", "nope")
    assert c.get(P + "/institutions?country=FR", headers=CAROL).status_code == 404
    appmod.app.state.bank_provider = Fake
    monkeypatch.delenv("FINANCE_LINK_REDIRECT_URL")
    assert post(c, "/link/start", json={"institution_id": "XX:Example Bank", "country": "FR"}).status_code == 404


def test_link_a_bank_start_then_complete_for_the_caller_only(w):
    c, st = w
    d = c.get(P + "/institutions?country=fr", headers=CAROL).json()
    assert d["institutions"][0]["name"] == "Example Bank" and d["country"] == "FR"
    s = post(c, "/link/start", json={"institution_id": "XX:Example Bank", "country": "fr"})
    assert s.status_code == 200, s.text
    state = s.json()["state"]
    assert s.json()["url"].startswith("https://bank.example/consent")
    # another person cannot finish somebody else's link
    assert post(c, "/link/complete", who=DAVE, json={"state": state, "code": "c1"}).status_code == 422
    ok = post(c, "/link/complete", json={"state": state, "code": "c1"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["accounts"][0]["name"] == "Current"
    mine = run(st.accounts("carol"))
    assert any(a.name == "Current" for a in mine) and not run(st.accounts("dave"))
    assert post(c, "/link/complete", json={"state": state, "code": "c1"}).status_code == 422       # a state is single use
    assert Fake.closed >= 3


def test_link_inputs_are_checked_and_a_provider_failure_is_a_clean_error(w):
    c, _ = w
    assert post(c, "/link/start", json={"institution_id": "x", "country": "FRA"}).status_code == 422
    assert post(c, "/link/start", json={"institution_id": "x;rm", "country": "FR"}).status_code == 422
    assert post(c, "/link/start", json={"institution_id": "x", "country": "FR", "person": "dave"}).status_code == 422
    state = post(c, "/link/start", json={"institution_id": "XX:Example Bank", "country": "FR"}).json()["state"]
    bad = post(c, "/link/complete", json={"state": state, "code": "bad"})
    assert bad.status_code == 422 and "refused" in bad.json()["detail"]
    assert post(c, "/link/complete", json={"state": "short", "code": "c1"}).status_code == 422


def test_an_account_without_a_feed_is_the_callers_own_and_personal(w):
    c, st = w
    r = post(c, "/accounts", json={"name": "Old bank", "kind": "bank", "currency": "eur", "balance": 120.5})
    assert r.status_code == 200 and r.json()["currency"] == "EUR"
    a = next(x for x in run(st.accounts("carol")) if x.id == r.json()["id"])
    assert a.manual and a.tipo == "personale" and a.titolari == ("carol",)
    assert post(c, "/accounts", json={"name": "x", "kind": "crypto"}).status_code == 422
    assert post(c, "/accounts", json={"name": "x", "tipo": "cointestato", "titolari": ["dave"]}).status_code == 422


def test_statement_check_writes_nothing_and_import_needs_the_approved_file(w):
    c, st = w
    before = len(run(st.transactions(["acc-sav"], TODAY - timedelta(days=400), TODAY + timedelta(days=1))))
    chk = post(c, "/statement/check?account=acc-sav", content=CSV.encode())
    assert chk.status_code == 200, chk.text
    d = chk.json()
    assert (d["rows"], d["first"], d["last"], d["account_name"]) == (2, "2026-10-01", "2026-10-02", "Rainy day")
    assert d["sha256"] == hashlib.sha256(CSV.encode()).hexdigest()
    assert len(run(st.transactions(["acc-sav"], TODAY - timedelta(days=400), TODAY + timedelta(days=1)))) == before
    other = (CSV + "2026-10-03;EXTRA;-1,00\n").encode()
    r = post(c, f"/statement?account=acc-sav&sha256={d['sha256']}", content=other)
    assert r.status_code == 409                                                       # not the file the person approved
    r = post(c, f"/statement?account=acc-sav&sha256={d['sha256']}", content=CSV.encode())
    assert r.status_code == 200 and r.json()["inserted"] == 2
    again = post(c, f"/statement?account=acc-sav&sha256={d['sha256']}", content=CSV.encode()).json()
    assert again["inserted"] == 0 and again["already_there"] == 2


def test_statement_for_somebody_elses_account_or_a_bad_file(w):
    c, _ = w
    sha = hashlib.sha256(CSV.encode()).hexdigest()
    assert post(c, "/statement/check?account=acc-sav", who=DAVE, content=CSV.encode()).status_code == 404
    assert post(c, f"/statement?account=acc-sav&sha256={sha}", who=DAVE, content=CSV.encode()).status_code == 404
    assert post(c, "/statement/check?account=acc-sav", content=b"").status_code == 422
    assert post(c, "/statement/check?account=acc-sav", content=b"nothing;useful\n1;2\n").status_code == 422
    assert post(c, "/statement?account=acc-sav&sha256=zz", content=CSV.encode()).status_code == 422
    big = b"x" * (5 * 1024 * 1024 + 1)
    assert post(c, "/statement/check?account=acc-sav", content=big).status_code == 413


def test_status_tells_the_apps_what_the_data_tab_may_offer(w, monkeypatch):
    c, _ = w
    d = c.get("/app/view/v1/status", headers=CAROL).json()["capabilities"]
    assert d["statement_import"] is True and d["bank_link"] is True
    monkeypatch.delenv("FINANCE_LINK_REDIRECT_URL")
    assert c.get("/app/view/v1/status", headers=CAROL).json()["capabilities"]["bank_link"] is False
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED")
    caps = c.get("/app/view/v1/status", headers=CAROL).json()["capabilities"]
    assert caps["statement_import"] is False and caps["bank_link"] is False


def test_a_one_session_bank_is_refused_before_the_provider_is_asked(w):
    from finance_agent import app as appmod
    c, st = w
    Fake.asked_consent = 0
    orig = Fake.start_consent

    async def counting(self, *a, **k):
        Fake.asked_consent += 1
        return await orig(self, *a, **k)

    Fake.start_consent = counting
    try:
        run(appmod.app.state.call_ledger.set_one_session("fake", "XX:Example Bank", True))
        r = post(c, "/link/start", json={"institution_id": "XX:Example Bank", "country": "FR"})
        assert r.status_code == 409 and r.json()["detail"].startswith("new_consent_blocked")
        assert Fake.asked_consent == 0 and not [x for x in run(st.connections("carol")) if x.id.startswith("pending:")]
        assert post(c, "/link/start", json={"institution_id": "XX:Other Bank", "country": "FR"}).status_code == 200   # another bank
        assert Fake.asked_consent == 1
        run(appmod.app.state.call_ledger.set_one_session("fake", "XX:Example Bank", False))
        assert post(c, "/link/start", json={"institution_id": "XX:Example Bank", "country": "FR"}).status_code == 200
    finally:
        Fake.start_consent = orig


def test_with_no_call_ledger_no_consent_is_started(w):
    from finance_agent import app as appmod
    c, _ = w
    appmod.app.state.call_ledger = None
    r = post(c, "/link/start", json={"institution_id": "XX:Example Bank", "country": "FR"})
    assert r.status_code == 503 and r.json()["detail"].startswith("ledger_unavailable")


def test_a_statement_into_an_account_with_a_bank_feed_is_refused_unless_the_overlap_check_is_asked_for(w):
    c, st = w
    sha = hashlib.sha256(CSV.encode()).hexdigest()
    chk = post(c, "/statement/check?account=acc-main", content=CSV.encode())
    assert chk.status_code == 409 and chk.json()["detail"].startswith("account_has_feed")
    assert post(c, f"/statement?account=acc-main&sha256={sha}", content=CSV.encode()).status_code == 409
    ok = post(c, "/statement/check?account=acc-main&allow_feed_overlap=true", content=CSV.encode())
    assert ok.status_code == 200 and ok.json()["feed_overlap_check"] is True


def test_with_the_overlap_check_the_movements_the_feed_already_holds_are_left_out(w):
    c, st = w
    from datetime import date
    feed = "Date;Description;Amount\n2026-10-08;GROCERY MARKET PARIS;-82,30\n2026-10-08;GROCERY MARKET PARIS;-82,30\n2026-10-09;BRAND NEW SHOP;-10,00\n"
    sha = hashlib.sha256(feed.encode()).hexdigest()
    r = post(c, f"/statement?account=acc-main&allow_feed_overlap=true&sha256={sha}", content=feed.encode())
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["already_in_feed"] == 2 and d["inserted"] == 1 and d["rows"] == 3          # the two groceries are the feed's own, the shop is new


def test_the_statement_check_reports_totals_in_and_out_and_the_largest_movement(w):
    c, _ = w
    d = post(c, "/statement/check?account=acc-sav", content=CSV.encode()).json()
    assert (d["rows"], d["total_in"], d["total_out"], d["largest"]) == (2, 2000.0, 3.5, 2000.0)
