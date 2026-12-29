# SPDX-License-Identifier: MPL-2.0
"""The complete, provider-neutral export of one person's native portfolio, and the importer that reads it back (SPEC 942.11, slice P6).

This is the no-lock-in guarantee: everything the native portfolio holds as a FACT leaves in a documented, versioned format that any
tool can read, and ERI can read back with zero differences. Format name: `eri.finance.portfolio.export/v1` (SPEC 942.11 calls it the
`eri.finance.export/v1` package of 924 extended with activities and prices; this is its portfolio part, versioned on its own).

A package is a set of plain files (also available as one zip, `to_zip`):

| file               | content                                                                                                  |
|--------------------|----------------------------------------------------------------------------------------------------------|
| `manifest.json`    | `{format, exported_at, files: {name: {sha256, rows}}}`: no person id, no name                           |
| `settings.json`    | `{accounts: [{account_id, base_currency, cost_basis_method, tracking, cash_managed, tax_wrapper, opened_on}]}` |
| `instruments.ndjson` | one instrument per line with its identifiers (`aliases`)                                               |
| `splits.ndjson`    | one split per line `{instrument, day, ratio, source}`                                                    |
| `activities.ndjson`| the WHOLE ledger, one row per line, in the vocabulary of SPEC 942.3.3: corrections (`supersedes`) and voids stay |
| `prices.csv`       | `listing,day,close,currency,kind,source`: the person's MANUAL quotes (and, on request, the provider closes) |

Rules, written once:

* **Lossless and deterministic.** Rows are sorted, numbers are decimal STRINGS (never floats), keys are sorted: two exports of the same
  state are byte-identical, apart from `exported_at` in the manifest. Ids, fingerprints, `seq`, `supersedes` and `voided` are kept, so
  an import adds nothing twice and an export of the imported store equals the first one.
* **Derived data is not exported** (lots, positions, snapshots): it is recomputed from the ledger, and the round trip is tested to give
  the same derived rows.
* **Validating importer.** The whole package is checked first (format, file hashes, every row, every reference) and nothing is written
  unless all of it is valid. Errors name a file and a line, never a value. Provider closes are market data and are NOT imported (only
  manual quotes are: they are the person's facts).
* **The accounts must already exist** in the target under the same ids (a fingerprint contains the account id); the importer creates
  the portfolio settings of an account, never the account.
* **Owner only, audited, never logged.** The routes that serve this are the person's own; the content never reaches a log.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .store import (Instrument, PortfolioAccount, PortfolioError, PortfolioStore, SplitEvent, StoredPrice, utcnow)
from .types import Activity, ActivityType, CostMethod, Flow, PriceKind, PricePoint

FORMAT = "eri.finance.portfolio.export/v1"
FILES = ("manifest.json", "settings.json", "instruments.ndjson", "splits.ndjson", "activities.ndjson", "prices.csv")
MAX_BYTES = 64 * 1024 * 1024          # of the unpacked package
MAX_ROWS = 2_000_000
_FAR_PAST, _FAR_FUTURE = date(1900, 1, 1), date(2999, 12, 31)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_CCY = re.compile(r"^[A-Z]{3}$")
PRICE_COLUMNS = ("listing", "day", "close", "currency", "kind", "source")
ACTIVITY_KEYS = ("account_id", "amount", "currency", "day", "fee", "fingerprint", "flow", "fx_rate", "id", "instrument", "note",
                 "pair_id", "quantity", "seq", "source", "split_ratio", "subtype", "supersedes", "tax", "type", "unit_price", "voided")
INSTRUMENT_KEYS = ("aliases", "asset_class", "country", "currency", "exchange_mic", "figi", "id", "isin", "kind", "listing", "name",
                   "provider_symbols", "quote_mode", "ticker")
ACCOUNT_KEYS = ("account_id", "base_currency", "cash_managed", "cost_basis_method", "opened_on", "tax_wrapper", "tracking")


class ExportError(PortfolioError):
    """The package is not valid or cannot be read. The message names a file and a line, never a value."""


# ── writing ───────────────────────────────────────────────────────────────────

def _s(x: Optional[Decimal]) -> Optional[str]:
    """A Decimal as a plain decimal string: `10`, `0.5`, never `1E+1` and never a float."""
    if x is None:
        return None
    d = Decimal(x)
    if d == 0:
        return "0"
    return format(d.normalize(), "f")


def _line(d: Mapping[str, Any]) -> str:
    return json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"


def _activity(a: Activity) -> Dict[str, Any]:
    return {"id": a.id, "account_id": a.account_id, "day": a.day.isoformat(), "seq": a.seq, "type": a.type.value,
            "instrument": a.instrument, "quantity": _s(a.quantity), "unit_price": _s(a.unit_price), "amount": _s(a.amount),
            "fee": _s(a.fee), "tax": _s(a.tax), "currency": a.currency, "fx_rate": _s(a.fx_rate), "flow": a.flow.value,
            "pair_id": a.pair_id, "split_ratio": _s(a.split_ratio), "subtype": a.subtype, "note": a.note, "source": a.source,
            "fingerprint": a.fingerprint, "supersedes": a.supersedes, "voided": bool(a.voided)}


def _file_entry(data: bytes, rows: int) -> Dict[str, Any]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "rows": rows}


async def build_package(store: PortfolioStore, person: str, *, include_provider_prices: bool = False,
                        now: Optional[datetime] = None) -> Dict[str, bytes]:
    """The package of `person` as {file name: bytes}. Reads only that person's rows (the store keys everything by person)."""
    accounts = await store.accounts(person)
    insts = await store.instruments(person)
    acts = await store.activities(person)
    splits = await store.split_events(person)
    settings = {"accounts": [
        {"account_id": a.account_id, "base_currency": a.base_currency, "cost_basis_method": a.cost_basis_method.value,
         "tracking": a.tracking, "cash_managed": bool(a.cash_managed), "tax_wrapper": a.tax_wrapper,
         "opened_on": a.opened_on.isoformat() if a.opened_on else None} for a in sorted(accounts, key=lambda x: x.account_id)]}
    inst_lines: List[str] = []
    for i in sorted(insts, key=lambda x: x.id):
        al = [{"scheme": s, "value": v, "exchange_mic": m} for s, v, m in await store.aliases(person, i.id)]
        inst_lines.append(_line({"id": i.id, "kind": i.kind, "name": i.name, "currency": i.currency, "isin": i.isin, "ticker": i.ticker,
                                 "exchange_mic": i.exchange_mic, "figi": i.figi, "listing": i.listing,
                                 "provider_symbols": dict(sorted(dict(i.provider_symbols).items())), "asset_class": i.asset_class,
                                 "quote_mode": i.quote_mode, "country": i.country, "aliases": sorted(al, key=lambda r: (r["scheme"], r["value"], r["exchange_mic"])),
                                 **({"quote_scale": _s(i.quote_scale)} if i.quote_scale != 1 else {}),
                                 **({"class_source": i.class_source} if i.class_source else {})}))     # only when set: older packages stay identical
    split_lines = [_line({"instrument": s.instrument, "day": s.day.isoformat(), "ratio": _s(s.ratio), "source": s.source})
                   for s in sorted(splits, key=lambda s: (s.instrument, s.day))]
    act_lines = [_line(_activity(a)) for a in sorted(acts, key=lambda a: (a.account_id, a.day, a.seq, a.id))]
    prices: List[StoredPrice] = []
    for l in sorted({i.listing for i in insts if i.listing}):
        for p in await store.prices(l, _FAR_PAST, _FAR_FUTURE, person):
            if p.point.kind == PriceKind.MANUAL and p.person == person or (include_provider_prices and p.point.kind != PriceKind.MANUAL):
                prices.append(p)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(PRICE_COLUMNS)
    for p in sorted(prices, key=lambda p: (p.point.listing, p.point.day, p.point.kind.value, p.point.source)):
        pt = p.point
        w.writerow([pt.listing, pt.day.isoformat(), _s(pt.close), pt.currency, pt.kind.value, pt.source])
    body = {"settings.json": (json.dumps(settings, sort_keys=True, indent=1, ensure_ascii=False) + "\n").encode("utf-8"),
            "instruments.ndjson": "".join(inst_lines).encode("utf-8"), "splits.ndjson": "".join(split_lines).encode("utf-8"),
            "activities.ndjson": "".join(act_lines).encode("utf-8"), "prices.csv": buf.getvalue().encode("utf-8")}
    rows = {"settings.json": len(settings["accounts"]), "instruments.ndjson": len(inst_lines), "splits.ndjson": len(split_lines),
            "activities.ndjson": len(act_lines), "prices.csv": len(prices)}
    stamp = (now or utcnow()).astimezone(timezone.utc).replace(microsecond=0).isoformat()
    manifest = {"format": FORMAT, "exported_at": stamp, "files": {n: _file_entry(body[n], rows[n]) for n in sorted(body)}}
    return {"manifest.json": (json.dumps(manifest, sort_keys=True, indent=1) + "\n").encode("utf-8"), **body}


