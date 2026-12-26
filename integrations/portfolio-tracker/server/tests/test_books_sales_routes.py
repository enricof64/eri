# SPDX-License-Identifier: MPL-2.0
"""Books, the sale side, over HTTP (docs/dev/eri-finance-settings.md 3.2.1): the flag gates it, the sheet comes with the preview, the write needs the
revision and the acknowledged warnings, a card is refused, one caller never reads or undoes another's matches, the audit line has the op's name and
no number. Invented data only."""
import asyncio
from datetime import date
from decimal import Decimal

import pytest

from conftest import BOB
from finance_agent import app as appmod
from finance_agent.books.store_a import MemorySecurity
from finance_agent.native.model import StoredAccount
from finance_agent.native.portfolio import entry, instruments as ins
from finance_agent.native.portfolio.store import MemoryPortfolioStore, PortfolioAccount
from finance_agent.native.store import MemoryStore
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks

P = "/app/view/v1/books"
D = Decimal


def run(c):
    return asyncio.run(c)


@pytest.fixture
def sales(client, monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_BOOKS_ENABLED", "FINANCE_PORTFOLIO_ENABLED"):
        monkeypatch.setenv(k, "1")
    st = appmod.app.state
    st.native_store = MemoryStore()
    st.portfolio_store = MemoryPortfolioStore(st.native_store)
    st.portfolio_schema_ready = True
    st.plan_books_security, st.plan_books_security_ready = MemorySecurity(), True
    st.plan_links, st.plan_links_ready = MemoryLinks(), True
    st.plan_settings, st.plan_settings_ready = MemorySettings(), True
    run(st.native_store.save_account(StoredAccount("a-brk", "alice", "Broker", "investment", "EUR", manual=True)))
    run(st.portfolio_store.save_account(PortfolioAccount("a-brk", "alice")))
    inst = run(ins.create_instrument(st.portfolio_store, "alice", currency="EUR", name="World fund", ticker="WRLD", exchange_mic="XETR"))
    ids = [run(entry.create_activity(st.portfolio_store, "alice", entry.ActivityArgs(account_id="a-brk", day=d, type=t, instrument=inst.id, quantity=D(q),
                                                                                       amount=D(a), currency="EUR")))["activity_id"]
           for d, t, q, a in ((date(2026, 1, 5), "BUY", "10", "100"), (date(2026, 3, 5), "BUY", "10", "200"), (date(2026, 4, 10), "SELL", "10", "300"))]
    yield client, st, ids
    for k in ("native_store", "portfolio_store", "portfolio_schema_ready", "plan_books_security", "plan_books_security_ready", "plan_links",
              "plan_links_ready", "plan_settings", "plan_settings_ready"):
        setattr(st, k, None)


def test_off_is_404_and_the_view_is_hidden(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert client.get(P + "/sale-matches").status_code == 404
    assert client.post(P + "/prepare", json={"operation": "sale_match", "args": {"activity_id": "x", "lot_activity_id": "y"}}).status_code == 404


def test_prepare_returns_the_sheet_and_write_needs_the_revision_and_the_ack(sales):
    c, st, (b1, b2, s) = sales
    body = {"operation": "sale_match", "args": {"activity_id": s, "lot_activity_id": b2, "units": "10"}}
    pr = c.post(P + "/prepare", json=body)
    assert pr.status_code == 200 and pr.json()["rev"]
    sh = pr.json()["sheet"]
    assert (sh["effect"]["realised_before_cents"], sh["effect"]["realised_after_cents"]) == (20000, 10000) and sh["effect"]["lots_created"] == 0
    assert {x["code"] for x in sh["checks"] if x["level"] == "warn"} == {"gain_changes"}
    assert run(st.portfolio_store.lot_matches("alice")) == []
    args = {**body["args"], "rev": pr.json()["rev"]}
    assert c.post(P + "/write", json={**body, "args": args}).status_code == 422                       # a warning is not acknowledged
    warns = [x["code"] for x in sh["checks"] if x["level"] == "warn"]
    ok = c.post(P + "/write", json={**body, "args": {**args, "ack": warns}})
    assert ok.status_code == 200 and "saved" in ok.json()["message"]
    again = c.post(P + "/write", json={**body, "args": {**args, "ack": warns}})
    assert again.status_code == 200 and "Already" in again.json()["message"]
    assert len(run(st.portfolio_store.lot_matches("alice"))) == 1
    audits = [a[2] for a in st.plan_settings.audits]
    assert audits and set(audits) == {"books:sale_match"}                                                # the name of the op, no unit and no amount


def test_a_stale_revision_is_409_and_a_card_is_refused(sales):
    c, st, (b1, b2, s) = sales
    body = {"operation": "sale_match", "args": {"activity_id": s, "lot_activity_id": b2, "units": "10", "ack": ["gain_changes"], "rev": "0" * 16}}
    assert c.post(P + "/write", json=body).status_code == 409
    assert c.post(P + "/prepare", json={**body, "via": "card"}).status_code == 422
    assert c.post(P + "/write", json={**body, "via": "card"}).status_code == 422
    assert run(st.portfolio_store.lot_matches("alice")) == []


def test_the_view_and_the_undo_belong_to_the_caller(sales):
    c, st, (b1, b2, s) = sales
    base = {"operation": "sale_match", "args": {"activity_id": s, "lot_activity_id": b2, "units": "10"}}
    rev = c.post(P + "/prepare", json=base).json()["rev"]
    c.post(P + "/write", json={**base, "args": {**base["args"], "rev": rev, "ack": ["gain_changes"]}})
    v = c.get(P + "/sale-matches").json()
    assert len(v["sales"]) == 1 and v["sales"][0]["realised_cents"] == 10000 and v["sales"][0]["matches"][0]["state"] == "confirmed"
    assert c.get(P + "/sale-matches", headers=BOB).json()["sales"] == []
    mid = v["sales"][0]["matches"][0]["id"]
    assert c.post(P + "/write", headers=BOB, json={"operation": "sale_unmatch", "args": {"match_id": mid}}).status_code == 409   # bob has no such match
    assert run(st.portfolio_store.lot_matches("alice", None, ("confirmed",)))
    rev = c.post(P + "/prepare", json={"operation": "sale_unmatch", "args": {"match_id": mid}}).json()["rev"]
    done = c.post(P + "/write", json={"operation": "sale_unmatch", "args": {"match_id": mid, "rev": rev}})
    assert done.status_code == 200 and "removed" in done.json()["message"]
    assert c.get(P + "/sale-matches").json()["sales"][0]["realised_cents"] == 20000                       # the default again
    assert c.post(P + "/prepare", json={"operation": "sale_match", "args": {"activity_id": s, "lot_activity_id": b2, "bogus": 1}}).status_code == 422
