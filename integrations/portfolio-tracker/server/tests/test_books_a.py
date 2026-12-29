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


# ── the allocation of an outflow to purchases ───────────────────────────────────────────────────────────────────────────

def _setup(w, outflow=-502.5, qty="10", price="50.00", fee="1.00", desc="TRANSFER TO BROKER WORLD"):
    act = w.buy(qty=qty, price=price, fee=fee)
    tx = w.add_tx("alice", "a-bank", date(2026, 12, 9), outflow, desc)
    return act, tx


def link(w, c, act, tx, amount=None, person="alice", ack=None, **kw):
    """The two steps of the sheet: prepare, then write with its revision and the warnings acknowledged."""
    o = registry.OPS["security_link"]
    args = {"activity_id": act, "out_tx": tx, **({"amount": amount} if amount else {})}
    clean = o.validate(args)
    prep = run(o.prepare(c, person, clean))
    sh = run(S.sheet(c, person, clean)) if prep.preview and "already" not in prep.preview else None
    warn = [x["code"] for x in (sh or {}).get("checks", []) if x["level"] == "warn"]
    clean = o.validate({**args, "ack": warn if ack is None else ack})
    clean["rev"] = prep.rev
    return sh, run(o.execute(c, person, clean))


def test_link_allocates_the_whole_outflow_and_closes_the_gap_with_the_fee(w):
    act, tx = _setup(w)                                              # 10 x 50 = 500 + fee 1.00; the bank paid 502.50
    assert w.lot_cost() == Decimal("501.00")
    sh, msg = link(w, w.ctx(), act, tx)
    assert "saved" in msg and "invested" in msg
    assert sh["allocation"]["amount_cents"] == 50250 and sh["effect"]["cost_basis_before_cents"] == 50100 and sh["effect"]["cost_basis_after_cents"] == 50250
    assert sh["effect"]["lots_created"] == 0 and sh["effect"]["fee_after_cents"] == 250 and sh["outflow"]["unallocated_after_cents"] == 0
    assert w.lot_cost() == Decimal("502.50")                         # the cost basis is what was paid, to the cent
    sl = run(w.security.links("alice", ("confirmed",)))
    assert len(sl) == 1 and sl[0].activity_id == act and sl[0].amount_cents == 50250 and sl[0].outflow_cents == 50250 and sl[0].currency == "EUR"
    assert len([a for a in run(w.ps.activities("alice", ["a-brk"])) if a.supersedes]) == 1   # a correction row, the original stays
    assert run(w.links.links("alice", ("confirmed",))) == []         # no transfer link: the allocation is its own overlay


def test_one_outflow_funds_several_purchases_and_the_sum_never_exceeds_it(w):
    tx = w.add_tx("alice", "a-bank", date(2026, 12, 9), -50000.0, "TRANSFER TO BROKER WORLD")
    acts = [w.buy(qty=str(q), price="1000.00", fee="0", day=date(2026, 12, 10)) for q in (10, 11, 12, 13, 14)]    # five purchases of ~10,000+
    c = w.ctx()
    for i, act in enumerate(acts[:4]):
        link(w, c, act, tx, amount=f"{10000 + 1000 * i}.00" if i else "10000.00")
    done = sum(l.amount_cents for l in run(w.security.links("alice", ("confirmed",))))
    assert done == 1000000 + 1100000 + 1200000 + 1300000
    sh = run(S.sheet(c, "alice", registry.OPS["security_link"].validate({"activity_id": acts[4], "out_tx": tx})))
    assert sh["outflow"]["allocated_before_cents"] == done and sh["allocation"]["amount_cents"] == 5000000 - done      # the default is what is left
    with pytest.raises(OpError, match="less left"):
        link(w, c, acts[4], tx, amount="4000.01")                                                                    # over-allocation is refused
    link(w, c, acts[4], tx, amount="4000.00")
    assert sum(l.amount_cents for l in run(w.security.links("alice", ("confirmed",)))) == 5000000                    # the whole outflow, never more


