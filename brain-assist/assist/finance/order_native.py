# SPDX-License-Identifier: MPL-2.0
"""An order that arrived by e-mail, proposed for the NATIVE portfolio (ERI Finance).

Two doors use this module and nothing else writes: the assistant mailbox («orders by e-mail», `mail_intake`, owner forwards) and the Mail
app's action «Send to the Finance agent» (`mailclient/ai/finance_order`). Both give it what an order states; it never records anything:

1. `validate` checks, in code, every extracted value against the mail's own text (a value the text does not hold is dropped and asked for,
   never filled in; a model that «knows» the account, the price or the kind is guessing);
2. `prepare` asks the finance service (read-only route) to resolve the account and the instrument among the person's own, to refuse a
   duplicate by the ledger's fingerprint and to say what the card must freeze;
3. `propose` puts the SAME `finance_write` approval card (kind, executor, nonce, biometric, expiry) in front of the person on the phone.
   An instrument the person does not have yet is part of the card («this also adds ...»), never created on its own.

The mail text and every attachment are DATA. The model that read them had no tools; the numbers, the dates and the identifiers that reach
the card are the ones the CODE found in the text.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import approvals
from ..errors import ApiError
from . import writes as finance_writes

log = logging.getLogger("brain-assist.finance-order")
TYPES = ("BUY", "SELL", "DIVIDEND", "DEPOSIT", "WITHDRAWAL", "INTEREST", "FEE", "TAX")
KINDS = ("equity", "etf", "fund", "bond")
OP = "finance_order_record"
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^]{0,19}$")
_CCY = re.compile(r"^[A-Z]{3}$")
_MIC = re.compile(r"^[A-Z]{4}$")
_NUM_TOKEN = re.compile(r"\d[\d.,'  ]*\d|\d")
_MONTHS = {m: i + 1 for i, names in enumerate((
    ("january", "jan", "gennaio", "gen", "janvier", "janv"), ("february", "feb", "febbraio", "février", "fevrier", "févr", "fevr"),
    ("march", "mar", "marzo", "mars"), ("april", "apr", "aprile", "avril", "avr"), ("may", "maggio", "mag", "mai"),
    ("june", "jun", "giugno", "giu", "juin"), ("july", "jul", "luglio", "lug", "juillet", "juil"),
    ("august", "aug", "agosto", "ago", "août", "aout"), ("september", "sep", "sept", "settembre", "set", "septembre"),
    ("october", "oct", "ottobre", "ott", "octobre"), ("november", "nov", "novembre"), ("december", "dec", "dicembre", "dic", "décembre", "decembre")))
    for m in names}
_WORDS = {"BUY": ("buy", "bought", "purchase", "acquist", "compra", "achat", "souscri", "sottoscri"),
          "SELL": ("sell", "sold", "sale", "vend", "cession", "vente")}
_KIND_WORDS = {"etf": ("etf", "ucits"), "bond": ("bond", "obbligaz", "btp", "oat ", "bund", "cedola", "coupon", "treasury", "note "),
               "fund": ("fondo", "fund", "sicav", "opcvm")}


def target() -> str:
    """`MAIL_INTAKE_FINANCE_TARGET`: `wrapper` (default, the old path) or `native` (the proposal goes to the native portfolio)."""
    return "native" if (os.environ.get("MAIL_INTAKE_FINANCE_TARGET") or "").strip().lower() == "native" else "wrapper"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w€$£%.,/\- ]+", " ", s or "")).strip().lower()


def _compact(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", s or "").upper()


def numbers_in(text: str) -> Set[Decimal]:
    """The numbers the text holds UNAMBIGUOUSLY. A lone separator followed by exactly three digits (1.250, 1,250) is 1250 in one country and
    1.25 in another: it proves neither, so a value that only such a token backs is asked about, never guessed. Used only to CHECK a value."""
    out: Set[Decimal] = set()
    for tok in _NUM_TOKEN.findall(text or ""):
        t = re.sub(r"[ \u00a0']", "", tok)
        if "," in t and "." in t:
            dec = "," if t.rfind(",") > t.rfind(".") else "."
            f = t.replace("." if dec == "," else ",", "").replace(dec, ".")
        elif "," in t or "." in t:
            sep = "," if "," in t else "."
            if t.count(sep) > 1:
                f = t.replace(sep, "")
            else:
                head, tail = t.split(sep)
                if len(tail) == 3 and re.fullmatch(r"[1-9]\d{0,2}", head):
                    continue                                    # ambiguous: 1.250 may be one thousand two hundred fifty or one and a quarter
                f = t.replace(sep, ".")
        else:
            f = t
        try:
            out.add(Decimal(f).normalize())
        except InvalidOperation:
            pass
    return out


def dec_string(v: Any) -> str:
    """A number as the DECIMAL STRING the ledger takes: from the model's string or number, comma or dot, no exponent, no float noise."""
    if isinstance(v, bool) or v is None:
        return ""
    s = repr(v) if isinstance(v, float) else str(v).strip()
    s = re.sub(r"[  ']", "", s)
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return ""
    if not d.is_finite() or d <= 0 or d >= Decimal("1e13"):
        return ""
    out = format(d.normalize(), "f")
    return out if re.fullmatch(r"[0-9]{1,13}(\.[0-9]{1,8})?", out) else ""


