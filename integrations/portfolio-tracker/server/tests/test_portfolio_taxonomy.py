# SPDX-License-Identifier: MPL-2.0
"""Instrument taxonomy: the deterministic rules, the stored choice that rules never overwrite, the allocation by kind and the
migration text. Invented securities only."""
import re
from decimal import Decimal

import pytest
from portfolio_store_support import make_backend, run

from finance_agent.native.portfolio import cli as CLI
from finance_agent.native.portfolio import instruments as INS
from finance_agent.native.portfolio import store as PS
from finance_agent.native.portfolio import taxonomy as TX
from finance_agent.native.portfolio.classify import ClassRecord, resolve
from finance_agent.native.portfolio.types import PositionDay, ValueStatus
from finance_agent.native.portfolio import valuation as V
from datetime import date

ME = "nova"


@pytest.mark.parametrize("name,kind,cls", [
    ("Example World UCITS ETF EUR Acc", "etf", "equity"),
    ("Example Govt Bond UCITS ETF", "etf", "bond"),
    ("Example Gold ETC", "etf", "commodity"),
    ("Example Sovereign 0.75 05/03/27 EMTN", "bond", "bond"),
    ("Example State Bonds - EXB 0 01/31/27", "bond", "bond"),
    ("REPUBLIC (GOVT OF) - XYZ 2.5% 15/06/2030 OAT", "bond", "bond"),
    ("Example Funds - Euro Cash Fund", "cash_equivalent", "cash"),
    ("Example Monetaire Sicav", "cash_equivalent", "cash"),
    ("Example Global Bond Index Fund", "fund", "bond"),
    ("Example Balanced Fund", "fund", "mixed"),
    ("Example Equity Fund", "fund", "equity"),
    ("Example Bitcoin Trust", "crypto", "crypto"),
    ("Luna Corp, Societe Anonyme", "equity", "equity"),
    ("", "equity", "equity"),
])
def test_rules_propose_kind_and_class_from_the_name(name, kind, cls):
    p = TX.infer(name)
    assert (p.kind, p.asset_class) == (kind, cls) and p.rule
    assert TX.infer(name) == p                                           # deterministic


def test_a_provider_hint_wins_over_a_generic_name_but_not_the_other_way():
    assert TX.infer("Luna Holdings", hint="ETF").kind == "etf"
    assert TX.infer("Luna Holdings", hint="MUTUALFUND").kind == "fund"
    assert TX.infer("Example Sovereign 0.75 05/03/27 EMTN", hint="EQUITY").kind == "bond"      # a default hint is not a statement
    assert TX.infer("Luna Holdings", hint="unknown-word").kind == "equity"


def test_the_stored_choice_is_used_and_an_unclassified_row_is_proposed():
    assert TX.resolve("equity", "", "", "Example Sovereign 0.75 05/03/27 EMTN") == ("bond", "bond")
    assert TX.resolve("equity", "", "manual", "Example Sovereign 0.75 05/03/27 EMTN") == ("equity", "equity")
    assert TX.resolve("etf", "", "auto", "Anything") == ("etf", "equity")
    assert TX.resolve("etf", "bond", "", "Anything") == ("etf", "bond")


def test_manual_beats_rules_in_the_classification_precedence():
    recs = [ClassRecord("i1", "instrument", kind="bond", asset_class="bond"), ClassRecord("i1", "manual", kind="fund", asset_class="mixed")]
    c = resolve(recs, date(2026, 12, 29)).classes["i1"]
    assert (c.kind, c.asset_class) == ("fund", "mixed")


def _pos(i, v):
    return PositionDay("a", i, date(2026, 12, 29), Decimal(1), Decimal(v), Decimal(v), "EUR", Decimal(v), Decimal(v), ValueStatus.FRESH)


def test_allocation_by_type_names_the_kinds_and_folds_money_market_into_liquidity():
    classes = {"s": V.Classification(name="S", kind="equity", asset_class="equity"), "b": V.Classification(name="B", kind="bond"),
               "e": V.Classification(name="E", kind="etf"), "f": V.Classification(name="F", kind="fund"),
               "m": V.Classification(name="M", kind="cash_equivalent")}
    pos = [_pos(k, 100) for k in classes]
    res = V.allocate(pos, classes, "type", {"EUR": Decimal(100)})
    got = {s["key"]: s["value"] for s in res.slices}
    assert set(got) == {"equity", "bond", "etf", "fund", "cash"} and got["cash"] == 200.0
    assert {s["key"]: s["label"] for s in res.slices}["cash"] == "Cash and money market"


