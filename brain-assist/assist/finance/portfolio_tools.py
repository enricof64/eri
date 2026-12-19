# SPDX-License-Identifier: MPL-2.0
"""The Finance agent's five tools for the native portfolio (SPEC 942.8.2): `finance_activity_create`, `finance_activity_supersede`,
`finance_quote_set`, `finance_instrument_map` and `finance_cost_basis_set`. Each one VALIDATES, then puts a `finance_write` approval card
in front of the person (the same kind, executor, nonce, biometric and expiry as SPEC §919/§936) and stops: nothing is written until the
person presses «Approve» on their phone, and a typed «yes» approves nothing. They are off with the rest of the finance writes
(`FINANCE_WRITES_ENABLED`, off by default) and they ask nothing while the server's native portfolio is off.

* Amounts, quantities, prices and rates are DECIMAL STRINGS in the tool schema and are frozen on the card as strings (never floats), so
  the card shows exactly what will be written and the finance service parses exactly that.
* The card's title names no instrument and no figure; its body, which only the person reads, carries what will be written.
* What the model gets back is a plain sentence: never an id, a figure the person did not type, or the approval's nonce.
* The finance AGENT PROMPT is not touched by this module: the guidance lives in these tool descriptions.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any, Dict, Optional, Tuple

from .. import approvals
from . import view as finance_view, writes as finance_writes
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.finance-portfolio-tools")
KIND = finance_writes.KIND
NOT_ON = "Not done: ERI Finance writes are not enabled on this server, so nothing was asked of the person."
TYPES = ("BUY", "SELL", "DIVIDEND", "INTEREST", "FEE", "TAX", "SPLIT", "TRANSFER_IN", "TRANSFER_OUT", "DEPOSIT", "WITHDRAWAL",
         "CONVERSION", "CREDIT", "ADJUSTMENT")
METHODS = ("fifo", "average", "lifo", "hifo")
_DEC = re.compile(r"^-?\d{1,14}(\.\d{1,8})?$")
_ID = re.compile(r"^[A-Za-z0-9_.:@\-]{1,80}$")
_SCHEME = re.compile(r"^[a-z][a-z0-9_:\-]{0,39}$")
_SUB = re.compile(r"^[a-z_]{1,20}$")
_CCY = re.compile(r"^[A-Za-z]{3}$")
_NUMBERS = ("quantity", "unit_price", "amount", "fee", "tax", "fx_rate", "split_ratio")


def _text(v: Any, n: int = 80) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v or "")).strip()[:n]


def _decimal(v: Any, what: str, signed: bool = False) -> Tuple[Optional[str], str]:
    """A decimal STRING (at most 8 decimals) from a string, an integer or a float with no binary noise; else a sentence."""
    if isinstance(v, bool):
        return None, f"{what} must be a decimal number"
    s = repr(v) if isinstance(v, float) else str(v).strip()
    if "e" in s.lower() or not _DEC.match(s) or (s.startswith("-") and not signed):
        return None, f"{what} must be a plain decimal number" + ("" if signed else " (a magnitude: the type gives the direction)")
    return s, ""


def _gate(ctx: ToolContext) -> Tuple[Optional[str], str]:
    """(person, "") or (None, a sentence): writes on, the person's own session, the hourly limit."""
    from ..tools import files as ftools
    if not finance_writes.enabled():
        return None, NOT_ON
    if not ftools.allowed(ctx):
        return None, "Not done: finance writes are asked from a person's own session only."
    try:
        return finance_writes._gate(ctx.principal), ""
    except ApiError as e:
        report(err=e.code)
        return None, f"Not done: {e.message}."


async def _portfolio_on(ctx: ToolContext) -> str:
    """"" when the server's native portfolio is on for this person, else the sentence to answer."""
    try:
        st = await finance_view._call(ctx.principal, "native/portfolio/status", {})
    except ApiError as e:
        report(err=e.code)
        return "Not done: the native portfolio is not reachable on this server, so nothing was asked of the person."
    return "" if st.get("enabled") else "Not done: the native portfolio is not enabled on this server, so nothing was asked of the person."


async def _ask(ctx: ToolContext, who: str, op: str, label: str, arg: str, args: Dict[str, Any], title: str, body: str) -> str:
    pl = {"op": op, "owner": who, "args": args}
    channel = {**(ctx.channel or {}), **approvals.origin(ctx), "channel": "finance"}
    res = await approvals.create_custom(ctx.principal, channel, getattr(ctx.session, "id", None), KIND, op, arg[:120], label, pl,
                                        title, body, "finance")
    st = res.get("status")
    mins = max(1, round(approvals.ttl_s() / 60))
    if st == "duplicate":
        return f"«{label}»: the same request is already waiting for approval. Nothing was done: do not repeat it."
    if st == "recently_refused":
        report(err="finance.recently_refused")
        return f"«{label}»: the person refused the same request a moment ago. Nothing was done: do not offer it again now."
    if st == "too_many":
        report(err="finance.too_many")
        return "Too many approvals are already waiting. Nothing was done."
    if st == "undelivered":
        report(err="finance.undelivered")
        return "The approval request could not reach the person's phone, so it was cancelled. Nothing was done: say so."
    if st != "created":
        report(err="finance.approval_unavailable")
        return "The approval could not be asked for. Nothing was done."
    report(no_undo=True)                  # only the card's button runs the effect
    where = "a card is shown in this conversation" if res.get("inline") else "the person was asked on their phone"
    return (f"«{label}» needs the person's approval: {where} (Approve / Deny, expires in {mins} min). NOTHING has been done yet. "
            "Tell the person in one sentence what you asked for; a typed «yes» approves nothing, only the card does. "
            "Do not repeat the request and do not say it is done.")


