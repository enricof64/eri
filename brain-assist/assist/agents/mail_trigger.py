# SPDX-License-Identifier: MPL-2.0
"""E-mail to an agent's OWN address as a trigger (SPEC §426): sender verification. Pure functions plus one entry.

A mail may wake an agent only when ALL of these hold; the first failure refuses it and says which, as a code
(never the text of the mail):

1. the mail trigger is on (`AGENT_MAIL_TRIGGER`, with the triggers flag), the hook is enabled, and the install says
   which `Authentication-Results` it trusts (`AGENT_MAIL_AUTHSERV_ID`; unset = fail closed: nothing is accepted);
2. the agent's own address is in `To` or `Cc`: a BCC-only delivery (a copy the sender hid, a list expansion) is ignored;
3. it is not automatic: `Auto-Submitted`, `X-Auto-Response-Suppress`, an empty `Return-Path`, lists and bulk, delivery
   reports, `noreply`-style senders, spam, and anything sent from one of OUR addresses or carrying the agent's own
   marker header (`X-ERI-Agent`), so a reply of the agent can never wake it again: loops stop here;
4. the sender is on the hook's allowlist: `me` (an address of the owner's own mailboxes), `my-domain` (the domain of
   the agent's address), `@domain` or one exact address; an empty list accepts nobody;
5. AND the sender is authenticated: the topmost `Authentication-Results` header, whose authserv-id is the configured
   one, says `dmarc=pass` aligned with the From domain, or `dkim=pass` with `header.d` aligned with it. The contract
   of the work order said «DKIM or allowlist»: an allowlist alone is a From line anyone can write, so here it is both.

Header trust, stated exactly. `himalaya` joins repeated headers into one string, so a sender's own forged
`Authentication-Results` rides along with the real one. Only the FIRST segment (the one the receiving server wrote at
the top; a server prepends its own) is read, and only if its authserv-id equals the configured one. A mis-split can
only lose a pass, never invent one. The body is data: it reaches the agent only through `untrusted.wrap_untrusted`.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .. import mail_rules

AUTHSERV_ENV = "AGENT_MAIL_AUTHSERV_ID"
DOMAIN_ENV = "AGENT_MAIL_DOMAIN"
LOCAL_ENV = "AGENT_MAIL_LOCAL"
ADDR_RX = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ALIAS_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,38}$")
BODY_CHARS = 1500
# a new «<authserv-id>;» starts here: a bare token (no `=`) followed by `;`, after whitespace
_SEG = re.compile(r"\s+(?=[A-Za-z0-9][A-Za-z0-9.-]*(?:\s+\d+)?\s*;)")


@dataclass
class Verdict:
    ok: bool
    reason: str = ""            # a code: bcc, automated, not_allowed, not_authenticated, no_authserv, ...


def authserv_id() -> str:
    return (os.getenv(AUTHSERV_ENV) or "").strip().lower()


def address_of(agent: Dict[str, Any]) -> str:
    """The agent's own address: `<local>+<alias>@<domain>` (the plus part is the agent's @alias). Refused with a
    precise error when the install has no domain or the agent has no alias."""
    from ..errors import ApiError
    domain = (os.getenv(DOMAIN_ENV) or "").strip().lower()
    local = (os.getenv(LOCAL_ENV) or "agent").strip().lower()
    alias = str(((agent.get("meta") or {}).get("alias")) or "").strip().lower()
    if not domain or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
        raise ApiError(422, "triggers.mail_domain", "the mail trigger needs AGENT_MAIL_DOMAIN to be set on the server")
    if not ALIAS_RX.match(alias):
        raise ApiError(422, "triggers.mail_alias", "the mail trigger needs the agent to have an @alias first")
    return f"{local}+{alias}@{domain}"


def addresses(value: str) -> List[str]:
    return [a.lower() for a in ADDR_RX.findall(value or "")]


def _domain(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower() if "@" in addr else ""


def _aligned(from_dom: str, d: str) -> bool:
    d = (d or "").strip().lower().rstrip(".")
    return bool(from_dom and d) and (from_dom == d or from_dom.endswith("." + d))


def trusted_results(headers: Dict[str, str]) -> Optional[List[Dict[str, str]]]:
    """The result items of the trusted `Authentication-Results` segment: `[{"method","result","props"...}]`, or None
    when there is none from our server."""
    want = authserv_id()
    raw = (headers.get("authentication-results") or "").strip()
    if not want or not raw:
        return None
    if mail_rules.ar_provenance_reason(headers):      # sender-supplied (below our Received) or a local mailbox login: treated as absent
        return None
    first = _SEG.split(raw, maxsplit=1)[0]
    parts = [x.strip() for x in first.split(";")]
    head = re.split(r"\s+", parts[0].lower())[0] if parts and parts[0] else ""
    if head != want:
        return None
    out: List[Dict[str, str]] = []
    for item in parts[1:]:
        m = re.match(r"([a-z0-9-]+)\s*=\s*([a-z]+)\b(.*)$", item, re.I | re.S)
        if not m:
            continue
        d = {"method": m.group(1).lower(), "result": m.group(2).lower()}
        for pm in re.finditer(r"([a-z0-9-]+\.[a-z0-9-]+)\s*=\s*([^\s;()]+)", m.group(3), re.I):
            d[pm.group(1).lower()] = pm.group(2).strip('"').lower()
        out.append(d)
    return out


def authenticated(headers: Dict[str, str], sender: str) -> bool:
    """DMARC pass aligned with the From domain, or DKIM pass whose signing domain is aligned with it. A DMARC
    `fail` refuses even when a DKIM line passes."""
    res = trusted_results(headers)
    if not res:
        return False
    fd = _domain(sender)
    if any(r["method"] == "dmarc" and r["result"] in ("fail", "temperror", "permerror") for r in res):
        return False
    for r in res:
        if r["method"] == "dmarc" and r["result"] == "pass" and _aligned(fd, r.get("header.from", fd)):
            return True
        if r["method"] == "dkim" and r["result"] == "pass" and _aligned(fd, r.get("header.d", "")):
            return True
    return False


def allowed(sender: str, allow: Sequence[str], me: Iterable[str], own_domain: str) -> bool:
    s = (sender or "").lower()
    mine = {m.lower() for m in me}
    for a in allow:
        a = a.strip().lower()
        if a == "me" and s in mine:
            return True
        if a == "my-domain" and own_domain and _domain(s) == own_domain:
            return True
        if a.startswith("@") and len(a) > 1 and (_domain(s) == a[1:] or _domain(s).endswith("." + a[1:])):
            return True
        if "@" in a and not a.startswith("@") and a == s:
            return True
    return False


def evaluate(headers: Dict[str, str], hook: Dict[str, Any], *, agent_address: str, me: Iterable[str] = (),
             own: Iterable[str] = ()) -> Verdict:
    """The decision, from headers alone. `own` = OUR addresses (the assistant's, the agent's): NOT the owner's
    personal ones, or every «only me» mail would be dropped as sent from one of our own mailboxes."""
    h = {k.lower(): v for k, v in headers.items()}
    if not hook.get("enabled"):
        return Verdict(False, "disabled")
    if not authserv_id():
        return Verdict(False, "no_authserv")
    addr = (agent_address or "").lower()
    if addr not in addresses(h.get("to", "")) + addresses(h.get("cc", "")):
        return Verdict(False, "bcc")             # not addressed to us in To/Cc: a hidden copy is ignored
    if h.get("x-eri-agent"):
        return Verdict(False, "loop")
    own_set = tuple(sorted({a.lower() for a in own} | {addr}))
    why = mail_rules.automated_reason(h, own_set)
    if why:
        return Verdict(False, "loop" if "nostra casella" in why or "Auto-Submitted" in why else "automated")
    sender = mail_rules.addr_of(h.get("from", ""))
    if "@" not in sender:
        return Verdict(False, "automated")
    if not allowed(sender, hook.get("allow") or [], me, _domain(addr)):
        return Verdict(False, "not_allowed")
    if not authenticated(h, sender):
        return Verdict(False, "not_authenticated")
    return Verdict(True)


def fields_of(headers: Dict[str, str], body: str) -> Dict[str, str]:
    """What reaches the prompt (as data): who, the subject and the first part of the text."""
    from . import triggers
    h = {k.lower(): v for k, v in headers.items()}
    return triggers.pick({"from": mail_rules.addr_of(h.get("from", "")), "subject": h.get("subject", ""),
                          "body": " ".join((body or "").split())[:BODY_CHARS]}, ["from", "subject", "body"])


def accept(hook: Dict[str, Any], headers: Dict[str, str], body: str, *, me: Iterable[str] = (),
           own: Iterable[str] = (), now: Optional[float] = None) -> Dict[str, Any]:
    """One mail the mail layer handed over for this hook: verified, then through the funnel like any trigger.
    `{"status": "refused", "reason": <code>}` when it is not accepted (the mail is untouched: peek, never read/marked).
    No poller calls this yet (the assistant mailbox has its own live auto-reply job): the day a dedicated account
    exists, it is one call per new message."""
    import time
    from ..proactive import agent_events
    from . import triggers
    now = time.time() if now is None else now
    if not triggers.mail_enabled() or hook.get("kind") != "mail":
        return {"status": "refused", "reason": "off"}
    from .. import mail_agent_ledger as ledger
    low = {k.lower(): x for k, x in headers.items()}
    mid = low.get("message-id", "") or f"{now}"
    dom = _domain(mail_rules.addr_of(low.get("from", "")))
    v = evaluate(headers, hook, agent_address=hook.get("address") or "", me=me, own=own)
    if not v.ok:
        triggers.count("mail_" + v.reason)
        out = {"status": "refused", "reason": v.reason}
        ledger.record_trigger(hook, mid, out, dom, now=now)         # the owner's timeline says what the trigger did with it (SPEC §941.5F)
        return out
    r = agent_events.fire(hook, fields_of(headers, body), now, dedupe=mid)
    r.pop("http", None)
    ledger.record_trigger(hook, mid, r, dom, now=now)
    return r
