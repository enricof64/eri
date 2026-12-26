# SPDX-License-Identifier: MPL-2.0
"""Shared helpers of the P6 tests (SPEC 942, slice P6): an invented portfolio written through the real entry functions, and a fake
Postgres driver for the switch store. Invented people, tickers and amounts only."""
import sys
import types
from datetime import date
from decimal import Decimal

from finance_agent.native.portfolio import entry as ent
from finance_agent.native.portfolio import switch as SW
from finance_agent.native.portfolio.store import Instrument, SplitEvent
from finance_agent.native.portfolio.types import ActivityType, CostMethod
from portfolio_store_support import _Conn, run  # noqa: F401  (re-exported)

CAROL, DAVE = "carol", "dave"
ACC = "acc-inv"
TODAY = date(2026, 12, 15)


def on(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")


async def seed(be, person=CAROL, acct=ACC, sfx=""):
    """Two instruments (an ETF and a manually quoted one), a split, a correction, a void, a manual quote, an average-cost account."""
    await be.account(person, acct, cost_basis_method=CostMethod.AVERAGE, tax_wrapper="demo-wrapper", opened_on=date(2026, 1, 2))
    s = be.store
    await s.save_instrument(Instrument(id="ins-atlw" + sfx, person=person, currency="EUR", kind="etf", name="Atlas World Equity ETF",
                                       isin="XX0000000000", ticker="ATLW" + sfx.upper(), exchange_mic="XAMS", asset_class="equity", country="XX"))
    await s.add_alias(person, "ins-atlw" + sfx, "isin", "XX0000000000")
    await s.save_instrument(Instrument(id="ins-art" + sfx, person=person, currency="EUR", kind="manual", name="Harbour Print No. 7",
                                       quote_mode="manual"))
    A = ent.ActivityArgs
    d = lambda y, m, dd: date(y, m, dd)  # noqa: E731
    await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 1, 5), type=ActivityType.DEPOSIT, amount=Decimal("10000")))
    first = await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 1, 10), type=ActivityType.BUY, instrument="ins-atlw" + sfx,
                                                   quantity=Decimal("10"), unit_price=Decimal("100")))
    await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 2, 10), type=ActivityType.BUY, instrument="ins-atlw" + sfx,
                                           quantity=Decimal("5"), unit_price=Decimal("110.5"), fee=Decimal("1.5")))
    await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 3, 3), type=ActivityType.SELL, instrument="ins-atlw" + sfx,
                                           quantity=Decimal("4"), unit_price=Decimal("120")))
    await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 4, 1), type=ActivityType.DIVIDEND, instrument="ins-atlw" + sfx,
                                           amount=Decimal("12.5"), tax=Decimal("2")))
    await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 5, 4), type=ActivityType.BUY, instrument="ins-art" + sfx,
                                           quantity=Decimal("1"), unit_price=Decimal("300")))
    wrong = await ent.create_activity(s, person, A(account_id=acct, day=d(2026, 6, 1), type=ActivityType.FEE, amount=Decimal("9")))
    await ent.void_activity(s, person, wrong["activity_id"])
    await ent.supersede_activity(s, person, ent.SupersedeArgs(account_id=acct, day=d(2026, 1, 10), type=ActivityType.BUY,
                                                              instrument="ins-atlw" + sfx, quantity=Decimal("10"), unit_price=Decimal("100.25"),
                                                              replaces=first["activity_id"]))
    await s.add_split(person, SplitEvent("ins-atlw" + sfx, d(2026, 9, 1), Decimal("2"), "manual"))
    await ent.set_manual_quote(s, person, ent.QuoteArgs(instrument="ins-art" + sfx, day=d(2026, 11, 30), close=Decimal("340.5")))
    await ent.set_manual_quote(s, person, ent.QuoteArgs(instrument="ins-atlw" + sfx, day=d(2026, 12, 1), close=Decimal("131.25")))


class SwitchPg:
    """A fake psycopg for the switch store: the four vetted statements on plain Python tables."""

    def __init__(self):
        self.executed, self.commits, self.rollbacks, self.schema_runs = [], 0, 0, 0
        self.settings, self.trail = {}, []
        self.fail_audit = False
        self._before = None
        self.handlers = {SW.SQL_GET: self._get, SW.SQL_PUT: self._put, SW.SQL_AUDIT_ADD: self._audit_add, SW.SQL_AUDIT: self._audit,
                         SW.SCHEMA_SWITCH_FILE.read_text(encoding="utf-8"): self._schema}

    def _schema(self, p):
        self.schema_runs += 1
        return ([], 0)

    def _get(self, p):
        r = self.settings.get(p["person"])
        return [dict(r)] if r else []

    def _put(self, p):
        self._before = {k: dict(v) for k, v in self.settings.items()}
        self.settings[p["person"]] = {"source": p["source"], "previous_source": p["previous"], "state": p["state"],
                                      "override": p["override"], "note": p["note"]}
        return ([], 1)

    def _audit_add(self, p):
        if self.fail_audit:
            if self._before is not None:                    # the real transaction rolls the setting back with the failed audit row
                self.settings = self._before
            raise RuntimeError("audit down")
        self.trail.append(dict(p))
        return ([], 1)

    def _audit(self, p):
        return [dict(r) for r in reversed(self.trail) if r["person"] == p["person"]][: p["limit"]]

    def install(self, monkeypatch):
        db = self
        mod = types.ModuleType("psycopg")

        class AC:
            @staticmethod
            async def connect(dsn, **kw):
                return _Conn(db)
        mod.AsyncConnection = AC
        rows = types.ModuleType("psycopg.rows")
        rows.dict_row = object()
        monkeypatch.setitem(sys.modules, "psycopg", mod)
        monkeypatch.setitem(sys.modules, "psycopg.rows", rows)


def probation(days=30, last="2026-12-14", month_end=True, dividend=True, split=None, result="pass"):
    """A probation record as `parity.advance` writes it: `days` consecutive clean runs ending on `last`."""
    from datetime import timedelta
    end = date.fromisoformat(last)
    runs = {}
    for k in range(days):
        runs[(end - timedelta(days=k)).isoformat()] = {"passed": True, "open": 0,
                                                       "covered": {"month_end": month_end if k == 3 else False,
                                                                   "dividend": dividend if k == 4 else False, "split": split if k == 5 else None}}
    return {"runs": runs, "last_run": last, "last_result": result, "last_pass": last, "version": 1}
