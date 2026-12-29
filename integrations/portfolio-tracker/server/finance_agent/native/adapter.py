# SPDX-License-Identifier: MPL-2.0
"""The native adapter of the read contract (SPEC §900, §904): balances and movements in ERI's own store.

It answers the same models as the Wealthfolio adapter. What the store does not hold (positions with prices,
lots, per-period movers, regions and sectors) is declared `false` in `capabilities()` and the screens hide it:
never a zero, never a broken card.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import wfswitch
from ..view import engine
from ..view.adapters import _INVESTMENT_TYPES, AdapterError, ReadOnlyWealthfolio, ViewAdapter, WealthfolioAdapter
from ..view.contract import (AccountSummary, Accounts, Allocation, AttentionCard, Component, Goal, Goals, HistoryPoint,
                             InvestmentAccount, Meta, Movement, Movers, NetWorth, Returns, Slice, Source, StaleItem,
                             TotalBasis, TotalLine)
from . import balance_anchor as BA
from .model import StoredAccount
from .portfolio.readmodel import PortfolioView
from .portfolio.source import PortfolioSource
from .store import NativeStore

log = logging.getLogger(__name__)

_ASSET_KINDS = ("bank", "savings", "cash", "investment", "other")
_VIEW_KIND = {"bank": "bank", "cash": "bank", "savings": "savings", "investment": "investment", "loan": "loan",
              "other": "other"}
_CLASS_LABEL = {"bank": "Cash", "cash": "Cash", "savings": "Savings", "investment": "Investments", "other": "Other"}
STALE_BALANCE_DAYS = 7


def _dates(start: date, end: date) -> List[date]:
    """Daily up to a month, weekly up to ~7 months, then month ends; always includes the first and the last day."""
    span = (end - start).days
    out = {start, end}
    if span <= 31:
        step = 1
    elif span <= 210:
        step = 7
    else:
        step = 0
    if step:
        d = start
        while d < end:
            out.add(d)
            d += timedelta(days=step)
    else:
        y, m = start.year, start.month
        while True:
            last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
            if last > end:
                break
            if last > start:
                out.add(last)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return sorted(out)


class NativeAdapter(ViewAdapter):
    id = "eri-native"

    def __init__(self, store: NativeStore, person: str, currency: str = "EUR", portfolio: Optional[PortfolioSource] = None,
                 assets: Any = None, wrapper: Any = None, aliases: Any = None, anchors: Any = None):
        self.store, self.person, self.currency = store, person, currency
        # The wrapper period: the person's Wealthfolio (read only) and the reader of `finance.account_alias`. While the
        # investments are NOT on the native ledger (no portfolio switch), the wrapper is the only place that knows them: the
        # views add its investment accounts (never an account that is aliased to a native one, so nothing counts twice).
        self._wf = ReadOnlyWealthfolio(wrapper) if wrapper is not None and not isinstance(wrapper, ReadOnlyWealthfolio) else wrapper
        self._aliases = aliases
        self._anchors = anchors                     # `balance_anchor.AnchorStore` or None: the fallback balance for a feed with none
        self._computed: Dict[str, BA.Computed] = {}      # native account id -> anchor + movements (see _load_computed)
        self._computed_day: Optional[date] = None
        self._wfp: Optional[Dict[str, Any]] = None
        self._wfp_day: Optional[date] = None
        self._fill: Dict[str, AccountSummary] = {}      # native account id -> its wrapper account, valued by the wrapper (see _wrapper_part)
        self._assets = assets                       # SPEC 922: `assets.networth.AssetsNetWorth`, or None (flag off: nothing below changes)
        # SPEC 942 (slice P4): the portfolio hook. `portfolio` is None unless FINANCE_PORTFOLIO_ENABLED is on (the route
        # decides), and `_pf` stays None until the source has data for THIS person: then nothing below differs from before.
        self._pf_source = portfolio
        self._pf: Optional[PortfolioView] = None
        self._pf_day: Optional[date] = None
        self._pf_warn: List[str] = []

    def capabilities(self) -> Dict[str, bool]:
        caps = {"net_worth": True, "history": True, "allocation": True, "accounts": True, "movements": True,
                "performance": True, "goals": True, "bank_feed": True, "consent": True}
        if self._pf is not None:                    # flips only with data (SPEC 942.10)
            caps.update(self._pf.capabilities())
        return caps

    async def prepare(self, today: date) -> None:
        """Load the person's portfolio (and, in the wrapper period, the wrapper's investments) once per adapter and day.
        Public so `/status` (which only asks for capabilities) can call it. A failing source never turns into zeros: the
        balances stay and a warning says why."""
        await self._prepare_pf(today)
        await self._load_wrapper(today)
        await self._load_computed(today)

    async def _load_computed(self, today: date) -> None:
        """«Balance computed from the ledger»: only for an account with NO feed balance, no portfolio value and no wrapper value, and only
        when the person gave an anchor. A store that fails leaves the account as it was (the «no balance yet» warning), never a number."""
        if self._anchors is None or self._computed_day == today:
            return
        self._computed_day, self._computed = today, {}
        try:
            need = [a for a in await self._mine() if a.balance is None and a.kind not in ("loan", "investment")
                    and not self._pf_has(a) and a.id not in self._fill]
            found = await self._anchors.anchors([a.id for a in need]) if need else {}
            for a in need:
                an = found.get(a.id)
                if an is None:
                    continue
                rows = await self.store.transactions([a.id], an.as_of, today)
                self._computed[a.id] = BA.compute(an, rows, a.currency, today)
        except Exception as e:  # noqa: BLE001 - never a silent zero: the account keeps its «no balance yet» warning
            log.warning("computed balances failed: %s", type(e).__name__)
            self._computed = {}

    def _computed_ok(self, a: StoredAccount) -> Optional[BA.Computed]:
        c = self._computed.get(a.id)
        return c if c is not None and c.ok and a.balance is None else None

    def _computed_notes(self, accs: Sequence[StoredAccount]) -> List[str]:
        out = []
        for a in accs:
            c = self._computed.get(a.id)
            if c is None or a.balance is not None:
                continue
            out.append(c.label(a.name) if c.ok else f"{a.name}: balance NOT computed: {BA.REFUSALS.get(c.reason, c.reason)}")
        return out

    async def _prepare_pf(self, today: date) -> None:
        if self._pf_source is None or self._pf_day == today:
            return
        self._pf_day, self._pf, self._pf_warn = today, None, []
        try:
            data = await self._pf_source.load(self.person, today)
            if data is None or data.config.base_currency != self.currency:
                return
            mine = {a.id for a in await self._mine() if a.kind == "investment"}
            view = PortfolioView(data, sorted(mine), today)
        except Exception as e:                      # noqa: BLE001 - the screens keep the balances
            log.warning("portfolio source failed: %s", type(e).__name__)
            self._pf_warn = ["portfolio data is unavailable right now: investment accounts show their stored balance"]
            return
        if view.has_data():
            self._pf = view

    def meta(self, today: date, sources: Optional[List[Source]] = None, warnings: Optional[List[str]] = None,
             assumptions: Optional[List[str]] = None) -> Meta:
        m = super().meta(today, sources, warnings, assumptions)
        m.warnings.extend(w for w in self._pf_warn if w not in m.warnings)
        return m

    def _pf_has(self, a: StoredAccount) -> bool:
        return self._pf is not None and a.id in self._pf.accounts

    async def _mine(self) -> List[StoredAccount]:
        return [a for a in await self.store.accounts(self.person) if a.active]

    async def _held_accounts(self) -> set:
        """The accounts an entity holds (SPEC 926): empty unless the entities hook is installed, so with the flag off nothing is filtered."""
        if self._assets is not None and hasattr(self._assets, "held_accounts"):
            return await self._assets.held_accounts(self.person)
        return set()

    def _value(self, a: StoredAccount) -> float:
        if self._pf_has(a):                         # one helper: net worth, accounts, allocation, goals all agree
            return self._pf.value(a.id)             # type: ignore[union-attr]
        if a.id in self._fill:                      # an investment account the native ledger does not value yet: the wrapper does
            return float(self._fill[a.id].value)
        c = self._computed_ok(a)
        if c is not None:                           # no feed balance, no wrapper value: the anchor plus the movements after it, said out loud
            return float(c.value)                   # type: ignore[arg-type]
        return abs(a.balance) if a.kind == "loan" and a.balance is not None else float(a.balance or 0.0)

    def _src(self, accounts: Sequence[StoredAccount], today: date) -> List[Source]:
        feed = any(not a.manual for a in accounts)
        out = []
        if feed:
            out.append(Source(id="native-feed", label="Bank feed (ERI accounts)", kind="bank_feed", as_of=today))
        if any(a.manual for a in accounts):
            out.append(Source(id="native-manual", label="Statements and typed balances", kind="manual", as_of=today))
        if any(self._computed_ok(a) is not None for a in accounts):
            out.append(Source(id="native-computed", label="Balance computed from the ledger (anchor + movements after it)", kind="computed",
                              as_of=max((c.last_move or c.anchor.as_of for c in self._computed.values() if c.ok), default=today)))
        return out or [Source(id="native", label="ERI accounts", kind="manual", as_of=today)]


    # ── the wrapper's investments (wrapper period) ──────────────────────────
    async def _wrapper_part(self, today: date) -> Optional[Dict[str, Any]]:
        """The wrapper's investments for the views: `rows` (investment accounts of the person's Wealthfolio the native
        ledger does not hold at all), `fill` ({native id: AccountSummary}: wrapper investment accounts ALIASED to a native
        account that has no value of its own; they value that account, `_value` reads them), `other` / `liab` (the wrapper's
        property-like assets and liabilities; the views use them only while the native side holds none of that kind), `failed`. None when there is no
        wrapper to read or when the portfolio is on the native ledger (then it is the source of those accounts)."""
        await self.prepare(today)
        return self._wfp

    async def _load_wrapper(self, today: date) -> None:
        if self._wf is None or self._pf is not None:
            self._wfp, self._fill = None, {}
            return
        if self._wfp_day == today:
            return
        self._wfp_day, self._wfp, self._fill = today, None, {}
        try:
            wa = WealthfolioAdapter(self._wf, self.currency)
            active = [a for a in await wa._accounts() if bool(a.get("isActive", True))]
            cur = await self._wf.current()
            per = {x.get("accountId"): x for x in cur.get("accounts") or []}
            try:
                aliases = dict((await self._aliases.aliases()) if self._aliases is not None else {})
            except Exception:  # noqa: BLE001 - fail closed: no aliases known
                aliases = {}
            mine = {a.id: a for a in await self._mine()}
            allrows = [wa._summary(a, per.get(a.get("id"), {})) for a in active]
            rows, fill, aliased = [], {}, 0
            for r, a in zip(allrows, active):
                if r.id not in aliases:
                    if str(a.get("accountType") or "").upper() in _INVESTMENT_TYPES:
                        rows.append(r)                  # an investment account the native ledger does not hold at all
                    continue                            # (an unaliased cash account is a bank account the feed owns)
                nat = mine.get(aliases[r.id])
                # an aliased account that the native ledger values itself is counted natively (once); one it cannot value
                # (no balance, no portfolio data) takes the wrapper's value, or it would silently be zero. Any wrapper type.
                if nat is not None and nat.kind != "loan" and nat.balance is None and not self._pf_has(nat) and nat.id not in fill:
                    fill[nat.id] = r
                else:
                    aliased += 1
            nw = await self._wf.net_worth()
            other = [(str(c.get("category") or c.get("name") or "other"), str(c.get("name") or c.get("category") or "Other"),
                      float(c.get("value") or 0.0))
                     for c in (nw.get("assets") or {}).get("breakdown") or []
                     if str(c.get("category") or "").lower() not in ("investments", "cash") and float(c.get("value") or 0.0) != 0.0]
            liab = [("liability:" + str(c.get("name") or "liability"), str(c.get("name") or "Liability"), float(c.get("value") or 0.0))
                    for c in (nw.get("liabilities") or {}).get("breakdown") or [] if float(c.get("value") or 0.0) != 0.0]
            self._fill = fill
            self._wfp = {"rows": rows, "fill": fill, "other": other, "liab": liab, "failed": False,
                         "aliased": aliased, "filled": len(fill)}
        except Exception as e:  # noqa: BLE001 - never a silent zero: the totals say they miss the investments
            log.warning("wrapper investments failed: %s", type(e).__name__)
            self._wfp = {"rows": [], "fill": {}, "other": [], "liab": [], "failed": True, "aliased": 0, "filled": 0}

    def _wrapper_off_note(self) -> str:
        """A switched-off wrapper source (`FINANCE_WEALTHFOLIO_ENABLED=0`, `wfswitch`) no longer «fills» an account the native
        ledger cannot value (no bank balance, no portfolio data): the figure is missing, never a silent zero, and this line says
        which source is gone. Empty while the source is on or the portfolio is already native."""
        if wfswitch.enabled() or self._pf is not None:
            return ""
        return ("Wealthfolio source is off (FINANCE_WEALTHFOLIO_ENABLED=0): accounts without a bank balance or portfolio data "
                "are no longer filled from it; their value is missing from these totals until the portfolio is on ERI")

    @staticmethod
    def _wf_source(today: date) -> Source:
        return Source(id="wealthfolio", label="Investments (Wealthfolio)", kind="provider", as_of=today)

    def _fill_notes(self, accounts: Sequence[StoredAccount]) -> List[str]:
        """The «from Wealthfolio» wording for accounts valued by the wrapper (`_fill`), the same in the list, the detail and the
        overview; an account the wrapper itself values at zero says so instead of looking like a bug."""
        mine = [a for a in accounts if a.id in self._fill]
        if not mine:
            return []
        out = [f"{len(mine)} account(s) are valued from Wealthfolio until the portfolio is moved to ERI: "
               + ", ".join(a.name for a in mine)]
        zero = [a.name for a in mine if float(self._fill[a.id].value) == 0.0]
        if zero:
            out.append("Wealthfolio holds no value (no positions, no cash) for: " + ", ".join(zero) + ": check them there")
        return out

    @staticmethod
    def _wf_used(wfp: Optional[Dict[str, Any]], extras: Sequence[Any] = ()) -> bool:
        return wfp is not None and bool(wfp["rows"] or wfp["fill"] or extras)

    async def _wf_extras(self, today: date) -> Tuple[list, list]:
        """The wrapper's other assets (property, vehicles, collectibles) and liabilities, while the native side holds none of that
        kind: an entity-held asset (SPEC 922) or a native loan account takes over its side by itself, nothing is counted twice."""
        wfp = await self._wrapper_part(today)
        if wfp is None or wfp["failed"]:
            return [], []
        loans = any(a.kind == "loan" for a in await self._mine())
        nat_assets = False
        if self._assets is not None:
            held, _ = await self._assets.load(self.person, today)
            nat_assets = bool(held)
        return ([] if nat_assets else list(wfp["other"])), ([] if loans else list(wfp["liab"]))

    _WF_FAILED = ("Wealthfolio investments could not be read right now: this total does NOT include them")

    async def _wrapper_history(self, start: date, today: date) -> List[Tuple[date, float, float, float]]:
        """(day, net worth, liabilities, investments) of the wrapper, sorted."""
        raw = await self._wf.net_worth_history(start.isoformat(), today.isoformat())     # type: ignore[union-attr]
        out: List[Tuple[date, float, float, float]] = []
        for p in sorted(raw, key=lambda p: str(p.get("date"))):
            try:
                d = date.fromisoformat(str(p.get("date"))[:10])
            except ValueError:
                continue
            if p.get("netWorth") is None and p.get("portfolioValue") is None:
                continue
            pv = float(p.get("portfolioValue") or 0.0)
            out.append((d, float(p["netWorth"]) if p.get("netWorth") is not None else pv, float(p.get("totalLiabilities") or 0.0), pv))
        return out
    @staticmethod
    def _at(series: Sequence[Tuple[date, float, float, float]], d: date) -> Tuple[float, float, float]:
        """The point on `d`: the last one on or before it, the first one for days before the series starts."""
        v = series[0][1:]
        for p in series:
            if p[0] > d:
                break
            v = p[1:]
        return v

    # ── net worth ───────────────────────────────────────────────────────────
    async def net_worth(self, period: str, today: date) -> NetWorth:
        await self.prepare(today)
        accs = await self._mine()
        held_acc = await self._held_accounts()                    # SPEC 926: an account an entity holds is counted through the stake
        accs = [a for a in accs if a.id not in held_acc]
        comps: List[Component] = []
        warnings: List[str] = []
        stale: List[StaleItem] = []
        for a in accs:
            val = self._value(a)
            if a.balance is None and not self._pf_has(a) and a.id not in self._fill and self._computed_ok(a) is None:
                warnings.append(f"{a.name}: no balance yet")
            if a.kind == "loan":
                comps.append(Component(key="liability:" + a.id, label=a.name, kind="liability", value=round(val, 2),
                                       manual=a.manual))
            else:
                comps.append(Component(key=a.kind, label=a.name, kind="asset", value=round(val, 2),
                                       manual=a.manual and not self._pf_has(a) and a.id not in self._fill))
            if a.balance_at is not None and not a.manual and not self._pf_has(a) and (today - a.balance_at).days >= STALE_BALANCE_DAYS:
                stale.append(StaleItem(label=a.name, days=(today - a.balance_at).days))
        warnings += self._computed_notes(accs)
        wfp = await self._wrapper_part(today)
        if wfp is not None:
            if wfp["failed"]:
                warnings.append(self._WF_FAILED)
            for r in wfp["rows"]:
                comps.append(Component(key="investment", label=r.name, kind="asset", value=round(r.value, 2), manual=False))
        x_assets, x_liabs = await self._wf_extras(today)
        for cat, label, v in x_assets:
            comps.append(Component(key=cat, label=label, kind="asset", value=round(v, 2), manual=True))
        for key, label, v in x_liabs:
            comps.append(Component(key=key, label=label, kind="liability", value=round(abs(v), 2), manual=True))
        wf_in = self._wf_used(wfp, list(x_assets) + list(x_liabs))
        unvalued = [a.name for a in accs if a.kind == "investment" and a.balance is None and not self._pf_has(a) and a.id not in self._fill]
        if unvalued:                                # never a silent zero: say that these accounts are NOT in the totals
            warnings.append(f"{len(unvalued)} investment account(s) have no value yet and are NOT in these totals")
        if unvalued or any(a.balance is None and not self._pf_has(a) for a in accs):
            off = self._wrapper_off_note()
            if off:                                 # FINANCE_WEALTHFOLIO_ENABLED=0: the wrapper no longer fills those accounts, say why
                warnings.append(off)
        held, asset_notes, asset_excl = [], [], []
        if self._assets is not None:                # SPEC 922.1: the person's share of each held asset, in the base currency only
            held, asset_notes = await self._assets.load(self.person, today)
            for rec, vals, share in held:
                v = self._assets.value_on(vals, share, today)
                if v is None or rec.currency != self.currency:
                    asset_excl.append(rec.name + (" (other currency)" if v is not None else " (no value)"))
                    continue
                comps.append(Component(key="asset:" + rec.id, label=rec.name, kind="asset", value=round(v, 2), manual=True))
            warnings += asset_notes
            if hasattr(self._assets, "entity_excludes"):
                asset_excl += await self._assets.entity_excludes(self.person, today)
        assets = [c for c in comps if c.kind == "asset"]
        liabs = [c for c in comps if c.kind == "liability"]
        total_assets = round(sum(c.value for c in assets), 2)
        total_liab = round(sum(c.value for c in liabs), 2)
        fin = [c for c in assets if c.key == "investment"]
        wf_extra = bool(x_assets or x_liabs)
        src = "ERI accounts" + ((" + Wealthfolio (investments, property, debts)" if wf_extra else " + Wealthfolio investments") if wf_in else "")
        note = ("Balances typed or read from a statement file are as of that file." if any(a.manual for a in accs) else "")
        totals = [
            TotalLine(view="total", value=total_assets,
                      basis=TotalBasis(includes=[c.label for c in assets], excludes=[c.label for c in liabs] + asset_excl or ["liabilities"],
                                       source=src, as_of=today, note=note)),
            TotalLine(view="net", value=round(total_assets - total_liab, 2),
                      basis=TotalBasis(includes=[c.label for c in assets] + [f"- {c.label}" for c in liabs], excludes=[],
                                       source=src, as_of=today, note=note)),
            TotalLine(view="financial", value=round(sum(c.value for c in fin), 2),
                      basis=TotalBasis(includes=[c.label for c in fin],
                                       excludes=[c.label for c in assets if c.key != "investment"] + [c.label for c in liabs],
                                       source=src, as_of=today)),
        ]
        hist = await self._history(accs, period, today)
        if held:                                    # the assets enter the history at the value they had on each day
            shifted = []
            for h in hist:
                add = sum(x for x in (self._assets.value_on(v, sh, h.date) for r, v, sh in held if r.currency == self.currency) if x is not None)
                shifted.append(h.model_copy(update={"assets": round(h.assets + add, 2), "net": round(h.net + add, 2)}))
            hist = shifted
        if wf_in:                                   # what the wrapper contributes enters the history at the shape it had on each day
            wf_net = sum(r.value for r in wfp["rows"])
            wf_net += sum(r.value for r in wfp["fill"].values()) + sum(v for _, _, v in x_assets) - sum(abs(v) for _, _, v in x_liabs)
            wf_liab = sum(abs(v) for _, _, v in x_liabs)
            try:
                first = hist[0].date if hist else engine.period_start(period, today, first=engine.month_back(today, 120))
                ser = await self._wrapper_history(first, today)
            except Exception as e:  # noqa: BLE001
                log.warning("wrapper history failed: %s", type(e).__name__)
                ser = []
                warnings.append("The history does not include the Wealthfolio values (their daily values could not be read)")
            if ser:
                # the wrapper's own curve, scaled so that its last day equals what the views add today: the part of the wrapper
                # that the native side values itself is not in that figure, so the shape is an approximation, the end point is exact
                last = ser[-1]
                k_net = wf_net / last[1] if last[1] > 0 else 1.0
                k_liab = wf_liab / last[2] if last[2] > 0 else 0.0

                def add(d):
                    n, li, pv = self._at(ser, d)
                    return n * k_net, li * k_liab, pv * k_net
                if hist:
                    out = []
                    for h in hist:
                        n, li, pv = add(h.date)
                        out.append(h.model_copy(update={"assets": round(h.assets + n + li, 2), "net": round(h.net + n, 2),
                                                        "liabilities": round(h.liabilities + li, 2),
                                                        "portfolio": round((h.portfolio or 0.0) + pv, 2)}))
                    hist = out
                else:
                    hist = [HistoryPoint(date=d, net=round(add(d)[0], 2), assets=round(add(d)[0] + add(d)[1], 2),
                                         liabilities=round(add(d)[1], 2), portfolio=round(add(d)[2], 2)) for d, *_ in ser]
            if wfp["filled"]:
                warnings.append(f"{wfp['filled']} account(s) are valued from Wealthfolio until the portfolio is moved to ERI")
            if wfp["aliased"]:
                warnings.append(f"{wfp['aliased']} Wealthfolio account(s) are also in ERI: counted once, history approximated")
        change_abs = change_ratio = None
        if len(hist) >= 2:
            a, b = hist[0], hist[-1]
            change_abs = round(b.net - a.net, 2)
            change_ratio = round(b.net / a.net - 1, 6) if a.net > 0 else None
        if stale:
            worst = max(stale, key=lambda s: s.days)
            warnings.append(f"{len(stale)} account(s) with an old balance (worst: {worst.label}, {worst.days} days)")
        sources, assumptions = self._src(accs, today), ["History is rebuilt backwards from the current balances and the booked movements."]
        if wf_in:
            sources = sources + [Source(id="wealthfolio", kind="provider", as_of=today,
                                        label="Wealthfolio (investments, property, debts)" if wf_extra else "Investments (Wealthfolio)")]
            assumptions = assumptions + ["Investments, property and debts are read from Wealthfolio until they are moved to ERI; money moved "
                                         "from a bank account to an investment account is a change of place, not a loss."]
        contributions = None
        pfa = [a.id for a in accs if self._pf_has(a)]
        if pfa:
            names = {a.id: a.name for a in accs}
            sources = sources + self._pf.sources(pfa)[0:]                  # type: ignore[union-attr]
            warnings = warnings + self._pf.warnings(pfa, names)            # type: ignore[union-attr]
            assumptions = assumptions + ["Investment accounts with portfolio data are valued from their positions at the latest "
                                         "prices; the history of those accounts is the daily valuation of the portfolio."]
            assumptions += self._pf.assumptions(pfa)                       # type: ignore[union-attr]
            if len(hist) >= 2 and hist[0].net_contribution is not None and hist[-1].net_contribution is not None:
                contributions = round(hist[-1].net_contribution - hist[0].net_contribution, 2)
        return NetWorth(meta=self.meta(today, sources, warnings, assumptions),
                        period=period.upper(), totals=totals, components=comps, stale=stale, history=hist,
                        change_abs=change_abs, change_ratio=change_ratio, contributions_in_period=contributions)

    async def _history(self, accs: Sequence[StoredAccount], period: str, today: date) -> List[HistoryPoint]:
        movers = [a for a in accs if a.kind != "loan" and a.balance is not None and not self._pf_has(a)]
        ids = [a.id for a in accs]
        first = None
        pfa = [a.id for a in accs if self._pf_has(a)]
        if period.upper() == "ALL":
            rows = await self.store.transactions(ids, date(1970, 1, 1), today)
            first = min((r["date"] for r in rows), default=None)
            pf_first = min((d for d in (self._pf.result.first_day(i) for i in pfa) if d), default=None) if pfa else None  # type: ignore[union-attr]
            first = min((d for d in (first, pf_first) if d), default=None)
        start = engine.period_start(period, today, first=first)
        if not accs:
            return []
        rows = await self.store.transactions([a.id for a in movers], start - timedelta(days=1), today)
        by: Dict[str, List[Tuple[date, float]]] = defaultdict(list)
        for r in rows:
            by[r["wealthfolio_account_id"]].append((r["date"], float(r["amount"])))
        pts: List[HistoryPoint] = []
        for d in _dates(start, today):
            assets = liabs = 0.0
            pf_value = pf_contrib = 0.0
            for a in accs:
                if a.kind == "loan":
                    liabs += self._value(a)
                    continue
                if self._pf_has(a):                 # valued from the positions of that day (SPEC 942.10)
                    v, c = self._pf.at(a.id, d)     # type: ignore[union-attr]
                    assets += v
                    pf_value += v
                    pf_contrib += c
                    continue
                bal, ref = a.balance, a.balance_at or today
                if bal is None:
                    c = self._computed_ok(a)         # anchor + movements, as of today: the history walks back from it like from a feed balance
                    if c is None:
                        continue
                    bal, ref = c.value, today
                moves = by.get(a.id, [])
                if d <= ref:
                    v = bal - sum(x for day, x in moves if d < day <= ref)
                else:
                    v = bal + sum(x for day, x in moves if ref < day <= d)
                assets += v
            pts.append(HistoryPoint(date=d, net=round(assets - liabs, 2), assets=round(assets, 2),
                                    liabilities=round(liabs, 2), portfolio=round(pf_value, 2) if pfa else None,
                                    net_contribution=round(pf_contrib, 2) if pfa else None))
        return pts

    # ── accounts ────────────────────────────────────────────────────────────
    def _summary(self, a: StoredAccount) -> AccountSummary:
        kind = _VIEW_KIND.get(a.kind, "other")
        val = self._value(a)
        if a.id in self._fill:                      # the wrapper's figures under the native account's identity
            return self._fill[a.id].model_copy(update={"id": a.id, "name": a.name, "group": a.institution or self._fill[a.id].group,
                                                       "institution": a.institution or self._fill[a.id].institution, "active": a.active})
        if self._pf_has(a):
            return AccountSummary(id=a.id, name=a.name, kind=kind, group=a.institution, currency=a.currency, value=round(val, 2),
                                  cash=self._pf.cash(a.id), invested=self._pf.invested(a.id),       # type: ignore[union-attr]
                                  as_of=self._pf.as_of(a.id), active=a.active,                      # type: ignore[union-attr]
                                  institution=a.institution or None)
        c = self._computed_ok(a)
        return AccountSummary(id=a.id, name=a.name, kind=kind, group=a.institution, currency=a.currency,
                              value=round(val, 2), cash=round(val, 2) if kind in ("bank", "savings") else None,
                              invested=round(val, 2) if kind == "investment" else None,
                              as_of=(c.last_move or c.anchor.as_of) if c is not None else a.balance_at,
                              active=a.active, institution=a.institution or None)

    async def accounts(self, today: date) -> Accounts:
        await self.prepare(today)
        accs = await self._mine()
        rows = [self._summary(a) for a in sorted(accs, key=lambda a: (a.institution, a.name))]
        basis = TotalBasis(includes=["the balance of every account listed"], excludes=["accounts not linked to ERI"],
                           source="ERI accounts", as_of=today)
        sources, warnings = self._src(accs, today), []
        wfp = await self._wrapper_part(today)
        if wfp is not None:
            if wfp["failed"]:
                warnings.append(self._WF_FAILED)
            warnings.extend(self._fill_notes(accs))
            if self._wf_used(wfp):
                rows = rows + sorted(wfp["rows"], key=lambda r: (r.group or "", r.name))
                sources = sources + [self._wf_source(today)]
                basis = TotalBasis(includes=["the balance of every account listed, including the investment accounts read from Wealthfolio"],
                                   excludes=["accounts not linked to ERI"], source="ERI accounts + Wealthfolio investments", as_of=today)
        pfa = [a.id for a in accs if self._pf_has(a)]
        if pfa:
            sources = sources + self._pf.sources(pfa)                                                  # type: ignore[union-attr]
            warnings = warnings + self._pf.warnings(pfa, {a.id: a.name for a in accs})                            # type: ignore[union-attr]
            basis = TotalBasis(includes=["the balance of every account listed; investment accounts with portfolio data are "
                                         "cash plus positions at the latest prices"],
                               excludes=["accounts not linked to ERI"] + [f"positions without a price ({a.name})" for a in accs
                                                                          if self._pf_has(a) and self._pf.excluded(a.id)],  # type: ignore[union-attr]
                               source="ERI accounts", as_of=today)
        warnings = warnings + self._computed_notes(accs)
        return Accounts(meta=self.meta(today, sources, warnings), accounts=rows, basis=basis)

    # ── allocation ──────────────────────────────────────────────────────────
    async def allocation(self, dimension: str, today: date) -> Allocation:
        await self.prepare(today)
        dim = dimension.lower()
        held_acc = await self._held_accounts()
        accs = [a for a in await self._mine() if a.kind != "loan" and a.id not in held_acc]
        if self._pf is not None and dim in ("asset", "currency", "type", "class", "region", "sector"):
            return self._pf_allocation(dim, accs, today)
        if dim == "asset":
            items = [(a.id, a.name, self._value(a)) for a in accs]
        elif dim == "currency":
            by: Dict[str, float] = defaultdict(float)
            for a in accs:
                by[a.currency] += self._value(a)
            items = [(k, k, v) for k, v in by.items()]
        elif dim in ("type", "class"):
            by = defaultdict(float)
            for a in accs:
                by[_CLASS_LABEL.get(a.kind, "Other")] += self._value(a)
            items = [(k, k, v) for k, v in by.items()]
        elif dim in ("region", "sector"):
            raise AdapterError(f"{dim}: the native store does not classify holdings yet")
        else:
            raise AdapterError("dimension must be one of asset, type, class, currency")
        wfp = await self._wrapper_part(today)
        x_assets, _x_liabs = await self._wf_extras(today)
        wf_src: List[Source] = []
        if self._wf_used(wfp, x_assets):
            wf_src = [Source(id="wealthfolio", kind="provider", as_of=today,
                             label="Wealthfolio (investments, property)" if x_assets else "Investments (Wealthfolio)")]
            if dim == "asset":
                items += [(r.id, r.name, r.value) for r in wfp["rows"]] + [(c, lbl, v) for c, lbl, v in x_assets]
            elif dim == "currency":
                items += [(r.currency, r.currency, r.value) for r in wfp["rows"]] + [(self.currency, self.currency, v) for _, _, v in x_assets]
            else:
                items += [("Investments", "Investments", sum(r.value for r in wfp["rows"]))] + [(lbl, lbl, v) for _, lbl, v in x_assets]
            merged: Dict[str, Tuple[str, float]] = {}
            for k, lbl, v in items:
                merged[k] = (lbl, merged.get(k, (lbl, 0.0))[1] + v)
            items = [(k, lbl, v) for k, (lbl, v) in merged.items()]
        slices = engine.allocation([(k, lbl, v) for k, lbl, v in items if v > 0], top=12)
        total = round(sum(v for _, _, v in items if v > 0), 2)
        basis = TotalBasis(includes=["the balance of every account of the person" + (", plus the Wealthfolio investment accounts" + (" and property" if x_assets else "") if wf_src else "")],
                           excludes=["liabilities"], source="ERI accounts" + ((" + Wealthfolio (investments, property)" if x_assets else " + Wealthfolio investments") if wf_src else ""), as_of=today)
        return Allocation(meta=self.meta(today, self._src(accs, today) + wf_src, [self._WF_FAILED] if wfp and wfp["failed"] else []),
                          dimension=dim, total=total,
                          slices=[Slice(**s) for s in slices], basis=basis)

    def _pf_allocation(self, dim: str, accs: Sequence[StoredAccount], today: date) -> Allocation:
        """Allocation when the person has portfolio data (SPEC 942.7): accounts with positions are expanded into their
        positions (and cash); the other accounts keep their balance line. Region and sector are positions only."""
        pf = self._pf
        assert pf is not None
        if dim in ("region", "sector") and not pf.capabilities()["allocation_" + dim]:
            raise AdapterError(f"{dim}: the native store does not classify holdings yet")
        plain = [a for a in accs if not self._pf_has(a)]
        inner = pf.allocation(dim)
        items: List[Tuple[str, str, float]] = list(inner.items)
        if dim == "asset":
            items += [(a.id, a.name, self._value(a)) for a in plain]
        elif dim == "currency":
            by: Dict[str, float] = defaultdict(float)
            for a in plain:
                by[a.currency] += self._value(a)
            items += [(k, k, v) for k, v in by.items()]
        elif dim in ("type", "class"):
            by = defaultdict(float)
            for a in plain:
                by[_CLASS_LABEL.get(a.kind, "Other")] += self._value(a)
            items += [(k, k, v) for k, v in by.items()]
        slices = engine.allocation([(k, lbl, v) for k, lbl, v in items if v > 0], top=12)
        total = round(sum(v for _, _, v in items if v > 0), 2)
        names = {a.id: a.name for a in accs}
        pfa = [a.id for a in accs if self._pf_has(a)]
        warnings = pf.warnings(pfa, names)
        coverage = None
        if dim in ("type", "class", "region", "sector"):
            coverage = inner.coverage
            if coverage < 0.95:
                warnings.append(f"classification covers {coverage * 100:.0f} % of the portfolio")
        if pf.resolved.stale and dim in ("region", "sector"):
            warnings.append("classification data older than 7 days for " + ", ".join(pf.symbol(i) for i in pf.resolved.stale))
        excl = ["liabilities"] + ([f"positions without a price ({names[i]})" for i in pfa if pf.excluded(i)])
        if dim in ("region", "sector"):
            basis = TotalBasis(includes=["investment positions valued at the latest price"],
                               excludes=["bank and savings balances"] + excl, source="ERI portfolio", as_of=today,
                               note="Today's classification applied to today's positions.")
        else:
            basis = TotalBasis(includes=["the balance of every account of the person; positions at the latest price"],
                               excludes=excl, source="ERI accounts", as_of=today,
                               note="Today's classification applied to today's positions." if dim in ("type", "class") else "")
        return Allocation(meta=self.meta(today, self._src(accs, today) + pf.sources(pfa), warnings, pf.assumptions(pfa)),
                          dimension=dim, total=total, slices=[Slice(**s) for s in slices], coverage_ratio=coverage, basis=basis)

    # ── investment account ──────────────────────────────────────────────────
    async def investment_account(self, account_id: str, period: str, today: date) -> InvestmentAccount:
        await self.prepare(today)
        acc = next((a for a in await self._mine() if a.id == account_id), None)
        if acc is None:
            wfp = await self._wrapper_part(today)
            if wfp is not None and any(r.id == account_id for r in wfp["rows"]):        # an account only the wrapper knows
                return await WealthfolioAdapter(self._wf, self.currency).investment_account(account_id, period, today)
            raise AdapterError("unknown account")
        if acc.kind not in ("investment", "savings"):
            raise AdapterError("this account is not an investment or savings account")
        if self._pf_has(acc):
            return self._pf_account(acc, period, today)
        if acc.id in self._fill:                    # valued by the wrapper: its detail (positions, returns) is the wrapper's too
            try:
                inv = await WealthfolioAdapter(self._wf, self.currency).investment_account(self._fill[acc.id].id, period, today)
                meta = self.meta(today, [self._wf_source(today)], self._fill_notes([acc]))
                return inv.model_copy(update={"account": self._summary(acc), "meta": meta})
            except Exception as e:  # noqa: BLE001 - fall back to the value only
                log.warning("wrapper account detail failed: %s", type(e).__name__)
        rows = await self.store.transactions([acc.id], date(1970, 1, 1), today)
        rows.sort(key=lambda r: (r["date"], r["transaction_id"]), reverse=True)
        moves = [Movement(id=r["transaction_id"][:12], date=r["date"], type="DEPOSIT" if r["amount"] > 0 else "WITHDRAWAL",
                          amount=round(abs(float(r["amount"])), 2), currency=r["currency"], note=r["description"])
                 for r in rows[:200]]
        flows = [(r["date"], float(r["amount"])) for r in rows if r["amount"]]
        ret = Returns(period=period.upper())
        val = self._value(acc)
        if flows and val > 0:
            x = engine.mwr(flows, val, today)
            if x is not None:
                ret.mwr_annualised, ret.source = round(x, 6), "computed"
                ret.notes.append("money-weighted return computed from the dated deposits and withdrawals")
        if ret.source == "none":
            ret.notes.append("returns are not available: the native store holds balances and movements, not positions")
        basis = TotalBasis(includes=["the balance of this account"], excludes=["positions and prices"], source="ERI accounts",
                           as_of=acc.balance_at or today)
        return InvestmentAccount(meta=self.meta(today, self._src([acc], today) + ([self._wf_source(today)] if acc.id in self._fill else []),
                                         list(ret.notes) + self._fill_notes([acc])), account=self._summary(acc),
                                 basis=basis, positions=[], returns=ret, movements=moves)

    def _pf_account(self, acc: StoredAccount, period: str, today: date) -> InvestmentAccount:
        """The account detail from the portfolio engine: positions, lots, movements, dividends, returns (SPEC 942.10)."""
        pf = self._pf
        assert pf is not None
        positions = pf.positions(acc.id)
        returns = pf.returns(acc.id, period)
        miss = pf.excluded(acc.id)
        as_of = pf.as_of(acc.id)
        basis = TotalBasis(includes=["cash and positions of this account, valued at the latest price of each position"],
                           excludes=["other accounts", "pending orders"] + [f"{pf.symbol(p.instrument)} (no price)" for p in miss],
                           source="ERI portfolio", as_of=as_of,
                           note="Prices dated before the as-of day are carried forward." if as_of < today else "")
        warnings = pf.warnings([acc.id], {acc.id: acc.name}) + list(returns.notes)
        return InvestmentAccount(meta=self.meta(today, self._src([acc], today) + pf.sources([acc.id]), warnings,
                                                pf.assumptions([acc.id])),
                                 account=self._summary(acc), basis=basis, positions=positions, returns=returns,
                                 lots=pf.lots(acc.id), movements=pf.movements(acc.id), dividends=pf.dividends(acc.id))

    async def attention_cards(self, today: date) -> List[AttentionCard]:
        """Cards of the Today strip from the portfolio (missing and old prices, negative cash). Empty without portfolio data."""
        await self.prepare(today)
        if self._pf is None:
            return []
        return self._pf.attention({a.id: a.name for a in await self._mine()})

    async def movers(self, period: str, today: date) -> Movers:
        await self.prepare(today)
        if self._pf is not None:
            best, worst, res = self._pf.movers(period)
            warn = [f"{self._pf.symbol(i)}: left out of the movers ({why.replace('_', ' ')})" for i, why in res.skipped]
            return Movers(meta=self.meta(today, self._pf.sources(self._pf.accounts), warn, self._pf.assumptions(self._pf.accounts)),
                          period=period.upper(), best=best, worst=worst)
        return Movers(meta=self.meta(today, self._src([], today), ["the native store has no priced positions: no movers"]),
                      period="ALL", best=[], worst=[])

    async def goals(self, today: date) -> Goals:
        await self.prepare(today)
        mine = {a.id: a for a in await self._mine()}
        out: List[Goal] = []
        for g in await self.store.goals(self.person):
            cur = sum(self._value(mine[i]) for i in g.account_ids if i in mine)
            prog = (cur / g.target) if g.target else 0.0
            out.append(Goal(name=g.name, target=round(g.target, 2), current=round(cur, 2), progress=round(prog, 6),
                            target_date=g.target_date, achieved=g.achieved or prog >= 1.0,
                            on_track=engine.on_track(g.started, g.target_date, today, prog)))
        return Goals(meta=self.meta(today, self._src(list(mine.values()), today)), goals=out)
