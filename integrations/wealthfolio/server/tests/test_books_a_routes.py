# SPDX-License-Identifier: MPL-2.0
"""Books slice A routes: the flag gates everything (404 = today), hidden from OpenAPI, per-person isolation with two callers, prepare/write
with a frozen revision, the audit line carries the operation name and no value. Invented data only."""
import pytest

from conftest import ALICE, BOB
from finance_agent import app as appmod
from finance_agent.books.store_a import MemorySecurity
from finance_agent.native.model import StoredAccount
from finance_agent.native.portfolio.store import MemoryPortfolioStore
from finance_agent.native.store import MemoryStore
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks

P = "/app/view/v1/books"
MARK = "ZZ-PLANTED-MARKER-77"


@pytest.fixture
def books(client, monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_BOOKS_ENABLED", "FINANCE_PORTFOLIO_ENABLED"):
        monkeypatch.setenv(k, "1")
    st = appmod.app.state
    st.native_store = MemoryStore()
    st.portfolio_store = MemoryPortfolioStore(st.native_store)
    st.portfolio_schema_ready = True
    st.plan_books_security, st.plan_books_security_ready = MemorySecurity(), True
    st.plan_links, st.plan_links_ready = MemoryLinks(), True
    st.plan_settings, st.plan_settings_ready = MemorySettings(), True
    import asyncio
    for a in (StoredAccount("a-bank", "alice", "Current", "bank", "EUR", manual=True),
              StoredAccount("a-joint", "alice", "Household", "bank", "EUR", "cointestato", ("alice", "bob"), manual=True),
              StoredAccount("b-bank", "bob", MARK, "bank", "EUR", manual=True)):
        asyncio.run(st.native_store.save_account(a))
    yield client, st
    for k in ("native_store", "portfolio_store", "portfolio_schema_ready", "plan_books_security", "plan_books_security_ready", "plan_links",
              "plan_links_ready", "plan_settings", "plan_settings_ready"):
        setattr(st, k, None)


def test_off_is_404_and_hidden(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert not [p for p in client.get("/openapi.json").json()["paths"] if "/books" in p]
    assert client.get(P + "/accounts").status_code == 404
    assert client.post(P + "/prepare", json={"operation": "account_create", "args": {"name": "x"}}).status_code == 404
    monkeypatch.setenv("FINANCE_BOOKS_ENABLED", "1")                       # the books also need the native store
    assert client.get(P + "/accounts").status_code == 404


def test_accounts_list_is_the_callers_only_and_marks_joint(books):
    c, _ = books
    a = c.get(P + "/accounts").json()["accounts"]
    assert sorted(x["id"] for x in a) == ["a-bank", "a-joint"]
    joint = next(x for x in a if x["id"] == "a-joint")
    assert joint["joint"] is True and joint["editable"] is False
    b = c.get(P + "/accounts", headers=BOB).json()["accounts"]
    assert sorted(x["id"] for x in b) == ["a-joint", "b-bank"] and MARK not in str(a)                  # a holder sees the joint account
    assert next(x for x in b if x["id"] == "a-joint")["editable"] is False and next(x for x in b if x["id"] == "b-bank")["editable"] is True
    assert c.get(P + "/nope").status_code == 404


def test_write_family_validates_freezes_a_revision_and_is_idempotent(books):
    c, st = books
    body = {"operation": "account_create", "args": {"name": "Holiday", "kind": "savings"}}
    pr = c.post(P + "/prepare", json=body)
    assert pr.status_code == 200 and pr.json()["rev"] and "Holiday" in pr.json()["preview"]
    ok = c.post(P + "/write", json={**body, "args": {**body["args"], "rev": pr.json()["rev"]}})
    assert ok.status_code == 200 and "added" in ok.json()["message"]
    again = c.post(P + "/write", json=body)
    assert again.status_code == 200 and "already there" in again.json()["message"]
    assert [x["name"] for x in c.get(P + "/accounts").json()["accounts"]].count("Holiday") == 1
    assert c.post(P + "/prepare", json={"operation": "nope", "args": {}}).status_code == 422
    assert c.post(P + "/prepare", json={"operation": "account_create", "args": {"name": "x", "kind": "bad"}}).status_code == 422
    assert c.post(P + "/prepare", json={**body, "person": "bob"}).status_code == 422                   # a body never names another person
    audits = [a[2] for a in st.plan_settings.audits]
    assert audits and set(audits) == {"books:account_create"} and "Holiday" not in " ".join(audits)    # the name of the op, no value


def test_one_person_cannot_edit_or_archive_anothers_account(books):
    c, st = books
    for op, args in (("account_update", {"account_id": "b-bank", "name": "Hijacked"}), ("account_archive", {"account_id": "b-bank"}),
                     ("account_update", {"account_id": "a-joint", "name": "Ours"})):
        assert c.post(P + "/write", json={"operation": op, "args": args}).status_code == 422
    import asyncio
    assert next(a for a in asyncio.run(st.native_store.accounts("bob")) if a.id == "b-bank").name == MARK
    # bob editing alice's account is just as unknown
    assert c.post(P + "/write", headers=BOB, json={"operation": "account_update", "args": {"account_id": "a-bank", "name": "x"}}).status_code == 422
    assert c.post(P + "/write", json={"operation": "account_update", "args": {"account_id": "a-bank", "name": "Everyday"}}).status_code == 200


def test_stale_revision_is_409(books):
    c, _ = books
    pr = c.post(P + "/prepare", json={"operation": "account_update", "args": {"account_id": "a-bank", "name": "One"}}).json()
    c.post(P + "/write", json={"operation": "account_update", "args": {"account_id": "a-bank", "name": "Two"}})
    r = c.post(P + "/write", json={"operation": "account_update", "args": {"account_id": "a-bank", "name": "One", "rev": pr["rev"]}})
    assert r.status_code == 409


def test_securities_and_links_views_need_the_portfolio(books, monkeypatch):
    c, _ = books
    assert c.get(P + "/securities").status_code == 200 and c.get(P + "/securities").json()["securities"] == []
    assert c.get(P + "/securities", headers=BOB).json()["securities"] == []
    r = c.post(P + "/write", json={"operation": "security_create", "args": {"name": "Global fund", "currency": "EUR", "ticker": "GLBL"}})
    assert r.status_code == 200
    assert [s["ticker"] for s in c.get(P + "/securities").json()["securities"]] == ["GLBL"]
    assert c.get(P + "/securities", headers=BOB).json()["securities"] == []                          # bob sees none of alice's
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    assert c.get(P + "/securities").status_code == 409


def test_require_cards_refuses_a_screen_write_but_not_a_card(books):
    c, st = books
    import asyncio
    asyncio.run(st.plan_settings.put("alice", {"require_cards": True}))
    body = {"operation": "account_update", "args": {"account_id": "a-bank", "name": "Everyday"}}
    assert c.post(P + "/write", json=body).status_code == 403
    assert c.post(P + "/prepare", json=body).status_code == 200                       # asking what it would do is not a change
    assert c.post(P + "/write", json={**body, "via": "card"}).status_code == 200


def test_prepare_returns_the_confirmation_sheet_and_the_agent_cannot_confirm(books, monkeypatch):
    from datetime import date
    from books_support import World
    from finance_agent.view import books_routes as B
    c, st = books
    w = World()
    act = w.buy()
    tx = w.add_tx("alice", "a-bank", date(2026, 12, 9), -502.5, "TRANSFER TO BROKER WORLD")
    monkeypatch.setattr(B, "_ctx", lambda request, actor="person": w.ctx("alice", actor))
    args = {"activity_id": act, "out_tx": tx}
    pr = c.post(P + "/prepare", json={"operation": "security_link", "args": args})
    assert pr.status_code == 200 and pr.json()["sheet"]["effect"]["cost_basis_after_cents"] == 50250 and pr.json()["sheet"]["effect"]["lots_created"] == 0
    warn = [x["code"] for x in pr.json()["sheet"]["checks"] if x["level"] == "warn"]
    assert c.post(P + "/write", json={"operation": "security_link", "args": {**args, "rev": pr.json()["rev"]}}).status_code == 422 if warn else True
    ok = c.post(P + "/write", json={"operation": "security_link", "args": {**args, "ack": warn, "rev": pr.json()["rev"]}})
    assert ok.status_code == 200 and "saved" in ok.json()["message"]
    assert c.post(P + "/prepare", json={"operation": "security_link", "args": args, "via": "card"}).status_code == 422       # the agent may only propose
    assert c.post(P + "/write", json={"operation": "security_unlink", "args": {"link_id": 1}, "via": "card"}).status_code == 422