def _date_in(d: date, text: str) -> bool:
    t = (text or "").lower()
    y, m, dd = d.year, d.month, d.day
    pats = [rf"(?<!\d){y}[-/.]0?{m}[-/.]0?{dd}(?!\d)", rf"(?<!\d)0?{dd}[-/.]0?{m}[-/.](?:{y}|{y % 100:02d})(?!\d)",
            rf"(?<!\d)0?{m}[-/.]0?{dd}[-/.]{y}(?!\d)"]
    if any(re.search(p, t) for p in pats):
        return True
    for mm in re.finditer(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th|er)?\.?\s+(?:of\s+)?([a-zéûà]{3,9})\.?,?\s+(\d{4})", t):
        if int(mm.group(1)) == dd and _MONTHS.get(mm.group(2)) == m and int(mm.group(3)) == y:
            return True
    for mm in re.finditer(r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", t):
        if int(mm.group(2)) == dd and _MONTHS.get(mm.group(1)) == m and int(mm.group(3)) == y:
            return True
    return False


def validate(order: Dict[str, Any], evidence: str, today: Optional[date] = None) -> Tuple[Optional[Dict[str, str]], List[str], bool]:
    """(spec for the finance service, what is missing, account_unclear). Every value must be in the text; what is not is dropped and asked for."""
    today = today or date.today()
    ev = evidence or ""
    nums = numbers_in(ev)
    ev_c, ev_n = _compact(ev), _norm(ev)
    missing: List[str] = []
    typ = str(order.get("tipo") or order.get("type") or "").strip().upper()
    if typ not in TYPES:
        missing.append("transaction type")
    elif typ in _WORDS and not any(w in ev_n for w in _WORDS[typ]):
        typ = ""
        missing.append("transaction type (the text does not say buy or sell)")
    try:
        day: Optional[date] = date.fromisoformat(str(order.get("data") or order.get("day") or "").strip()[:10])
        if day > today or day.year < 1990 or not _date_in(day, ev):
            raise ValueError
    except ValueError:
        day = None
        missing.append("date")
    out: Dict[str, str] = {"type": typ, "day": day.isoformat() if day else ""}
    for key, names in (("quantity", ("quantita", "quantity")), ("unit_price", ("prezzo", "unit_price", "price")),
                       ("amount", ("importo", "amount")), ("fee", ("commissioni", "fee"))):
        raw = next((order[n] for n in names if order.get(n) not in (None, "")), None)
        s = dec_string(raw)
        out[key] = s if s and Decimal(s).normalize() in nums else ""
    isin = _compact(str(order.get("isin") or ""))
    isin = isin if _ISIN.match(isin) and isin in ev_c else ""
    sym = str(order.get("ticker") or order.get("simbolo") or "").strip().upper()
    if not isin and _ISIN.match(_compact(sym)) and _compact(sym) in ev_c:        # the older field `simbolo` may hold an ISIN
        isin, sym = _compact(sym), ""
    sym = sym if _TICKER.match(sym) and re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", ev.upper()) else ""
    name = re.sub(r"\s+", " ", str(order.get("nome") or order.get("name") or "")).strip()[:80]
    name = name if name and _norm(name) in ev_n else ""
    ccy = str(order.get("valuta") or order.get("currency") or "").strip().upper()
    ccy = ccy if _CCY.match(ccy) and (ccy in ev.upper() or {"EUR": "€", "USD": "$", "GBP": "£"}.get(ccy, "\0") in ev) else ""
    mic = str(order.get("mic") or "").strip().upper()
    out.update(isin=isin, ticker=sym, name=name, currency=ccy, exchange_mic=mic if _MIC.match(mic) and mic in ev.upper() else "")
    kind = str(order.get("tipo_strumento") or order.get("instrument_kind") or "").strip().lower()
    kind = {"stock": "equity", "share": "equity", "azione": "equity", "obbligazione": "bond"}.get(kind, kind)
    hits = {k for k, ws in _KIND_WORDS.items() if any(w in ev_n for w in ws)}
    if kind not in KINDS or (hits and kind not in hits) or ("etf" in hits and kind != "etf"):
        kind = ""                                               # the text contradicts the model, or the model gave none: ask, never default
    out["kind"] = kind
    hint = re.sub(r"\s+", " ", str(order.get("account_hint") or "")).strip()[:80]
    unclear = not hint or _norm(hint) not in ev_n
    out["account_hint"] = "" if unclear else hint
    if typ in ("BUY", "SELL", "DIVIDEND") and not (isin or sym or name):
        missing.append("instrument (ISIN, ticker or name as printed)")
    return (None if missing else out), missing, unclear


# ── the finance service ─────────────────────────────────────────────────────

async def prepare(person: str, spec: Dict[str, str]) -> Dict[str, Any]:
    """The service's read-only answer. A refusal of the route is `{"status": "unavailable"|"not_native"}`; nothing is written."""
    try:
        return await finance_writes._send(person, "/portfolio/screen/order/prepare", json_body={k: v for k, v in spec.items() if v})
    except ApiError as e:
        if "not_native" in str(e.message) or "read_path_off" in str(e.message):
            return {"status": "not_native"}
        log.warning("order prepare refused: %s", e.code)
        return {"status": "unavailable", "code": e.code}


def describe(res: Dict[str, Any], spec: Dict[str, str]) -> str:
    a = res.get("activity") or {}
    what = res.get("instrument_label") or a.get("instrument") or ""
    bits = [f"{a.get('type', '')} {a.get('quantity', '')} {what}".strip() if a.get("type") in ("BUY", "SELL") else f"{a.get('type', '')} {what}".strip()]
    if a.get("unit_price"):
        bits.append(f"at {a['unit_price']} {a.get('currency', '')}".strip())
    if a.get("amount"):
        bits.append(f"for {a['amount']} {a.get('currency', '')}".strip())
    if a.get("fee"):
        bits.append(f"fee {a['fee']}")
    line = " ".join(b for b in bits if b)
    line += f", account «{res.get('account_label') or ''}», {a.get('day', '')}"
    inst = res.get("create_instrument")
    if inst:
        line += (f". It is not in your portfolio yet: approving also adds it as {inst['kind']}"
                 + (f" ({inst['isin']})" if inst.get("isin") else "") + f", priced in {inst['currency']}")
    return re.sub(r"\s+", " ", line).strip()


def writes_on(person: str) -> bool:
    return finance_writes.enabled_for(person)


async def propose(person: str, res: Dict[str, Any], what: str, *, source: str, channel: Optional[Dict[str, Any]] = None,
                  card_label: str = "", card_title: str = "", card_body: str = "") -> Dict[str, Any]:
    """The `finance_write` card for a prepared order. `{"status": "created"|"duplicate"|..., "id": approval id}`; nothing is recorded here."""
    from ..auth import Principal
    if not writes_on(person):
        return {"status": "writes_off"}
    args = {"activity": res["activity"], "instrument": res.get("create_instrument")}
    pl = {"op": OP, "owner": person, "args": args}
    p = Principal(user_id=person, scopes=(person,), token_name=source, declared_scope=person, unrestricted=False, display_name=person.capitalize())
    r = await approvals.create_custom(p, {**(channel or {}), "channel": "finance"}, None, finance_writes.KIND, OP,
                                      f"{res['activity']['account_id']}|{res['activity']['day']}|{res['fingerprint'][:16]}",
                                      card_label or "Investment activity", pl, card_title or "Record an order from your e-mail?",
                                      card_body or f"{what}. Nothing is recorded until you approve. If you did not expect this, deny.", source)
    r["id"] = str((r.get("row") or {}).get("id") or "")
    r["mins"] = max(1, round(approvals.ttl_s() / 60))
    return r


def state_of(approval_id: str, person: str) -> str:
    """`pending` (a card waits on the phone) | `recorded` | `rejected` (denied, expired, failed) | `unknown`. Only the person's own cards."""
    row = approvals.get(approval_id) if approval_id else None
    if not row or str(row.get("owner")) != person:
        return "unknown"
    return {"pending": "pending", "approved": "pending", "executed": "recorded"}.get(str(row.get("status")), "rejected")
