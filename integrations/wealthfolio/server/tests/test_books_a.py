# SPDX-License-Identifier: MPL-2.0
"""Books slice A: accounts, securities and the link between a purchase and the outflow that paid it (docs/dev/eri-finance-settings.md).
Idempotency, undo, per-person isolation and the cost basis, on in-memory stores. Invented data only."""
from datetime import date
from decimal import Decimal

import pytest

import finance_agent.books.accounts  # noqa: F401  register
import finance_agent.books.securities  # noqa: F401
from books_support import World, do, run
from finance_agent.books import registry, securities as S
from finance_agent.native.model import StoredAccount
from finance_agent.plan.opsbase import OpError, StaleRequest


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")


@pytest.fixture
def w():
    return World()


# ── accounts ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_account_create_is_idempotent_and_personal(w):
    c = w.ctx()
    _, m1 = do("account_create", c, "alice", {"name": "Holiday fund", "kind": "savings", "currency": "eur", "balance": "120.5"})
    _, m2 = do("account_create", c, "alice", {"name": "Holiday fund", "kind": "savings", "currency": "EUR"})
    assert "added" in m1 and "already there" in m2
    mine = [a for a in run(w.native.accounts("alice")) if a.name == "Holiday fund"]
    assert len(mine) == 1 and mine[0].tipo == "personale" and mine[0].titolari == ("alice",) and mine[0].balance == 120.5
    assert not [a for a in run(w.native.accounts("bob")) if a.name == "Holiday fund"]


def test_account_create_investment_makes_a_portfolio_account_and_validates(w):
    c = w.ctx()
    do("account_create", c, "alice", {"name": "Second broker", "kind": "investment"})
    inv = next(a for a in run(w.native.accounts("alice")) if a.name == "Second broker")
    assert run(w.ps.account("alice", inv.id)) is not None
    for bad in ({"name": "", "kind": "bank"}, {"name": "x", "kind": "joint"}, {"name": "x", "currency": "EURO"},
                {"name": "x", "bogus": 1}, {"name": "x", "balance": 1.5}, {"name": "a\x00b"}):
        with pytest.raises(OpError):
            registry.OPS["account_create"].validate(dict(bad))


def test_account_update_rename_flags_and_idempotent(w):
    c = w.ctx()
    do("account_update", c, "alice", {"account_id": "a-bank", "name": "Everyday", "is_card": True, "liquidity_role": "reserve"})
    assert next(a for a in run(w.native.accounts("alice")) if a.id == "a-bank").name == "Everyday"
    assert run(w.security.account_flags("alice"))["a-bank"] == (True, "reserve")
    _, again = do("account_update", c, "alice", {"account_id": "a-bank", "name": "Everyday", "is_card": True, "liquidity_role": "reserve"})
    assert "already" in again
    do("account_update", c, "alice", {"account_id": "a-bank", "liquidity_role": ""})            # back to the default of the kind
    assert run(w.security.account_flags("alice"))["a-bank"] == (True, "")
    with pytest.raises(OpError):
        registry.OPS["account_update"].validate({"account_id": "a-bank"})                     # nothing to change
    with pytest.raises(OpError):
        registry.OPS["account_update"].validate({"account_id": "a-bank", "liquidity_role": "mine"})
    with pytest.raises(OpError):
        do("account_update", c, "alice", {"account_id": "a-brk", "kind": "bank"})              # a portfolio account keeps its kind


def test_account_update_refuses_stale_revision(w):
    c = w.ctx()
    o = registry.OPS["account_update"]
    clean = o.validate({"account_id": "a-bank", "name": "One"})
    rev = run(o.prepare(c, "alice", clean)).rev
    do("account_update", c, "alice", {"account_id": "a-bank", "name": "Two"})
    with pytest.raises(StaleRequest):
        run(o.execute(c, "alice", {**clean, "rev": rev}))
    assert next(a for a in run(w.native.accounts("alice")) if a.id == "a-bank").name == "Two"


