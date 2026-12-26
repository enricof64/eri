# SPDX-License-Identifier: MPL-2.0
"""Statement files as a bank feed (SPEC §904): CSV, OFX and QIF.

For installers whose bank no provider covers, and as the fallback when a
consent lapses. Pure functions: bytes/text in, `FeedTransaction` rows out, with
a stable fingerprint per movement, so importing the same statement twice, or two
overlapping statements, never counts a movement twice.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional, Sequence, Tuple, Union

from .model import FeedBalance, FeedTransaction, with_fingerprints

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 20000
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d.%m.%y", "%Y/%m/%d", "%Y%m%d")


class ImportError_(ValueError):
    """The file cannot be read as a statement (wrong format, too big)."""


@dataclass
class CsvMapping:
    """How the columns of one bank's export map to a movement. Columns by header name (or 0-based index as text)."""
    date: str = "date"
    amount: str = ""                    # one signed column ...
    debit: str = ""                     # ... or two columns (both positive numbers)
    credit: str = ""
    description: Sequence[str] = ("description",)
    counterparty: str = ""
    currency: str = ""
    default_currency: str = "EUR"
    delimiter: str = ""                 # "" = detect
    decimal: str = "."
    date_format: str = ""               # "" = try the common ones (day first)
    skip_lines: int = 0
    has_header: bool = True
    invert_sign: bool = False           # some exports list a card's spending as positive

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "CsvMapping":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        if isinstance(known.get("description"), str):
            known["description"] = (known["description"],)
        return cls(**known)  # type: ignore[arg-type]


@dataclass
class ImportResult:
    rows: List[FeedTransaction] = field(default_factory=list)
    balance: Optional[FeedBalance] = None
    errors: List[str] = field(default_factory=list)      # «line 7: bad date» — the file is imported, the bad lines are listed
    format: str = ""


def decode(data: Union[bytes, str]) -> str:
    if isinstance(data, str):
        return data
    if len(data) > MAX_BYTES:
        raise ImportError_(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ImportError_("the file is not text")


_MINUS = "-\u2212\u2013\u2012\u2014\ufe63\uff0d"


def parse_amount(s: str, decimal: str = ".") -> Optional[float]:
    """A bank-export amount as a signed float. The sign is read AFTER the currency and spaces are stripped, so
    `€ -12,50`, `€-12.50`, `EUR -12.50` and the Unicode minus all stay negative. A lone comma followed by one or two
    digits is a decimal comma even when `decimal` is the default ".": `12,50` is 12.50, not 1250; `1,250` stays 1250."""
    t = (s or "").strip()
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")") or t.upper().endswith("DR")
    t = re.sub(r"[^0-9.,\-+" + _MINUS + "]", "", t)
    if any(c in _MINUS for c in t):
        neg = True
    t = re.sub(r"[^0-9.,]", "", t)
    if "," in t and "." in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
    elif decimal == ",":
        dec = ","
    elif "," in t and t.count(",") == 1 and re.search(r",\d{1,2}$", t):
        dec = ","
    else:
        dec = "."
    if dec == ",":
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        v = abs(float(t))
    except ValueError:
        return None
    return -v if neg else v


def parse_date(s: str, fmt: str = "") -> Optional[date]:
    t = (s or "").strip()[:19]
    if not t:
        return None
    for f in ([fmt] if fmt else list(DATE_FORMATS)):
        for cand in (t, t[:10], t[:8]):
            try:
                return datetime.strptime(cand, f).date()
            except ValueError:
                continue
    return None


def detect(text: str) -> str:
    head = text.lstrip()[:2000].upper()
    if "<OFX>" in head or "OFXHEADER" in head or "<STMTTRN>" in text.upper():
        return "ofx"
    if head.startswith("!TYPE:") or re.search(r"^\^$", text, re.M) and re.search(r"^T[-+0-9]", text, re.M):
        return "qif"
    return "csv"


# ── CSV ─────────────────────────────────────────────────────────────────────

