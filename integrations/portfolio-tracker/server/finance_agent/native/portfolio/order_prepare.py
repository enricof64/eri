# SPDX-License-Identifier: MPL-2.0
"""READ-ONLY preparation of an order that arrived by e-mail, for the native portfolio.

The mail side (brain-assist) reads a bank or broker order and extracts what the text states, as strings. This module turns that into
what the approval card must freeze, WITHOUT writing anything:

* the account is one of the caller's own investment accounts, accepted only when exactly one matches the hint (never guessed);
* the instrument is found by ISIN, ticker or exact name among the caller's own instruments; an unknown one becomes a PROPOSAL to
  create it (`create_instrument`, kind among the stored kinds), never created here;
* the currency is the instrument's (a mail that states another one is refused, not converted); a cash movement uses the currency the
  mail states, else the account's;
* a bond is not priced by guesswork: its percent-of-nominal price is ambiguous, so a BUY or SELL of a bond needs the settled total
  and is recorded as that total (the engine takes `amount` as the whole cost or proceeds when it is set);
* the fingerprint of the activity is the ledger's own, so a re-forwarded order is `already_recorded` before any card is made.

Every number is a decimal STRING. Answers carry field names, never values of other people's data.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import entry
from .instruments import instrument_id, norm_value
from .store import KINDS, PortfolioError, PortfolioStore
from ...market import core

TYPES = ("BUY", "SELL", "DIVIDEND", "INTEREST", "FEE", "TAX", "DEPOSIT", "WITHDRAWAL")
_DEC = re.compile(r"^[0-9]{1,13}(\.[0-9]{1,8})?$")
_CCY = re.compile(r"^[A-Z]{3}$")
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^]{0,19}$")
_MIC = re.compile(r"^[A-Z]{4}$")
NOTE = "forwarded e-mail"


def _s(v: Any, n: int = 120) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v if v is not None else "")).strip()[:n]


def _dec(v: Any) -> Optional[str]:
    s = _s(v, 30)
    if not s:
        return None
    if not _DEC.match(s):
        raise ValueError("number")
    return s if Decimal(s) > 0 else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


async def _find_account(store: PortfolioStore, person: str, hint: str, names: Mapping[str, Sequence[str]]):
    """(account, choices). Exactly one of the person's own investment accounts must match the hint."""
    own = await store.accounts(person)
    label = lambda a: next((n for n in names.get(a.account_id, ()) if n), a.account_id)  # noqa: E731
    h = _norm(hint)
    hits = []
    for a in own:
        keys = [_norm(x) for x in names.get(a.account_id, ()) if x]
        if h and any(k and (h == k or (len(h) >= 4 and h in k) or (len(k) >= 4 and k in h)) for k in keys):
            hits.append(a)
    return (hits[0] if len(hits) == 1 else None), [label(a) for a in own][:12]


async def _find_instrument(store: PortfolioStore, person: str, isin: str, ticker: str, name: str):
    if isin:
        iid = await store.find_alias(person, "isin", isin)
        if iid:
            return await store.instrument(person, iid)
    if ticker:
        iid = await store.find_alias(person, "ticker", ticker)
        if iid:
            return await store.instrument(person, iid)
    mine = await store.instruments(person)
    for val, field in ((isin, "isin"), (ticker, "ticker")):          # an instrument whose own field says it, with no alias stored
        hits = [i for i in mine if val and getattr(i, field).upper() == val]
        if len(hits) == 1:
            return hits[0]
    if name:
        hits = [i for i in mine if i.name and _norm(i.name) == _norm(name)]
        if len(hits) == 1:
            return hits[0]
    return None


