# SPDX-License-Identifier: MPL-2.0
"""The parity checker of the native portfolio against Wealthfolio (SPEC 942.9, slice P5).

    python -m finance_agent.native.portfolio.parity --person NAME --boundary YYYY-MM-DD --account WF_ID [--account ...]
        [--to YYYY-MM-DD] [--signoff F.json] [--tol layer=value ...] [--json] [--report-file F] [--record] [--show-accounts]

(The spec names `finance_agent.native.portfolio_parity`; this slice owns only `native/portfolio/`, so the command lives here.)

READ-ONLY and repeatable. It runs the native engine on the activities the import wrote, reads Wealthfolio's own figures through the
`ParitySource` Protocol (reads only: `RestParitySource` goes through `ReadOnlyWealthfolio`; a tiny allow-list facade adds the quote
history), and compares layer by layer with the tolerances of 942.9. It makes no network call of its own and writes nothing, except
what is asked for explicitly: `--report-file` (mode 0600, outside the repository) and `--record`, which updates the probation
file (below).

Exit codes: 0 pass (every blocking difference signed off, and something was compared), 1 fail, 2 refusal (feature off, a source that
cannot be read, an unmapped account, a boundary that disagrees with the recorded one, a date in the future).

**Layers** (`LAYERS`): `ledger` (every Wealthfolio activity against the native row it became: missing, extra, date shift, quantity,
price, fx, amount ...), `positions` (quantity per instrument, cash per currency), `cost`, `valuation`, `prices`, `realised`,
`income`, `performance` (TWR and money-weighted), `allocation`. A layer that cannot be compared says why (`not_comparable`): there
is no per-day figure to read, the cost-basis methods differ, the two ledgers differ after the boundary, ... so «pass» is never
confused with «equal». Wealthfolio's figures that are CURRENT (holdings, valuation, performance, allocation) are compared only when
the run is for today AND both ledgers hold the same number of activities from the boundary on (the owner keeps both in step).

**Differences** carry an opaque id (a hash that includes the compared numbers, so a sign-off expires when they change), the layer,
the kind, a day and a numeric delta (as a fraction where the layer is a ratio). They never carry a name, a ticker, an ISIN, an
account name or id, a description or an absolute amount: accounts and instruments are opaque handles whose mapping stays local
(`--show-accounts` prints the account handles next to the ids YOU passed). A MISSING or EXTRA item has no delta at all, only the order
of magnitude. `source_difference` and `method_difference` are shown, but do not fail the run: they are known differences of source.

**Probation** (SPEC 942.9/942.16 decision 6): with `--record` a run is appended to the host file `FINANCE_PORTFOLIO_PARITY_STATE_FILE`
(JSON, mode 0600, ids and dates only). The switch slice reads it with `probation_status`. Rules, written once: a day counts once (a
second run the same day replaces that day's result); a failing day resets the streak; a calendar day without a run resets it too
(a daily dry run is the point); the coverage flags (month end, dividend, split) accumulate only inside the current streak; a run that
compared nothing is not a pass; `fresh` means the last pass is at most 7 days old.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple

from ...view import engine as _engine
from .. import history as H
from ..boundary import Boundary, BoundaryError
from ..rawdb import SourceError
from ..store import StoreError
from . import entry as ent
from . import perf_inputs
from . import valuation as val
from . import wf_import as WI
from .lots import EngineConfig, replay
from .pricesync import load_book
from .store import PortfolioError, PortfolioStore, portfolio_enabled, q8
from .types import ZERO, Activity, ActivityType, CostMethod

T = ActivityType
LAYERS = ("ledger", "positions", "cost", "valuation", "prices", "realised", "income", "performance", "allocation")
KINDS = ("missing", "extra", "value", "rounding", "source_difference", "method_difference", "price_difference", "boundary_violation",
         "date_shift")
NON_BLOCKING = frozenset({"source_difference", "method_difference"})
PERIODS = ("1M", "3M", "YTD", "1Y", "ALL")
PROBATION_DAYS = 30
FRESH_DAYS = 7
ENV_STATE = "FINANCE_PORTFOLIO_PARITY_STATE_FILE"
DEFAULT_STATE_NAME = "portfolio-parity-state.json"
TAXONOMY = ("type", "class", "region", "sector")
# Said in every report, whatever the outcome: what a pass does NOT cover (942.9: «pass is never confused with equal»)
CAVEATS: Dict[str, List[str]] = {
    "ledger": ["compares Wealthfolio's rows with what the import mapped from them: it proves the import, not the engine"],
    "positions": ["quantities and cash are compared at the run day only, not at several past dates: Wealthfolio gives no past holdings"],
    "cost": ["the number of lots per position is not compared: Wealthfolio's holdings give none"],
    "income": ["compared with the sum of Wealthfolio's dividend and interest activities (what the wrapper screens show), not with an engine of its own"],
    "performance": ["only the account totals Wealthfolio states are compared; a figure it does not give is listed as not comparable",
                    "the time-weighted return is compared with the flow-at-start-of-day convention Wealthfolio uses; the native figure shown in "
                    "the app puts a flow at the end of its day, so after a large deposit or purchase the two can differ by design"],
}


@dataclass(frozen=True)
class Tolerances:
    """The defaults of 942.9; every one is overridable per run (`--tol layer=value`)."""
    quantity: Decimal = Decimal("1e-6")
    cash: Decimal = Decimal("0.01")
    cost: Decimal = Decimal("0.01")
    value_pct: Decimal = Decimal("0.0001")        # 0.01 % of value ...
    value_abs: Decimal = Decimal("1.00")          # ... or this, whichever is larger
    price_pct: Decimal = Decimal("0.005")         # 0.5 %
    realised: Decimal = Decimal("0.01")
    income: Decimal = Decimal("0.01")
    twr: Decimal = Decimal("1e-4")                # absolute, on the fraction
    mwr: Decimal = Decimal("5e-4")
    allocation: Decimal = Decimal("1e-3")


# ── what the source gives (all plain data, no private text in anything that is printed) ───────────────────────────────────────

@dataclass(frozen=True)
class WfHolding:
    ident: WI.Identity
    cash: bool
    currency: str
    quantity: Decimal                  # units, or the local amount for a cash row
    cost_base: Optional[Decimal]
    value_base: Optional[Decimal]


@dataclass(frozen=True)
class WfValuation:
    total_base: Decimal
    as_of: Optional[date] = None


@dataclass(frozen=True)
class WfPerf:
    twr: Optional[Decimal]             # cumulative, a fraction
    irr: Optional[Decimal]             # as Wealthfolio states it


class ParitySource(WI.WealthfolioSource, Protocol):
    """Everything the checker may ask Wealthfolio. `None` always means «Wealthfolio does not give this figure»: the layer is then
    reported as not comparable, never reconstructed from the same activities (that would be a circular proof)."""

    async def holdings(self, account: str) -> List[WfHolding]: ...
    async def valuation(self, account: str) -> Optional[WfValuation]: ...
    async def valuation_series(self, account: str, days: Sequence[date]) -> Optional[Dict[date, Decimal]]: ...
    async def performance(self, account: Optional[str], period: str, start: date, end: date) -> Optional[WfPerf]:
        """`account=None` is the total of the compared accounts."""
    async def allocations(self, account: str) -> Dict[str, Dict[str, Decimal]]:
        """Taxonomy dimensions (`type`, `class`, `region`, `sector`) -> label -> ratio."""
    async def quotes(self, ident: WI.Identity, start: date, end: date) -> Optional[Dict[date, Decimal]]: ...
    async def realised_by_year(self, account: str) -> Optional[Dict[int, Decimal]]: ...


def _dec(x: Any) -> Optional[Decimal]:
    if x is None or x == "" or isinstance(x, bool):
        return None
    try:
        d = Decimal(str(x))
    except Exception:  # noqa: BLE001
        return None
    return d if d.is_finite() else None


def _base(v: Any) -> Optional[Decimal]:
    """Wealthfolio money fields are {local, base} or plain numbers (`portfolio.base`)."""
    if isinstance(v, Mapping):
        v = v.get("base", v.get("local"))
    return _dec(v)


def _local(v: Any) -> Optional[Decimal]:
    if isinstance(v, Mapping):
        v = v.get("local", v.get("base"))
    return _dec(v)


def parse_holdings(rows: Iterable[Mapping[str, Any]]) -> List[WfHolding]:
    """The REST holdings (`/holdings/query`, the keys the wrapper already reads) as typed rows. ASSUMPTION, unverified: a cash row
    carries its currency in `localCurrency` (or the instrument) and its amount in `quantity` or `marketValue.local`."""
    out: List[WfHolding] = []
    for h in rows:
        ins = h.get("instrument") or {}
        cash = str(h.get("holdingType") or "").lower() == "cash"
        ccy = str(ins.get("currency") or h.get("localCurrency") or "").upper()
        ident = WI.Identity(asset_id=str(ins.get("id") or h.get("assetId") or ""), ticker=str(ins.get("symbol") or ""),
                            isin=str(ins.get("isin") or "").upper(), mic=str(ins.get("exchangeMic") or "").upper(), currency=ccy,
                            name=str(ins.get("name") or ""))
        qty = _dec(h.get("quantity"))
        if qty is None:
            qty = _local(h.get("marketValue")) or ZERO
        out.append(WfHolding(ident, cash, ccy, qty, _base(h.get("costBasis")), _base(h.get("marketValue"))))
    return out


def parse_performance(perf: Mapping[str, Any]) -> Optional[WfPerf]:
    r = (perf or {}).get("returns") or {}
    twr = _dec(r.get("twr"))                                   # cumulative
    irr = _dec(r.get("annualizedIrr")) if r.get("annualizedIrr") is not None else _dec(r.get("irr"))     # annualised, as `returns_line` prefers
    return None if twr is None and irr is None else WfPerf(twr, irr)


def parse_allocations(tax: Mapping[str, Any]) -> Dict[str, Dict[str, Decimal]]:
    """`/allocations/query`: `securityTypes|assetClasses|regions|sectors` -> `categories[{categoryName, percentage}]`."""
    keys = {"type": "securityTypes", "class": "assetClasses", "region": "regions", "sector": "sectors"}
    out: Dict[str, Dict[str, Decimal]] = {}
    for dim, k in keys.items():
        cats = ((tax or {}).get(k) or {}).get("categories") or []
        rows = {str(c.get("categoryName") or c.get("categoryId")): (_dec(c.get("percentage")) or ZERO) / 100 for c in cats}
        if rows:
            out[dim] = rows
    return out


def parse_quotes(rows: Iterable[Mapping[str, Any]]) -> Dict[date, Decimal]:
    """ASSUMPTION, unverified: quote history rows carry a `timestamp` (or `date`) and a `close`."""
    out: Dict[date, Decimal] = {}
    for q in rows or []:
        raw = q.get("timestamp") or q.get("date") or q.get("day")
        px = _dec(q.get("close"))
        try:
            d = date.fromisoformat(str(raw)[:10])
        except ValueError:
            continue
        if px is not None:
            out[d] = px
    return out


class _QuoteReader:
    """An allow-list facade over the raw client: the quote history and nothing else (`ReadOnlyWealthfolio` does not expose it)."""
    _READS = frozenset({"quote_history"})

    def __init__(self, wf: Any):
        object.__setattr__(self, "_wf", wf)

    def __getattr__(self, name: str) -> Any:
        if name in self._READS:
            return getattr(object.__getattribute__(self, "_wf"), name)
        raise AttributeError(f"{name}: the quote reader is read-only")

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("the quote reader is read-only")


class RestParitySource(WI.RestWealthfolioSource):
    """The REST implementation. Figures Wealthfolio's REST API does not give per account (a per-day valuation series, realised gain
    by year, a total return) are `None` here: those layers are reported as not comparable. Not exercised against a live
    instance by this slice."""

    def __init__(self, wf: Any):
        super().__init__(wf)
        self._quotes = _QuoteReader(wf)

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "RestParitySource":
        from ..legacy_feed import wf_from_env
        return cls(wf_from_env(dict(env) if env is not None else None))

    async def holdings(self, account: str) -> List[WfHolding]:
        return parse_holdings(await self._wf.holdings(account))

    async def valuation(self, account: str) -> Optional[WfValuation]:
        cur = await self._wf.current(account) or {}
        row = next((x for x in cur.get("accounts") or [] if str(x.get("accountId")) == account), None)
        total = _dec((row or {}).get("totalValueBase"))
        if total is None:
            return None
        try:
            as_of = date.fromisoformat(str((row or {}).get("sourceDataAsOf") or "")[:10])
        except ValueError:
            as_of = None
        return WfValuation(total, as_of)

    async def valuation_series(self, account: str, days: Sequence[date]) -> Optional[Dict[date, Decimal]]:
        return None                       # `net_worth_history` is a global total (banks and manual assets included)

    async def performance(self, account: Optional[str], period: str, start: date, end: date) -> Optional[WfPerf]:
        if account is None:
            return None
        return parse_performance(await self._wf.performance(account, "" if period == "ALL" else start.isoformat(), end.isoformat()))

    async def allocations(self, account: str) -> Dict[str, Dict[str, Decimal]]:
        return parse_allocations(await self._wf.allocations(account))

    async def quotes(self, ident: WI.Identity, start: date, end: date) -> Optional[Dict[date, Decimal]]:
        if not ident.asset_id:
            return None
        try:
            got = parse_quotes(await self._quotes.quote_history(ident.asset_id))
        except Exception:  # noqa: BLE001 - a provider/shape problem is a missing layer, not a crash
            return None
        return {d: v for d, v in got.items() if start <= d <= end} or None

    async def realised_by_year(self, account: str) -> Optional[Dict[int, Decimal]]:
        return None


# ── handles and differences ──────────────────────────────────────────────────

def _h(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def account_handle(native_account_id: str) -> str:
    return "acct-" + _h("pa1", native_account_id)[:6]


def instrument_handle(account: str, key: str) -> str:
    """Account handle + the native instrument id (or, for a Wealthfolio-only holding, a hash of its identifiers): never a bare
    hash of an ISIN, a ticker or a Wealthfolio id."""
    return "pos-" + _h("pi1", account, key)[:6]


def _q(x: Optional[Decimal]) -> str:
    return "-" if x is None else format(x.quantize(Decimal("0.0001")).normalize(), "f")


def _mag(x: Optional[Decimal]) -> Optional[int]:
    if x is None or x == 0:
        return None
    return int(math.floor(math.log10(abs(float(x)))))


@dataclass
class Difference:
    id: str
    layer: str
    kind: str
    account: str
    instrument: str = ""
    day: str = ""
    field: str = ""
    delta: Optional[str] = None
    delta_pct: Optional[str] = None
    magnitude: Optional[int] = None
    blocking: bool = True
    signed_off: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


class Collector:
    """Builds differences with stable, value-bound ids (duplicates get a `.n` suffix, as in the cash parity of SPEC 934)."""

    def __init__(self, signoff: Mapping[str, str]):
        self.signoff = signoff
        self.items: List[Difference] = []
        self._seen: Dict[str, int] = defaultdict(int)

    def add(self, layer: str, kind: str, account: str, *, instrument: str = "", day: str = "", field: str = "",
            wf: Optional[Decimal] = None, native: Optional[Decimal] = None, ratio: bool = False) -> Difference:
        base = _h("pd1", layer, kind, account, instrument, day, field, _q(wf), _q(native))[:10]
        self._seen[base] += 1
        did = base if self._seen[base] == 1 else f"{base}.{self._seen[base]}"
        delta = pct = None
        if kind not in ("missing", "extra") and wf is not None and native is not None:
            d = native - wf
            delta = format(d.quantize(Decimal("0.000001")).normalize(), "f")
            if not ratio and wf != 0:
                pct = format((d / abs(wf)).quantize(Decimal("0.000001")).normalize(), "f")
        mag = _mag(wf if wf is not None else native)
        diff = Difference(did, layer, kind, account, instrument, day, field, delta, pct, mag, kind not in NON_BLOCKING,
                          did in self.signoff)
        self.items.append(diff)
        return diff


@dataclass
class LayerNote:
    layer: str
    account: str
    reason: str                    # a fixed phrase: never row content


@dataclass
class Report:
    boundary: str
    as_of: str
    accounts: List[str]
    differences: List[Difference]
    notes: List[LayerNote]
    compared: Dict[str, int]
    stale_signoffs: int = 0
    covered: Dict[str, Optional[bool]] = field(default_factory=dict)

    @property
    def open_blocking(self) -> int:
        return sum(1 for d in self.differences if d.blocking and not d.signed_off)

    @property
    def passed(self) -> bool:
        return self.open_blocking == 0 and sum(self.compared.values()) > 0

    @property
    def verdict(self) -> str:
        return "pass" if self.passed else "fail"

    def as_dict(self) -> Dict[str, Any]:
        layers = {}
        for ly in LAYERS:
            ds = [d for d in self.differences if d.layer == ly]
            layers[ly] = {"compared": self.compared.get(ly, 0), "differences": len(ds),
                          "open": sum(1 for d in ds if d.blocking and not d.signed_off),
                          "signed_off": sum(1 for d in ds if d.signed_off),
                          "not_comparable": [{"account": n.account, "reason": n.reason} for n in self.notes if n.layer == ly],
                          "caveats": CAVEATS.get(ly, [])}
        return {"verdict": self.verdict, "boundary": self.boundary, "as_of": self.as_of, "accounts": self.accounts,
                "open_differences": self.open_blocking, "stale_signoffs": self.stale_signoffs, "covered": self.covered,
                "layers": layers, "differences": [d.as_dict() for d in self.differences]}


def render_text(rep: Report) -> str:
    d = rep.as_dict()
    out = [f"parity {rep.verdict.upper()}  boundary {rep.boundary}  as of {rep.as_of}  accounts {len(rep.accounts)}  "
           f"open differences {rep.open_blocking}"]
    for ly in LAYERS:
        x = d["layers"][ly]
        out.append(f"- {ly}: compared {x['compared']}, differences {x['differences']} (open {x['open']}, signed off {x['signed_off']}), "
                   f"not comparable {len(x['not_comparable'])}")
        for n in x["not_comparable"]:
            out.append(f"    not comparable {n['account']}: {n['reason']}")
        for c in x["caveats"]:
            out.append(f"    note: {c}")
    for df in rep.differences:
        tail = (f" delta {df.delta}" if df.delta is not None else "") + (f" ({df.delta_pct})" if df.delta_pct is not None else "")
        out.append(f"  {df.id} {df.layer}/{df.kind} {df.account} {df.instrument} {df.day} {df.field}{tail}"
                   f"{' [signed off]' if df.signed_off else ''}{' [informational]' if not df.blocking else ''}".rstrip())
    if not rep.compared or not sum(rep.compared.values()):
        out.append("nothing could be compared: this is NOT a pass")
    out.append("PASS means every blocking difference is signed off; it does not mean the two are identical: read the not comparable lines.")
    return "\n".join(out)


# ── native figures ──────────────────────────────────────────────────────────

@dataclass
class Native:
    account_id: str
    handle: str
    method: Any
    base: str
    acts: List[Activity]
    result: Any
    book: Any
    instruments: Dict[str, Any]
    first: Optional[date]


async def load_native(store: PortfolioStore, person: str, account_id: str, to: date) -> Native:
    acct = await store.account(person, account_id)
    if acct is None:
        raise PortfolioError("unknown account")
    acts = [a for a in await store.activities(person, [account_id])]
    used = {a.instrument for a in acts if a.instrument}
    insts = [i for i in await store.instruments(person) if i.id in used]
    eff = [a for a in acts if not a.voided]
    first = min((a.day for a in eff), default=None)
    ccys = {a.currency for a in acts if a.currency} | {i.currency for i in insts}
    book = await load_book(store, person, insts, first, to, ccys, acct.base_currency)
    cfg = EngineConfig(base_currency=acct.base_currency.upper(), cost_method=acct.cost_basis_method, fx=book.fx, prices=book.prices)
    return Native(account_id, account_handle(account_id), acct.cost_basis_method, acct.base_currency.upper(), acts,
                  replay(acts, cfg, until=to), book, {i.id: i for i in insts}, first)


def sample_days(first: Optional[date], to: date) -> List[date]:
    """Month ends in the window plus the last day (942.9, valuation row)."""
    if first is None:
        return []
    out, y, m = [], first.year, first.month
    while True:
        nxt = date(y + (m == 12), 1 if m == 12 else m + 1, 1)
        end = nxt - timedelta(days=1)
        if end >= to:
            break
        if end >= first:
            out.append(end)
        y, m = nxt.year, nxt.month
    out.append(to)
    return sorted(set(out))


def _tol_value(t: Tolerances, wf: Decimal) -> Decimal:
    return max(t.value_abs, abs(wf) * t.value_pct)


# ── the comparison ───────────────────────────────────────────────────────────

@dataclass
class Context:
    source: ParitySource
    store: PortfolioStore
    person: str
    boundary: Boundary
    to: date
    today: date
    tol: Tolerances
    col: Collector
    notes: List[LayerNote] = field(default_factory=list)
    compared: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    covered: Dict[str, Optional[bool]] = field(default_factory=lambda: {"month_end": False, "dividend": False, "split": None})

    def skip(self, layer: str, account: str, reason: str) -> None:
        self.notes.append(LayerNote(layer, account, reason))

    def did(self, layer: str, n: int = 1) -> None:
        self.compared[layer] += n


def _close(a: Decimal, b: Decimal, tol: Decimal) -> bool:
    return abs(a - b) <= tol


async def _ledger(cx: Context, ap: WI.AccountPlan, nat: Native) -> None:
    A, ly = nat.handle, "ledger"
    cx.did(ly, ap.before)
    for key in ap.waiting_keys:
        cx.col.add(ly, "missing", A, instrument=instrument_handle(A, "wait|" + key), field="instrument")
    for act in ap.new_rows:
        cx.col.add(ly, "missing", A, instrument=instrument_handle(A, act.instrument or "cash"), day=act.day.isoformat(), field="row",
                   wf=act.amount or act.quantity * act.unit_price)
    for reason, n in sorted(ap.skipped.items()):                 # rows Wealthfolio has that could not be represented: never silent
        cx.col.add(ly, "missing", A, field="skipped:" + reason, wf=Decimal(n), ratio=True)
    for name, n in sorted(ap.unsupported_types.items()):
        cx.col.add(ly, "missing", A, field="type:" + (name if re.fullmatch(r"[A-Z_]{1,24}", name) else "other"), wf=Decimal(n), ratio=True)
    if ap.doubtful:
        cx.col.add(ly, "missing", A, field="duplicate_id", wf=Decimal(ap.doubtful), ratio=True)
    for old in ap.gone_rows:
        cx.col.add(ly, "extra", A, instrument=instrument_handle(A, old.instrument or "cash"), day=old.day.isoformat(), field="row",
                   native=old.amount or old.quantity * old.unit_price)
    fields = (("quantity", "quantity"), ("unit_price", "price"), ("amount", "amount"), ("fee", "fee"), ("tax", "tax"),
              ("fx_rate", "fx"), ("split_ratio", "split_ratio"))
    for want, have in ap.pairs:
        inst = instrument_handle(A, have.instrument or "cash")
        if want.day != have.day:
            cx.col.add(ly, "date_shift", A, instrument=inst, day=have.day.isoformat(), field="day",
                       wf=Decimal(want.day.toordinal()), native=Decimal(have.day.toordinal()), ratio=True)
        for attr, name in fields:
            w, n = q8(getattr(want, attr)) if getattr(want, attr) is not None else None, \
                q8(getattr(have, attr)) if getattr(have, attr) is not None else None
            if w != n:
                cx.col.add(ly, "value", A, instrument=inst, day=have.day.isoformat(), field=name, wf=w, native=n)
        for attr in ("type", "currency", "instrument", "subtype"):
            if getattr(want, attr) != getattr(have, attr):
                cx.col.add(ly, "value", A, instrument=inst, day=have.day.isoformat(), field=attr)
    everyone = await cx.store.activities(cx.person)
    legs: Dict[str, List[Activity]] = defaultdict(list)
    for a in everyone:
        if a.pair_id and not a.voided and a.type in (T.TRANSFER_IN, T.TRANSFER_OUT) and a.flow.value == "internal":
            legs[a.pair_id].append(a)
    for a in nat.acts:
        if a.voided or a.flow.value != "internal" or a.type not in (T.TRANSFER_IN, T.TRANSFER_OUT):
            continue
        mates = [x for x in legs.get(a.pair_id or "", []) if x.account_id != a.account_id and x.type != a.type]
        if not a.pair_id or len(mates) != 1:
            cx.col.add(ly, "value", A, instrument=instrument_handle(A, a.instrument or "cash"), day=a.day.isoformat(), field="pair")
    b = cx.boundary
    for a in nat.acts:
        if a.voided:
            continue
        if (a.source.startswith(WI.SOURCE_PREFIX) and b.is_native(a.day)) or (not a.source.startswith(WI.SOURCE_PREFIX) and b.is_history(a.day)):
            cx.col.add(ly, "boundary_violation", A, instrument=instrument_handle(A, a.instrument or "cash"), day=a.day.isoformat(), field="day")


def _current_ok(cx: Context, ap: WI.AccountPlan, nat: Native, layer: str) -> Optional[str]:
    """Why Wealthfolio's CURRENT figures cannot be compared with the native ones at `to` (None = they can)."""
    if cx.to != cx.today:
        return "Wealthfolio's figures are for today: the run is for another day"
    tail = sum(1 for a in nat.acts if not a.voided and cx.boundary.is_native(a.day) and not a.source.startswith(WI.SOURCE_PREFIX))
    if tail != ap.from_boundary:
        return "the two ledgers hold a different number of activities from the boundary on"
    return None


