# SPDX-License-Identifier: MPL-2.0
"""`ticket_report`: any agent opens a ticket for the coding side (SPEC §872).

An agent that hits a hole in its own tools (a tool that fails, a data source that is not covered, a
missing capability) says so where the code is worked on instead of telling the person to remember it.
The ticket lands in the project named by `AGENT_TICKET_PROJECT` (default «eri») of the work-space
ticket store (eri-brain-api ``/v1/internal/spaces/<space>/projects/<project>/tickets``, SPEC §59), created
AS the person speaking with ``via=eri:<agent id>`` (``eri`` for plain ERI): the person's own
membership and project rights decide, exactly as for ``ticket_create``.

What makes it safe to hand to every agent (it is a baseline tool, SPEC §868):
- It only ever CREATES a ticket. No assignee is set, so no hand-off wakes anybody: nothing starts.
- At most ``AGENT_TICKETS_PER_DAY`` (5) tickets per agent and person in 24 hours; the same title
  again within ``AGENT_TICKETS_DEDUPE_DAYS`` (7) days is not created, the model is told the key.
- A secret or credential-looking text (token, key, IBAN, card number) is REFUSED, never stored;
  e-mail addresses and phone numbers are masked.
- The ticket carries labels naming the agent and the channel, so the board shows who asked.
- Off unless `AGENT_TICKET_REPORT=1` (the tool block of every chat grows by one tool when it is turned on).
- Never in a closed channel profile, a channel token or a non-owner role (the baseline's rules).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from .. import datadir
from ..speaker import speaker_name
from ..tool_core import ServerTool, ToolContext, register, report
from . import client
from .client import TicketError

log = logging.getLogger("brain-assist.ticket-report")

NAME = "ticket_report"
STORE_FILE = "agent_tickets.sqlite"
TITLE_MAX = 120
BODY_MAX = 4000
AREA_MAX = 40
SEVERITY = {"low": "low", "normal": "medium", "high": "high"}
_AREA_RE = re.compile(r"[^a-z0-9_-]+")

SECRET_REFUSAL = ("Refused: the text contains a secret or credential-looking string (token, key, IBAN, card "
                  "number), and nothing was sent. Describe the problem without the value and call again.")

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d ().-]{8,}\d(?![\w.])")


def enabled() -> bool:
    """`AGENT_TICKET_REPORT`: off by default. On, `ticket_report` is offered (plain ERI and agents alike) and the
    personal tool block grows by this one tool, once. Off, the block is byte for byte what it was."""
    return os.getenv("AGENT_TICKET_REPORT", "").strip().lower() in ("1", "true", "yes", "on")


def per_day() -> int:
    """`AGENT_TICKETS_PER_DAY`: tickets one agent may open for one person in 24 h (0 = tool off)."""
    try:
        return max(0, int(os.getenv("AGENT_TICKETS_PER_DAY", "5")))
    except ValueError:
        return 5


def dedupe_days() -> int:
    """`AGENT_TICKETS_DEDUPE_DAYS`: the same title is not opened twice inside this window."""
    try:
        return max(0, int(os.getenv("AGENT_TICKETS_DEDUPE_DAYS", "7")))
    except ValueError:
        return 7


def project_ref() -> str:
    """`AGENT_TICKET_PROJECT`: key, slug or name of the project that receives the tickets."""
    return (os.getenv("AGENT_TICKET_PROJECT") or "eri").strip()


def offered(p: Any) -> bool:
    """A person's own profile in the personal space only: never the shared/secretary profiles, a channel token
    or a work-space turn (those have their own ticket tools, SPEC §59)."""
    uid = getattr(p, "user_id", "") or ""
    if not enabled() or getattr(p, "space", None) is not None:
        return False
    if uid in ("", "family", "secretary") or str(getattr(p, "token_name", "") or "").startswith("channel:"):
        return False
    return per_day() > 0


def offer(names: List[str], p: Any) -> List[str]:
    """`names` with `ticket_report` at the tail for a person's own open profile (plain ERI and agents alike, so the
    tool block stays the same with and without an agent, SPEC §17.3)."""
    return names if NAME in names or not offered(p) else names + [NAME]


# ── the small ledger (rate limit + dedupe) ───────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS agent_tickets (
  person TEXT NOT NULL, agent TEXT NOT NULL, title_key TEXT NOT NULL, ticket_key TEXT NOT NULL,
  created REAL NOT NULL)"""