async def prepare(store: PortfolioStore, person: str, spec: Mapping[str, Any], names: Mapping[str, Sequence[str]],
                  today: Optional[date] = None) -> Dict[str, Any]:
    """`status`: ready | already_recorded | account_unclear | needs | invalid. Writes nothing."""
    today = today or date.today()
    typ = _s(spec.get("type"), 20).upper()
    if typ not in TYPES:
        return {"status": "invalid", "fields": ["type"]}
    try:
        day = date.fromisoformat(_s(spec.get("day"), 10))
    except ValueError:
        return {"status": "invalid", "fields": ["day"]}
    if day > today or day.year < 1990:
        return {"status": "invalid", "fields": ["day"]}
    try:
        qty, price, amount, fee = (_dec(spec.get(k)) for k in ("quantity", "unit_price", "amount", "fee"))
    except ValueError:
        return {"status": "invalid", "fields": ["number"]}
    account, choices = await _find_account(store, person, _s(spec.get("account_hint"), 80), names)
    if account is None:
        return {"status": "account_unclear", "choices": choices}

    isin = norm_value("isin", _s(spec.get("isin"), 20))
    ticker = norm_value("ticker", _s(spec.get("ticker"), 20))
    name = _s(spec.get("name"), 80)
    if isin and not core.isin_ok(isin):
        return {"status": "invalid", "fields": ["isin"]}
    if ticker and not _TICKER.match(ticker):
        return {"status": "invalid", "fields": ["ticker"]}
    needs_inst = typ in ("BUY", "SELL", "DIVIDEND")
    inst = await _find_instrument(store, person, isin, ticker, name) if (isin or ticker or name) else None
    create: Optional[Dict[str, Any]] = None
    missing: List[str] = []
    mail_ccy = _s(spec.get("currency"), 3).upper()
    if mail_ccy and not _CCY.match(mail_ccy):
        return {"status": "invalid", "fields": ["currency"]}
    kind_hint = _s(spec.get("kind"), 20).lower()
    kind = inst.kind if inst else kind_hint

    ccy = ""
    instrument_ref: Optional[str] = None
    if needs_inst:
        if inst is not None:
            instrument_ref, ccy = inst.id, inst.currency
            if mail_ccy and mail_ccy != inst.currency:
                return {"status": "invalid", "fields": ["currency"]}
        elif not (isin or ticker or name):
            missing.append("instrument")
        else:
            if kind_hint not in KINDS or kind_hint in ("manual", "cash_equivalent"):
                missing.append("instrument kind (stock, bond, ETF or fund)")
            if not mail_ccy:
                missing.append("currency")
            mic = _s(spec.get("exchange_mic"), 4).upper()
            if mic and not _MIC.match(mic):
                mic = ""
            if not missing:
                create = {"kind": kind_hint, "name": name, "isin": isin, "ticker": ticker, "exchange_mic": mic, "currency": mail_ccy}
                instrument_ref, ccy = instrument_id(person, isin, ticker, mic, name), mail_ccy
    else:
        ccy = mail_ccy or account.base_currency

    if typ in ("BUY", "SELL"):
        if not qty:
            missing.append("quantity")
        if kind == "bond":
            if not amount:
                missing.append("settled total (a bond price is not guessed)")
            price = None
        elif not price:
            missing.append("unit price")
    elif typ == "DIVIDEND":
        if not amount:
            missing.append("amount")
    elif not amount:
        missing.append("amount")
    if missing:
        return {"status": "needs", "missing": missing}

    act: Dict[str, Any] = {"account_id": account.account_id, "day": day.isoformat(), "type": typ, "currency": ccy, "note": NOTE}
    if instrument_ref:
        act["instrument"] = instrument_ref
    for k, v in (("quantity", qty if typ in ("BUY", "SELL") else None), ("unit_price", price), ("amount", amount), ("fee", fee)):
        if v:
            act[k] = v
    try:
        args = entry.ActivityArgs(**act)
        entry.validate(args)
    except (PortfolioError, ValueError):
        return {"status": "invalid", "fields": ["activity"]}
    fp = entry._to_activity(args, "agent").fingerprint
    if any(a.fingerprint == fp and not a.voided for a in await store.activities(person, [account.account_id])):
        return {"status": "already_recorded", "fingerprint": fp}
    return {"status": "ready", "activity": act, "create_instrument": create, "fingerprint": fp,
            "account_label": next((n for n in names.get(account.account_id, ()) if n), ""),
            "instrument_label": (inst.name or inst.ticker or inst.isin) if inst else (name or ticker or isin)}


def split_order_args(args: Mapping[str, Any]) -> Dict[str, Any]:
    """The frozen args of a `finance_order_record` card: {"activity": ..., "instrument": spec or None}, strictly those keys."""
    if set(args) - {"activity", "instrument"} or not isinstance(args.get("activity"), Mapping):
        raise PortfolioError("the order is malformed")
    ins = args.get("instrument")
    if ins is not None and (not isinstance(ins, Mapping) or set(ins) - {"kind", "name", "isin", "ticker", "exchange_mic", "currency"}):
        raise PortfolioError("the instrument is malformed")
    return {"activity": dict(args["activity"]), "instrument": dict(ins) if ins else None}


__all__ = ["prepare", "split_order_args", "TYPES", "NOTE"]