def to_zip(files: Mapping[str, bytes]) -> bytes:
    """One zip of the package. Fixed timestamps, fixed order: the same package is the same bytes."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in FILES:
            if n in files:
                z.writestr(zipfile.ZipInfo(n, (1980, 1, 1, 0, 0, 0)), files[n], zipfile.ZIP_DEFLATED)
    return out.getvalue()


def from_zip(data: bytes) -> Dict[str, bytes]:
    """The files of a zip, with the limits of a hostile input: only the known names, a bound on the unpacked size, no path tricks."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ExportError("the package is not a zip file") from None
    infos = z.infolist()
    if any(i.filename not in FILES for i in infos) or len({i.filename for i in infos}) != len(infos):
        raise ExportError("the package holds a file this format does not know")
    if sum(i.file_size for i in infos) > MAX_BYTES:
        raise ExportError("the package is too large")
    return {i.filename: z.read(i) for i in infos}


# ── reading ───────────────────────────────────────────────────────────────────

def _dec(v: Any, where: str, optional: bool = False) -> Optional[Decimal]:
    if v is None:
        if optional:
            return None
        raise ExportError(f"{where}: a number is missing")
    if not isinstance(v, str):
        raise ExportError(f"{where}: numbers are strings, never floats")
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise ExportError(f"{where}: not a number") from None
    if not d.is_finite():
        raise ExportError(f"{where}: not a finite number")
    return d