def _col(row: List[str], header: List[str], ref: str) -> str:
    if not ref:
        return ""
    if header and ref in header:
        i = header.index(ref)
    elif ref.isdigit():
        i = int(ref)
    else:
        return ""
    return row[i].strip() if 0 <= i < len(row) else ""


def parse_csv(text: str, m: CsvMapping, account_uid: str) -> ImportResult:
    lines = text.splitlines()[m.skip_lines:]
    sample = "\n".join(lines[:5])
    delim = m.delimiter or (";" if sample.count(";") > sample.count(",") else ("\t" if sample.count("\t") > sample.count(",") else ","))
    rd = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    res = ImportResult(format="csv")
    header: List[str] = []
    if m.has_header and rd:
        header = [h.strip() for h in rd[0]]
        rd = rd[1:]
    if len(rd) > MAX_ROWS:
        raise ImportError_(f"more than {MAX_ROWS} rows")
    for n, row in enumerate(rd, start=m.skip_lines + (2 if m.has_header else 1)):
        if not any(c.strip() for c in row):
            continue
        d = parse_date(_col(row, header, m.date), m.date_format)
        if d is None:
            res.errors.append(f"line {n}: bad or missing date")
            continue
        if m.amount:
            v = parse_amount(_col(row, header, m.amount), m.decimal)
        else:
            dv = parse_amount(_col(row, header, m.debit), m.decimal)
            cv = parse_amount(_col(row, header, m.credit), m.decimal)
            v = None if dv is None and cv is None else (abs(cv or 0.0) - abs(dv or 0.0))
        if v is None:
            res.errors.append(f"line {n}: bad or missing amount")
            continue
        if m.invert_sign:
            v = -v
        desc = " ".join(x for x in (_col(row, header, c) for c in m.description) if x)
        res.rows.append(FeedTransaction(account_uid=account_uid, booked_at=d, amount=round(v, 2),
                                        currency=(_col(row, header, m.currency) or m.default_currency).upper()[:3],
                                        counterparty=_col(row, header, m.counterparty), description=desc[:300]))
    return res


# ── OFX ─────────────────────────────────────────────────────────────────────

_TAG = re.compile(r"<([A-Z0-9.]+)>([^<\r\n]*)")


def _ofx_day(s: str) -> Optional[date]:
    return parse_date(s.strip()[:8], "%Y%m%d")


_STMTTRN = re.compile(r"<STMTTRN>", re.I)
_CURDEF = re.compile(r"<CURDEF>\s*([A-Z]{3})", re.I)
BALANCE_WINDOW = 400          # the ledger balance block is a few tags long: only this much text after `<LEDGERBAL>` is looked at


def _ofx_blocks(text: str) -> List[str]:
    """The text of every `<STMTTRN>` block, in ONE pass: a block ends at its closing tag, the next block or the end of the list, whichever
    comes first. Each search is bounded by the next block's start, so the work is linear in the text (no pattern backtracks across it)."""
    starts = [m.end() for m in _STMTTRN.finditer(text)]
    if len(starts) > MAX_ROWS:
        raise ImportError_(f"more than {MAX_ROWS} rows")
    up = text.upper()
    out: List[str] = []
    for i, s in enumerate(starts):
        limit = starts[i + 1] - len("<STMTTRN>") if i + 1 < len(starts) else len(text)
        end = limit
        for closer in ("</STMTTRN>", "</BANKTRANLIST>"):
            j = up.find(closer, s, limit)
            if j != -1 and j < end:
                end = j
        out.append(text[s:end])
    return out


def _ofx_balance(text: str) -> Optional[Tuple[str, str]]:
    """(amount text, date text) of the ledger balance: the tags inside `<LEDGERBAL>`, looked at in a short window, never a search across the file."""
    i = text.upper().find("<LEDGERBAL>")
    if i == -1:
        return None
    seg = text[i:i + BALANCE_WINDOW]
    end = seg.upper().find("</LEDGERBAL>")
    tags = {k.upper(): v.strip() for k, v in _TAG.findall(seg if end == -1 else seg[:end])}
    amt, day = tags.get("BALAMT", ""), tags.get("DTASOF", "")
    return (amt, day) if amt and day else None


