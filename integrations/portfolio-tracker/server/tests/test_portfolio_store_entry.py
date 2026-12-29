# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P3: instruments and identifier mapping, statement/CSV import (preview then commit, idempotent), manual entry and
approved writes, the repeatable recompute and the CLI. Invented people, tickers, accounts and amounts only; both store backends."""
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from market_p2 import Net, install
from portfolio_store_support import D, make_backend, run

from finance_agent.market import core
from finance_agent.market import registry as R
from finance_agent.native.portfolio import cli as CLI
from finance_agent.native.portfolio import entry as E
from finance_agent.native.portfolio import importer_roles as IR
from finance_agent.native.portfolio import instruments as INS
from finance_agent.native.portfolio import pricesync as PSY
from finance_agent.native.portfolio import recompute as RC
from finance_agent.native.portfolio.lots import EngineConfig, replay
from finance_agent.native.portfolio.store import (Instrument, MemoryPortfolioStore, PortfolioError, StoredPrice)
from finance_agent.native.portfolio.types import ActivityType, CostMethod, PriceKind, PricePoint, ValueStatus
from finance_agent.native.portfolio.valuation import daily_series

CAROL, DAVE = "carol", "dave"


def isin(body="XX000000000"):
    for c in "0123456789":
        if core.isin_ok(body + c):
            return body + c
    raise AssertionError


ISIN_A, ISIN_B = isin("XX000000001"), isin("XX000000002")


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")


class Resolver:
    """Scripted listing resolver: identifier -> candidates (an invented market)."""

    def __init__(self, table):
        self.table, self.asked = table, []

    async def candidates(self, scheme, value):
        self.asked.append((scheme, value))
        return list(self.table.get(value, []))


ZZAA = INS.Candidate("ZZAA", "Atlas World Equity ETF", "Xetra", "XETR", "EUR", "yahoo", "etf")
MARKET = Resolver({"ZZAA": [ZZAA], ISIN_B: [INS.Candidate("ZZBB.DE", "Borealis Bond Fund", "Xetra", "XETR", "EUR", "yahoo"),
                                            INS.Candidate("ZZBB.AS", "Borealis Bond Fund", "Amsterdam", "XAMS", "EUR", "yahoo")]})

CSV = """Date,Type,Symbol,Quantity,Price,Amount,Fee,Tax,Currency
2026-03-02,Deposit,,,,5000,,,EUR
2026-03-03,Buy,ZZAA,10,100.00,1001.00,1.00,,EUR
2026-03-03,Buy,ZZAA,10,100.00,1001.00,1.00,,EUR
2026-03-10,Dividend,ZZAA,,,4.20,,1.80,EUR
2026-04-01,Sell,ZZAA,5,110.00,549.00,1.00,,EUR
"""


# ── instruments ──────────────────────────────────────────────────────────────

def test_a_bad_isin_is_refused_before_anything_is_looked_up(be):
    async def go():
        bad = ISIN_A[:-1] + str((int(ISIN_A[-1]) + 1) % 10)
        r = await INS.resolve(be.store, CAROL, bad, resolvers=[MARKET])
        with pytest.raises(PortfolioError):
            await INS.create_instrument(be.store, CAROL, currency="EUR", isin=bad)
        return r, MARKET.asked
    r, asked = run(go())
    assert r.status == "invalid" and asked == []


def test_the_persons_own_mapping_wins_then_the_market_and_one_listing_creates_the_instrument(be):
    async def go():
        mine = await INS.create_instrument(be.store, CAROL, currency="EUR", name="Atlas World Equity ETF", isin=ISIN_A, ticker="ZZAA", exchange_mic="XETR")
        again = await INS.create_instrument(be.store, CAROL, currency="EUR", isin=ISIN_A, ticker="ZZAA", exchange_mic="XETR")
        hit = await INS.resolve(be.store, CAROL, ISIN_A, resolvers=[Resolver({})])
        other = await INS.resolve(be.store, DAVE, ISIN_A, resolvers=[Resolver({})])                   # dave has nothing: a different person
        new = await INS.resolve(be.store, CAROL, "ZZAA ", scheme="ticker", currency="EUR", resolvers=[MARKET])
        return mine, again, hit, other, new, await be.store.instruments(CAROL)
    mine, again, hit, other, new, insts = run(go())
    assert mine.id == again.id and hit.status == "resolved" and hit.instrument_id == mine.id
    assert other.status == "unresolved" and new.status == "resolved" and mine.listing == "ZZAA@XETR"
    assert len(insts) == 1                                                                             # the same security is one instrument


def test_an_ambiguous_identifier_is_never_auto_picked_it_waits_for_the_persons_choice(be):
    async def go():
        r = await INS.resolve(be.store, CAROL, ISIN_B, currency="EUR", resolvers=[MARKET])
        waiting = await be.store.unresolved(CAROL)
        none = await be.store.instruments(CAROL)
        chosen = await INS.confirm(be.store, CAROL, "isin", ISIN_B, r.candidates[1])
        after = await INS.resolve(be.store, CAROL, ISIN_B, resolvers=[Resolver({})])
        return r, waiting, none, chosen, after, await be.store.unresolved(CAROL)
    r, waiting, none, chosen, after, left = run(go())
    assert r.status == "ambiguous" and len(r.candidates) == 2 and none == [] and len(waiting) == 1
    assert chosen.ticker == "ZZBB.AS" and after.status == "resolved" and after.instrument_id == chosen.id and left == []


def test_no_listing_found_is_unresolved_and_a_preview_resolution_writes_nothing(be):
    async def go():
        r = await INS.resolve(be.store, CAROL, "NOSUCH", currency="EUR", resolvers=[MARKET])
        pending = await INS.resolve(be.store, CAROL, "ZZAA", currency="EUR", resolvers=[MARKET], create=False)
        amb = await INS.resolve(be.store, CAROL, ISIN_B, currency="EUR", resolvers=[MARKET], create=False)
        return r, pending, amb, await be.store.instruments(CAROL), await be.store.unresolved(CAROL)
    r, pending, amb, insts, unres = run(go())
    assert r.status == "unresolved" and pending.status == "resolved" and pending.pending.ticker == "ZZAA" and amb.status == "ambiguous"
    assert insts == [] and [u["value"] for u in unres] == ["NOSUCH"]                                   # only the real run stored its question


def test_the_same_fund_on_two_exchanges_is_one_security_with_two_listings(be):
    async def go():
        a = await INS.create_instrument(be.store, CAROL, currency="EUR", isin=ISIN_A, ticker="ZZAA", exchange_mic="XETR")
        b = await INS.create_instrument(be.store, CAROL, currency="GBP", isin=ISIN_A, ticker="ZZAA", exchange_mic="XLON")
        return a, b
    a, b = run(go())
    assert a.id == b.id and a.listing == "ZZAA@XETR" and b.currency == "EUR"             # found by its ISIN: the instrument is the security
    assert b.listing == "ZZAA@XETR" and b.exchange_mic == "XETR" and b.ticker == "ZZAA"   # a second broker's row never moves what is priced


def test_a_second_row_for_a_known_security_keeps_its_listing_currency_and_kind_and_only_adds_aliases(be):
    async def go():
        first = await INS.create_instrument(be.store, CAROL, currency="EUR", kind="etf", name="Atlas World Equity ETF", isin=ISIN_A, ticker="ZZAA", exchange_mic="XETR")
        second = await INS.create_instrument(be.store, CAROL, currency="GBP", kind="equity", isin=ISIN_A, ticker="ZZAA.L", exchange_mic="XLON", figi="BBG000000001")
        stored = await be.store.instrument(CAROL, first.id)
        return first, second, stored, await be.store.find_alias(CAROL, "ticker", "ZZAA.L", "XLON"), await be.store.find_alias(CAROL, "figi", "BBG000000001")
    first, second, stored, london, figi = run(go())
    assert (stored.listing, stored.currency, stored.kind, stored.ticker, stored.exchange_mic) == ("ZZAA@XETR", "EUR", "etf", "ZZAA", "XETR")
    assert second.id == first.id == stored.id and london == first.id and figi == first.id and stored.figi == "BBG000000001" and stored.name


def test_a_bare_ticker_in_a_statement_resolves_to_the_instrument_without_any_network(be):
    async def go():
        await INS.create_instrument(be.store, CAROL, currency="EUR", ticker="ZZAA", exchange_mic="XETR")
        a = await INS.resolve(be.store, CAROL, "zzaa", scheme="ticker")
        other = await INS.create_instrument(be.store, CAROL, currency="USD", ticker="ZZAA", exchange_mic="XNYS")      # same ticker, another security
        b = await INS.resolve(be.store, CAROL, "ZZAA", scheme="ticker")
        return a, other, b
    a, other, b = run(go())
    assert a.status == "resolved" and b.instrument_id == a.instrument_id != other.id        # the bare alias is never stolen by a later listing


# ── import: preview, commit, idempotence ─────────────────────────────────────

async def acct(be, person=CAROL, account="acc-1"):
    await be.account(person, account)
    return account


def test_a_preview_writes_nothing_and_says_what_a_commit_would_do(be):
    async def go():
        await acct(be)
        plan = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
        return plan, await be.store.activities(CAROL), await be.store.instruments(CAROL), await be.store.unresolved(CAROL)
    plan, acts, insts, unres = run(go())
    assert plan.summary() == {"new": 5, "already_present": 0, "doubtful": 0, "instruments_to_resolve": 0, "blocked_rows": 0,
                              "bad_lines": 0, "plan_id": plan.plan_id}
    assert acts == [] and insts == [] and unres == [] and [i.ticker for i in plan.pending_instruments] == ["ZZAA"]


def test_commit_imports_exactly_the_preview_and_a_reimport_adds_nothing(be):
    async def go():
        await acct(be)
        plan = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
        res = await IR.commit_import(be.store, CAROL, plan, expect_plan_id=plan.plan_id, expect_new=5)
        again = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
        res2 = await IR.commit_import(be.store, CAROL, again, expect_plan_id=again.plan_id)
        return res, again, res2, await be.store.activities(CAROL), await be.store.instruments(CAROL), await be.store.account(CAROL, "acc-1")
    res, again, res2, acts, insts, a = run(go())
    assert (res.inserted, res.already_present, res.instruments_created) == (5, 0, 1)
    assert again.summary()["new"] == 0 and again.summary()["already_present"] == 5 and res2.inserted == 0
    assert len(acts) == 5 and len(insts) == 1 and a.dirty_from == date(2026, 3, 2)
    buys = [x for x in acts if x.type == ActivityType.BUY]
    assert len(buys) == 2 and buys[0].fingerprint != buys[1].fingerprint                  # two identical same-day trades stay two
    assert buys[0].unit_price == D("100") and buys[0].fee == D("1") and buys[0].amount == D("1001") and buys[0].instrument == insts[0].id


def test_an_overlapping_statement_adds_only_the_new_rows(be):
    later = """Date,Type,Symbol,Quantity,Price,Amount,Fee,Tax,Currency