def test_one_purchase_is_funded_by_several_outflows_and_the_fee_is_corrected_when_funded(w):
    act = w.buy(qty="10", price="50.00", fee="1.00")                  # cost 501.00
    t1 = w.add_tx("alice", "a-bank", date(2026, 12, 9), -300.0, "TRANSFER TO BROKER WORLD")
    t2 = w.add_tx("alice", "a-save", date(2026, 12, 9), -202.0, "TRANSFER TO BROKER WORLD")
    c = w.ctx()
    sh1, _ = link(w, c, act, t1)
    assert any(x["code"] == "partial_purchase" for x in sh1["checks"]) and w.lot_cost() == Decimal("501.00")    # not funded yet: no correction
    sh2, _ = link(w, c, act, t2)
    assert sh2["funding"]["funded"] and w.lot_cost() == Decimal("502.00")                                       # 300 + 202 = 502: the fee closes the gap
    with pytest.raises(OpError, match="needs less|less left|nothing is left"):
        link(w, c, act, w.add_tx("alice", "a-bank", date(2026, 12, 9), -50.0, "TRANSFER TO BROKER WORLD"))        # the purchase is full


def test_warnings_must_be_acknowledged_and_a_rev_is_mandatory(w):
    act, tx = _setup(w, desc="VIR 4411")                              # nothing in the text points at the security or the broker
    c = w.ctx()
    o = registry.OPS["security_link"]
    clean = o.validate({"activity_id": act, "out_tx": tx})
    prep = run(o.prepare(c, "alice", clean))
    with pytest.raises(OpError, match="confirm the sheet first"):
        run(o.execute(c, "alice", dict(clean)))                       # no revision
    with pytest.raises(OpError, match="confirm each warning"):
        run(o.execute(c, "alice", {**clean, "rev": prep.rev}))        # revision but no acknowledgement of «no_hint»
    assert not run(w.security.links("alice"))
    run(o.execute(c, "alice", {**o.validate({"activity_id": act, "out_tx": tx, "ack": ["no_hint", "fee_correction"]}), "rev": prep.rev}))
    assert len(run(w.security.links("alice", ("confirmed",)))) == 1


def test_the_agent_may_only_propose_never_confirm(w):
    act, tx = _setup(w)
    c = w.ctx(actor="agent_card")
    o = registry.OPS["security_link"]
    clean = o.validate({"activity_id": act, "out_tx": tx})
    for fn in (o.prepare, o.execute):
        with pytest.raises(OpError, match="agent may only propose"):
            run(fn(c, "alice", {**clean, "rev": "x"}))
    for name in ("security_unlink", "security_reject"):
        with pytest.raises(OpError, match="agent may only propose"):
            run(registry.OPS[name].prepare(c, "alice", registry.OPS[name].validate({"link_id": 1} if name == "security_unlink" else {"activity_id": act, "out_tx": tx})))
    assert run(S.proposals(w.ctx(), "alice"))                         # the proposals themselves are readable


def test_link_is_idempotent_and_replays_safely(w):
    act, tx = _setup(w)
    c = w.ctx()
    link(w, c, act, tx)
    _, again = link(w, c, act, tx)
    assert "Already linked" in again and len(run(w.security.links("alice", ("confirmed",)))) == 1
    assert len([a for a in run(w.ps.activities("alice", ["a-brk"])) if a.supersedes]) == 1
    cur = S.current_of(run(w.ps.activities("alice", ["a-brk"])), act)             # the screen may pass the CURRENT id after our correction
    _, third = link(w, c, cur.id, tx)
    assert "Already linked" in third and w.lot_cost() == Decimal("502.50")
    with pytest.raises(StaleRequest, match="another amount"):
        link(w, c, act, tx, amount="100.00")


def test_unlink_restores_both_sides_and_remembers_the_pair(w):
    act, tx = _setup(w)
    c = w.ctx()
    link(w, c, act, tx)
    lid = run(w.security.links("alice", ("confirmed",)))[0].id
    _, msg = do("security_unlink", c, "alice", {"link_id": lid})
    assert "counts as spending again" in msg and w.lot_cost() == Decimal("501.00")
    assert [l.state for l in run(w.security.links("alice"))] == ["undone"]
    _, again = do("security_unlink", c, "alice", {"link_id": lid}, rev=False)
    assert "Already unlinked" in again
    link(w, c, act, tx)                                               # an undone pair is not a ban
    assert w.lot_cost() == Decimal("502.50")


def test_undoing_one_of_two_allocations_keeps_the_other_and_recomputes_the_fee(w):
    act = w.buy(qty="10", price="50.00", fee="1.00")
    t1 = w.add_tx("alice", "a-bank", date(2026, 12, 9), -300.0, "TRANSFER TO BROKER WORLD")
    t2 = w.add_tx("alice", "a-save", date(2026, 12, 9), -202.0, "TRANSFER TO BROKER WORLD")
    c = w.ctx()
    link(w, c, act, t1)
    link(w, c, act, t2)
    assert w.lot_cost() == Decimal("502.00")
    second = [l for l in run(w.security.links("alice", ("confirmed",))) if l.out_tx == t2][0]
    do("security_unlink", c, "alice", {"link_id": second.id})
    assert w.lot_cost() == Decimal("501.00") and len(run(w.security.links("alice", ("confirmed",)))) == 1       # not funded any more: the declared fee


