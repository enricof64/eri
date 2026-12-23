# SPDX-License-Identifier: MPL-2.0
"""Books slice B routes: the tree and the classification view and ops through the screens' pair, two callers, flag off, no leak of one person's
categories or suggestions to the other. Invented data only."""
import asyncio

import pytest

from conftest import BOB
from finance_agent import app as appmod
from finance_agent.books.store_b import MemoryCategories
from finance_agent.books.store_a import MemorySecurity
from finance_agent.native.portfolio.store import MemoryPortfolioStore
from finance_agent.native.store import MemoryStore
from finance_agent.plan import categoriser as CAT
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks
from finance_agent.plan.store_rules import MemoryRuleStore

P = "/app/view/v1/books"
NAMES = ("native_store", "portfolio_store", "plan_books_security", "plan_books_categories", "plan_links", "plan_settings", "plan_rules")


@pytest.fixture
def books(client, monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_BOOKS_ENABLED", "FINANCE_PORTFOLIO_ENABLED"):
        monkeypatch.setenv(k, "1")
    for k in ("FINANCE_PLAN_ENABLED", "FINANCE_PLAN_RULES"):
        monkeypatch.setenv(k, "1")
    for k in ("FINANCE_BOOKS_LLM_URL", "FINANCE_BOOKS_LLM_MODEL", "FINANCE_MATCH_URL"):
        monkeypatch.delenv(k, raising=False)
    st = appmod.app.state
    st.native_store = MemoryStore()
    st.portfolio_store = MemoryPortfolioStore(st.native_store)
    st.portfolio_schema_ready = True
    for n, o in (("plan_books_security", MemorySecurity()), ("plan_books_categories", MemoryCategories()), ("plan_links", MemoryLinks()),
                 ("plan_settings", MemorySettings()), ("plan_rules", MemoryRuleStore())):
        setattr(st, n, o)
        setattr(st, n + "_ready", True)
    asyncio.run(st.plan_settings.put("alice", {"enabled": True}))                           # the plan's categorisation is on for alice only
    yield client, st
    for n in NAMES + ("portfolio_schema_ready",) + tuple(n + "_ready" for n in NAMES[2:]):
        setattr(st, n, None)


def test_tree_through_the_screens_pair_and_isolation(books):
    c, st = books
    assert c.get(P + "/categories").json()["tree"] == []
    r = c.post(P + "/write", json={"operation": "category_create", "args": {"name": "House"}})
    assert r.status_code == 200 and "added" in r.json()["message"]
    assert c.post(P + "/write", json={"operation": "category_create", "args": {"name": "Utilities", "parent": "House"}}).status_code == 200
    tree = c.get(P + "/categories").json()["tree"]
    assert tree[0]["name"] == "House" and tree[0]["children"][0]["name"] == "Utilities"
    assert c.get(P + "/categories", headers=BOB).json()["tree"] == []                                  # bob sees none of it
    assert c.post(P + "/write", headers=BOB, json={"operation": "category_archive", "args": {"name": "House"}}).status_code == 422
    assert c.post(P + "/write", json={"operation": "category_move", "args": {"name": "House", "parent": "Utilities"}}).status_code == 422
    assert c.post(P + "/write", json={"operation": "category_create", "args": {"name": "Transfer"}}).status_code == 422
    assert {a[2] for a in st.plan_settings.audits} == {"books:category_create"}                         # the op name, never the category


def test_classification_view_run_and_the_queue(books):
    c, st = books
    d = c.get(P + "/classification").json()
    assert d["last_run"] is None and d["queue"] == [] and d["engine"]["configured"] == "python" and d["model"] == {"configured": False, "local": False}
    pr = c.post(P + "/prepare", json={"operation": "classify_run", "args": {"days": 30}})
    assert pr.status_code == 200 and "No category changes" in pr.json()["preview"]
    w = c.post(P + "/write", json={"operation": "classify_run", "args": {"days": 30, "rev": pr.json()["rev"]}})
    assert w.status_code == 200 and w.json()["message"].startswith("Checked")
    assert c.get(P + "/classification").json()["last_run"]["engine"] == "python"
    assert c.get(P + "/classification", headers=BOB).json()["last_run"] is None
    asyncio.run(st.plan_rules.put_suggestion("alice", "aaaaaaaaaaaa", CAT.Suggestion("zeta", "Fuel", 0.9, "by the name"), "local-test"))
    q = c.get(P + "/classification").json()["queue"]
    assert q == [{"tx_id": "aaaaaaaaaaaa", "category": "Fuel", "confidence": 0.9, "rationale": "by the name", "by": "model"}]
    assert c.get(P + "/classification", headers=BOB).json()["queue"] == []
    assert c.post(P + "/write", headers=BOB, json={"operation": "suggestion_reject", "args": {"tx_id": "aaaaaaaaaaaa"}}).status_code == 409
    assert c.post(P + "/write", json={"operation": "suggestion_reject", "args": {"tx_id": "aaaaaaaaaaaa"}}).status_code == 200
    assert c.get(P + "/classification").json()["queue"] == []


def test_a_person_whose_plan_is_off_gets_a_clear_409_not_a_silent_write(books):
    c, st = books
    r = c.post(P + "/write", headers=BOB, json={"operation": "classify_run", "args": {"days": 30}})
    assert r.status_code == 409 and "rules of your plan are off" in r.json()["detail"]
    assert c.get(P + "/classification", headers=BOB).json()["rules_on"] is False and c.get(P + "/classification").json()["rules_on"] is True
    assert asyncio.run(st.plan_books_categories.last_run("bob")) is None


def test_off_is_404(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert client.get(P + "/categories").status_code == 404 and client.get(P + "/classification").status_code == 404