# ── validation of an activity (shared by create and supersede) ──────────────

def _activity_args(a: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    out: Dict[str, Any] = {}
    acct = _text(a.get("account_id"), 100)
    if not finance_writes.ACCOUNT_RX.match(acct):
        return None, "Not done: account_id is the id of one of the person's investment accounts."
    out["account_id"] = acct
    try:
        out["day"] = date.fromisoformat(_text(a.get("day"), 10)).isoformat()
    except ValueError:
        return None, "Not done: day is a date as YYYY-MM-DD."
    typ = _text(a.get("type"), 20).upper()
    if typ not in TYPES:
        return None, "Not done: type is one of " + ", ".join(TYPES) + "."
    out["type"] = typ
    inst = _text(a.get("instrument"), 80)
    if inst:
        if not _ID.match(inst):
            return None, "Not done: instrument is the id of one of the person's instruments."
        out["instrument"] = inst
    for k in _NUMBERS:
        if a.get(k) in (None, ""):
            continue
        v, why = _decimal(a[k], k, signed=(k == "amount" and typ in ("CONVERSION", "ADJUSTMENT")))
        if why:
            return None, f"Not done: {why}."
        out[k] = v
    ccy = _text(a.get("currency"), 10).upper()
    if ccy:
        if not _CCY.match(ccy):
            return None, "Not done: currency is a 3-letter code."
        out["currency"] = ccy
    sub = _text(a.get("subtype"), 20).lower()
    if sub:
        if not _SUB.match(sub):
            return None, "Not done: subtype is not valid."
        out["subtype"] = sub
    if _text(a.get("note"), 300):
        out["note"] = _text(a.get("note"), 300)
    rank = a.get("rank")
    if rank not in (None, ""):
        try:
            r = int(rank)
        except (TypeError, ValueError):
            return None, "Not done: rank is a whole number."
        if not 0 <= r <= 999:
            return None, "Not done: rank is between 0 and 999."
        out["rank"] = r
    return out, ""


def _line(a: Dict[str, Any]) -> str:
    bits = [f"{a['type']} on {a['day']}"]
    if a.get("instrument"):
        bits.append(f"instrument {a['instrument']}")
    for k in _NUMBERS:
        if a.get(k):
            bits.append(f"{k.replace('_', ' ')} {a[k]}")
    if a.get("currency"):
        bits.append(a["currency"])
    return ", ".join(bits)


# ── the tools ───────────────────────────────────────────────────────────────

async def _create(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    args, bad = _activity_args(a)
    if args is None:
        return bad
    off = await _portfolio_on(ctx)
    if off:
        return off
    return await _ask(ctx, who, "finance_activity_create", "Investment activity", f"{args['account_id']}|{args['day']}|{args['type']}|{args.get('instrument', '')}",
                      args, "Record an activity in your investment account?",
                      f"{_line(args)}. It is added to your own portfolio ledger; you can correct or void it later. Nothing else is changed.")


async def _supersede(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    args, bad = _activity_args(a)
    if args is None:
        return bad
    rep = _text(a.get("replaces"), 80)
    if not _ID.match(rep):
        return "Not done: replaces is the id of the activity to correct."
    args["replaces"] = rep
    off = await _portfolio_on(ctx)
    if off:
        return off
    return await _ask(ctx, who, "finance_activity_supersede", "Correct an investment activity", f"{rep}|{args['day']}|{args['type']}", args,
                      "Correct an activity in your investment account?",
                      f"The activity will be replaced by: {_line(args)}. The old row stays in the history, marked as replaced.")


async def _quote(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    inst = _text(a.get("instrument"), 80)
    if not _ID.match(inst):
        return "Not done: instrument is the id of one of the person's instruments."
    try:
        day = date.fromisoformat(_text(a.get("day"), 10)).isoformat()
    except ValueError:
        return "Not done: day is a date as YYYY-MM-DD."
    close, bad = _decimal(a.get("close"), "close")
    if bad:
        return f"Not done: {bad}."
    args: Dict[str, Any] = {"instrument": inst, "day": day, "close": close}
    ccy = _text(a.get("currency"), 10).upper()
    if ccy:
        if not _CCY.match(ccy):
            return "Not done: currency is a 3-letter code."
        args["currency"] = ccy
    off = await _portfolio_on(ctx)
    if off:
        return off
    return await _ask(ctx, who, "finance_quote_set", "Manual price", f"{inst}|{day}", args, "Save a manual price for one of your instruments?",
                      f"Price {close}{(' ' + args['currency']) if 'currency' in args else ''} on {day} for {inst}. A manual price wins over a "
                      "market price of the same day, and only your own valuation changes.")


async def _map(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    inst, scheme, value = _text(a.get("instrument"), 80), _text(a.get("scheme"), 40).lower(), _text(a.get("value"), 80)
    mic = re.sub(r"[^A-Za-z0-9]", "", _text(a.get("exchange_mic"), 10)).upper()
    if not _ID.match(inst) or not _SCHEME.match(scheme) or not value:
        return "Not done: give the instrument id, a scheme (isin, ticker, figi, wealthfolio, provider:<id>) and the identifier."
    args = {"instrument": inst, "scheme": scheme, "value": value, **({"exchange_mic": mic} if mic else {})}
    off = await _portfolio_on(ctx)
    if off:
        return off
    return await _ask(ctx, who, "finance_instrument_map", "Instrument identifier", f"{inst}|{scheme}|{value}", args,
                      "Map an identifier to one of your instruments?",
                      f"{scheme} «{value}»{(' on ' + mic) if mic else ''} will name {inst} from now on, for your own portfolio only.")


async def _method(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    acct, method = _text(a.get("account_id"), 100), _text(a.get("method"), 10).lower()
    if not finance_writes.ACCOUNT_RX.match(acct) or method not in METHODS:
        return "Not done: give the investment account id and a method: " + ", ".join(METHODS) + "."
    off = await _portfolio_on(ctx)
    if off:
        return off
    return await _ask(ctx, who, "finance_cost_basis_set", "Cost-basis method", f"{acct}|{method}", {"account_id": acct, "method": method},
                      "Change the cost-basis method of an investment account?",
                      f"The account will use {method.upper()} from now on and its lots, gains and values are recomputed from its history. "
                      "No activity is changed. This is bookkeeping, not tax advice.")


def _tool(name: str, description: str, props: Dict[str, Any], handler, required: Tuple[str, ...] = ()) -> ServerTool:
    return register(ServerTool(
        name=name, description=description, parameters={"type": "object", "properties": props, "required": list(required)},
        handler=handler, timeout_s=90, source="finance", idempotency="natural"))
# idempotency "natural": a tool only asks for a card (an identical pending one is refused as a duplicate, a refused one is not asked
# again for 30 minutes); the effect runs only on the person's approval, once.


_S = {"type": "string"}
_ACT = {"account_id": _S, "day": {"type": "string", "description": "YYYY-MM-DD"}, "type": {"type": "string", "enum": list(TYPES)},
        "instrument": _S, "quantity": _S, "unit_price": _S, "amount": _S, "fee": _S, "tax": _S, "currency": _S, "fx_rate": _S,
        "subtype": _S, "split_ratio": _S, "note": _S, "rank": {"type": "integer"}}
_NUM = ("Numbers are DECIMAL STRINGS like \"10\" or \"130.25\" (a magnitude: the type gives the direction). BUY/SELL need instrument, quantity "
        "and unit_price (or amount); DIVIDEND/INTEREST need amount (net) and tax for the withholding; SPLIT needs instrument and split_ratio "
        "(new units per old); DEPOSIT/WITHDRAWAL/FEE/TAX need amount. `rank` only for a second identical trade on the same day.")

CREATE = _tool(
    "finance_activity_create",
    "Propose ONE activity of the person's native investment ledger (buy, sell, dividend, deposit, split...). A card asks their approval on "
    "their phone; nothing is written before. account_id and instrument are ids the person already has in ERI Finance. " + _NUM,
    _ACT, _create, ("account_id", "day", "type"))
SUPERSEDE = _tool(
    "finance_activity_supersede",
    "Propose the CORRECTION of one activity: give `replaces` (the id of the row to correct) and the full corrected row. The old row stays "
    "in the history. A card asks the person's approval. " + _NUM,
    {**_ACT, "replaces": _S}, _supersede, ("replaces", "account_id", "day", "type"))
QUOTE = _tool(
    "finance_quote_set",
    "Propose a MANUAL price (close) of one instrument on one day, for an instrument no market source prices. close is a decimal string. A "
    "card asks the person's approval; only their own valuation changes.",
    {"instrument": _S, "day": {"type": "string", "description": "YYYY-MM-DD"}, "close": _S, "currency": _S}, _quote, ("instrument", "day", "close"))
MAP = _tool(
    "finance_instrument_map",
    "Propose mapping an external identifier (isin, ticker, figi, wealthfolio id, provider:<id>) onto an instrument the person already has, "
    "so imports and quotes find it. A card asks their approval.",
    {"instrument": _S, "scheme": _S, "value": _S, "exchange_mic": _S}, _map, ("instrument", "scheme", "value"))
METHOD = _tool(
    "finance_cost_basis_set",
    "Propose the cost-basis method of one investment account: fifo, average, lifo or hifo. The account is recomputed from its history. A "
    "card asks the person's approval. Bookkeeping, not tax advice.",
    {"account_id": _S, "method": {"type": "string", "enum": list(METHODS)}}, _method, ("account_id", "method"))