def test_account_archive_restore_never_deletes_and_refuses_when_linked(w):
    c = w.ctx()
    do("account_archive", c, "alice", {"account_id": "a-save"})
    assert next(a for a in run(w.native.accounts("alice")) if a.id == "a-save").active is False
    _, again = do("account_archive", c, "alice", {"account_id": "a-save"})
    assert "already" in again
    do("account_restore", c, "alice", {"account_id": "a-save"})
    assert next(a for a in run(w.native.accounts("alice")) if a.id == "a-save").active is True
    # an account in a live link cannot be archived
    from finance_agent.plan.types import Link
    run(w.links.save_link("alice", Link(0, "alice", "aaaaaaaaaaaa", None, "a-brk", "investment", "confirmed", 1.0, (), 100, "a-bank", "a-brk", None, None)))
    with pytest.raises(StaleRequest):
        do("account_archive", c, "alice", {"account_id": "a-bank"})


def test_accounts_are_isolated_between_people_and_joint_is_the_operators(w):
    c = w.ctx()
    for op in ("account_update", "account_archive", "account_restore"):
        args = {"account_id": "b-bank", "name": "Mine now"} if op == "account_update" else {"account_id": "b-bank"}
        with pytest.raises(OpError, match="not found"):
            do(op, c, "alice", args)                                                           # bob's account is just as unknown
    assert next(a for a in run(w.native.accounts("bob")) if a.id == "b-bank").name == "Bob current"
    for op, args in (("account_update", {"account_id": "a-joint", "name": "Ours"}), ("account_archive", {"account_id": "a-joint"})):
        with pytest.raises(OpError, match="operator"):
            do(op, c, "alice", args)


# ── securities ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_security_create_and_map_are_idempotent_and_personal(w):
    c = w.ctx()
    _, m1 = do("security_create", c, "alice", {"name": "Global fund", "currency": "EUR", "ticker": "GLBL", "exchange_mic": "XETR"})
    _, m2 = do("security_create", c, "alice", {"name": "Global fund", "currency": "EUR", "ticker": "GLBL", "exchange_mic": "XETR"})
    assert "added" in m1 and "already" in m2
    insts = run(w.ps.instruments("alice"))
    assert len(insts) == 1 and not run(w.ps.instruments("bob"))
    iid = insts[0].id
    _, m3 = do("security_map", c, "alice", {"instrument": iid, "scheme": "figi", "value": "bbg000000001"})
    _, m4 = do("security_map", c, "alice", {"instrument": iid, "scheme": "figi", "value": "BBG000000001"})
    assert "added" in m3 and "already" in m4
    with pytest.raises(OpError):
        do("security_map", w.ctx(), "bob", {"instrument": iid, "scheme": "figi", "value": "BBG000000002"})   # bob has no such security
    with pytest.raises(OpError):
        registry.OPS["security_map"].validate({"instrument": iid, "scheme": "wealthfolio", "value": "x"})
    with pytest.raises(OpError, match="ISIN"):
        do("security_create", c, "alice", {"name": "Bad", "currency": "EUR", "isin": "XX0000000000"})


def test_securities_need_the_native_portfolio(w, monkeypatch):
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    with pytest.raises(StaleRequest, match="native portfolio"):
        do("security_create", w.ctx(), "alice", {"name": "Fund", "currency": "EUR"})


# ── the link between a purchase and an outflow ─────────────────────────────────────────────────────────────────────────

def _setup(w, outflow=-502.5, qty="10", price="50.00", fee="1.00"):
    act = w.buy(qty=qty, price=price, fee=fee)
    tx = w.add_tx("alice", "a-bank", date(2026, 12, 9), outflow, "TRANSFER TO BROKER")
    return act, tx


def test_the_effect_is_stated_truthfully_when_the_transfers_filter_is_off(w):
    act, tx = _setup(w)
    c = w.ctx()
    c.transfers_flag = False
    prev, msg = do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    assert "keeps counting as spending" in prev and "keeps counting as spending" in msg and "stops counting" not in prev
    assert w.lot_cost() == Decimal("502.50")                         # the cost basis is right either way
    c2 = World()
    act2, tx2 = _setup(c2)
    on = c2.ctx()
    prev2, msg2 = do("security_link", on, "alice", {"activity_id": act2, "out_tx": tx2})
    assert "stops counting as spending" in prev2 and "counts as invested" in msg2.replace("stops counting as spending and ", "")


