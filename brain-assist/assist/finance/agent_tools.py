# SPDX-License-Identifier: MPL-2.0
"""The ERI Finance agent's own tools for the bank side (SPEC §936): link a bank, adopt a session, add an account, import a statement
from a chat attachment, sync now, and the household split writes. Each one VALIDATES, then puts a `finance_write` approval card in
front of the person (the same kind, executor, nonce, biometric and expiry as SPEC §919/§920) and stops: nothing is done until the
person presses «Approve» on their phone. They work in native AND wrapper mode (they need only the native store, never the person's
mode), and they are off with the rest of the finance writes (`FINANCE_WRITES_ENABLED`, off by default).

What the model never sees or touches:
- the bank's consent address (it stays in `finance_writes._LINKS`, read once by the person's own client), codes, account numbers,
  payloads, file content: results are counts, names, dates and plain sentences;
- the approval's id or nonce (they go to the client), the sha256 of a file after it is staged, the household `rev` / `balance_id`
  (read server-side and frozen on the card).

Read side (no approval): the OpenAPI GETs `native_status` and `native_institutions` of the finance service (SPEC §936, `view/status_routes.py`).

Interface for the owner of `finance_writes.py` (slice B): the card ops of this module (`sync_now`, `split_write`) are run by `execute_approved`
below, which re-registers itself as the `finance_write` executor and hands every other op back to `finance_writes.execute_approved`. After the
merge of both slices the two can be folded into one table of ops.
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Dict, Optional, Tuple

import httpx

from .. import approvals, attachment_bridge, http
from . import view as finance_view, writes as finance_writes
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.finance-agent-tools")
KIND = finance_writes.KIND
HOUSEHOLD = "/app/view/v1/household"
NOT_ON = "Not done: ERI Finance writes are not enabled on this server, so nothing was asked of the person."
KINDS = ("bank", "savings", "cash", "investment", "loan")


# ── the card, from a tool ──────────────────────────────────────────────────

def _gate(ctx: ToolContext) -> Tuple[Optional[str], str]:
    """(person, "") or (None, a sentence). The same gate as the apps' routes: writes on, own session, 20 an hour."""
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


def _say(e: ApiError) -> str:
    return f"Not done: {str(getattr(e, 'message', '') or e.code)[:200]}."


async def _ask(ctx: ToolContext, who: str, op: str, label: str, arg: str, payload: Dict[str, Any], title: str, body: str) -> str:
    pl = {"op": op, "owner": who, **payload}
    channel = {**(ctx.channel or {}), **approvals.origin(ctx), "channel": "finance"}
    res = await approvals.create_custom(ctx.principal, channel, getattr(ctx.session, "id", None), KIND, op, arg[:120], label, pl,
                                        title, body, "finance")
    st = res.get("status")
    if st not in ("created", "duplicate"):
        if payload.get("staged"):
            finance_writes._unstage(str(payload["staged"]))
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


def _text(v: Any, n: int = 80) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v or "")).strip()[:n]


def _number(v: Any, what: str, lo: float = -1e9, hi: float = 1e9) -> Tuple[Optional[float], str]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None, f"{what} must be a number"
    if not math.isfinite(f) or not lo <= f <= hi:
        return None, f"{what} is out of range"
    return f, ""


def _shares(v: Any) -> Tuple[Dict[str, Dict[str, float]], str]:
    """The model's `shares` ({person: {bucket: weight}}), bounded and cleaned: at most 10 people, 20 buckets each, finite weights."""
    if not isinstance(v, dict) or len(v) > 10:
        return {}, "shares is {person: {bucket: weight}} for at most 10 people"
    out: Dict[str, Dict[str, float]] = {}
    for who_, w in v.items():
        if not isinstance(w, dict) or len(w) > 20:
            return {}, "shares is {person: {bucket: weight}} with at most 20 buckets each"
        row: Dict[str, float] = {}
        for k, x in w.items():
            f, bad = _number(x, "a share", 0, 100000)
            if bad:
                return {}, bad
            row[_text(k, 30).lower()] = f
        out[_text(who_, 40).lower()] = row
    return out, ""


# ── link a bank ────────────────────────────────────────────────────────────