async def _match_holdings(cx: Context, nat: Native, holdings: List[WfHolding]) -> Tuple[List[Tuple[WfHolding, Optional[str]]], set]:
    out, claimed = [], set()
    for h in holdings:
        if h.cash:
            out.append((h, None))
            continue
        got = await WI._resolve(cx.store, cx.person, h.ident, False)
        iid = got.instrument if got.status == "resolved" else None
        out.append((h, iid))
        if iid:
            claimed.add(iid)
    return out, claimed


async def _current(cx: Context, ap: WI.AccountPlan, nat: Native, wf_method: Optional[Any]) -> None:
    A = nat.handle
    why = _current_ok(cx, ap, nat, "positions")
    layers = ("positions", "cost", "valuation", "allocation")
    if why:
        for ly in layers:
            cx.skip(ly, A, why)
        return
    holdings = await cx.source.holdings(ap.ref)
    matched, claimed = await _match_holdings(cx, nat, holdings)
    pos = val.value_positions(nat.result, nat.account_id, cx.to, nat.book.prices, nat.book.fx)
    by_inst = {p.instrument: p for p in pos}
    # positions: quantity per instrument, cash per currency
    for h, iid in matched:
        if h.cash:
            continue
        key = iid or "wf|" + "|".join(h.ident.key)
        ih = instrument_handle(A, key)
        p = by_inst.get(iid) if iid else None
        if p is None:
            cx.col.add("positions", "missing", A, instrument=ih, wf=h.quantity)
        else:
            cx.did("positions")
            if not _close(h.quantity, p.quantity, cx.tol.quantity):
                cx.col.add("positions", "value", A, instrument=ih, field="quantity", wf=h.quantity, native=p.quantity)
    for iid, p in by_inst.items():
        if iid not in claimed:
            cx.col.add("positions", "extra", A, instrument=instrument_handle(A, iid), native=p.quantity)
    st = nat.result.state_at(nat.account_id, cx.to)
    cash_native = {c: v for c, v in (st.cash.items() if st else ()) if v != 0}
    cash_wf: Dict[str, Decimal] = {}
    for h, _ in matched:
        if h.cash:
            cash_wf[h.currency] = cash_wf.get(h.currency, ZERO) + h.quantity
    for ccy in sorted(set(cash_native) | set(cash_wf)):
        w, n = cash_wf.get(ccy, ZERO), cash_native.get(ccy, ZERO)
        cx.did("positions")
        if not _close(w, n, cx.tol.cash):
            cx.col.add("positions", "value", A, instrument=instrument_handle(A, "cash|" + ccy), field="cash", wf=w, native=n)
    # cost: only when the methods agree (an account that states none is assumed to use the documented default, FIFO)
    wf_m = wf_method or CostMethod.FIFO
    if wf_m != nat.method:
        cx.skip("cost", A, "the cost-basis methods differ between the two sides")
        cx.col.add("cost", "method_difference", A, field="method")
    else:
        for h, iid in matched:
            p = by_inst.get(iid) if iid else None
            if h.cash or p is None or h.cost_base is None or p.cost_total_base is None:
                continue
            cx.did("cost")
            if not _close(h.cost_base, p.cost_total_base, cx.tol.cost):
                cx.col.add("cost", "value", A, instrument=instrument_handle(A, iid), field="cost", wf=h.cost_base, native=p.cost_total_base)
    # valuation at `to`
    wv = await cx.source.valuation(ap.ref)
    snap = val.daily_series(nat.result, nat.account_id, nat.book.prices, nat.book.fx, cx.to, cx.to)
    if wv is None or not snap:
        cx.skip("valuation", A, "Wealthfolio gives no valuation for this account, or the native one is empty")
    else:
        cx.did("valuation")
        n = snap[0].total_value
        if not _close(wv.total_base, n, _tol_value(cx.tol, wv.total_base)):
            cx.col.add("valuation", "value", A, day=cx.to.isoformat(), field="total", wf=wv.total_base, native=n)
        elif (cx.to + timedelta(days=1)).month != cx.to.month:
            cx.covered["month_end"] = True
    # allocation: asset and currency from the holdings on both sides; the taxonomy dimensions are another data source
    _allocation(cx, A, matched, pos, nat)
    for dim, rows in (await cx.source.allocations(ap.ref)).items():
        if dim in TAXONOMY and rows:
            cx.col.add("allocation", "source_difference", A, field=dim, wf=Decimal(len(rows)), native=ZERO, ratio=True)
            cx.skip("allocation", A, f"the {dim} dimension comes from another data source (classification): not compared")