def test_link_refusals(w):
    act, tx = _setup(w)
    c = w.ctx()
    from_broker = w.add_tx("alice", "a-brk", date(2026, 12, 9), -502.5, "BROKER SIDE")
    inflow = w.add_tx("alice", "a-bank", date(2026, 12, 9), 502.5, "REFUND")
    for out, text in ((inflow, "negative"), (from_broker, "other accounts")):
        with pytest.raises(OpError, match=text):
            link(w, c, act, out)
    with pytest.raises(StaleRequest):
        link(w, c, act, "ffffffffffff")
    with pytest.raises(OpError, match="not found"):
        link(w, c, "act-nope", tx)
    for bad in ({"activity_id": act, "out_tx": "xyz"}, {"activity_id": act}, {"activity_id": act, "out_tx": tx, "person": "bob"},
                {"activity_id": act, "out_tx": tx, "amount": 1.5}, {"activity_id": act, "out_tx": tx, "amount": "0"},
                {"activity_id": act, "out_tx": tx, "amount": "10.001"}, {"activity_id": act, "out_tx": tx, "ack": "no_hint"}):
        with pytest.raises(OpError):
            registry.OPS["security_link"].validate(dict(bad))


def test_a_transfer_between_own_accounts_and_a_foreign_currency_are_not_allocated(w):
    act, tx = _setup(w)
    from finance_agent.plan.types import Link
    run(w.links.save_link("alice", Link(0, "alice", tx, "bbbbbbbbbbbb", None, "internal", "confirmed", 1.0, (), 50250, "a-bank", "a-save", None, None)))
    with pytest.raises(StaleRequest, match="transfer between your own accounts"):
        link(w, w.ctx(), act, tx)
    w2 = World()
    act2, tx2 = _setup(w2)
    run(w2.native.save_account(StoredAccount("a-bank", "alice", "Current", "bank", "USD", manual=True)))
    with pytest.raises(OpError, match="different currencies"):
        link(w2, w2.ctx(), act2, tx2)


def test_the_effect_is_stated_truthfully_when_the_transfers_filter_is_off(w):
    act, tx = _setup(w)
    c = w.ctx()
    c.transfers_flag = False
    sh, msg = link(w, c, act, tx)
    assert "keeps counting as spending" in msg and "stops counting" not in msg
    assert w.lot_cost() == Decimal("502.50")                         # the cost basis is right either way


def test_a_crash_after_the_allocation_is_completed_by_replaying(w, monkeypatch):
    act, tx = _setup(w)
    c = w.ctx()
    real = S._set_fee

    async def boom(*a, **k):
        raise RuntimeError("process died")
    monkeypatch.setattr(S, "_set_fee", boom)
    with pytest.raises(RuntimeError):
        link(w, c, act, tx)
    assert len(run(w.security.links("alice", ("confirmed",)))) == 1 and w.lot_cost() == Decimal("501.00")   # half done
    monkeypatch.setattr(S, "_set_fee", real)
    w.rows["alice"].clear()                                           # even if the feed no longer lists the movement
    o = registry.OPS["security_link"]
    w.add_tx("alice", "a-bank", date(2026, 12, 9), -502.5, "TRANSFER TO BROKER WORLD")
    run(o.execute(c, "alice", {**o.validate({"activity_id": act, "out_tx": tx}), "rev": "any"}))
    assert w.lot_cost() == Decimal("502.50") and len(run(w.security.links("alice", ("confirmed",)))) == 1