def _day(v: Any, where: str) -> date:
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ExportError(f"{where}: not a date") from None


def _str(v: Any, where: str, n: int = 300, optional: bool = False) -> Optional[str]:
    if v is None and optional:
        return None
    if not isinstance(v, str) or len(v) > n:
        raise ExportError(f"{where}: not a text of at most {n} characters")
    return v


def _ndjson(name: str, data: bytes) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for n, raw in enumerate(data.decode("utf-8", errors="strict").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            raise ExportError(f"{name} line {n}: not JSON") from None
        if not isinstance(row, dict):
            raise ExportError(f"{name} line {n}: not an object")
        out.append(row)
        if len(out) > MAX_ROWS:
            raise ExportError(f"{name}: too many rows")
    return out


@dataclass
class Parsed:
    accounts: List[PortfolioAccount] = field(default_factory=list)
    instruments: List[Tuple[Instrument, List[Tuple[str, str, str]]]] = field(default_factory=list)
    splits: List[SplitEvent] = field(default_factory=list)
    activities: List[Activity] = field(default_factory=list)
    quotes: List[PricePoint] = field(default_factory=list)
    skipped_market_prices: int = 0
    exported_at: str = ""


def _only(row: Mapping[str, Any], keys: Sequence[str], where: str) -> None:
    extra = set(row) - set(keys)
    miss = set(keys) - set(row)
    if extra or miss:
        raise ExportError(f"{where}: unexpected or missing fields")


def validate(files: Mapping[str, bytes], person: str) -> Parsed:
    """Reads and checks the WHOLE package; returns what an import would write. Raises `ExportError` on the first problem."""
    try:
        man = json.loads(files["manifest.json"].decode("utf-8"))
    except (KeyError, ValueError, UnicodeDecodeError):
        raise ExportError("manifest.json is missing or unreadable") from None
    if not isinstance(man, dict) or man.get("format") != FORMAT:
        raise ExportError(f"the format is not {FORMAT}")
    listed = man.get("files")
    if not isinstance(listed, dict) or set(listed) != set(FILES) - {"manifest.json"} or set(files) - set(FILES):
        raise ExportError("manifest.json does not list exactly the files of the format")
    for n, meta in listed.items():
        if n not in files or not isinstance(meta, dict) or hashlib.sha256(files[n]).hexdigest() != meta.get("sha256"):
            raise ExportError(f"{n}: does not match its checksum")
    if sum(len(b) for b in files.values()) > MAX_BYTES:
        raise ExportError("the package is too large")
    out = Parsed(exported_at=str(man.get("exported_at") or ""))
    try:
        st = json.loads(files["settings.json"].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ExportError("settings.json: not JSON") from None
    if not isinstance(st, dict) or not isinstance(st.get("accounts"), list):
        raise ExportError("settings.json: no accounts list")
    ids = set()
    for k, a in enumerate(st["accounts"], 1):
        w = f"settings.json account {k}"
        if not isinstance(a, dict):
            raise ExportError(f"{w}: not an object")
        _only(a, ACCOUNT_KEYS, w)
        aid = _str(a["account_id"], w, 80)
        if not aid or aid in ids:
            raise ExportError(f"{w}: empty or repeated account id")
        ids.add(aid)
        ccy = _str(a["base_currency"], w, 3)
        if not _CCY.match(ccy or ""):
            raise ExportError(f"{w}: currency must be three capital letters")
        try:
            method = CostMethod(a["cost_basis_method"])
        except ValueError:
            raise ExportError(f"{w}: unknown cost-basis method") from None
        if a["tracking"] not in ("activities", "holdings") or not isinstance(a["cash_managed"], bool):
            raise ExportError(f"{w}: tracking or cash_managed is not valid")
        out.accounts.append(PortfolioAccount(account_id=aid, person=person, base_currency=ccy, cost_basis_method=method,
                                             tracking=a["tracking"], cash_managed=a["cash_managed"],
                                             tax_wrapper=_str(a["tax_wrapper"], w, 40) or "",
                                             opened_on=_day(a["opened_on"], w) if a["opened_on"] else None))
    inst_ids = set()
    for k, r in enumerate(_ndjson("instruments.ndjson", files["instruments.ndjson"]), 1):
        w = f"instruments.ndjson line {k}"
        _only({k: v for k, v in r.items() if k not in ("quote_scale", "class_source")}, INSTRUMENT_KEYS, w)   # both optional (absent = 1, "")
        csrc = r.get("class_source", "")
        if csrc not in ("", "auto", "manual"):
            raise ExportError(f"{w}: class_source is not valid")
        scale = _dec(r["quote_scale"], w) if "quote_scale" in r else Decimal(1)
        if scale is None or scale <= 0:
            raise ExportError(f"{w}: quote_scale is not valid")
        iid = _str(r["id"], w, 80)
        if not iid or iid in inst_ids:
            raise ExportError(f"{w}: empty or repeated instrument id")
        inst_ids.add(iid)
        ps = r["provider_symbols"]
        if not isinstance(ps, dict) or not all(isinstance(a, str) and isinstance(b, str) for a, b in ps.items()):
            raise ExportError(f"{w}: provider_symbols is not a map of texts")
        al = r["aliases"]
        if not isinstance(al, list):
            raise ExportError(f"{w}: aliases is not a list")
        aliases = []
        for x in al:
            if not isinstance(x, dict) or set(x) != {"scheme", "value", "exchange_mic"}:
                raise ExportError(f"{w}: an alias is not valid")
            aliases.append((_str(x["scheme"], w, 40) or "", _str(x["value"], w, 80) or "", _str(x["exchange_mic"], w, 10) or ""))
        ccy = _str(r["currency"], w, 3)
        if not _CCY.match(ccy or "") or r["quote_mode"] not in ("provider", "manual"):
            raise ExportError(f"{w}: currency or quote_mode is not valid")
        out.instruments.append((Instrument(id=iid, person=person, currency=ccy, kind=_str(r["kind"], w, 20) or "equity",
                                           name=_str(r["name"], w, 200) or "", isin=_str(r["isin"], w, 12) or "",
                                           ticker=_str(r["ticker"], w, 40) or "", exchange_mic=_str(r["exchange_mic"], w, 10) or "",
                                           figi=_str(r["figi"], w, 20) or "", listing=_str(r["listing"], w, 120) or "",
                                           provider_symbols=dict(ps), asset_class=_str(r["asset_class"], w, 40) or "",
                                           quote_mode=r["quote_mode"], country=_str(r["country"], w, 2) or "", quote_scale=scale,
                                           class_source=csrc), aliases))
    for k, r in enumerate(_ndjson("splits.ndjson", files["splits.ndjson"]), 1):
        w = f"splits.ndjson line {k}"
        _only(r, ("instrument", "day", "ratio", "source"), w)
        if r["instrument"] not in inst_ids:
            raise ExportError(f"{w}: unknown instrument")
        ratio = _dec(r["ratio"], w)
        if ratio is None or ratio <= 0:
            raise ExportError(f"{w}: a ratio is positive")
        out.splits.append(SplitEvent(r["instrument"], _day(r["day"], w), ratio, _str(r["source"], w, 40) or "manual"))
    seen_ids, seen_fp = set(), set()
    for k, r in enumerate(_ndjson("activities.ndjson", files["activities.ndjson"]), 1):
        w = f"activities.ndjson line {k}"
        _only(r, ACTIVITY_KEYS, w)
        if r["account_id"] not in ids:
            raise ExportError(f"{w}: the account is not in settings.json")
        if r["instrument"] is not None and r["instrument"] not in inst_ids:
            raise ExportError(f"{w}: unknown instrument")
        try:
            typ, flow = ActivityType(r["type"]), Flow(r["flow"])
        except ValueError:
            raise ExportError(f"{w}: unknown type or flow") from None
        fp = r["fingerprint"]
        if not isinstance(fp, str) or not _HEX64.match(fp) or not isinstance(r["id"], str) or not r["id"]:
            raise ExportError(f"{w}: id or fingerprint is not valid")
        if r["id"] in seen_ids or (r["account_id"], fp) in seen_fp:
            raise ExportError(f"{w}: repeated id or fingerprint")
        seen_ids.add(r["id"])
        seen_fp.add((r["account_id"], fp))
        if not isinstance(r["seq"], int) or isinstance(r["seq"], bool) or not isinstance(r["voided"], bool):
            raise ExportError(f"{w}: seq or voided is not valid")
        out.activities.append(Activity(
            id=r["id"], account_id=r["account_id"], day=_day(r["day"], w), type=typ, seq=r["seq"], instrument=r["instrument"],
            quantity=_dec(r["quantity"], w), unit_price=_dec(r["unit_price"], w), amount=_dec(r["amount"], w), fee=_dec(r["fee"], w),
            tax=_dec(r["tax"], w), currency=_str(r["currency"], w, 3) or "", fx_rate=_dec(r["fx_rate"], w, True), flow=flow,
            pair_id=_str(r["pair_id"], w, 80, True), split_ratio=_dec(r["split_ratio"], w, True), subtype=_str(r["subtype"], w, 20, True),
            note=_str(r["note"], w, 300) or "", source=_str(r["source"], w, 80) or "", fingerprint=fp,
            supersedes=_str(r["supersedes"], w, 80, True), voided=r["voided"]))
    for a in out.activities:
        if a.supersedes and a.supersedes not in seen_ids:
            raise ExportError("activities.ndjson: a correction points to a row that is not in the package")
    listings = {i.listing or "" for i, _ in out.instruments}
    rd = csv.reader(io.StringIO(files["prices.csv"].decode("utf-8")))
    head = next(rd, None)
    if tuple(head or ()) != PRICE_COLUMNS:
        raise ExportError("prices.csv: the header is not the one of the format")
    for k, row in enumerate(rd, 2):
        w = f"prices.csv line {k}"
        if len(row) != len(PRICE_COLUMNS):
            raise ExportError(f"{w}: wrong number of columns")
        l, d, c, ccy, kind, src = row
        if kind == PriceKind.MANUAL.value:
            if l not in listings:
                raise ExportError(f"{w}: a quote for a listing that is not an instrument of the package")
            close = _dec(c, w)
            if close is None or close <= 0 or not _CCY.match(ccy):
                raise ExportError(f"{w}: a price is positive and its currency three capital letters")
            out.quotes.append(PricePoint(l, _day(d, w), close, ccy, False, src or "manual", PriceKind.MANUAL))
        elif kind in (PriceKind.PROVIDER.value, PriceKind.DERIVED.value):
            out.skipped_market_prices += 1
        else:
            raise ExportError(f"{w}: unknown price kind")
    return out


@dataclass(frozen=True)
class ImportReport:
    accounts: int
    instruments: int
    activities_new: int
    activities_already_there: int
    quotes: int
    skipped_market_prices: int
    dry_run: bool

    def public(self) -> Dict[str, Any]:
        return {"accounts": self.accounts, "instruments": self.instruments, "activities_new": self.activities_new,
                "activities_already_there": self.activities_already_there, "quotes": self.quotes,
                "skipped_market_prices": self.skipped_market_prices, "dry_run": self.dry_run}


async def import_package(store: PortfolioStore, person: str, files: Mapping[str, bytes], *, dry_run: bool = False) -> ImportReport:
    """Validate the whole package, then write it for `person`. Idempotent: a second import adds nothing. Counts only."""
    pk = validate(files, person)
    for a in pk.accounts:                                           # the account must exist for this person: refused before any write
        try:
            known = await store.account(person, a.account_id)
        except PortfolioError:
            known = None
        if known is None and not dry_run:
            await _own_or_refuse(store, a)
    if dry_run:
        have = {a.fingerprint for a in await store.activities(person)}
        new = sum(1 for a in pk.activities if a.fingerprint not in have)
        return ImportReport(len(pk.accounts), len(pk.instruments), new, len(pk.activities) - new, len(pk.quotes),
                            pk.skipped_market_prices, True)
    for a in pk.accounts:
        cur = await store.account(person, a.account_id)
        if cur is None or (cur.base_currency, cur.cost_basis_method, cur.tracking, cur.cash_managed, cur.tax_wrapper, cur.opened_on) != \
                (a.base_currency, a.cost_basis_method, a.tracking, a.cash_managed, a.tax_wrapper, a.opened_on):
            await store.save_account(a)
    for inst, aliases in pk.instruments:
        await store.save_instrument(inst)
        for scheme, value, mic in aliases:
            await store.add_alias(person, inst.id, scheme, value, mic)
    for s in pk.splits:
        await store.add_split(person, s)
    new = already = 0
    for acct in sorted({a.account_id for a in pk.activities}):
        n, d = await store.add_activities(person, acct, [a for a in pk.activities if a.account_id == acct], "import:package")
        new, already = new + n, already + d
    if pk.quotes:
        await store.put_prices([StoredPrice(q, utcnow(), False, person) for q in pk.quotes])
    return ImportReport(len(pk.accounts), len(pk.instruments), new, already, len(pk.quotes), pk.skipped_market_prices, False)


async def _own_or_refuse(store: PortfolioStore, a: PortfolioAccount) -> None:
    """Creating the settings row of an account is how the store checks the account is the person's own investment account: do it
    once now so a package for somebody else's account is refused BEFORE any other row is written."""
    try:
        await store.save_account(a)
    except PortfolioError:
        raise ExportError("an account of the package is not one of your investment accounts here") from None


__all__ = ["FORMAT", "FILES", "ExportError", "ImportReport", "Parsed", "build_package", "to_zip", "from_zip", "validate", "import_package"]