def _allocation(cx: Context, A: str, matched: List[Tuple[WfHolding, Optional[str]]], pos: List[Any], nat: Native) -> None:
    wf_asset: Dict[str, Decimal] = {}
    wf_ccy: Dict[str, Decimal] = {}
    for h, iid in matched:
        if h.value_base is None or h.value_base <= 0:
            continue
        key = ("cash|" + h.currency) if h.cash else (iid or "wf|" + "|".join(h.ident.key))
        wf_asset[key] = wf_asset.get(key, ZERO) + h.value_base
        wf_ccy[h.currency] = wf_ccy.get(h.currency, ZERO) + h.value_base
    n_asset: Dict[str, Decimal] = {}
    n_ccy: Dict[str, Decimal] = {}
    for p in pos:
        if p.value_base is not None and p.value_base > 0:
            n_asset[p.instrument] = p.value_base
            n_ccy[p.currency] = n_ccy.get(p.currency, ZERO) + p.value_base
    st = nat.result.state_at(nat.account_id, cx.to)
    for ccy, amt in (st.cash.items() if st else ()):
        v = val.convert(nat.book.fx, amt, ccy, nat.base, cx.to) if amt > 0 else None
        if v is not None and v > 0:
            n_asset["cash|" + ccy] = v
            n_ccy[ccy] = n_ccy.get(ccy, ZERO) + v
    for dim, w, n in (("asset", wf_asset, n_asset), ("currency", wf_ccy, n_ccy)):
        tw, tn = sum(w.values(), ZERO), sum(n.values(), ZERO)
        if tw <= 0 or tn <= 0:
            continue
        cx.did("allocation")
        for key in sorted(set(w) | set(n)):
            rw, rn = w.get(key, ZERO) / tw, n.get(key, ZERO) / tn
            if abs(rw - rn) > cx.tol.allocation:
                label = key if dim == "currency" else instrument_handle(A, key)
                cx.col.add("allocation", "value", A, instrument=label if dim == "asset" else "", field=dim + (":" + key if dim == "currency" else ""),
                           wf=rw, native=rn, ratio=True)