2026-03-03,Buy,ZZAA,10,100.00,1001.00,1.00,,EUR
2026-03-03,Buy,ZZAA,10,100.00,1001.00,1.00,,EUR
2026-04-01,Sell,ZZAA,5,110.00,549.00,1.00,,EUR
2026-04-20,Deposit,,,,300,,,EUR
"""

    async def go():
        await acct(be)
        for text in (CSV, later):
            plan = await IR.plan_import(be.store, CAROL, "acc-1", text, resolvers=[MARKET])
            await IR.commit_import(be.store, CAROL, plan, expect_plan_id=plan.plan_id)
        return await be.store.activities(CAROL)
    assert len(run(go())) == 6                                                           # 5 + the one new deposit


def test_a_row_that_looks_like_one_already_held_is_doubtful_and_only_imported_when_accepted(be):
    shifted = """Date,Type,Symbol,Quantity,Price,Amount,Fee,Tax,Currency
2026-04-03,Sell,ZZAA,5,110.00,549.00,1.00,,EUR
2026-04-03,Sell,ZZAA,5,110.00,550.00,1.00,,EUR
"""

    async def go():
        await acct(be)
        p1 = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
        await IR.commit_import(be.store, CAROL, p1, expect_plan_id=p1.plan_id)
        p2 = await IR.plan_import(be.store, CAROL, "acc-1", shifted, resolvers=[MARKET])
        skipped = await IR.commit_import(be.store, CAROL, p2, expect_plan_id=p2.plan_id)
        n_after_skip = len(await be.store.activities(CAROL))
        accepted = await IR.commit_import(be.store, CAROL, p2, expect_plan_id=p2.plan_id, accept_doubtful=[p2.doubtful[0][0].fingerprint])
        return p2, skipped, n_after_skip, accepted, len(await be.store.activities(CAROL))
    p2, skipped, n_after_skip, accepted, n = run(go())
    assert len(p2.doubtful) == 1 and len(p2.new) == 1                                     # the 550 amount is NOT fuzzy: it is a new row
    assert skipped.inserted == 1 and skipped.doubtful_skipped == 1 and n_after_skip == 6 and accepted.inserted == 1 and n == 7


def test_an_unresolved_instrument_stops_only_its_own_rows_and_a_later_choice_releases_them(be):
    text = f"""Date,Type,Symbol,Quantity,Price,Amount,Fee,Tax,Currency