def parse_ofx(text: str, account_uid: str) -> ImportResult:
    res = ImportResult(format="ofx")
    m = _CURDEF.search(text)
    cur = m.group(1).upper() if m else "EUR"
    blocks = _ofx_blocks(text)
    for i, b in enumerate(blocks, start=1):
        f = {k.upper(): v.strip() for k, v in _TAG.findall(b)}
        d = _ofx_day(f.get("DTPOSTED", ""))
        v = parse_amount(f.get("TRNAMT", ""), ".")
        if d is None or v is None:
            res.errors.append(f"transaction {i}: bad date or amount")
            continue
        res.rows.append(FeedTransaction(account_uid=account_uid, booked_at=d, amount=round(v, 2), currency=cur,
                                        counterparty=f.get("NAME", ""), description=" ".join(
                                            x for x in (f.get("NAME", ""), f.get("MEMO", "")) if x)[:300],
                                        uid=f.get("FITID", "")))
    bal = _ofx_balance(text)
    if bal:
        v = parse_amount(bal[0])
        if v is not None:
            res.balance = FeedBalance(account_uid=account_uid, amount=round(v, 2), currency=cur, as_of=_ofx_day(bal[1]))
    return res


# ── QIF ─────────────────────────────────────────────────────────────────────

def _qif_date(s: str, dayfirst: bool) -> Optional[date]:
    t = s.replace("'", "/").replace(" ", "").strip()
    m = re.fullmatch(r"(\d{1,4})[/.-](\d{1,2})[/.-](\d{1,4})", t)
    if not m:
        return None
    a, b, c = (int(x) for x in m.groups())
    if a > 31:                                   # year first
        y, mo, d = a, b, c
    else:
        d, mo, y = (a, b, c) if dayfirst else (b, a, c)
    if y < 100:
        y += 2000 if y < 70 else 1900
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def parse_qif(text: str, account_uid: str, dayfirst: bool = True, decimal: str = ".") -> ImportResult:
    res = ImportResult(format="qif")
    cur: Dict[str, str] = {}
    n = 0
    for line in text.splitlines() + ["^"]:
        if not line:
            continue
        c, rest = line[0], line[1:].strip()
        if c == "^":
            if cur:
                n += 1
                d = _qif_date(cur.get("D", ""), dayfirst)
                v = parse_amount(cur.get("T", cur.get("U", "")), decimal)
                if d is None or v is None:
                    res.errors.append(f"record {n}: bad date or amount")
                else:
                    res.rows.append(FeedTransaction(account_uid=account_uid, booked_at=d, amount=round(v, 2),
                                                    counterparty=cur.get("P", ""),
                                                    description=" ".join(x for x in (cur.get("P", ""), cur.get("M", "")) if x)[:300],
                                                    uid=cur.get("N", "")))
            cur = {}
        elif c in "DTUPMN":
            cur[c] = rest
    if len(res.rows) > MAX_ROWS:
        raise ImportError_(f"more than {MAX_ROWS} rows")
    return res


# ── guessing the columns of a CSV (SPEC §916) ───────────────────────────────

# Header words of the statements banks export, folded (lowercase, no accents). Matching is exact first, then «contains».
_HEADS = {
    "date": ("date", "data", "datum", "fecha", "booking date", "booked", "transaction date", "posting date", "date operation",
             "date de comptabilisation", "date comptable", "data operazione", "data contabile", "buchungstag", "buchungsdatum",
             "completed date", "started date", "fecha operacion", "fecha contable", "data transazione"),
    "amount": ("amount", "importo", "montant", "betrag", "importe", "valeur", "somme", "amount eur", "amount (eur)", "value"),
    "debit": ("debit", "debito", "dare", "uscite", "soll", "withdrawal", "withdrawals", "paid out", "money out", "addebito",
              "addebiti", "debe", "retrait"),
    "credit": ("credit", "credito", "avere", "entrate", "haben", "deposit", "deposits", "paid in", "money in", "accredito",
               "accrediti", "haber", "depot"),
    "description": ("description", "descrizione", "libelle", "wording", "details", "detail", "causale", "memo", "reference",
                    "verwendungszweck", "buchungstext", "narrative", "concepto", "motif", "text", "operazione", "note", "notes"),
    "counterparty": ("counterparty", "payee", "beneficiario", "beneficiary", "merchant", "empfanger", "tiers", "nome", "name"),
    "currency": ("currency", "devise", "divisa", "wahrung", "moneda"),
}