async def _prices(cx: Context, nat: Native) -> None:
    A = nat.handle
    days = sample_days(nat.first, cx.to)
    if not days:
        return
    missing_map = 0
    got_any = False
    for iid, inst in nat.instruments.items():
        ident = None
        for scheme, value, _mic in await cx.store.aliases(cx.person, iid):
            if scheme == "wealthfolio":
                ident = WI.Identity(asset_id=value)
        if ident is None:
            missing_map += 1
            continue
        q = await cx.source.quotes(ident, days[0], days[-1])
        if q is None:
            continue
        got_any = True
        for d in days:
            wfp = q.get(d)
            pt = nat.book.prices.on(iid, d)
            if wfp is None or pt is None:
                continue
            cx.did("prices")
            if abs(pt.close - wfp) > abs(wfp) * cx.tol.price_pct:
                cx.col.add("prices", "price_difference", A, instrument=instrument_handle(A, iid), day=d.isoformat(), field="close",
                           wf=wfp, native=pt.close)

    if missing_map:
        cx.skip("prices", A, f"{missing_map} instrument(s) have no Wealthfolio asset mapping (alias scheme `wealthfolio`)")
    if nat.instruments and not got_any and not missing_map:
        cx.skip("prices", A, "Wealthfolio's quote history could not be read")