def _store() -> str:
    return os.getenv("AGENT_TICKETS_STORE") or os.path.join(datadir.data_dir(), STORE_FILE)


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.execute(_SCHEMA)
    c.execute("CREATE INDEX IF NOT EXISTS agent_tickets_p ON agent_tickets(person, created)")
    return c


def _exec(sql: str, args: tuple = ()) -> List[tuple]:
    c = _db()
    try:
        with c:
            return c.execute(sql, args).fetchall()
    finally:
        c.close()


def title_key(title: str) -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return hashlib.sha256(re.sub(r"[^0-9a-z]+", " ", t).strip().encode()).hexdigest()[:24]


def _recent(person: str, agent: str, now: float) -> int:
    return int(_exec("SELECT COUNT(*) FROM agent_tickets WHERE person=? AND agent=? AND created>?",
                     (person, agent, now - 86400))[0][0])


def _same_title(person: str, tkey: str, now: float) -> Optional[str]:
    days = dedupe_days()
    if days <= 0:
        return None
    rows = _exec("SELECT ticket_key FROM agent_tickets WHERE person=? AND title_key=? AND created>? "
                 "ORDER BY created DESC LIMIT 1", (person, tkey, now - days * 86400))
    return rows[0][0] if rows else None


def _remember(person: str, agent: str, tkey: str, key: str, now: float) -> None:
    _exec("INSERT INTO agent_tickets (person, agent, title_key, ticket_key, created) VALUES (?,?,?,?,?)",
          (person, agent, tkey, key, now))
    _exec("DELETE FROM agent_tickets WHERE created<?", (now - 40 * 86400,))


# ── cleaning ─────────────────────────────────────────────────────────────────

_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _iban_ok(raw: str) -> bool:
    """A real IBAN (ISO 13616 check digits). An ISIN, a bond or fund code only LOOKS like one: that is the stuff
    an agent has to be able to write in a ticket."""
    s = re.sub(r"\s+", "", raw)
    if not 15 <= len(s) <= 34:
        return False
    n = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    return int(n) % 97 == 1