def test_proposals_are_ranked_partial_aware_and_never_applied(w):
    act = w.buy(qty="10", price="50.00", fee="1.00")                  # needs 501.00
    full = w.add_tx("alice", "a-bank", date(2026, 12, 9), -501.0, "VIR TRANSFER TO BROKER WORLD")
    part = w.add_tx("alice", "a-save", date(2026, 12, 9), -200.0, "VIR 7788")
    far = w.add_tx("alice", "a-save", date(2026, 11, 28), -501.0, "VIR 9900")
    c = w.ctx()
    ps = run(S.proposals(c, "alice"))
    assert len(ps) == 1 and ps[0]["needed_cents"] == 50100
    order = [x["out_tx"] for x in ps[0]["candidates"]]
    assert order == [full, part, far]                                                      # amount + hint first, a partial cover next, 12 days away last
    assert ps[0]["candidates"][1]["suggested_amount_cents"] == 20000 and ps[0]["candidates"][0]["reasons"]
    assert not run(w.security.links("alice"))                                                # nothing was linked
    link(w, c, act, part, amount="200.00")
    ps2 = run(S.proposals(c, "alice"))
    assert ps2[0]["needed_cents"] == 30100 and ps2[0]["candidates"][0]["out_tx"] == full and ps2[0]["candidates"][0]["suggested_amount_cents"] == 30100
    do("security_reject", c, "alice", {"activity_id": act, "out_tx": full})
    assert full not in [x["out_tx"] for p in run(S.proposals(c, "alice")) for x in p["candidates"]]               # a rejected pair is not proposed again


def test_the_ranker_is_the_documented_formula():
    from finance_agent.books.ranker import Outflow, Purchase, PythonRanker
    p = Purchase(date(2026, 12, 10), 100000, 500, isin="IE0000000009", name="World fund")
    r = PythonRanker().rank(p, [Outflow("a", date(2026, 12, 10), 100000, "IE0000000009 BUY"), Outflow("b", date(2026, 12, 20), 50000, "x"),
                                Outflow("c", date(2026, 12, 10), 900000, "x")])
    got = {x.tx_id: x for x in r}
    assert got["a"].score == round(0.40 * 1 + 0.35 * 1 + 0.25 * 0.5, 4) and got["a"].suggested_cents == 100000
    assert got["b"].score == round(0.40 * 0 + 0.35 * (0.4 + 0.4 * 0.5) + 0, 4)
    assert got["c"].score == round(0.40 + 0.35 * 0.7, 4) and got["c"].suggested_cents == 100000
    assert [x.tx_id for x in r] == ["a", "c", "b"] and PythonRanker().rank(p, []) == []


def test_link_authz_two_people(w):
    act, tx = _setup(w)
    run(w.native.save_account(StoredAccount("b-brk", "bob", "Bob broker", "investment", "EUR", manual=True)))
    cb = w.ctx("bob")
    with pytest.raises(OpError, match="not found"):
        link(w, cb, act, tx, person="bob")                                                   # alice's purchase does not exist for bob
    link(w, w.ctx(), act, tx)
    lid = run(w.security.links("alice"))[0].id
    with pytest.raises(StaleRequest, match="does not exist"):
        do("security_unlink", cb, "bob", {"link_id": lid})                                   # bob cannot see or undo alice's allocation
    assert run(w.security.links("bob")) == [] and run(S.proposals(cb, "bob")) == []
    assert [l.state for l in run(w.security.links("alice"))] == ["confirmed"]


def test_the_store_enforces_both_caps_itself():
    from finance_agent.books.store_a import MemorySecurity, OverAllocated, SecLink
    s = MemorySecurity()

    def al(act, out, amt):
        return SecLink(0, "alice", act, "brk", out, "bank", None, amt, 1000, "EUR", act, "confirmed")
    run(s.allocate("alice", al("a1", "o1", 600), 1000, 1000))
    with pytest.raises(OverAllocated):
        run(s.allocate("alice", al("a2", "o1", 401), 1000, 1000))                           # the outflow
    with pytest.raises(OverAllocated):
        run(s.allocate("alice", al("a1", "o2", 401), 1000, 1000))                           # the purchase
    run(s.allocate("alice", al("a2", "o1", 400), 1000, 1000))
    run(s.allocate("alice", al("a2", "o1", 400), 1000, 1000))                               # the same pair again is the same row
    assert len(run(s.links("alice", ("confirmed",)))) == 2
    assert run(s.links("bob")) == []


def test_account_update_sets_the_institution_of_any_non_joint_account(w):
    c = w.ctx()
    do("account_update", c, "alice", {"account_id": "a-brk", "institution": "Example Broker"})
    assert next(a for a in run(w.native.accounts("alice")) if a.id == "a-brk").institution == "Example Broker"
    _, again = do("account_update", c, "alice", {"account_id": "a-brk", "institution": "Example Broker"})
    assert "already" in again
    with pytest.raises(OpError):
        registry.OPS["account_update"].validate({"account_id": "a-brk", "institution": "x" * 61})