async def _series(cx: Context, ap: WI.AccountPlan, nat: Native, series: List[Any]) -> None:
    A = nat.handle
    days = [d for d in sample_days(nat.first, cx.to)]
    got = await cx.source.valuation_series(ap.ref, days)
    if got is None:
        cx.skip("valuation", A, "Wealthfolio gives no per-day valuation for one account: only today's total is compared")
        return
    by = {s.day: s for s in series}
    for d in days:
        if d in got and d in by:
            cx.did("valuation")
            if not _close(got[d], by[d].total_value, _tol_value(cx.tol, got[d])):
                cx.col.add("valuation", "value", A, day=d.isoformat(), field="total", wf=got[d], native=by[d].total_value)


async def _income(cx: Context, ap: WI.AccountPlan, nat: Native) -> None:
    A = nat.handle
    native: Dict[Tuple[int, str], Decimal] = {}
    for r in nat.result.income:
        if r.kind in ("dividend", "interest") and cx.boundary.is_history(r.day) and r.account_id == nat.account_id:
            k = (r.day.year, r.currency)
            native[k] = native.get(k, ZERO) + r.net
    wf = ap.income
    for k in sorted(set(native) | set(wf)):
        cx.did("income")
        w, n = wf.get(k, ZERO), native.get(k, ZERO)
        if not _close(w, n, cx.tol.income):
            cx.col.add("income", "value", A, day=str(k[0]), field="income:" + k[1], wf=w, native=n)