def test_link_closes_the_gap_with_the_fee_so_cost_basis_is_the_outflow(w):
    act, tx = _setup(w)                                              # 10 x 50 = 500 + fee 1.00; the bank paid 502.50
    assert w.lot_cost() == Decimal("501.00")
    c = w.ctx()
    prev, msg = do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    assert "invested" in prev and "linked" in msg
    assert w.lot_cost() == Decimal("502.50")                         # the cost basis is what was paid, to the cent
    tl = run(w.links.links("alice", ("confirmed",)))
    assert len(tl) == 1 and tl[0].kind == "investment" and tl[0].in_tx is None and tl[0].counterpart_account == "a-brk" and tl[0].out_tx == tx
    sl = run(w.security.links("alice", ("confirmed",)))
    assert len(sl) == 1 and sl[0].activity_id == act and sl[0].fee_before_cents == 100 and sl[0].fee_after_cents == 250 and sl[0].transfer_link_id == tl[0].id
    assert len([a for a in run(w.ps.activities("alice", ["a-brk"])) if a.supersedes]) == 1   # a correction row, the original stays


def test_link_is_idempotent_and_replays_safely(w):
    act, tx = _setup(w)
    c = w.ctx()
    do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    _, again = do("security_link", c, "alice", {"activity_id": act, "out_tx": tx}, rev=False)
    assert "Already linked" in again and len(run(w.links.links("alice", ("confirmed",)))) == 1
    assert len([a for a in run(w.ps.activities("alice", ["a-brk"])) if a.supersedes]) == 1
    # the screen may pass the CURRENT id of the purchase after our correction: still the same link
    cur = S.current_of(run(w.ps.activities("alice", ["a-brk"])), act)
    _, third = do("security_link", c, "alice", {"activity_id": cur.id, "out_tx": tx}, rev=False)
    assert "Already linked" in third and w.lot_cost() == Decimal("502.50")


def test_unlink_restores_both_sides_and_remembers_the_pair(w):
    act, tx = _setup(w)
    c = w.ctx()
    do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    link_id = run(w.security.links("alice", ("confirmed",)))[0].id
    _, msg = do("security_unlink", c, "alice", {"link_id": link_id})
    assert "counts as spending again" in msg
    assert w.lot_cost() == Decimal("501.00")                         # the fee is what it was
    assert not run(w.links.links("alice", ("auto", "confirmed")))
    assert [l.state for l in run(w.security.links("alice"))] == ["undone"]
    _, again = do("security_unlink", c, "alice", {"link_id": link_id}, rev=False)
    assert "Already unlinked" in again
    # the person may link again on purpose (an undone pair is not a ban)
    do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    assert w.lot_cost() == Decimal("502.50")


def test_link_refusals(w):
    act, tx = _setup(w)
    c = w.ctx()
    bad_amount = w.add_tx("alice", "a-bank", date(2026, 12, 9), -900.0, "OTHER")
    small = w.add_tx("alice", "a-bank", date(2026, 12, 9), -400.0, "SMALL")
    inflow = w.add_tx("alice", "a-bank", date(2026, 12, 9), 502.5, "REFUND")
    from_broker = w.add_tx("alice", "a-brk", date(2026, 12, 9), -502.5, "BROKER SIDE")
    for out, text in ((bad_amount, "larger"), (small, "smaller"), (inflow, "negative"), (from_broker, "other accounts")):
        with pytest.raises(OpError, match=text):
            do("security_link", c, "alice", {"activity_id": act, "out_tx": out})
    with pytest.raises(StaleRequest):
        do("security_link", c, "alice", {"activity_id": act, "out_tx": "ffffffffffff"})
    with pytest.raises(OpError, match="not found"):
        do("security_link", c, "alice", {"activity_id": "act-nope", "out_tx": tx})
    for bad in ({"activity_id": act, "out_tx": "xyz"}, {"activity_id": act}, {"activity_id": act, "out_tx": tx, "person": "bob"}):
        with pytest.raises(OpError):
            registry.OPS["security_link"].validate(dict(bad))


def test_one_purchase_and_one_outflow_in_at_most_one_live_link(w):
    act, tx = _setup(w)
    tx2 = w.add_tx("alice", "a-save", date(2026, 12, 9), -502.5, "SECOND")
    c = w.ctx()
    do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    with pytest.raises(StaleRequest):
        do("security_link", c, "alice", {"activity_id": act, "out_tx": tx2})
    act2 = w.buy(qty="50", price="10.00", fee="0", day=date(2026, 12, 11))
    with pytest.raises(StaleRequest):
        do("security_link", c, "alice", {"activity_id": act2, "out_tx": tx})                    # the outflow is taken