def _luhn_ok(raw: str) -> bool:
    d = [int(c) for c in raw if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    tot = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x = x * 2 - 9 if x * 2 > 9 else x * 2
        tot += x
    return tot % 10 == 0


def has_secret(text: str) -> bool:
    """A credential, a real IBAN or a card number. The agent's usual redactor also flags ISINs as IBANs, so the
    token patterns are reused and those two shapes are checked with their own check digits."""
    from ..agents import notes
    from ..code import cli_sync
    if any(rx.search(text) for rx in cli_sync._SECRET_RES):
        return True
    if any(_iban_ok(m.group(0)) for m in _IBAN.finditer(text)):
        return True
    if any(_luhn_ok(m.group(0)) for m in _CARD.finditer(text)):
        return True
    stripped = _IBAN.sub(" ", _CARD.sub(" ", text))
    return notes.redact(stripped)[1] > 0


def mask_personal(text: str) -> str:
    return _PHONE.sub("[phone]", _EMAIL.sub("[email]", text))


def _label(v: str) -> str:
    return _AREA_RE.sub("-", v.strip().lower()).strip("-")[:AREA_MAX]


def _channel(ctx: ToolContext) -> str:
    ch = ctx.channel or {}
    raw = str(ch.get("channel") or ch.get("kind") or "") or str(getattr(ctx.principal, "token_name", "") or "chat")
    return _label(raw.split(":")[0]) or "chat"


async def _target(ctx: ToolContext) -> Tuple[Optional[Dict[str, Any]], str]:
    """(the project, "") or (None, why): the one project named by `AGENT_TICKET_PROJECT` the person reaches."""
    from ..tools import code_task
    try:
        cands = await code_task.candidates(ctx.principal)
    except Exception as e:                                       # noqa: BLE001 - a lookup must not break the turn
        log.info("ticket_report: project lookup failed (%s)", type(e).__name__)
        return None, "The ticket store cannot be reached right now."
    hit = code_task.match(cands, project_ref())
    if not hit:
        return None, "No ticket project for the coding side is set up for this person."
    return hit[0], ""


async def _handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from . import tools as work_tools
    from .handoff import via_of
    if not offered(ctx.principal):
        return "Tool not available here."
    title = " ".join(str(args.get("title") or "").split())[:TITLE_MAX]
    desc = str(args.get("description") or "").strip()
    if not title or not desc:
        return "title and description are required: say what failed, what you tried and the exact error."
    if has_secret(title) or has_secret(desc):
        report(source="mem0:tickets", err="ticket_report.secret")
        return SECRET_REFUSAL
    sev = str(args.get("severity") or "normal").strip().lower()
    if sev not in SEVERITY:
        return "severity: low, normal or high."
    person, agent = ctx.principal.user_id, (ctx.agent_id or "eri")
    now = time.time()
    tkey = title_key(title)
    if (old := _same_title(person, tkey, now)):
        report(source="mem0:tickets", results=0)
        return (f"Already reported as {old} in the last {dedupe_days()} days: not opened again. "
                "Do not retry; the person can add details on that ticket.")
    if _recent(person, agent, now) >= per_day():
        report(source="mem0:tickets", err="ticket_report.limit")
        return (f"Limit reached: {per_day()} tickets per day for this agent. Tell the person what is wrong "
                "in the chat instead.")
    project, why = await _target(ctx)
    if project is None:
        report(source="mem0:tickets", err="ticket_report.no_project")
        return why
    who = ctx.agent_name or "ERI"
    labels = ["agent-report", "agent:" + (_label(who) or "eri"), "channel:" + _channel(ctx)]
    area = _label(str(args.get("area") or ""))
    if area:
        labels.append("area:" + area)
    body = (mask_personal(desc)[:BODY_MAX] + f"\n\n— Opened by the agent «{who}» through {speaker_name()} "
            f"({_channel(ctx)}), severity {sev}. Nothing was started on it.")
    payload = {"title": mask_personal(title), "body": body, "type": "bug", "priority": SEVERITY[sev],
               "labels": labels}
    try:
        t = await client.call("POST", client.space_path(project["space_id"], "projects", project["id"], "tickets"),
                              as_user=person, via=via_of(ctx.agent_id) if ctx.agent_id else "eri",
                              json=payload, headers={"Idempotency-Key": "eri-rep-" + tkey + "-" + person[:20]})
    except TicketError as e:
        report(source="mem0:tickets", err="ticket_report.failed")
        return work_tools._err_text(e)
    key = str((t or {}).get("key") or "")
    _remember(person, agent, tkey, key, now)
    report(source="mem0:tickets", results=1)
    return f"Ticket {key} opened: «{title}». Nothing was started on it; the person will see it on the board."


register(ServerTool(
    NAME,
    "Open a ticket for the coding side when something in your own tools fails or is missing and you cannot "
    "fix it yourself (a tool error, a data source that does not cover what the person needs, a missing "
    "capability). description: what failed, what you tried, the EXACT error text; never a password, key or "
    "token. severity: low, normal (default) or high. area: optional short topic (e.g. wealthfolio). It only "
    "creates the ticket: nothing starts. A few per day at most; the same title is not opened twice. Tell the "
    "person you opened it.",
    {"type": "object", "properties": {
        "title": {"type": "string", "description": "one line, what is wrong"},
        "description": {"type": "string", "description": "what failed, what you tried, exact error"},
        "area": {"type": "string"},
        "severity": {"type": "string", "enum": list(SEVERITY)}},
     "required": ["title", "description"]},
    _handle, source="mem0:tickets", allow=offered, idempotency="key", idem_fields=("title",),
    ability="open a ticket for the coding side"))