2026-03-02,Deposit,,,,5000,,,EUR
2026-03-03,Buy,ZZAA,10,100.00,1000.00,,,EUR
2026-03-04,Buy,{ISIN_B},4,25.00,100.00,,,EUR
2026-03-05,Buy,NOSUCH,1,10.00,10.00,,,EUR
"""

    async def go():
        await acct(be)
        p = await IR.plan_import(be.store, CAROL, "acc-1", text, resolvers=[MARKET])
        res = await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        left = len(await be.store.activities(CAROL))
        await INS.confirm(be.store, CAROL, "isin", ISIN_B, MARKET.table[ISIN_B][0])
        p2 = await IR.plan_import(be.store, CAROL, "acc-1", text, resolvers=[MARKET])
        await IR.commit_import(be.store, CAROL, p2, expect_plan_id=p2.plan_id)
        return p, res, left, p2, len(await be.store.activities(CAROL))
    p, res, left, p2, total = run(go())
    assert p.summary()["instruments_to_resolve"] == 2 and p.summary()["blocked_rows"] == 2 and len(p.new) == 2 and left == 2
    assert p2.summary()["instruments_to_resolve"] == 1 and total == 3                      # the ISIN row came through, NOSUCH still waits
    assert all("ZZBB" not in json.dumps(p.summary()) for _ in [0])                         # the summary names nobody


def test_an_import_feeds_the_one_tap_queue_with_its_candidates_only_at_commit(be):
    text = f"""Date,Type,Symbol,Quantity,Price,Amount
2026-03-04,Buy,{ISIN_B},4,25.00,100.00
2026-03-05,Buy,NOSUCH,1,10.00,10.00
"""

    async def go():
        await acct(be)
        p = await IR.plan_import(be.store, CAROL, "acc-1", text, IR.RoleMapping(columns={"date": "Date", "type": "Type", "symbol": "Symbol",
                                 "quantity": "Quantity", "unit_price": "Price", "amount": "Amount"}, default_currency="EUR"), resolvers=[MARKET])
        before = await be.store.unresolved(CAROL)
        await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        return before, await be.store.unresolved(CAROL), await be.store.unresolved(DAVE)
    before, after, dave = run(go())
    assert before == [] and dave == [] and {u["value"]: len(u["candidates"]) for u in after} == {ISIN_B: 2, "NOSUCH": 0}


def test_unknown_labels_and_bad_dates_are_listed_and_the_rest_is_imported(be):
    text = """Date,Type,Symbol,Quantity,Price,Amount,Fee,Tax,Currency
2026-03-02,Deposit,,,,5000,,,EUR
2026-13-45,Deposit,,,,10,,,EUR
2026-03-04,Gizmo,ZZAA,1,1,1,,,EUR
2026-03-05,Buy,ZZAA,,,,,,EUR
"""

    async def go():
        await acct(be)
        return await IR.plan_import(be.store, CAROL, "acc-1", text, resolvers=[MARKET])
    p = run(go())
    assert len(p.new) == 1 and len(p.errors) == 3 and any("'Gizmo'" in e and "type_map" in e for e in p.errors)
    assert any("bad or missing date" in e for e in p.errors) and any("without a quantity" in e for e in p.errors)


def test_commit_refuses_a_plan_that_is_not_the_previewed_one(be):
    async def go():
        await acct(be)
        p = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
        for bad in (dict(expect_plan_id="0" * 24), dict(expect_plan_id=p.plan_id, expect_new=4), dict(expect_plan_id=p.plan_id, expect_doubtful=1)):
            with pytest.raises(PortfolioError):
                await IR.commit_import(be.store, CAROL, p, **bad)
        p.new.pop()                                                                          # tampered after the preview
        with pytest.raises(PortfolioError):
            await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        return await be.store.activities(CAROL)
    assert run(go()) == []


def test_somebody_elses_account_cannot_be_imported_into(be):
    async def go():
        await acct(be)
        with pytest.raises(PortfolioError):
            await IR.plan_import(be.store, DAVE, "acc-1", CSV, resolvers=[MARKET])
    run(go())


def test_a_mapping_with_decimal_commas_semicolons_and_a_broker_vocabulary_round_trips_through_json(be):
    """An INVENTED broker export in Italian words: the mechanism, not a broker list (SPEC 942.8.1)."""
    text = """Estratto conto di esempio