async def _realised(cx: Context, ap: WI.AccountPlan, nat: Native, why: Optional[str], wf_method: Optional[Any]) -> None:
    A = nat.handle
    if why:
        cx.skip("realised", A, why)
        return
    got = await cx.source.realised_by_year(ap.ref)
    if got is None:
        cx.skip("realised", A, "Wealthfolio gives no realised gain by year")
        return
    if (wf_method or CostMethod.FIFO) != nat.method:
        cx.skip("realised", A, "the cost-basis methods differ between the two sides")
        return
    native: Dict[int, Decimal] = {}
    count: Dict[int, int] = {}
    for d in nat.result.disposals:
        if d.kind.value in ("sale", "cover") and d.realised_base is not None:
            native[d.day.year] = native.get(d.day.year, ZERO) + d.realised_base
            count[d.day.year] = count.get(d.day.year, 0) + 1
    for y in sorted(set(got) | set(native)):
        cx.did("realised")
        w, n = got.get(y, ZERO), native.get(y, ZERO)
        if not _close(w, n, cx.tol.realised * max(1, count.get(y, 0))):          # 0.01 per disposal
            cx.col.add("realised", "value", A, day=str(y), field="realised", wf=w, native=n)


async def _performance(cx: Context, scope: Optional[str], handle: str, series: List[Any]) -> None:
    for code in PERIODS:
        perf = perf_inputs.performance(series, code, cx.to)
        if perf is None:
            continue
        wp = await cx.source.performance(scope, code, perf.start, cx.to)
        if wp is None:
            cx.skip("performance", handle, f"Wealthfolio gives no {code} return for this scope")
            continue
        # Wealthfolio's time-weighted return puts a day's external flow at the START of the day; the native engine (the figure the app
        # shows) puts it at the END. They are the same chain under two timing conventions, so the like-for-like figure is compared (a
        # difference that remains is then a real one) and the convention is said in the report.
        twr_like = perf_inputs.time_weighted_flow_at_start(series, perf.start, cx.to)
        for name, w, n, tol in (("twr", wp.twr, twr_like if twr_like is not None else perf.twr, cx.tol.twr),
                                ("mwr", wp.irr, perf.mwr_annualised, cx.tol.mwr)):
            if w is None or n is None:
                continue
            cx.did("performance")
            nd = Decimal(str(n))
            if abs(w - nd) > tol:
                cx.col.add("performance", "value", handle, day=code, field=name, wf=w, native=nd, ratio=True)