def _fold(h: str) -> str:
    t = unicodedata.normalize("NFKD", h or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9()]+", " ", t)).strip()


def _find(header: List[str], role: str) -> List[str]:
    """The header cells that play `role`, in file order (an exact word first, then a cell that contains one)."""
    words = _HEADS[role]
    folded = [_fold(h) for h in header]
    exact = [header[i] for i, f in enumerate(folded) if f in words]
    loose = [header[i] for i, f in enumerate(folded) if f and header[i] not in exact and any(re.search(rf"\b{re.escape(w)}\b", f) for w in words)]
    return exact + loose


def guess_mapping(text: str) -> Optional[CsvMapping]:
    """Work out the column mapping of a bank's CSV from its header (English, Italian, French, German, Spanish words).
    Looks for the header in the first 20 lines (statements often start with a preamble). None when it cannot tell: the
    caller then asks for an explicit mapping. Day first is assumed for ambiguous dates, as everywhere in this module."""
    lines = text.splitlines()
    for skip in range(min(20, len(lines))):
        chunk = lines[skip:skip + 40]
        sample = "\n".join(chunk[:5])
        delim = ";" if sample.count(";") > sample.count(",") and sample.count(";") >= sample.count("\t") else ("\t" if sample.count("\t") > sample.count(",") else ",")
        rows = list(csv.reader(io.StringIO("\n".join(chunk)), delimiter=delim))
        if not rows or len(rows[0]) < 3:
            continue
        header = [c.strip() for c in rows[0]]
        dates, amount = _find(header, "date"), _find(header, "amount")
        debit, credit = _find(header, "debit"), _find(header, "credit")
        if not dates or not (amount or (debit and credit)):
            continue
        used = {dates[0]}
        m = CsvMapping(date=dates[0], delimiter=delim, skip_lines=skip)
        if amount:
            m.amount = amount[0]
            used.add(amount[0])
        else:
            m.debit, m.credit = debit[0], credit[0]
            used.update((debit[0], credit[0]))
        desc = [c for c in _find(header, "description") if c not in used][:3]
        cp = [c for c in _find(header, "counterparty") if c not in used and c not in desc]
        if not desc and not cp:
            continue
        m.description = tuple(desc or cp[:1])
        if cp and desc:
            m.counterparty = cp[0]
        cur = _find(header, "currency")
        if cur:
            m.currency = cur[0]
        numeric = [c for c in (m.amount, m.debit, m.credit) if c]
        comma = dot = 0
        for r in rows[1:]:
            for c in numeric:
                v = _col(r, header, c)
                comma += bool(re.search(r",\d{1,2}\s*(?:[A-Za-z]{0,3})?$", v))
                dot += bool(re.search(r"\.\d{1,2}\s*(?:[A-Za-z]{0,3})?$", v))
        m.decimal = "," if comma > dot else "."
        return m
    return None


# ── entry point ─────────────────────────────────────────────────────────────

def parse(data: Union[bytes, str], account_uid: str, fmt: str = "", mapping: Optional[CsvMapping] = None,
          dayfirst: bool = True) -> ImportResult:
    text = decode(data)
    kind = (fmt or detect(text)).lower()
    if kind == "ofx":
        res = parse_ofx(text, account_uid)
    elif kind == "qif":
        res = parse_qif(text, account_uid, dayfirst)
    elif kind == "csv":
        mapping = mapping or guess_mapping(text)
        if mapping is None:
            raise ImportError_("the columns of this CSV could not be recognised: give a column mapping "
                               "(date, amount or debit/credit, description)")
        res = parse_csv(text, mapping, account_uid)
    else:
        raise ImportError_("format must be csv, ofx or qif")
    res.rows = with_fingerprints(account_uid, res.rows)
    return res