Data;Operazione;Titolo;Quantità;Prezzo;Importo;Commissioni;Valuta
02/03/2026;Versamento;;;;5.000,00;;EUR
03/03/2026;Acquisto;ZZAA;10;100,50;1.006,00;1,00;EUR
10/03/2026;Cedola;ZZAA;;;3,10;;EUR
"""
    mapping = {"columns": {"date": "Data", "type": "Operazione", "symbol": "Titolo", "quantity": "Quantità", "unit_price": "Prezzo",
                           "amount": "Importo", "fee": "Commissioni", "currency": "Valuta"},
               "type_map": {"Versamento": "DEPOSIT", "Acquisto": "BUY", "Cedola": "DIVIDEND"}, "delimiter": ";", "decimal": ",",
               "date_format": "%d/%m/%Y", "skip_lines": 1}

    async def go():
        await acct(be)
        m = IR.RoleMapping.from_dict(json.loads(json.dumps(mapping)))
        p = await IR.plan_import(be.store, CAROL, "acc-1", text, m, resolvers=[MARKET])
        await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        return await be.store.activities(CAROL)
    acts = run(go())
    assert [a.type for a in acts] == [ActivityType.DEPOSIT, ActivityType.BUY, ActivityType.DIVIDEND]
    assert acts[0].amount == D("5000") and acts[1].unit_price == D("100.50") and acts[1].amount == D("1006") and acts[1].fee == D("1")
    assert all(isinstance(a.amount, Decimal) for a in acts)


def test_a_mapping_that_names_an_unknown_role_or_type_is_refused():
    with pytest.raises(IR.RoleError):
        IR.RoleMapping.from_dict({"columns": {"date": "d", "colour": "c"}})
    with pytest.raises(IR.RoleError):
        IR.RoleMapping.from_dict({"columns": {"date": "d"}, "type_map": {"x": "SWAP"}})
    with pytest.raises(IR.RoleError):
        IR.RoleMapping.from_dict({"columns": {"type": "t"}})


def test_the_header_guess_reads_a_generic_export_and_a_cash_statement_is_deposits_and_withdrawals(be):
    m = IR.guess_mapping(CSV)
    assert m is not None and m.columns["symbol"] == "Symbol" and m.columns["unit_price"] == "Price" and m.decimal == "."
    cash = "Date,Amount,Currency\n2026-03-02,1000.50,EUR\n2026-03-09,-200.25,EUR\n"

    async def go():
        await acct(be)
        p = await IR.plan_import(be.store, CAROL, "acc-1", cash)
        await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        return await be.store.activities(CAROL)
    acts = run(go())
    assert [(a.type, a.amount) for a in acts] == [(ActivityType.DEPOSIT, D("1000.5")), (ActivityType.WITHDRAWAL, D("200.25"))]
    async def unreadable():
        await acct(be)
        await IR.plan_import(be.store, CAROL, "acc-1", "nothing,useful\n1,2\n")
    with pytest.raises(IR.RoleError):
        run(unreadable())


def test_decimals_are_exact_and_never_float():
    for text, dec, want in (("1,234.56", ".", "1234.56"), ("1.234,56", ",", "1234.56"), ("(5)", ".", "-5"), ("5-", ".", "-5"), ("0.1", ".", "0.1"),
                            ("12345678.12345678", ".", "12345678.12345678")):
        assert IR.parse_decimal(text, dec) == Decimal(want)
    assert IR.parse_decimal("", ".") is None and IR.parse_decimal("abc", ".") is None
    assert IR.parse_decimal("0.1") + IR.parse_decimal("0.2") == Decimal("0.3")


def test_a_split_row_imports_with_its_ratio(be):
    text = "Date,Type,Symbol,Ratio\n2026-04-01,Split,ZZAA,2\n"

    async def go():
        await acct(be)
        p = await IR.plan_import(be.store, CAROL, "acc-1", text, IR.RoleMapping(columns={"date": "Date", "type": "Type", "symbol": "Symbol", "ratio": "Ratio"}), resolvers=[MARKET])
        await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        return (await be.store.activities(CAROL))[0]
    a = run(go())
    assert a.type == ActivityType.SPLIT and a.split_ratio == D(2)


# ── manual entry and approved writes ─────────────────────────────────────────

def args(**kw):
    base = dict(account_id="acc-1", day=date(2026, 3, 3), type="BUY", instrument="ins-a", quantity="10", unit_price="100", amount="1000", currency="EUR")
    base.update(kw)
    return E.ActivityArgs(**base)


async def with_inst(be):
    await acct(be)
    await be.store.save_instrument(replace(Instrument("ins-a", CAROL, "EUR", ticker="ZZAA", exchange_mic="XETR"), listing="ZZAA@XETR"))


def test_everything_is_off_unless_both_flags_are_on(be, monkeypatch):
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED", raising=False)
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED", raising=False)
    async def go():
        await with_inst(be)
        with pytest.raises(E.Disabled):
            await E.create_activity(be.store, CAROL, args())
        with pytest.raises(E.Disabled):
            await E.execute_approved(be.store, "finance_activity_create", CAROL, args().model_dump())
        return await be.store.activities(CAROL)
    assert run(go()) == []


def test_manual_entry_validates_and_two_identical_trades_need_their_own_rank(be, on):
    async def go():
        await with_inst(be)
        r1 = await E.create_activity(be.store, CAROL, args())
        with pytest.raises(PortfolioError):
            await E.create_activity(be.store, CAROL, args())                                  # the same trade twice: refused
        r2 = await E.create_activity(be.store, CAROL, args(rank=1))                           # a deliberate second identical trade
        for bad in (args(quantity="0"), args(instrument=None), args(type="SPLIT", split_ratio=None), args(type="SELL", subtype="odd"),
                    args(type="DEPOSIT", instrument=None, amount="-5"), args(currency="EU"), args(instrument="ins-unknown", rank=2),
                    args(type="ADJUSTMENT", subtype=None), args(type="CONVERSION", pair_id=None, amount="5"), args(type="TRANSFER_IN", flow="internal", pair_id=None)):
            with pytest.raises(PortfolioError):
                await E.create_activity(be.store, CAROL, bad)
        with pytest.raises(PortfolioError):
            await E.create_activity(be.store, DAVE, args(rank=3))                             # not his account
        return r1, r2, await be.store.activities(CAROL)
    r1, r2, acts = run(go())
    assert r1["activity_id"] != r2["activity_id"] and len(acts) == 2 and acts[0].seq == 0 and acts[1].seq == 1


def test_floats_extra_fields_and_negative_magnitudes_never_reach_the_ledger():
    with pytest.raises(ValueError):
        E.ActivityArgs(account_id="a", day=date(2026, 3, 3), type="DEPOSIT", amount=10.5)
    with pytest.raises(ValueError):
        E.ActivityArgs(account_id="a", day=date(2026, 3, 3), type="DEPOSIT", amount="10", person="dave")
    with pytest.raises(ValueError):
        E.ActivityArgs(account_id="a", day=date(2026, 3, 3), type="DEPOSIT", amount="NaN")
    assert E.ActivityArgs(account_id="a", day=date(2026, 3, 3), type="DEPOSIT", amount="10.5").amount == D("10.5")


def test_the_agent_path_runs_only_the_five_named_operations_as_the_cards_owner(be, on):
    async def go():
        await with_inst(be)
        made = await E.execute_approved(be.store, "finance_activity_create", CAROL, args().model_dump(mode="json"))
        fix = await E.execute_approved(be.store, "finance_activity_supersede", CAROL,
                                       {**args(quantity="12", amount="1200").model_dump(mode="json"), "replaces": made["activity_id"]})
        with pytest.raises(PortfolioError):                                                    # dave's card can never touch carol's row
            await E.execute_approved(be.store, "finance_activity_supersede", DAVE, {**args(quantity="1").model_dump(mode="json"), "replaces": fix["activity_id"]})
        with pytest.raises(PortfolioError):
            await E.execute_approved(be.store, "finance_cost_basis_set", DAVE, {"account_id": "acc-1", "method": "lifo"})
        with pytest.raises(PortfolioError):
            await E.execute_approved(be.store, "wipe_everything", CAROL, {})
        with pytest.raises(ValueError):
            await E.execute_approved(be.store, "finance_quote_set", CAROL, {"instrument": "ins-a", "day": "2026-03-03", "close": "5", "person": "dave"})
        m = await E.execute_approved(be.store, "finance_instrument_map", CAROL, {"instrument": "ins-a", "scheme": "wealthfolio", "value": "wf-123"})
        meth = await E.execute_approved(be.store, "finance_cost_basis_set", CAROL, {"account_id": "acc-1", "method": "hifo"})
        return made, fix, m, meth, await be.store.activities(CAROL), await be.store.find_alias(CAROL, "wealthfolio", "wf-123"), await be.store.account(CAROL, "acc-1")
    made, fix, m, meth, acts, alias, a = run(go())
    assert set(made) == {"activity_id", "day"} and set(fix) == {"activity_id", "replaces"}        # ids and dates only: no name, no amount
    assert len(acts) == 2 and next(x for x in acts if x.id == fix["activity_id"]).supersedes == made["activity_id"]
    assert alias == "ins-a" and a.cost_basis_method == CostMethod.HIFO and a.dirty_from == date.min
    assert E.AGENT_OPERATIONS == ("finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map", "finance_cost_basis_set", "finance_order_record")


def test_a_row_can_only_be_corrected_once_two_live_successors_would_count_twice(be, on):
    async def go():
        await with_inst(be)
        a = await E.create_activity(be.store, CAROL, args())
        raw = args(quantity="12", amount="1200").model_dump(mode="json")
        first = await E.execute_approved(be.store, "finance_activity_supersede", CAROL, {**raw, "replaces": a["activity_id"]})
        with pytest.raises(PortfolioError):
            await E.execute_approved(be.store, "finance_activity_supersede", CAROL, {**args(quantity="13", amount="1300").model_dump(mode="json"), "replaces": a["activity_id"]})
        live = [x for x in lots_effective(await be.store.activities(CAROL))]
        await E.void_activity(be.store, CAROL, first["activity_id"])                    # voiding the correction frees the original again
        again = await E.execute_approved(be.store, "finance_activity_supersede", CAROL, {**args(quantity="14", amount="1400").model_dump(mode="json"), "replaces": a["activity_id"]})
        return live, first, again, lots_effective(await be.store.activities(CAROL))
    live, first, again, final = run(go())
    assert [x.id for x in live] == [first["activity_id"]] and [x.id for x in final] == [again["activity_id"]]


def lots_effective(rows):
    from finance_agent.native.portfolio.lots import effective
    return effective(rows)


def test_void_and_supersede_are_scoped_to_the_owner_and_dirty_the_account(be, on):
    async def go():
        await with_inst(be)
        a = await E.create_activity(be.store, CAROL, args())
        await be.store.clear_dirty(CAROL, "acc-1")
        with pytest.raises(PortfolioError):
            await E.void_activity(be.store, DAVE, a["activity_id"])
        await E.void_activity(be.store, CAROL, a["activity_id"])
        with pytest.raises(PortfolioError):
            await E.supersede_activity(be.store, CAROL, E.SupersedeArgs(**{**args().model_dump(), "replaces": a["activity_id"]}))      # voided
        return (await be.store.account(CAROL, "acc-1")).dirty_from
    assert run(go()) == date(2026, 3, 3)


# ── recompute ────────────────────────────────────────────────────────────────

def px(day, close, listing="ZZAA@XETR", adjusted=False, kind=PriceKind.PROVIDER, source="yahoo"):
    return StoredPrice(PricePoint(listing, day, D(close), "EUR", adjusted, source, kind), datetime(2026, 5, 1, tzinfo=timezone.utc))


async def seeded(be):
    """Import the CSV and give the instrument a month of prices."""
    await acct(be)
    p = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
    await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
    prices, d = [], date(2026, 3, 2)
    while d <= date(2026, 4, 30):
        if d.weekday() < 5:
            prices.append(px(d, 100 + (d - date(2026, 3, 2)).days))
        d = d.fromordinal(d.toordinal() + 1)
    await be.store.put_prices(prices)


def test_the_recompute_equals_the_pure_engine_on_the_same_inputs(be):
    async def go():
        await seeded(be)
        rep = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        snaps = await be.store.snapshots(CAROL, "acc-1")
        insts = await be.store.instruments(CAROL)
        acts = await be.store.activities(CAROL)
        book = await PSY.load_book(be.store, CAROL, insts)
        direct = daily_series(replay(acts, EngineConfig(base_currency="EUR", cost_method=CostMethod.FIFO, fx=book.fx, prices=book.prices)),
                              "acc-1", book.prices, book.fx, end=date(2026, 4, 30))
        return rep, snaps, direct, await be.store.lots(CAROL, "acc-1"), await be.store.disposals(CAROL, "acc-1"), await be.store.account(CAROL, "acc-1")
    rep, snaps, direct, lots, disposals, acct_ = run(go())
    assert [(s.day, s.total_value, s.positions_value, s.net_contribution) for s in snaps] == [(s.day, s.total_value, s.positions_value, s.net_contribution) for s in direct]
    assert rep.days == len(snaps) == 60 and rep.issues == {} and acct_.dirty_from is None
    # 20 bought (two lots of 10), 5 sold FIFO: 5 left of the first lot, 10 of the second; realised on 5 units
    assert sorted(l.quantity_open for l in lots) == [D(5), D(10)] and len(disposals) == 1 and disposals[0].quantity == D(5)


def test_a_partial_recompute_from_the_watermark_equals_a_full_one_and_rerunning_changes_nothing(be, on):
    async def go():
        await seeded(be)
        await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        full = await RC.derived_digest(be.store, CAROL, "acc-1")
        await E.create_activity(be.store, CAROL, E.ActivityArgs(account_id="acc-1", day=date(2026, 4, 15), type="DEPOSIT", amount="250"))
        partial = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        d_partial = await RC.derived_digest(be.store, CAROL, "acc-1")
        await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30), full=True)
        d_full = await RC.derived_digest(be.store, CAROL, "acc-1")
        again = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30), full=True)
        return full, partial, d_partial, d_full, await RC.derived_digest(be.store, CAROL, "acc-1"), again
    full, partial, d_partial, d_full, d_again, again = run(go())
    assert partial.from_day == date(2026, 4, 15) and partial.days == 16                         # only from the first affected day
    assert d_partial == d_full == d_again and d_partial != full


def test_dropping_every_derived_row_and_recomputing_gives_the_identical_result(be):
    async def go():
        await seeded(be)
        await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        before = await RC.derived_digest(be.store, CAROL, "acc-1")
        await be.store.drop_derived(CAROL, "acc-1")
        empty = await be.store.snapshots(CAROL, "acc-1")
        await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        return before, empty, await RC.derived_digest(be.store, CAROL, "acc-1")
    before, empty, after = run(go())
    assert empty == [] and before == after


def test_a_missing_price_is_missing_not_zero_and_an_oversold_row_is_reported_not_silent(be):
    async def go():
        await acct(be)
        text = """Date,Type,Symbol,Quantity,Price,Amount,Fee,Tax,Currency