async def compare(source: ParitySource, store: PortfolioStore, aliases: H.AliasStore, person: str, boundary: Boundary,
                  refs: Sequence[str], *, to: date, today: date, tol: Tolerances = Tolerances(),
                  signoff: Optional[Mapping[str, str]] = None, env: Optional[Mapping[str, str]] = None) -> Report:
    plan = await WI.build_plan(source, store, aliases, person, boundary, refs, env=env)
    if plan.unmapped:
        raise ParityRefusal(f"{len(plan.unmapped)} Wealthfolio account(s) have no alias: map them first (wf_import alias set)")
    for ap in plan.accounts:
        for b in ap.blocked:
            if b in (WI.BLOCK_BOUNDARY, WI.BLOCK_FEED, WI.BLOCK_UNLISTED):
                raise ParityRefusal(f"{account_handle(ap.account_id)}: {b}")
        if WI.recorded_boundary(ap.account_id, env) is None:
            raise ParityRefusal(f"{account_handle(ap.account_id)}: no boundary is recorded for this account: run the import first")
    col = Collector(signoff or {})
    cx = Context(source, store, person, boundary, to, today, tol, col)
    wf_accounts = {str(a.get("id")): a for a in await source.accounts()}
    handles: List[str] = []
    totals: List[List[Any]] = []
    for ap in plan.accounts:
        nat = await load_native(store, person, ap.account_id, to)
        handles.append(nat.handle)
        wf_method = WI.method_of(wf_accounts.get(ap.ref, {}))
        await _ledger(cx, ap, nat)
        why = _current_ok(cx, ap, nat, "")
        await _current(cx, ap, nat, wf_method)
        await _prices(cx, nat)
        await _income(cx, ap, nat)
        await _realised(cx, ap, nat, why, wf_method)
        series = val.daily_series(nat.result, nat.account_id, nat.book.prices, nat.book.fx, nat.first, to) if nat.first else []
        await _series(cx, ap, nat, series)
        totals.append(series)
        clean = not any(d.layer == "valuation" and d.account == nat.handle and d.blocking for d in col.items)
        if why:
            cx.skip("performance", nat.handle, why)
        elif not clean:
            cx.skip("performance", nat.handle, "the valuation layer differs: returns are not compared until it is clean")
        else:
            await _performance(cx, ap.ref, nat.handle, series)
    if len(totals) > 1 and not any(n.layer == "performance" for n in cx.notes):
        merged = val.merge_snapshots([s for s in totals if s])
        await _performance(cx, None, "total", merged)
    if plan.accounts and any(a.type == T.SPLIT for a in (x for p in plan.accounts for x in p.built)):
        cx.covered["split"] = bool(cx.compared.get("positions")) and not any(d.layer == "positions" and d.blocking for d in col.items)
    # coverage (probation): a month end = the valuation was compared (clean) on a month end; a dividend = the history holds one AND the
    # positions, cash and valuation of the run were compared without a blocking difference
    clean_now = all(not (d.blocking and d.layer in ("positions", "valuation", "ledger")) for d in col.items)
    ran = bool(cx.compared.get("positions")) and bool(cx.compared.get("valuation"))
    cx.covered["dividend"] = bool(any(ap.income for ap in plan.accounts)) and ran and clean_now
    if cx.covered["month_end"] and not clean_now:
        cx.covered["month_end"] = False
    ids = {d.id for d in col.items}
    stale = len([k for k in (signoff or {}) if k not in ids])
    return Report(boundary.day.isoformat(), to.isoformat(), handles, col.items, cx.notes, dict(cx.compared), stale, cx.covered)


class ParityRefusal(Exception):
    """A refusal with a message that is safe to print."""


# ── probation (what the switch slice reads) ──────────────────────────────────

def _state_path(env: Optional[Mapping[str, str]] = None) -> str:
    """`FINANCE_PORTFOLIO_PARITY_STATE_FILE`, else `portfolio-parity-state.json` NEXT TO the boundaries file (`FINANCE_PORTFOLIO_BOUNDARIES_FILE`):
    one folder to mount read-write, and the cron job and the app (same container, same env) always agree on the path. With neither
    variable set the answer is "" (nothing recorded, nobody eligible): never a guessed location."""
    e = os.environ if env is None else env
    explicit = (e.get("FINANCE_PORTFOLIO_PARITY_STATE_FILE") or "").strip()
    if explicit:
        return explicit
    bounds = (e.get("FINANCE_PORTFOLIO_BOUNDARIES_FILE") or "").strip()
    return os.path.join(os.path.dirname(bounds) or ".", DEFAULT_STATE_NAME) if bounds else ""