def test_create_infers_and_set_class_is_manual_and_never_overwritten():
    async def go():
        st = make_backend("memory", None).store
        a = await INS.create_instrument(st, ME, currency="EUR", name="Example Sovereign 0.75 05/03/27 EMTN", ticker="XS0000000009")
        assert (a.kind, a.asset_class, a.class_source) == ("bond", "bond", "auto")
        e = await INS.create_instrument(st, ME, currency="EUR", name="Example World UCITS ETF", ticker="EXW", exchange_mic="XPAR")
        assert e.kind == "etf"
        e2 = await INS.set_class(st, ME, e.id, kind="fund")
        assert (e2.kind, e2.asset_class, e2.class_source) == ("fund", "equity", "manual")
        again = await INS.create_instrument(st, ME, currency="EUR", name="Example World UCITS ETF", ticker="EXW", exchange_mic="XPAR")
        assert again.kind == "fund" and again.class_source == "manual"        # an import never moves the person's choice
        rows = await INS.reclassify(st, ME, apply=True, redo_auto=True)
        assert [r.instrument for r in rows] == [a.id]                          # the manual one is not even examined
        with pytest.raises(PS.PortfolioError):
            await INS.set_class(st, ME, e.id, kind="stock")
        with pytest.raises(PS.PortfolioError):
            await INS.set_class(st, ME, e.id, asset_class="gems")
        with pytest.raises(PS.PortfolioError):
            await INS.set_class(st, ME, "ins-none", kind="etf")
    run(go())


def test_reclassify_dry_run_writes_nothing_and_apply_fixes_legacy_rows():
    async def go():
        st = make_backend("memory", None).store
        legacy = PS.Instrument(id="ins-legacy", person=ME, currency="EUR", kind="equity", name="Example Funds - Euro Cash Fund",
                               ticker="LU0000000000", listing="isin:LU0000000000")
        await st.save_instrument(legacy)
        rows = await INS.reclassify(st, ME)
        assert [(r.kind, r.asset_class, r.changes) for r in rows] == [("cash_equivalent", "cash", True)]
        assert (await st.instrument(ME, "ins-legacy")).kind == "equity"        # dry run
        await INS.reclassify(st, ME, apply=True)
        got = await st.instrument(ME, "ins-legacy")
        assert (got.kind, got.asset_class, got.class_source) == ("cash_equivalent", "cash", "auto")
        assert await INS.reclassify(st, ME) == []                              # nothing left unless --redo-auto
    run(go())


def test_the_migration_is_additive_idempotent_and_reversible():
    up, down = PS.SCHEMA_CLASS_FILE.read_text(encoding="utf-8"), PS.ROLLBACK_CLASS_FILE.read_text(encoding="utf-8")
    code = "\n".join(l for l in up.splitlines() if not l.lstrip().startswith("--"))
    assert "ADD COLUMN IF NOT EXISTS class_source" in code and "DEFAULT ''" in code and "NOT EXISTS (SELECT 1 FROM pg_constraint" in code
    assert not re.search(r"\bDROP\b|\bDELETE\b|\bUPDATE\b", code)
    assert "DROP COLUMN IF EXISTS class_source" in down and "DROP CONSTRAINT IF EXISTS instrument_class_source_check" in down


def test_the_cli_classifies_and_sets_a_class(capsys):
    async def go():
        st = make_backend("memory", None).store
        await st.save_instrument(PS.Instrument(id="ins-1", person=ME, currency="EUR", name="Example Gold ETC", ticker="XGD", listing="XGD"))
        env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", "FINANCE_NATIVE_PG_DSN": "postgresql://x/y"}
        lines = []
        assert await CLI.run(["instrument", "classify", "--person", ME], store=st, out=lines.append, env=env) == CLI.EXIT_OK
        assert '"to": ["etf", "commodity"]' in lines[0] and "1 would change" in lines[-1]
        lines.clear()
        assert await CLI.run(["instrument", "set-class", "--person", ME, "--instrument", "ins-1", "--kind", "metal"], store=st,
                             out=lines.append, env=env) == CLI.EXIT_OK
        assert '"class_source": "manual"' in lines[0] and '"asset_class": "commodity"' in lines[0]
    run(go())