2026-03-02,Deposit,,,,5000,,,EUR
2026-03-03,Buy,ZZAA,10,100.00,1000.00,,,EUR
2026-03-04,Sell,ZZAA,25,100.00,2500.00,,,EUR
"""
        p = await IR.plan_import(be.store, CAROL, "acc-1", text, resolvers=[MARKET])
        await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        rep = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 3, 10))
        return rep, await be.store.snapshots(CAROL, "acc-1"), await be.store.positions(CAROL, "acc-1")
    rep, snaps, poss = run(go())
    assert rep.issues == {"finance.portfolio_oversold": 1} and not rep.clean
    assert snaps and all(s.status == ValueStatus.MISSING for s in snaps if s.day >= date(2026, 3, 3))      # no prices here: honest, never zero


def test_a_position_without_any_price_is_excluded_and_counted(be):
    async def go():
        await acct(be)
        p = await IR.plan_import(be.store, CAROL, "acc-1", CSV, resolvers=[MARKET])
        await IR.commit_import(be.store, CAROL, p, expect_plan_id=p.plan_id)
        rep = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 3, 20))
        return rep, await be.store.snapshots(CAROL, "acc-1"), await be.store.positions(CAROL, "acc-1")
    rep, snaps, poss = run(go())
    assert rep.no_price == 1 and all(s.status == ValueStatus.MISSING for s in snaps if s.day >= date(2026, 3, 3))
    assert all(p.value is None and p.value_status == ValueStatus.MISSING for p in poss) and all(s.positions_value == 0 for s in snaps)


def test_a_cost_method_change_changes_the_realised_gain_after_a_recompute(be, on):
    async def go():
        await seeded(be)
        # make the two lots differ in cost so FIFO and LIFO disagree
        await E.create_activity(be.store, CAROL, E.ActivityArgs(account_id="acc-1", day=date(2026, 3, 20), type="BUY", instrument=(await be.store.instruments(CAROL))[0].id,
                                                                  quantity="10", unit_price="150", amount="1500"))
        await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        fifo = (await be.store.disposals(CAROL, "acc-1"))[0].realised
        await E.set_cost_method(be.store, CAROL, E.CostMethodArgs(account_id="acc-1", method="lifo"))
        rep = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        return fifo, (await be.store.disposals(CAROL, "acc-1"))[0].realised, rep
    fifo, lifo, rep = run(go())
    assert fifo != lifo and rep.from_day == date(2026, 3, 2)               # a method change rebuilds the whole account


def test_an_empty_account_has_no_derived_rows(be):
    async def go():
        await acct(be)
        rep = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 30))
        return rep, await be.store.snapshots(CAROL, "acc-1")
    rep, snaps = run(go())
    assert rep.days == 0 and snaps == []


def test_recompute_person_only_touches_dirty_accounts_and_never_anothers(be):
    async def go():
        await seeded(be)
        await be.account(DAVE, "acc-d")
        first = await RC.recompute_person(be.store, CAROL, date(2026, 4, 30))
        second = await RC.recompute_person(be.store, CAROL, date(2026, 4, 30))
        return first, second, await RC.recompute_person(be.store, DAVE, date(2026, 4, 30)), await be.store.snapshots(DAVE, "acc-1")
    first, second, dave, leak = run(go())
    assert len(first) == 1 and second == [] and dave == [] and leak == []
    with pytest.raises(PortfolioError):
        run(RC.recompute_account(MemoryPortfolioStore(), CAROL, "nope"))


# ── the CLI ──────────────────────────────────────────────────────────────────

def test_the_cli_refuses_when_the_flag_is_off_and_prints_counts_only(tmp_path, monkeypatch):
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED", raising=False)
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED", raising=False)
    out = []
    assert run(CLI.run(["recompute", "--person", CAROL], store=MemoryPortfolioStore(), out=out.append)) == CLI.EXIT_REFUSED
    assert "off" in out[0]
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    monkeypatch.delenv("FINANCE_NATIVE_PG_DSN", raising=False)
    monkeypatch.delenv("FINANCE_NATIVE_PG_DSN_FILE", raising=False)
    out.clear()
    assert run(CLI.run(["recompute", "--person", CAROL], out=out.append)) == CLI.EXIT_REFUSED and "no native database" in out[0]


def test_the_cli_previews_commits_recomputes_and_dry_runs(be, on, tmp_path):
    f = tmp_path / "statement.csv"
    f.write_text(CSV)
    out = []
    ok = lambda argv, **kw: run(CLI.run(argv, store=be.store, out=out.append, **kw))

    class Registry(R.Registry):
        pass

    async def prep():
        await acct(be)
        await be.store.save_instrument(replace(Instrument("ins-a", CAROL, "EUR", ticker="ZZAA", exchange_mic="XETR"), listing="ZZAA@XETR"))
        await be.store.add_alias(CAROL, "ins-a", "ticker", "ZZAA")
    run(prep())
    install(Net())
    base = ["import", "{}", "--person", CAROL, "--account", "acc-1", "--file", str(f)]
    assert ok([a if a != "{}" else "preview" for a in base]) == CLI.EXIT_OK
    summary = json.loads(out[-1])
    assert summary["new"] == 5 and run(be.store.activities(CAROL)) == []                      # a preview writes nothing
    assert ok([a if a != "{}" else "commit" for a in base]) == CLI.EXIT_REFUSED and "plan id" in out[-1]
    assert ok([a if a != "{}" else "commit" for a in base] + ["--plan-id", "wrong"]) == CLI.EXIT_REFUSED
    code = ok([a if a != "{}" else "commit" for a in base] + ["--plan-id", summary["plan_id"]])
    assert code == CLI.EXIT_OK, out[-3:]
    assert json.loads(out[-1])["inserted"] == 5
    assert ok([a if a != "{}" else "commit" for a in base] + ["--plan-id", summary["plan_id"]]) == CLI.EXIT_REFUSED   # that preview is spent
    assert ok([a if a != "{}" else "preview" for a in base]) == CLI.EXIT_OK and json.loads(out[-1])["new"] == 0       # nothing left to import
    again = json.loads(out[-1])
    assert ok([a if a != "{}" else "commit" for a in base] + ["--plan-id", again["plan_id"]]) == CLI.EXIT_OK
    assert json.loads(out[-1])["inserted"] == 0
    assert ok(["recompute", "--person", CAROL, "--today", "2026-04-30"]) == CLI.EXIT_LOOK                  # no prices yet: look at it
    assert json.loads(out[-1])["instruments_without_price"] == 1
    reg = PSY.build_pricing_registry(__import__("finance_agent.market.budget", fromlist=["MemoryMarketLedger"]).MemoryMarketLedger())
    assert ok(["sync", "--person", CAROL, "--dry-run", "--today", "2026-04-30"], registry=reg) == CLI.EXIT_OK
    assert out[-1].endswith("none made") and any(line.startswith("plan price") for line in out) and core.http().requests_made == 0


def test_the_stale_window_comes_from_the_installer(monkeypatch):
    monkeypatch.delenv("FINANCE_PORTFOLIO_STALE_DAYS", raising=False)
    assert RC.stale_days() == 5
    monkeypatch.setenv("FINANCE_PORTFOLIO_STALE_DAYS", "9")
    assert RC.stale_days() == 9
    monkeypatch.setenv("FINANCE_PORTFOLIO_STALE_DAYS", "-2")
    assert RC.stale_days() == 5


def test_the_cli_creates_lists_chooses_and_maps_instruments(be, on):
    out = []
    ok = lambda argv: run(CLI.run(argv, store=be.store, out=out.append))

    async def prep():
        await be.store.save_unresolved(CAROL, "isin", ISIN_B, "", [{"symbol": "ZZBB.DE", "name": "Borealis Bond Fund", "exchange": "Xetra", "exchange_mic": "XETR",
                                                                     "currency": "EUR", "provider": "yahoo", "kind": "equity"},
                                                                    {"symbol": "ZZBB.AS", "name": "Borealis Bond Fund", "exchange": "Amsterdam", "exchange_mic": "XAMS",
                                                                     "currency": "EUR", "provider": "yahoo", "kind": "equity"}])
    run(prep())
    assert ok(["instrument", "waiting", "--person", CAROL]) == CLI.EXIT_LOOK and "1 identifier(s) waiting" in out[-1]
    assert ok(["instrument", "choose", "--person", CAROL, "--scheme", "isin", "--value", ISIN_B, "--pick", "7"]) == CLI.EXIT_REFUSED
    assert ok(["instrument", "choose", "--person", CAROL, "--scheme", "isin", "--value", ISIN_B, "--pick", "1"]) == CLI.EXIT_OK
    chosen = json.loads(out[-1])
    assert ok(["instrument", "waiting", "--person", CAROL]) == CLI.EXIT_OK and "0 identifier(s) waiting" in out[-1]
    assert ok(["instrument", "add", "--person", CAROL, "--currency", "EUR", "--name", "Painting share", "--manual"]) == CLI.EXIT_OK
    manual = json.loads(out[-1])
    assert ok(["instrument", "map", "--person", CAROL, "--instrument", chosen["instrument"], "--scheme", "wealthfolio", "--value", "wf-1"]) == CLI.EXIT_OK
    assert ok(["instrument", "add", "--person", CAROL, "--currency", "EU"]) == CLI.EXIT_REFUSED
    assert chosen["listing"] == "ZZBB.AS@XAMS" and manual["listing"].startswith("inst:") and run(be.store.find_alias(CAROL, "wealthfolio", "wf-1")) == chosen["instrument"]
    assert run(be.store.instrument(DAVE, chosen["instrument"])) is None


def test_the_cli_corrects_a_date_voids_and_restores_one_activity(be, on):
    out = []
    ok = lambda argv: run(CLI.run(argv, store=be.store, out=out.append))

    async def prep():
        await with_inst(be)
        return (await E.create_activity(be.store, CAROL, args()))["activity_id"]
    aid = run(prep())
    assert ok(["activity", "correct", "--person", CAROL, "--activity-id", aid]) == CLI.EXIT_REFUSED       # nothing to change
    assert ok(["activity", "correct", "--person", CAROL, "--activity-id", aid, "--day", "nope"]) == CLI.EXIT_REFUSED
    assert ok(["activity", "correct", "--person", DAVE, "--activity-id", aid, "--day", "2026-01-02"]) == CLI.EXIT_REFUSED   # not dave's
    assert ok(["activity", "correct", "--person", CAROL, "--activity-id", aid, "--day", "2026-01-02", "--dry-run"]) == CLI.EXIT_OK
    assert json.loads(out[-1])["dry_run"] is True and len(run(be.store.activities(CAROL))) == 1             # dry run wrote nothing
    assert ok(["activity", "correct", "--person", CAROL, "--activity-id", aid, "--day", "2026-01-02"]) == CLI.EXIT_OK
    new = json.loads(out[-1])["activity_id"]
    live = lots_effective(run(be.store.activities(CAROL)))
    assert [x.id for x in live] == [new] and live[0].day == date(2026, 1, 2) and live[0].quantity == run(be.store.activity(CAROL, aid)).quantity
    assert ok(["activity", "void", "--person", CAROL, "--activity-id", new]) == CLI.EXIT_OK                 # undo = void the NEW row
    assert [x.id for x in lots_effective(run(be.store.activities(CAROL)))] == [aid]
    assert ok(["activity", "restore", "--person", CAROL, "--activity-id", new]) == CLI.EXIT_OK
    assert [x.id for x in lots_effective(run(be.store.activities(CAROL)))] == [new]


def test_the_cli_applies_the_schema_before_it_does_anything(be, on):
    out = []
    run(CLI.run(["recompute", "--person", CAROL], store=be.store, out=out.append))
    assert (be.store.schema_ensured if be.name == "memory" else be.pg.schema_runs) == 1
