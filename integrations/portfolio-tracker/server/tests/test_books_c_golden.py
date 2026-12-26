# SPDX-License-Identifier: MPL-2.0
"""Attribution applied EVERYWHERE, golden per route: cash flow, categories, Sankey, the budget (its totals, its categories, its recurring) and the movement
list, on the real application with two holders of one joint account. With the flag off every route is byte-identical; with it on the two holders' parts
ADD UP to the account on every route (largest remainder), nothing is double counted, and the movements of one account keep their real amounts."""
import asyncio

import pytest

from conftest import ALICE, BOB
from finance_agent import app as appmod
from finance_agent.books.store_c import MemoryAttribution
from finance_agent.plan.settings import MemorySettings

P = "/app/view/v1"
Q = "?ambito=cointestato"                                  # only the joint account: 95.00 of expenses a month in the invented feed


@pytest.fixture
def world(client, monkeypatch):
    from finance_agent.native import wiring
    from finance_agent.native.store import MemoryStore
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_BOOKS_ENABLED", "FINANCE_NATIVE_ENABLED"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("FINANCE_BOOKS_ATTRIBUTION", raising=False)
    monkeypatch.setattr(wiring, "mode_for", lambda *a, **k: "wrapper")          # the bank feed stays the invented one; only the books' store is in memory
    st = appmod.app.state
    st.native_store = MemoryStore()
    st.plan_books_attribution, st.plan_books_attribution_ready = MemoryAttribution(), True
    st.plan_settings, st.plan_settings_ready = MemorySettings(), True
    yield client, monkeypatch, st
    for k in ("native_store", "plan_books_attribution", "plan_books_attribution_ready", "plan_settings", "plan_settings_ready"):
        setattr(st, k, None)


def numbers(c, who):
    """The joint account's spending as every reading shows it, in cents."""
    h = {"X-Brain-User": who}
    cf = c.get(P + "/cashflow" + Q, headers=h).json()
    cat = c.get(P + "/categories" + Q, headers=h).json()
    sk = c.get(P + "/sankey" + Q, headers=h).json()
    bu = c.get(P + "/budget" + Q, headers=h).json()
    c100 = lambda x: int(round(x * 100))  # noqa: E731
    return {"cashflow.last_month": c100(cf["months"][-1]["expenses"]), "cashflow.net": c100(cf["months"][-1]["net"]),
            "categories.total": c100(cat["total"]), "categories.item": c100(cat["categories"][0]["amount"]),
            "sankey.out": c100(next(l["value"] for l in sk["links"] if l["target"].startswith("out:"))),
            "budget.money_out": c100(bu["money_out"]), "budget.recurring": c100(bu["recurring"]), "budget.item": c100(bu["categories"][0]["amount"])}


def write(c, who, op, args):
    return c.post(P + "/books/write", headers={"X-Brain-User": who}, json={"operation": op, "args": args})


def test_flag_off_is_byte_identical_and_whole(world):
    c, mp, st = world
    whole = {w: numbers(c, w) for w in ("alice", "bob")}
    assert whole["alice"] == whole["bob"] and set(whole["alice"].values()) == {9500, -9500}
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    on = numbers(c, "alice")
    mp.delenv("FINANCE_BOOKS_ATTRIBUTION")
    assert numbers(c, "alice") == whole["alice"] and on != whole["alice"]                       # the flag is the only switch


def test_default_share_adds_up_on_every_route(world):
    c, mp, st = world
    whole = numbers(c, "alice")
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    a, b = numbers(c, "alice"), numbers(c, "bob")
    for k, w in whole.items():
        assert a[k] + b[k] == w, k                                                              # the two views of the account add up to the account
        assert abs(a[k]) in (4750,) and abs(b[k]) in (4750,), k                                # an equal share of 95.00


def test_an_agreed_split_adds_up_on_every_route_and_the_odd_cent_is_settled_once(world):
    c, mp, st = world
    whole = numbers(c, "alice")
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    assert write(c, "alice", "attribution_propose", {"account_id": "acc-joint", "percent": "61.23", "valid_from": "2025-10-01"}).status_code == 422      # closed months keep their value
    assert write(c, "alice", "attribution_propose", {"account_id": "acc-joint", "percent": "61.23", "valid_from": "2026-10-01"}).status_code == 200
    aid = asyncio.run(st.plan_books_attribution.agreements("bob"))[-1].id
    assert numbers(c, "alice") == numbers(c, "bob") and abs(numbers(c, "alice")["budget.money_out"]) == 4750      # proposed only: still the default
    assert write(c, "bob", "attribution_respond", {"agreement_id": aid, "accept": True}).status_code == 200
    a, b = numbers(c, "alice"), numbers(c, "bob")
    for k, w in whole.items():
        assert a[k] + b[k] == w, k
    assert abs(a["budget.money_out"]) == 5817 and abs(b["budget.money_out"]) == 3683           # 95.00 x 61.23% = 58.1685: the larger remainder takes the cent
    assert a["categories.item"] == a["categories.total"] == a["budget.item"] == 5817


def test_the_movements_of_the_account_keep_their_real_amounts_and_own_accounts_are_untouched(world):
    c, mp, st = world
    h = {"X-Brain-User": "alice"}
    base_bank = c.get(P + "/accounts/acc-joint/bank", headers=h).json()
    base_all = c.get(P + "/cashflow", headers=h).json()
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    assert c.get(P + "/accounts/acc-joint/bank", headers=h).json() == base_bank                # real amounts on the account's own list
    on_all = c.get(P + "/cashflow", headers=h).json()
    d = round(base_all["months"][-1]["expenses"] - on_all["months"][-1]["expenses"], 2)
    assert d == 47.5                                                                           # everything but the other holder's half is unchanged: nothing else moved
    ca = c.get(P + "/cashflow?ambito=personale", headers=h).json()
    mp.delenv("FINANCE_BOOKS_ATTRIBUTION")
    assert c.get(P + "/cashflow?ambito=personale", headers=h).json() == ca                     # personal accounts: never touched