async def _link_start(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    iid, country, prov = _text(a.get("institution_id"), 120), _text(a.get("country"), 8).upper(), _text(a.get("provider"), 40).lower()
    if not iid or not re.fullmatch(r"[A-Za-z0-9:_.\- ]{1,120}", iid) or not re.fullmatch(r"[A-Z]{2}", country):
        return "Not done: give the bank's exact id from native_institutions and a two-letter country."
    if prov and not finance_writes.PROVIDER_RX.match(prov):
        return "Not done: provider is not valid."
    bank = _text(iid.partition(":")[2] or iid, 60)
    pl: Dict[str, Any] = {"institution_id": iid, "country": country}
    if prov:
        pl["provider"] = prov
    out = await _ask(ctx, who, "start_link", f"Link a bank: {bank}", iid, pl, f"Link «{bank}» to ERI Finance?",
                     "You will be sent to your bank's own page to give consent: ERI never sees your bank credentials. "
                     "The link ends when the bank's consent ends. Some banks allow only one authorisation per person: for those ERI "
                     "refuses a new consent (it would end the live one) and tells you why instead."
                     + (f" Provider: {prov}." if prov else ""))
    if "needs the person's approval" in out:
        out += (" CAUTION: the chat cannot open the bank's page yet. After the approval the address is held for the person's own client "
                "(15 minutes), but only ERI Finance's Data tab asks for it, and only for a link started from that tab. Tell the person "
                "plainly that this link cannot be finished from the chat and that they should link the bank from ERI Finance, Data tab. "
                "Never promise that a page will open, and never ask for the address.")
    return out


async def _link_complete(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    raw = {k: _text(a.get(k), 2000) for k in ("state", "code", "connection_id")}
    url = _text(a.get("callback_url"), 3000)
    if url:                                           # the address the bank sent the person back to: only its query is read
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(url).query)
        for k in raw:
            if not raw[k] and q.get(k):
                raw[k] = _text(q[k][0], 2000)
    if not (raw["code"] or raw["connection_id"]) or (raw["connection_id"] and not finance_writes.SESSION_RX.match(raw["connection_id"])):
        return "Not done: the bank's answer needs a code or a connection id (they are in the address the person was sent back to)."
    if raw["state"] and not re.fullmatch(r"[A-Za-z0-9_\-]{8,200}", raw["state"]):
        return "Not done: the state is not valid."
    pl = {k: v for k, v in raw.items() if v}
    return await _ask(ctx, who, "complete_link", "Finish linking a bank", (raw["state"] or raw["connection_id"] or "")[:100], pl,
                      "Finish linking your bank?",
                      "You gave consent at your bank. The accounts it shares become yours in ERI Finance and their "
                      "movements are read from now on. Only your own accounts are added.")


async def _adopt(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    sid, prov = _text(a.get("session_id"), 100), _text(a.get("provider") or "enable_banking", 40).lower()
    if not finance_writes.SESSION_RX.match(sid) or not finance_writes.PROVIDER_RX.match(prov):
        return "Not done: session id or provider is not valid."
    inst = _text(a.get("institution_id"), 120)
    return await _ask(ctx, who, "adopt_session", "Adopt an existing bank session", sid,
                      {"session_id": sid, "institution_id": inst, "provider": prov}, "Use your existing bank connection?",
                      "ERI Finance takes over the bank authorisation you already gave, so you are not sent to your bank again. "
                      "The accounts it shares become yours in ERI Finance. Only your own accounts are added. "
                      f"Provider: {prov}; session «{sid[:8]}…»" + (f"; bank: {_text(inst.partition(':')[2] or inst, 60)}" if inst else "") + ".")


# ── an account by hand, a statement, a sync ────────────────────────────────

async def _add_account(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    name = _text(a.get("name"), 60)
    kind = _text(a.get("kind") or "bank", 20).lower()
    cur = _text(a.get("currency") or "EUR", 3).upper()
    if not name or kind not in KINDS or not re.fullmatch(r"[A-Z]{3}", cur):
        return "Not done: an account needs a name, a kind (" + ", ".join(KINDS) + ") and a 3-letter currency."
    bal = None
    if a.get("balance") not in (None, ""):
        bal, bad = _number(a.get("balance"), "balance")
        if bad:
            return f"Not done: {bad}."
    return await _ask(ctx, who, "add_account", f"Account: {name}", name,
                      {"name": name, "kind": kind, "currency": cur, "balance": bal}, f"Add the account «{name}»?",
                      f"Kind: {kind}, currency {cur}" + (f", opening balance {bal:.2f}" if bal is not None else ", no balance given")
                      + ". An account with no bank feed, for statement files you upload. It is yours alone.")


async def _import(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    acct, fmt = _text(a.get("account"), 100), _text(a.get("format"), 4).lower()
    if not finance_writes.ACCOUNT_RX.match(acct) or not finance_writes.FORMAT_RX.match(fmt):
        return "Not done: account must be an account id from native_status; format is csv, ofx or qif (or empty)."
    st, why = attachment_bridge.resolve(ctx, _text(a.get("attachment"), 120), finance_writes.MAX_FILE)
    if st is None:
        return "Not done: " + why
    try:
        chk = await finance_writes._send(who, "/statement/check", params={"account": acct, "format": fmt}, content=st.data)
    except ApiError as e:
        return _say(e)
    if chk.get("sha256") != st.sha256:
        return "Not done: ERI Finance read a different file."
    name = finance_writes._stage(st.data)
    rows, first, last = int(chk.get("rows") or 0), chk.get("first"), chk.get("last")
    acct_name = _text(chk.get("account_name"), 60)
    span = f" from {first} to {last}" if first and last else ""
    out = await _ask(
        ctx, who, "import_statement", f"Statement: {st.name[:80]}", acct,
        {"account": acct, "format": _text(chk.get("format"), 4), "sha256": st.sha256, "size": len(st.data), "staged": name,
         "filename": st.name[:80], "rows": rows},
        f"Import {rows} movement{'s' if rows != 1 else ''} into «{acct_name}»?",
        f"File «{st.name[:80]}» ({len(st.data) // 1024 + 1} KB){span}.{finance_writes.statement_totals(chk)} Movements already in the account are skipped, so importing the "
        "same file twice never counts one twice. Nothing else is read or changed.")
    if "needs the person's approval" in out:
        out += (f" The file has {rows} movement(s){span} for «{acct_name}»"
                + (f"; {chk.get('errors')} line(s) could not be read" if chk.get("errors") else "") + ".")
    return out


async def _sync(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    acct = _text(a.get("account"), 100)
    if acct and not finance_writes.ACCOUNT_RX.match(acct):
        return "Not done: account must be an account id from native_status."
    try:
        plan = await finance_writes._send(who, "/sync/check", json_body={"account": acct})
    except ApiError as e:
        if e.code == "finance.not_found" and "native" in str(e.message).lower():
            return ("Not done: this server does not use ERI's own bank store, so bank data arrives from the external workflow "
                    "and ERI cannot trigger a sync. Say so; the wrapper's tools show how fresh the data is.")
        return _say(e)
    if int(plan.get("planned_calls") or 0) <= 0:
        report(results=0)
        return "Nothing to sync now, so no approval was asked. " + _deferred_text(plan.get("deferred") or []) + (
            " Explain it to the person in plain words." if plan.get("deferred") else "")
    n = int(plan["planned_calls"])
    return await _ask(ctx, who, "sync_now", "Sync bank now", acct or "all", {"account": acct},
                      "Fetch your latest bank movements now?",
                      f"ERI will ask your bank for new movements: about {n} request(s) within today's allowance. "
                      f"Scope: {plan.get('scope') or 'your bank connections'}. A sync already done today is never repeated, "
                      "and no bank is asked more often than its limit.")


def _deferred_text(items: Any) -> str:
    parts = []
    for d in list(items)[:6]:
        when = f" (again after {d['next_allowed']})" if d.get("next_allowed") else ""
        parts.append(f"{_text(d.get('where'), 80)}: {_text(d.get('message'), 160)}{when}")
    return "; ".join(parts) + ("." if parts else "")


# ── the household split ────────────────────────────────────────────────────

ACTIONS = ("propose_rule", "agree", "set_income", "add_expense", "remove_expense", "settle", "reopen")
SPLIT_KINDS = ("equal", "income-proportional", "by-category")
CADENCES = ("weekly", "monthly", "quarterly")


async def _split(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, why = _gate(ctx)
    if who is None:
        return why
    act = _text(a.get("action"), 20).lower()
    if act not in ACTIONS:
        return "Not done: action is one of " + ", ".join(ACTIONS) + "."
    try:
        if act == "propose_rule":
            kind, cad = _text(a.get("kind"), 30), _text(a.get("cadence") or "monthly", 12)
            if kind not in SPLIT_KINDS or cad not in CADENCES:
                return f"Not done: kind is {' | '.join(SPLIT_KINDS)}; cadence is {' | '.join(CADENCES)}."
            body: Dict[str, Any] = {"kind": kind, "cadence": cad}
            if isinstance(a.get("buckets"), list):
                body["buckets"] = [_text(b, 30).lower() for b in a["buckets"][:20]]
            if a.get("shares") not in (None, {}):
                shares, bad = _shares(a.get("shares"))
                if bad:
                    return f"Not done: {bad}."
                body["shares"] = shares
            shown = ""
            if body.get("buckets"):
                shown += " Buckets: " + ", ".join(body["buckets"]) + "."
            if body.get("shares"):
                shown += " Shares: " + "; ".join(f"{who_}: " + ", ".join(f"{k} {v:g}" for k, v in w.items())
                                                 for who_, w in body["shares"].items())[:400] + "."
            return await _ask(ctx, who, "split_write", "Propose a split rule", f"rule:{kind}:{cad}",
                              {"action": act, "body": body}, "Propose this rule for the household's shared expenses?",
                              f"Rule: «{kind}», {cad}.{shown} It applies only when every adult of the household has agreed. ERI only "
                              "records who owes whom; it never moves money.")
        if act == "agree":
            view = await finance_view._call(ctx.principal, "household/split", {})
            rule = view.get("rule") or {}
            if rule.get("agreed") and not rule.get("is_default"):
                return "Nothing to do: you already agreed to the rule in force (or it needs nobody else)."
            rev = int(rule.get("rev") or 0)
            return await _ask(ctx, who, "split_write", "Agree to the split rule", f"agree:{rev}", {"action": act, "body": {"rev": rev}},
                              "Agree to the household's split rule?",
                              f"Rule: «{_text(rule.get('kind'), 30)}», {_text(rule.get('cadence'), 12)} (revision {rev}), proposed by "
                              f"{_text(rule.get('proposed_by'), 40) or 'the household'}. Agreeing is recorded for you only.")
        if act == "set_income":
            monthly = None
            if a.get("monthly") not in (None, ""):
                monthly, bad = _number(a.get("monthly"), "monthly", 0, 1e8)
                if bad:
                    return f"Not done: {bad}."
            return await _ask(ctx, who, "split_write", "Your income for the split", "income", {"action": act, "body": {"monthly": monthly}},
                              f"Share a monthly income of {monthly:.2f} with the split rule?" if monthly is not None else "Withdraw your income from the split rule?",
                              f"Monthly income {monthly:.2f}. Only the resulting weights are ever shown to the other adults, never the amount." if monthly is not None
                              else "The income-proportional rule cannot be applied until it is given again.")
        if act == "add_expense":
            day, bucket = _text(a.get("day"), 10), _text(a.get("bucket"), 30).lower()
            amount, bad = _number(a.get("amount"), "amount", 0.01, 1e8)
            if bad or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not bucket:
                return "Not done: give day (YYYY-MM-DD), a positive amount and a bucket."
            body = {"day": day, "amount": amount, "bucket": bucket, "note": _text(a.get("note"), 120), "ref": _text(a.get("ref"), 100)}
            return await _ask(ctx, who, "split_write", "Share an expense", f"common:{day}:{amount:.2f}:{bucket}",
                              {"action": act, "body": body}, f"Share an expense of {amount:.2f} ({bucket})?",
                              f"Day {day}, bucket «{bucket}»" + (f", note «{body['note']}»" if body["note"] else "") + (f", reference «{body['ref']}»" if body["ref"] else "")
                              + ". The other adults see this expense and nothing else of your accounts.")
        if act in ("remove_expense", "reopen"):
            key = "expense_id" if act == "remove_expense" else "settlement_id"
            n = a.get(key)
            if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 999_999_999:
                return f"Not done: {key} is the number shown in the household view."
            what = "shared expense" if act == "remove_expense" else "settlement"
            return await _ask(ctx, who, "split_write", f"Remove {what} {n}" if act == "remove_expense" else f"Reopen settlement {n}",
                              f"{act}:{n}", {"action": act, "id": n}, f"{'Remove' if act == 'remove_expense' else 'Reopen'} {what} {n}?",
                              "Only your own expense can be removed." if act == "remove_expense"
                              else "Only the latest settlement can be reopened, within the days the household allows.")
        view = await finance_view._call(ctx.principal, "household/split", {})                     # settle
        bal = view.get("balance") or {}
        if not bal.get("computed") or not bal.get("transfers"):
            return "Nothing to settle: no balance is due (or the rule cannot be applied yet)."
        lines = "; ".join(f"{_text(t.get('from_person'), 30)} pays {_text(t.get('to_person'), 30)} {float(t.get('amount') or 0):.2f}"
                          for t in bal["transfers"][:10])
        return await _ask(ctx, who, "split_write", "Settle the household balance", f"settle:{_text(bal.get('id'), 40)}",
                          {"action": act, "body": {"balance_id": _text(bal.get("id"), 100)}},
                          "Record that the household settled up?", f"{lines}. ERI only records it; it moves no money.")
    except ApiError as e:
        return _say(e)


# ── what the approval runs ─────────────────────────────────────────────────

_SPLIT_ROUTES = {
    "propose_rule": ("PUT", "/split/settings"), "agree": ("POST", "/split/settings/agree"), "set_income": ("PUT", "/split/income"),
    "add_expense": ("POST", "/common"), "settle": ("POST", "/split/settle"),
}


async def _household_send(owner: str, method: str, path: str, body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    base, headers = await finance_view.target_for(owner)
    try:
        r = await http.client().request(method, base + HOUSEHOLD + path, json=body, headers={"Accept": "application/json", **headers},
                                        timeout=30.0)
    except httpx.TimeoutException:
        raise ApiError(504, "finance.timeout", "ERI Finance did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "finance.provider_error", f"ERI Finance unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        d = finance_writes._fail_text(r)
        raise ApiError(422 if r.status_code in (400, 409, 422) else 404 if r.status_code == 404 else 502, "finance.invalid", d)
    try:
        out = r.json()
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


async def _run_sync(owner: str, pl: Dict[str, Any], label: str) -> Tuple[bool, str, str]:
    r = await finance_writes._send(owner, "/sync", json_body={"account": str(pl.get("account") or "")})
    msg = f"{int(r.get('inserted') or 0)} new movement(s), {int(r.get('calls') or 0)} bank request(s)."
    if r.get("deferred"):
        msg += " Left for later: " + _deferred_text(r["deferred"])
    if r.get("expired"):
        msg += " Consent over, link again: " + ", ".join(_text(x, 40) for x in r["expired"][:4]) + "."
    if r.get("errors"):
        msg += f" {len(r['errors'])} bank error(s); see ERI Finance."
    return (not r.get("errors") or bool(r.get("inserted"))), f"Synced: {label}", msg


async def _run_split(owner: str, pl: Dict[str, Any], label: str) -> Tuple[bool, str, str]:
    act = str(pl.get("action"))
    if act == "remove_expense":
        await _household_send(owner, "DELETE", f"/common/{int(pl['id'])}", None)
    elif act == "reopen":
        await _household_send(owner, "DELETE", f"/split/settle/{int(pl['id'])}", None)
    elif act in _SPLIT_ROUTES:
        m, path = _SPLIT_ROUTES[act]
        await _household_send(owner, m, path, dict(pl.get("body") or {}))
    else:
        return False, f"Not done: {label}", "the request is unknown"
    return True, f"Done: {label}", "Recorded in the household's shared expenses."


_MINE = {"sync_now": _run_sync, "split_write": _run_split}


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """The `finance_write` executor: this module's ops here, every other op (SPEC §919) to `finance_writes`."""
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return await finance_writes.execute_approved(row)
    op = pl.get("op")
    if op not in _MINE:
        return await finance_writes.execute_approved(row)
    label = str(row.get("label") or "Finance")
    owner = str(row.get("owner") or "")
    if not owner or str(pl.get("owner")) != owner:
        return False, f"Not done: {label}", "the request does not belong to its requester"
    if not finance_writes.enabled_for(owner):
        return False, f"Not done: {label}", "finance writes are not enabled on this server"
    try:
        return await _MINE[op](owner, pl, label)
    except ApiError as e:
        return False, f"Not done: {label}", str(getattr(e, "message", e))[:200]


approvals.register_executor(KIND, execute_approved)


# ── registration ───────────────────────────────────────────────────────────

def _tool(name: str, description: str, props: Dict[str, Any], handler, required: Tuple[str, ...] = (), ability: str = "") -> ServerTool:
    return register(ServerTool(
        name=name, description=description, parameters={"type": "object", "properties": props, "required": list(required)},
        handler=handler, timeout_s=90, source="finance", idempotency="natural", ability=ability))
# idempotency "natural": a tool only asks for a card (an identical pending one is refused as a duplicate, a refused one is not asked
# again for 30 minutes); the effect runs only on the person's approval, once.


LINK_START = _tool(
    "finance_link_start",
    "Ask the person to link a bank to ERI Finance (they approve a card on their phone, then give consent on their bank's own page). "
    "institution_id is the exact Id from native_institutions; country is its 2-letter country; provider only when they ask for a "
    "specific one (see native_status). You never see the bank's address or any credential. If the person's bank is already fed by "
    "an external workflow, use finance_adopt_session instead: a second consent can end that workflow's session on some banks.",
    {"institution_id": {"type": "string"}, "country": {"type": "string"}, "provider": {"type": "string"}},
    _link_start, ("institution_id", "country"))
LINK_COMPLETE = _tool(
    "finance_link_complete",
    "Finish a bank link from what the bank sent the person back with: pass `callback_url` (the address they were returned to) or "
    "`state` + `code` / `connection_id`. Normally ERI Finance's own page finishes it; use this only if the person pastes the address. "
    "A card asks their approval.",
    {"callback_url": {"type": "string"}, "state": {"type": "string"}, "code": {"type": "string"}, "connection_id": {"type": "string"}},
    _link_complete)
ADOPT = _tool(
    "finance_adopt_session",
    "Take over a bank authorisation that already exists (a session id the person already has) instead of sending them to their bank "
    "again. A card asks their approval; if the bank session belongs to another application it is refused with a clear message.",
    {"session_id": {"type": "string"}, "institution_id": {"type": "string"}, "provider": {"type": "string"}},
    _adopt, ("session_id",))
ADD_ACCOUNT = _tool(
    "finance_add_account",
    "Add an account with no bank feed (cash, a savings book, a bank that cannot be linked) for statement files; a card asks the "
    "person's approval. kind: bank, savings, cash, investment or loan.",
    {"name": {"type": "string"}, "kind": {"type": "string", "enum": list(KINDS)}, "currency": {"type": "string"},
     "balance": {"type": "number"}},
    _add_account, ("name",))
IMPORT = _tool(
    "finance_import_statement",
    "Import a bank statement the person attached to this chat (csv, ofx or qif) into one of their accounts. `account` is an account id "
    "from native_status; `attachment` the file (#n or name; empty when only one is attached). The file is read once, read-only, to "
    "tell the person how many movements it holds; a card then asks their approval. Importing the same file twice never doubles it.",
    {"account": {"type": "string"}, "attachment": {"type": "string"}, "format": {"type": "string", "enum": ["", "csv", "ofx", "qif"]}},
    _import, ("account",))
SYNC = _tool(
    "finance_sync_now",
    "Fetch the person's latest bank movements now. It goes through the bank call budget: if today's allowance is used, a sync already "
    "ran, the bank is blocked or the consent is over, you get the reason and the time it may run again and NO card is asked. "
    "`account` (an id from native_status) syncs that account's whole bank connection; empty syncs all their bank connections. "
    "Otherwise a card asks their approval.",
    {"account": {"type": "string"}}, _sync)
SPLIT = _tool(
    "finance_split_write",
    "Change the household's shared expenses (a card asks the person's approval each time). action: propose_rule (kind equal, "
    "income-proportional or by-category; cadence weekly, monthly or quarterly; optional buckets, shares), agree (to the rule "
    "in force), set_income (monthly, or empty to withdraw), add_expense (day, amount, bucket, note), remove_expense (expense_id), "
    "settle (records the balance shown, moves no money), reopen (settlement_id). Revision and balance ids are read for you.",
    {"action": {"type": "string", "enum": list(ACTIONS)}, "kind": {"type": "string"}, "cadence": {"type": "string"},
     "buckets": {"type": "array", "items": {"type": "string"}}, "shares": {"type": "object"}, "monthly": {"type": "number"},
     "day": {"type": "string"}, "amount": {"type": "number"}, "bucket": {"type": "string"}, "note": {"type": "string"},
     "ref": {"type": "string"}, "expense_id": {"type": "integer"}, "settlement_id": {"type": "integer"}},
    _split, ("action",))