def read_state(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """The whole probation file (`{}` when absent or unreadable: fail closed, nobody is eligible)."""
    path = _state_path(env)
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(path: str, state: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".parity-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=1, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def advance(person_state: Optional[Mapping[str, Any]], day: date, passed: bool, covered: Mapping[str, Optional[bool]], open_n: int
            ) -> Dict[str, Any]:
    """PURE. The probation record after a run on `day`. A day counts once (a re-run replaces it); a failing day or a missing
    calendar day resets the streak; coverage accumulates inside the current streak only."""
    s = dict(person_state or {})
    runs: Dict[str, Dict[str, Any]] = dict(s.get("runs") or {})
    runs[day.isoformat()] = {"passed": bool(passed), "open": int(open_n),
                             "covered": {k: (bool(covered.get(k)) if covered.get(k) is not None else None) for k in ("month_end", "dividend", "split")}}
    for k in sorted(runs)[:-120]:                        # keep ~4 months; the streak never needs more
        del runs[k]
    s["runs"] = runs
    s["version"] = 1
    s["last_run"] = day.isoformat()
    s["last_result"] = "pass" if passed else "fail"
    if passed:
        s["last_pass"] = day.isoformat()
    return s


def probation_status(person_state: Optional[Mapping[str, Any]], today: date, required_days: int = PROBATION_DAYS) -> Dict[str, Any]:
    """PURE, for the switch slice. `eligible` = the streak reached `required_days`, one month end and one dividend were compared inside
    it and (when the history has a split) a split too. `fresh` = the last pass is at most 7 days old (the eligibility of SPEC 942.11)."""
    s = dict(person_state or {})
    runs = s.get("runs") or {}
    streak, cov = 0, {"month_end": False, "dividend": False, "split": None}
    d = None
    try:
        d = date.fromisoformat(s.get("last_run") or "")
    except ValueError:
        d = None
    while d is not None and runs.get(d.isoformat(), {}).get("passed"):
        streak += 1
        c = runs[d.isoformat()].get("covered") or {}
        for k in ("month_end", "dividend"):
            cov[k] = cov[k] or bool(c.get(k))
        if c.get("split") is not None:
            cov["split"] = bool(cov["split"]) or bool(c.get("split"))
        d = d - timedelta(days=1)
    last_pass = None
    try:
        last_pass = date.fromisoformat(s.get("last_pass") or "")
    except ValueError:
        pass
    age = (today - last_pass).days if last_pass else None
    fresh = age is not None and 0 <= age <= FRESH_DAYS and s.get("last_result") == "pass"
    split_ok = cov["split"] is None or bool(cov["split"])
    if not runs:
        status = "none"
    elif s.get("last_result") != "pass":
        status = "failing"
    elif streak >= required_days and cov["month_end"] and cov["dividend"] and split_ok:
        status = "ready"
    else:
        status = "in_probation"
    return {"status": status, "streak": streak, "required_days": required_days, "last_run": s.get("last_run"),
            "last_pass": last_pass.isoformat() if last_pass else None, "age_days": age, "fresh": fresh, "coverage": cov,
            "eligible": status == "ready" and fresh}


def record_run(person: str, rep: Report, day: date, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    path = _state_path(env)
    if not path:
        raise ParityRefusal(f"{ENV_STATE} (or FINANCE_PORTFOLIO_BOUNDARIES_FILE, whose folder is then used) is not set: the probation cannot be recorded")
    state = read_state(env)
    people = dict(state.get("people") or {})
    people[person] = advance(people.get(person), day, rep.passed, rep.covered, rep.open_blocking)
    state["people"] = people
    _write_state(path, state)
    return probation_status(people[person], day)


# ── command line ────────────────────────────────────────────────────────────

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="finance_agent.native.portfolio.parity", description=__doc__.split("\n\n")[0])
    ap.add_argument("--person", required=True)
    ap.add_argument("--boundary", required=True, help="YYYY-MM-DD: must be the recorded boundary of the imported accounts")
    ap.add_argument("--account", action="append", default=[], help="Wealthfolio account id (repeatable)")
    ap.add_argument("--to", default="", help="compare as of this day (default: today)")
    ap.add_argument("--signoff", default="", help="JSON file {difference id: note}")
    ap.add_argument("--tol", action="append", default=[], help="layer tolerance override, e.g. cash=0.05 (see Tolerances)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--report-file", default="", help="write the JSON report here (mode 0600, outside the repository)")
    ap.add_argument("--record", action="store_true", help="append this run to the probation file")
    ap.add_argument("--show-accounts", action="store_true", help="print the account handle next to the id you passed")
    return ap


def _tolerances(items: Sequence[str]) -> Tolerances:
    t = Tolerances()
    for it in items:
        name, _, v = it.partition("=")
        if name not in Tolerances.__dataclass_fields__ or not v:
            raise ParityRefusal("--tol name=value with a name from: " + ", ".join(Tolerances.__dataclass_fields__))
        try:
            t = replace(t, **{name: Decimal(v)})
        except ArithmeticError:
            raise ParityRefusal("--tol needs a number") from None
    return t


async def run(argv: Sequence[str], *, source: Optional[ParitySource] = None, store: Optional[PortfolioStore] = None,
              aliases: Optional[H.AliasStore] = None, env: Optional[Mapping[str, str]] = None,
              out: Callable[[str], None] = print, today: Optional[date] = None) -> int:
    ns = _parser().parse_args(list(argv))
    if not portfolio_enabled(env):
        out("refused: the native portfolio is off (FINANCE_PORTFOLIO_ENABLED needs FINANCE_NATIVE_ENABLED)")
        return 2
    close = None
    try:
        today = today or date.today()
        boundary = Boundary.parse(ns.boundary, today)
        to = date.fromisoformat(ns.to) if ns.to else today
        if to > today:
            raise ParityRefusal("--to is in the future")
        if not ns.account:
            raise ParityRefusal("name at least one Wealthfolio account (--account)")
        if ns.record and to != today:
            raise ParityRefusal("--record needs a run for today: a run for another day skips every current layer")
        signoff = json.loads(Path(ns.signoff).read_text(encoding="utf-8")) if ns.signoff else {}
        if not isinstance(signoff, dict):
            raise ParityRefusal("the sign-off file must be a JSON object {id: note}")
        if store is None:
            from ..store import dsn_from_env
            from .store import PgPortfolioStore
            dsn = dsn_from_env(dict(env) if env is not None else None)
            if not dsn:
                raise ParityRefusal("no native database configured (FINANCE_NATIVE_PG_DSN)")
            store = PgPortfolioStore(dsn)
        if aliases is None:
            aliases = H.PgAliasStore(store._pg)                      # type: ignore[attr-defined]
        if source is None:
            source = RestParitySource.from_env(env)
            close = source.aclose
        rep = await compare(source, store, aliases, ns.person, boundary, ns.account, to=to, today=today, tol=_tolerances(ns.tol),
                            signoff=signoff, env=env)
        if ns.show_accounts:
            amap = await aliases.aliases(ns.person)
            for ref in ns.account:
                if ref in amap:
                    out(f"{account_handle(amap[ref])}\t{ref}")
        text = json.dumps(rep.as_dict(), indent=2, sort_keys=True) if ns.json else render_text(rep)
        out(text)
        if ns.report_file:
            fd = os.open(ns.report_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(rep.as_dict(), fh, indent=1, sort_keys=True)
            os.chmod(ns.report_file, 0o600)
        if ns.record:
            st = record_run(ns.person, rep, today, env)
            out(f"probation: {st['status']} streak {st['streak']}/{st['required_days']}")
        return 0 if rep.passed else 1
    except (ParityRefusal, WI.WfImportError, SourceError, StoreError, BoundaryError, PortfolioError, OSError, ValueError) as e:
        out(f"refused: {e}" if not isinstance(e, OSError) else "refused: cannot read or write a file")
        return 2
    finally:
        if close is not None:
            await close()


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper
    return asyncio.run(run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