def test_a_crash_after_the_first_step_is_completed_by_replaying(w, monkeypatch):
    act, tx = _setup(w)
    c = w.ctx()
    real = S._set_fee

    async def boom(*a, **k):
        raise RuntimeError("process died")
    monkeypatch.setattr(S, "_set_fee", boom)
    with pytest.raises(RuntimeError):
        do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    assert len(run(w.links.links("alice", ("confirmed",)))) == 1 and not run(w.security.links("alice"))     # half done
    assert w.lot_cost() == Decimal("501.00")
    monkeypatch.setattr(S, "_set_fee", real)
    from dataclasses import replace
    w.rows["alice"] = [replace(t, categoria="Investimenti", tipo="investimento") for t in w.rows["alice"]]     # what the single filter does: it re-tags
    _, msg = do("security_link", c, "alice", {"activity_id": act, "out_tx": tx}, rev=False)
    assert "linked" in msg and w.lot_cost() == Decimal("502.50")
    assert len(run(w.links.links("alice", ("confirmed",)))) == 1 and len(run(w.security.links("alice", ("confirmed",)))) == 1


def test_a_crash_replay_also_works_when_the_movement_is_no_longer_listed(w, monkeypatch):
    act, tx = _setup(w)
    c = w.ctx()
    real = S._set_fee

    async def boom(*a, **k):
        raise RuntimeError("process died")
    monkeypatch.setattr(S, "_set_fee", boom)
    with pytest.raises(RuntimeError):
        do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    monkeypatch.setattr(S, "_set_fee", real)
    w.rows["alice"].clear()                                         # the feed no longer returns it: the crash-left link still names it
    do("security_link", c, "alice", {"activity_id": act, "out_tx": tx}, rev=False)
    assert w.lot_cost() == Decimal("502.50") and len(run(w.security.links("alice", ("confirmed",)))) == 1


def test_reject_is_remembered_and_proposals_are_derived(w):
    act, tx = _setup(w)
    c = w.ctx()
    ps = run(S.proposals(c, "alice"))
    assert len(ps) == 1 and ps[0]["activity_id"] == act and [x["out_tx"] for x in ps[0]["candidates"]] == [tx] and not ps[0]["ambiguous"]
    assert ps[0]["candidates"][0]["gap_cents"] == 150
    twin = w.add_tx("alice", "a-save", date(2026, 12, 9), -502.5, "TWIN")
    ps = run(S.proposals(c, "alice"))
    assert ps[0]["ambiguous"] and len(ps[0]["candidates"]) == 2                                    # shown, never resolved by the server
    _, m = do("security_reject", c, "alice", {"activity_id": act, "out_tx": tx})
    _, m2 = do("security_reject", c, "alice", {"activity_id": act, "out_tx": tx})
    assert "will not be proposed" in m and "Already rejected" in m2
    ps = run(S.proposals(c, "alice"))
    assert [x["out_tx"] for x in ps[0]["candidates"]] == [twin] and not ps[0]["ambiguous"]
    do("security_link", c, "alice", {"activity_id": act, "out_tx": twin})
    assert run(S.proposals(c, "alice")) == []                                                      # a linked purchase is not proposed again
    with pytest.raises(StaleRequest):
        do("security_reject", c, "alice", {"activity_id": act, "out_tx": twin})                    # linked: unlink first


def test_link_authz_two_people(w):
    act, tx = _setup(w)
    run(w.native.save_account(StoredAccount("b-brk", "bob", "Bob broker", "investment", "EUR", manual=True)))
    cb = w.ctx("bob")
    with pytest.raises(OpError, match="not found"):
        do("security_link", cb, "bob", {"activity_id": act, "out_tx": tx})                          # alice's purchase does not exist for bob
    c = w.ctx()
    do("security_link", c, "alice", {"activity_id": act, "out_tx": tx})
    lid = run(w.security.links("alice"))[0].id
    with pytest.raises(StaleRequest, match="does not exist"):
        do("security_unlink", cb, "bob", {"link_id": lid})                                         # bob cannot see or undo alice's link
    assert run(w.security.links("bob")) == [] and run(S.proposals(cb, "bob")) == []
    assert [l.state for l in run(w.security.links("alice"))] == ["confirmed"]
