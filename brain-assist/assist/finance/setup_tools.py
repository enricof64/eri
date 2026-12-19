# SPDX-License-Identifier: MPL-2.0
"""The Settings chat's two ERI Finance tools (SPEC §937 on SPEC §838's closed toolset): read the setup checklist, read a guide.

Both are READ-ONLY. The agent never receives, asks for or sets a key: provider credentials are HOST FILES the operator creates
(the same store the cron sync reads), so the checklist only says which names are present, missing or too open, and the guide is a
constant text that says what to create and where. The secure card is NOT used for them (it stores connector rows, which the cron
sync cannot read, so it would make a second credential store). Offered only in the Settings chat, once the finance screens are on.
"""
from __future__ import annotations

from typing import Any, Dict, List


STATUS_NAME = "setup_finance_status"
GUIDE_NAME = "setup_finance_guide"

STATUS_DESCRIPTION = (
    "Where ERI Finance setup stands, read-only: native mode, which bank providers are configured (and, for an administrator, which "
    "host files or variables are missing or too open, by NAME only), the person's linked banks with consent end and call budget, "
    "boundary and feed status. Counts and names, never a value, path or key. `probe`=true makes ONE call to the provider's bank list "
    "to prove it is reachable: use it only when asked. Then read setup_finance_guide for what to do about each gap.")
STATUS_PARAMETERS = {"type": "object", "properties": {
    "probe": {"type": "boolean", "description": "One call to the provider's list of banks (cached 10 minutes). Default false."},
    "provider": {"type": "string", "description": "Provider to probe, default the operator's."},
    "country": {"type": "string", "description": "Two-letter country for the probe, default FR."}}}

GUIDE_DESCRIPTION = (
    "A constant how-to for one part of the ERI Finance setup: topic = enable_banking | powens | link | budget | boundary | feed | "
    "source. Say the steps in your own words, one step at a time. It names files and variables only: you never need, ask for or see "
    "a key, and the person must never type one in the chat.")
TOPICS = ("enable_banking", "powens", "link", "budget", "boundary", "feed", "source")
GUIDE_PARAMETERS = {"type": "object", "properties": {"topic": {"type": "string", "enum": list(TOPICS)}}, "required": ["topic"]}

NEVER = ("Never type a key, a secret or a token in the chat, and do not tell me one: you create the file on the host yourself and "
         "I only check that it is there, readable and not open to other users.")

GUIDE: Dict[str, str] = {
    "enable_banking": (
        "Enable Banking: 1) in the provider's developer console create ONE application for ERI Finance (if an existing workflow "
        "already uses one, reuse THAT application: a second one cannot adopt its sessions). 2) Generate the application's RSA key on "
        "the host (for example with openssl), keep it as a file readable only by the service user (mode 600), mounted read-only into "
        "the finance service. 3) Set FINANCE_EB_KEY_FILE to the file and FINANCE_EB_APP_ID (or FINANCE_EB_APP_ID_FILE) to the "
        "application id. 4) Register the return page you configured in FINANCE_LINK_REDIRECT_URL as the application's redirect URL, "
        "exactly. 5) Restart the finance service, then run setup_finance_status: the provider must read configured. " + NEVER),
    "powens": (
        "Powens: 1) create an application at the provider and note its domain. 2) Set FINANCE_POWENS_DOMAIN, FINANCE_POWENS_CLIENT_ID "
        "and FINANCE_POWENS_CLIENT_SECRET (each also accepts a _FILE variant pointing to a file with mode 600). 3) Set "
        "FINANCE_POWENS_TOKEN_FILE to a path the service can create and write (mode 600): the connection tokens live there, so put "
        "it in the backup set. 4) Register FINANCE_LINK_REDIRECT_URL as the redirect URL. 5) Restart the finance service and run "
        "setup_finance_status. Powens has not run against a real bank here yet: the first link is the first real test. One provider "
        "per account during the pilot. " + NEVER),
    "link": (
        "Linking a bank: the Finance agent in a normal chat starts it (a phone approval card), the bank's own page asks the person for "
        "consent (ERI never sees bank credentials), and a second card finishes it. If the bank was already connected by another "
        "workflow with the SAME provider application, adopt that session instead of consenting again: a new consent can expire the "
        "live one on banks that allow a single session. Ask the Finance agent. Check consent end and call budget with "
        "setup_finance_status afterwards."),
    "budget": (
        "Call budget: banks allow only a few background fetches per account and day (some only one), and a refused call can lock the "
        "other consumer out. Each connection has a policy (calls per day, allowed endpoints, calls reserved for an existing workflow, "
        "a block of several hours after a refusal). The status shows allowance, reservation and any block. While a workflow still "
        "fetches the same account, keep ERI's allowance at 0 or at the measured spare calls, and change it only with the operator. "
        "A dry run of the sync prints the planned calls and makes none."),
    "boundary": (
        "History boundary: movements before a date come from the old workflow's table (imported once), movements from that date on "
        "come from the bank feed, so nothing is counted twice. It is recorded per account in the file named by "
        "FINANCE_HISTORY_BOUNDARIES_FILE (set once, never moved). The status shows whether the file is set and how many accounts "
        "have a boundary. The import itself and its parity report are an operator command on the host (see the cutover runbook)."),
    "feed": (
        "Feed to the portfolio app: with FINANCE_LEGACY_FEED on, native bank movements keep the wrapper's views alive once the old "
        "workflow is off; writing activities into the portfolio app is a second flag (FINANCE_LEGACY_FEED_WF_PUSH) and needs each "
        "person's explicit opt-in. The status shows both flags and whether the person opted in. Opting in or out is done by the operator."),
    "source": (
        "Choosing the source: ERI Finance reads either the portfolio app (wrapper) or ERI's own system (native), per person. The person "
        "switches in the Finance screen of the app (a phone approval card). Nothing is copied or deleted, the other source keeps its "
        "data, and the same card switches back. Native needs at least one native account first (link, adopt or add one). You cannot "
        "switch it for them: tell them where."),
}


