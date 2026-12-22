# SPDX-License-Identifier: MPL-2.0
"""Broker statement and CSV import for the native portfolio (SPEC 942.8.1, slice P3).

It sits on the statement importer of SPEC 904 (`native/importer.py`): the same size and row caps, the same text decoding, the
same date parser and the same «bad lines are listed, the rest is imported» rule. What it adds is the **column roles** of an
investment statement and a **type vocabulary map**.

A mapping (`RoleMapping`, JSON through `to_dict` / `from_dict`) names, per ROLE, the column of the file that plays it:

| role           | meaning                                                              | required |
|----------------|----------------------------------------------------------------------|----------|
| `date`         | business date of the activity                                        | yes      |
| `type`         | the broker's label for the activity (see `type_map`)                 | no: without it, the sign of `amount` decides DEPOSIT / WITHDRAWAL |
| `symbol`       | ticker, or an ISIN (an ISIN is detected by its shape and check digit) | for BUY/SELL/SPLIT/dividends of a security |
| `isin`         | a separate ISIN column, preferred over `symbol` when both are given   | no       |
| `name`         | the security's name (used only when an instrument is created)         | no       |
| `quantity`     | units (the sign is ignored: the type gives the direction)             | for trades |
| `unit_price`   | price per unit                                                        | no: derived from amount and quantity |
| `amount`       | cash actually paid or received, NET of fee and tax (SPEC 942.3.3)     | no: derived from quantity and price |
| `fee`, `tax`   | explain the amount, never subtracted twice                            | no       |
| `currency`     | three letters; else `default_currency`                                | no       |
| `ratio`        | new units per old unit for SPLIT; else the `quantity` column is read  | no       |
| `note`         | free text kept on the row                                             | no       |

`type_map` maps the broker's label (case and accents ignored) to an activity type, optionally with a subtype
(`"label": "SELL:short"`, `"label": "CREDIT:bonus"`). **The repository ships the mechanism, an English generic vocabulary and
an invented example: no list of brokers.** An installer saves their own mapping with their own words; a label the map does
not know is listed as a bad line, with the label, so the map can be completed.

Nothing is written by `preview`. `commit` re-plans from the same bytes and refuses unless the plan id and the counts are the
ones that were previewed (SPEC 925.2): the file is committed exactly as shown. Rows of an unresolved instrument stop ONLY
themselves. Re-importing a file, or importing an overlapping statement, adds nothing twice: the fingerprint of an activity
covers (version, account, day, type, instrument, quantity, unit price, amount, currency, rank among identical rows of the
file), so two identical same-day trades in one file stay two and the same file twice stays one set. A row that looks like one
already held but is not identical (same type, instrument, quantity and amount, within three days) is **doubtful**: shown, and
imported only when the person says so (`accept_doubtful`).
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from .. import importer
from . import instruments as ins
from .store import Instrument, PortfolioError, PortfolioStore
from .types import Activity, ActivityType, Flow, ZERO, with_fingerprints

FUZZY_DAYS = 3
ROLES = ("date", "type", "symbol", "isin", "name", "quantity", "unit_price", "amount", "fee", "tax", "currency", "ratio", "note")

# English domain words only (a vocabulary of the domain, not of any broker); installers add their own in `type_map`.
GENERIC_VOCAB: Dict[str, str] = {
    "buy": "BUY", "purchase": "BUY", "bought": "BUY", "sell": "SELL", "sale": "SELL", "sold": "SELL",
    "dividend": "DIVIDEND", "dividends": "DIVIDEND", "interest": "INTEREST", "fee": "FEE", "fees": "FEE", "commission": "FEE",
    "tax": "TAX", "withholding tax": "TAX", "split": "SPLIT", "stock split": "SPLIT",
    "deposit": "DEPOSIT", "cash in": "DEPOSIT", "withdrawal": "WITHDRAWAL", "cash out": "WITHDRAWAL",
    "transfer in": "TRANSFER_IN", "transfer out": "TRANSFER_OUT", "conversion": "CONVERSION", "credit": "CREDIT",
    "bonus": "CREDIT:bonus", "adjustment": "ADJUSTMENT",
}

_ROLE_HEADS = {
    "date": ("date", "trade date", "settlement date", "booking date", "data", "datum", "fecha"),
    "type": ("type", "activity", "activity type", "transaction", "transaction type", "operation", "action", "tipo", "operazione"),
    "symbol": ("symbol", "ticker", "security", "instrument", "code"),
    "isin": ("isin",),
    "name": ("name", "description", "security name"),
    "quantity": ("quantity", "qty", "units", "shares", "quantita"),
    "unit_price": ("price", "unit price", "share price", "prezzo"),
    "amount": ("amount", "total", "net amount", "value", "importo"),
    "fee": ("fee", "fees", "commission", "commissions"),
    "tax": ("tax", "taxes", "withholding"),
    "currency": ("currency", "ccy", "devise", "valuta"),
    "ratio": ("ratio", "split ratio"),
}


class RoleError(ValueError):
    """A mapping or a file that cannot be used (the message is safe to print)."""


def _fold(s: str) -> str:
    t = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", t)).strip()


@dataclass
class RoleMapping:
    columns: Dict[str, str] = field(default_factory=dict)           # role -> header name (or 0-based index as text)
    type_map: Dict[str, str] = field(default_factory=dict)          # folded label -> "TYPE" or "TYPE:subtype"
    default_currency: str = "EUR"
    delimiter: str = ""                                             # "" = detect
    decimal: str = "."
    date_format: str = ""
    skip_lines: int = 0
    has_header: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "RoleMapping":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        m = cls(**known)                                            # type: ignore[arg-type]
        bad = [r for r in m.columns if r not in ROLES]
        if bad:
            raise RoleError(f"unknown role {bad[0]!r}")
        if "date" not in m.columns:
            raise RoleError("a mapping needs the `date` role")
        for label, t in m.type_map.items():
            _parse_type(t)
        return m

    def vocabulary(self) -> Dict[str, Tuple[ActivityType, Optional[str]]]:
        out = {k: _parse_type(v) for k, v in GENERIC_VOCAB.items()}
        out.update({_fold(k): _parse_type(v) for k, v in self.type_map.items()})
        return out


def _parse_type(s: str) -> Tuple[ActivityType, Optional[str]]:
    head, _, sub = s.partition(":")
    try:
        return ActivityType(head.strip().upper()), (sub.strip() or None)
    except ValueError:
        raise RoleError(f"unknown activity type {head!r}") from None


def parse_decimal(s: str, decimal: str = ".") -> Optional[Decimal]:
    """A number as an exact `Decimal` (never a float). Same sign rules as `importer.parse_amount`: `(5)`, `-5`, `5-` and `5 DR`
    are negative. None for an empty or unreadable cell."""
    t = (s or "").strip()
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-") or t.endswith("-") or t.upper().endswith("DR")
    t = re.sub(r"[^0-9.,]", "", t)
    t = t.replace(".", "").replace(",", ".") if decimal == "," else t.replace(",", "")
    try:
        v = abs(Decimal(t))
    except InvalidOperation:
        return None
    return -v if neg else v


def _cell(row: Sequence[str], header: Sequence[str], ref: str) -> str:
    if not ref:
        return ""
    if header and ref in header:
        i = header.index(ref)
    elif ref.isdigit():
        i = int(ref)
    else:
        return ""
    return row[i].strip() if 0 <= i < len(row) else ""


def guess_mapping(text: str) -> Optional[RoleMapping]:
    """Header-word guess for a generic export (English words plus a few common ones); None when the date and a way to tell
    the activity are not both found: the caller then asks for an explicit mapping."""
    lines = text.splitlines()
    for skip in range(min(20, len(lines))):
        sample = "\n".join(lines[skip:skip + 5])
        delim = ";" if sample.count(";") > sample.count(",") and sample.count(";") >= sample.count("\t") else ("\t" if sample.count("\t") > sample.count(",") else ",")
        rows = list(csv.reader(io.StringIO("\n".join(lines[skip:skip + 40])), delimiter=delim))
        if not rows or len(rows[0]) < 3:
            continue
        header = [c.strip() for c in rows[0]]
        folded = [_fold(h) for h in header]
        cols: Dict[str, str] = {}
        for role, words in _ROLE_HEADS.items():
            for i, f in enumerate(folded):
                if f in words and header[i] not in cols.values():
                    cols[role] = header[i]
                    break
        if "date" not in cols or not ({"amount", "quantity"} & set(cols)):
            continue
        numeric = [cols[r] for r in ("amount", "quantity", "unit_price", "fee", "tax") if r in cols]
        comma = dot = 0
        for r in rows[1:]:
            for c in numeric:
                v = _cell(r, header, c)
                comma += bool(re.search(r",\d{1,8}$", v))
                dot += bool(re.search(r"\.\d{1,8}$", v))
        return RoleMapping(columns=cols, decimal="," if comma > dot else ".", delimiter=delim, skip_lines=skip)
    return None


# ── parsing ──────────────────────────────────────────────────────────────────

@dataclass
class ParsedRow:
    line: int
    day: date
    type: ActivityType
    subtype: Optional[str]
    identifier: str = ""
    scheme: str = ""
    name: str = ""
    quantity: Decimal = ZERO
    unit_price: Decimal = ZERO
    amount: Decimal = ZERO
    fee: Decimal = ZERO
    tax: Decimal = ZERO
    currency: str = ""
    ratio: Optional[Decimal] = None
    note: str = ""


@dataclass
class ParseResult:
    rows: List[ParsedRow] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)          # «line 7: unknown activity label 'x'»


_NEEDS_INSTRUMENT = {ActivityType.BUY, ActivityType.SELL, ActivityType.SPLIT}
_TRADES = {ActivityType.BUY, ActivityType.SELL}


def parse_rows(data: Union[bytes, str], m: RoleMapping) -> ParseResult:
    try:
        text = importer.decode(data)
    except importer.ImportError_ as e:
        raise RoleError(str(e)) from None
    lines = text.splitlines()[m.skip_lines:]
    sample = "\n".join(lines[:5])
    delim = m.delimiter or (";" if sample.count(";") > sample.count(",") else ("\t" if sample.count("\t") > sample.count(",") else ","))
    rd = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    header: List[str] = []
    if m.has_header and rd:
        header = [h.strip() for h in rd[0]]
        rd = rd[1:]
    if len(rd) > importer.MAX_ROWS:
        raise RoleError(f"more than {importer.MAX_ROWS} rows")
    vocab = m.vocabulary()
    c = m.columns
    res = ParseResult()
    first = m.skip_lines + (2 if m.has_header else 1)
    for n, row in enumerate(rd, start=first):
        if not any(x.strip() for x in row):
            continue
        d = importer.parse_date(_cell(row, header, c.get("date", "")), m.date_format)
        if d is None:
            res.errors.append(f"line {n}: bad or missing date")
            continue
        num = {k: parse_decimal(_cell(row, header, c.get(k, "")), m.decimal) for k in ("quantity", "unit_price", "amount", "fee", "tax", "ratio")}
        label = _cell(row, header, c.get("type", ""))
        if label:
            t = vocab.get(_fold(label))
            if t is None:
                res.errors.append(f"line {n}: unknown activity label {label[:40]!r}: add it to the mapping's type_map")
                continue
            typ, sub = t
        else:                                                   # no type column: a cash statement, the sign decides
            amt = num["amount"]
            if amt is None or amt == 0:
                res.errors.append(f"line {n}: no activity type and no amount")
                continue
            typ, sub = (ActivityType.DEPOSIT if amt > 0 else ActivityType.WITHDRAWAL), None
        ident = _cell(row, header, c.get("isin", "")) or _cell(row, header, c.get("symbol", ""))
        scheme = ins.detect_scheme(ident) if ident else ""
        q, price, amount = abs(num["quantity"] or ZERO), abs(num["unit_price"] or ZERO), abs(num["amount"] or ZERO)
        if typ in _NEEDS_INSTRUMENT and not ident:
            res.errors.append(f"line {n}: {typ.value} without a symbol or ISIN")
            continue
        if typ in _TRADES and q == 0:
            res.errors.append(f"line {n}: {typ.value} without a quantity")
            continue
        if typ in _TRADES and amount == 0 and price == 0:
            res.errors.append(f"line {n}: {typ.value} without a price or an amount")
            continue
        if typ == ActivityType.SPLIT and not (num["ratio"] or num["quantity"]):
            res.errors.append(f"line {n}: SPLIT without a ratio")
            continue
        if typ in (ActivityType.DEPOSIT, ActivityType.WITHDRAWAL, ActivityType.FEE, ActivityType.TAX) and amount == 0:
            res.errors.append(f"line {n}: {typ.value} without an amount")
            continue
        ccy = (_cell(row, header, c.get("currency", "")) or m.default_currency).strip().upper()[:3]
        res.rows.append(ParsedRow(n, d, typ, sub, ident, scheme, _cell(row, header, c.get("name", "")), q, price, amount,
                                  abs(num["fee"] or ZERO), abs(num["tax"] or ZERO), ccy, num["ratio"] or (num["quantity"] if typ == ActivityType.SPLIT else None),
                                  _cell(row, header, c.get("note", ""))[:300]))
    return res


# ── the plan ─────────────────────────────────────────────────────────────────

@dataclass
class ImportPlan:
    account_id: str
    new: List[Activity] = field(default_factory=list)
    present: List[Activity] = field(default_factory=list)
    doubtful: List[Tuple[Activity, str]] = field(default_factory=list)       # (the new-looking row, the id it resembles)
    errors: List[str] = field(default_factory=list)
    blocked: Dict[str, int] = field(default_factory=dict)                    # identifier -> rows waiting for it
    pending_instruments: List[Instrument] = field(default_factory=list)      # created at commit, nothing was written by the preview
    to_ask: Dict[Tuple[str, str], List[Dict[str, Any]]] = field(default_factory=dict)   # (scheme, value) -> candidates: the one-tap queue
    plan_id: str = ""

    def summary(self) -> Dict[str, Any]:
        """Counts only: no instrument name, amount or description."""
        return {"new": len(self.new), "already_present": len(self.present), "doubtful": len(self.doubtful),
                "instruments_to_resolve": len(self.blocked), "blocked_rows": sum(self.blocked.values()),
                "bad_lines": len(self.errors), "plan_id": self.plan_id}


def _plan_id(account_id: str, new: Sequence[Activity], doubtful: Sequence[Tuple[Activity, str]]) -> str:
    raw = "|".join([account_id, *sorted(a.fingerprint for a in new), "~", *sorted(a.fingerprint for a, _ in doubtful)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _activity(person: str, account_id: str, r: ParsedRow, instrument: Optional[str], seq: int, source: str) -> Activity:
    t = r.type
    qty, price, amount = r.quantity, r.unit_price, r.amount
    if t in _TRADES and price == 0 and qty > 0:                          # derive the price from the cash actually moved
        net = amount - r.fee if t == ActivityType.BUY else amount + r.fee + r.tax
        price = (net / qty) if net > 0 else ZERO
    return Activity(id="", account_id=account_id, day=r.day, type=t, seq=seq, instrument=instrument, quantity=qty, unit_price=price,
                    amount=amount, fee=r.fee, tax=r.tax, currency=r.currency, flow=Flow.EXTERNAL, split_ratio=r.ratio if t == ActivityType.SPLIT else None,
                    subtype=r.subtype, note=r.note, source=source)


def _with_ids(rows: Sequence[Activity]) -> List[Activity]:
    return [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(rows)]


async def plan_import(store: PortfolioStore, person: str, account_id: str, data: Union[bytes, str], mapping: Optional[RoleMapping] = None,
                      resolvers: Sequence[ins.ListingResolver] = (), source: str = "import:csv") -> ImportPlan:
    """Read the file and say what a commit would do. WRITES NOTHING (not even an instrument)."""
    if await store.account(person, account_id) is None:
        raise PortfolioError("unknown account")
    text = importer.decode(data)
    m = mapping or guess_mapping(text)
    if m is None:
        raise RoleError("the columns of this file could not be recognised: give a mapping (date, type or amount, symbol, quantity, price)")
    parsed = parse_rows(text, m)
    plan = ImportPlan(account_id, errors=list(parsed.errors))
    cache: Dict[Tuple[str, str], ins.Resolution] = {}
    built: List[Tuple[Activity, ParsedRow]] = []
    for seq, r in enumerate(parsed.rows):
        inst: Optional[str] = None
        if r.identifier:
            key = (r.scheme, ins.norm_value(r.scheme, r.identifier))
            if key not in cache:
                cache[key] = await ins.resolve(store, person, r.identifier, scheme=r.scheme, currency=r.currency, name=r.name,
                                               resolvers=resolvers, create=False)
            res = cache[key]
            if res.status != "resolved":
                if res.status in ("ambiguous", "unresolved"):
                    plan.to_ask.setdefault(key, [ins._cand(c) for c in res.candidates])
                if r.type in _NEEDS_INSTRUMENT or r.type in (ActivityType.DIVIDEND, ActivityType.TRANSFER_IN, ActivityType.TRANSFER_OUT):
                    plan.blocked[r.identifier] = plan.blocked.get(r.identifier, 0) + 1
                    continue
            else:
                inst = res.instrument_id
                if res.pending is not None and all(p.id != res.pending.id for p in plan.pending_instruments):
                    plan.pending_instruments.append(res.pending)
        elif r.type in _NEEDS_INSTRUMENT:
            plan.blocked["(no identifier)"] = plan.blocked.get("(no identifier)", 0) + 1
            continue
        built.append((_activity(person, account_id, r, inst, seq, source), r))
    acts = _with_ids([a for a, _ in built])
    held = await store.activities(person, [account_id])
    by_fp = {a.fingerprint: a for a in held}
    for a in acts:
        if a.fingerprint in by_fp:
            plan.present.append(a)
            continue
        twin = _lookalike(a, held)
        if twin is not None:
            plan.doubtful.append((a, twin.id))
        else:
            plan.new.append(a)
    plan.plan_id = _plan_id(account_id, plan.new, plan.doubtful)
    return plan


def _lookalike(a: Activity, held: Sequence[Activity]) -> Optional[Activity]:
    """The controlled fuzzy tier (SPEC 942.3.3): same type, instrument, quantity and amount, date within three days. Quantity and
    amount are never fuzzy; a row is compared only with rows that are not already its exact twin."""
    for h in held:
        if h.voided:
            continue
        if (h.type == a.type and h.instrument == a.instrument and h.quantity == a.quantity and h.amount == a.amount
                and h.currency.upper() == a.currency.upper() and abs((h.day - a.day).days) <= FUZZY_DAYS and h.fingerprint != a.fingerprint):
            return h
    return None


@dataclass
class CommitResult:
    inserted: int
    already_present: int
    doubtful_skipped: int
    instruments_created: int


async def commit_import(store: PortfolioStore, person: str, plan: ImportPlan, *, expect_plan_id: str, expect_new: Optional[int] = None,
                        expect_doubtful: Optional[int] = None, accept_doubtful: Sequence[str] = (), created_by: str = "import"
                        ) -> CommitResult:
    """Commit exactly what the preview showed: refuses unless the plan id (and, when given, the counts) are the previewed ones."""
    if plan.plan_id != expect_plan_id or plan.plan_id != _plan_id(plan.account_id, plan.new, plan.doubtful):
        raise PortfolioError("the file is not the one that was previewed: preview it again")
    if expect_new is not None and expect_new != len(plan.new):
        raise PortfolioError("the number of new rows changed since the preview")
    if expect_doubtful is not None and expect_doubtful != len(plan.doubtful):
        raise PortfolioError("the number of doubtful rows changed since the preview")
    created = 0
    for inst in plan.pending_instruments:
        before = await store.instrument(person, inst.id)
        await ins.create_instrument(store, person, currency=inst.currency, name=inst.name, isin=inst.isin, ticker=inst.ticker,
                                    exchange_mic=inst.exchange_mic, kind=inst.kind, provider_symbols=inst.provider_symbols)
        created += before is None
    for (scheme, value), cands in plan.to_ask.items():                     # what the preview could not decide waits for the person
        await store.save_unresolved(person, scheme, value, "", cands)
    accept = set(accept_doubtful)
    rows = list(plan.new) + [a for a, _ in plan.doubtful if a.fingerprint in accept]
    new, dup = await store.add_activities(person, plan.account_id, rows, created_by)
    return CommitResult(new, len(plan.present) + dup, len(plan.doubtful) - sum(1 for a, _ in plan.doubtful if a.fingerprint in accept), created)


async def import_statement(store: PortfolioStore, person: str, account_id: str, data: Union[bytes, str],
                           mapping: Optional[RoleMapping] = None, *, resolvers: Sequence[ins.ListingResolver] = (),
                           commit: bool = False, expect_plan_id: str = "", accept_doubtful: Sequence[str] = ()
                           ) -> Tuple[ImportPlan, Optional[CommitResult]]:
    """Preview (default) or preview-then-commit. A commit needs the plan id of an earlier preview."""
    plan = await plan_import(store, person, account_id, data, mapping, resolvers)
    if not commit:
        return plan, None
    return plan, await commit_import(store, person, plan, expect_plan_id=expect_plan_id, accept_doubtful=accept_doubtful)


__all__ = ["RoleMapping", "RoleError", "ImportPlan", "CommitResult", "ParseResult", "ParsedRow", "plan_import", "commit_import",
           "import_statement", "parse_rows", "parse_decimal", "guess_mapping", "GENERIC_VOCAB", "ROLES"]