def _line(d: Dict[str, Any]) -> str:
    return "; ".join(f"{k}={v}" for k, v in d.items() if v not in (None, ""))


def render(d: Dict[str, Any], admin: bool, flags: Dict[str, bool]) -> str:
    """The checklist as short lines. Everything printed is a key of the finance service's answer or a flag name: no value."""
    out: List[str] = []
    src = d.get("source") or {}
    out.append(f"Native mode: on. Store reachable: {d.get('store_reachable')}. Source for this person: {src.get('current')} "
               f"(wrapper linked: {src.get('wrapper_linked')}).")
    a = d.get("accounts") or {}
    out.append(f"Accounts: {a.get('total', 0)} ({a.get('linked', 0)} from a bank feed, {a.get('manual', 0)} manual).")
    for p in d.get("providers") or []:
        row = f"Provider {p.get('id')}: {'configured' if p.get('configured') else 'NOT configured'}{', default' if p.get('default') else ''}"
        bad = [f"{c['name']} {c['state']}" for c in p.get("checks") or [] if c.get("state") != "ok"]
        if admin and bad:
            row += "; to fix: " + ", ".join(bad)
        out.append(row + ".")
    out.append(f"Return page set: {(d.get('link') or {}).get('redirect_url_set')}.")
    for c in d.get("connections") or []:
        b = c.get("budget")
        out.append(f"Connection {c.get('provider')}: state {c.get('state')}, {c.get('accounts')} account(s), consent ends "
                   f"{c.get('consent_ends')} ({c.get('consent_days_left')} days left)"
                   + (f"; budget {_line({k: b.get(k) for k in ('allowance_per_account_day', 'one_fetch_per_day', 'external_consumer', 'external_reserved_per_day', 'blocked_until')})}" if b
                      else "; budget unavailable") + ".")
    f = d.get("feed")
    if f:
        out.append("Feed to the wrapper: " + _line({k: f.get(k) for k in ("enabled", "wealthfolio_push", "opted_in", "aliased_accounts")}) + ".")
    if admin:
        if d.get("boundary"):
            out.append("History boundary: " + _line(d["boundary"]) + ".")
        if d.get("raw_ledger"):
            out.append("Raw ledger: " + _line(d["raw_ledger"]) + ".")
        if d.get("database"):
            out.append("Database credentials set: " + str(d["database"].get("dsn_configured")) + ".")
        out.append("ERI side: " + _line({k: v for k, v in flags.items()}) + ".")
    elif not admin:
        out.append("Host-level details are shown to an administrator only.")
    if d.get("probe"):
        out.append("Probe: " + _line(d["probe"]) + ".")
    return "\n".join(out)


async def _status(ctx: Any, args: Dict[str, Any]) -> str:
    from ..tool_core import report
    from .. import authz, secret_card
    from . import view as finance_view, writes as finance_writes
    from ..errors import ApiError
    if not secret_card.enabled() or not finance_view.enabled():
        return "Not available."
    try:
        person = secret_card.require_person(ctx.principal)
    except ApiError:
        report(source="finance_setup", err="person")
        return "Not available here: setup needs the person's own session."
    admin = authz.is_admin_user(person)
    params: Dict[str, str] = {"detail": "1" if admin else "0"}
    if args.get("probe"):
        params["probe"] = "1"
        if str(args.get("provider") or "").strip():
            params["provider"] = str(args["provider"]).strip().lower()[:40]
        if str(args.get("country") or "").strip():
            params["country"] = str(args["country"]).strip().upper()[:2]
    try:
        d = await finance_view._call(ctx.principal, "native/setup", params)
    except ApiError as e:
        report(source="finance_setup", err="finance")
        return f"The finance service could not answer ({getattr(e, 'code', 'error')}): native mode may be off, or the service is not reachable."
    report(source="finance_setup", results=1)
    return render(d, admin, {"screens": True, "writes": finance_writes.enabled()})


async def _guide(ctx: Any, args: Dict[str, Any]) -> str:
    from ..tool_core import report
    from .. import secret_card
    if not secret_card.enabled():
        return "Not available."
    t = str(args.get("topic") or "").strip().lower()
    report(source="finance_setup", results=1)
    return GUIDE.get(t) or ("Unknown topic. Topics: " + ", ".join(TOPICS) + ".")
