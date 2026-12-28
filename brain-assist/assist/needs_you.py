# SPDX-License-Identifier: MPL-2.0
"""«Needs you» («Serve a te», SPEC §421): ONE card per person with what is waiting for
that person, computed on every read from signals that already exist.

A VIEW, not a store: nothing is saved, nothing is posted into a conversation, a re-read
is always the current state and an item leaves when its source is resolved. The card is
scoped to the caller: a person never sees another person's items, and never an
owner/admin one (server approvals, connectors she cannot manage).

Every source is read on its own (`_safe`, 1.5 s each): a source that fails is reported in
`degraded`, never as «nothing waiting» and never by dropping the others. Titles are built
from labels the person already saw in the source, whitespace-collapsed, clipped and
stripped of anything that looks like a credential.

All of it is behind `NEEDS_YOU_ENABLED` (default off), read at call time.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .lang import default_lang
from .speaker import speaker_name
from . import instance as _inst

log = logging.getLogger("assist.needs_you")

KINDS = ("approval", "ask", "agent_proposal", "failed_run", "connector", "draft", "digest", "proposed_done",
         "crew_gate", "code_waiting", "bank_consent")
# What the person decides first: a question blocking something, then breakage, then the rest.
_ORDER = {k: i for i, k in enumerate(("approval", "ask", "crew_gate", "code_waiting", "failed_run", "bank_consent",
                                      "connector", "agent_proposal", "proposed_done", "draft", "digest"))}
PREFIX = {"approval": "ap", "ask": "ak", "agent_proposal": "pr", "failed_run": "fr", "connector": "cn",
          "draft": "dr", "digest": "dg", "proposed_done": "pd", "crew_gate": "cg", "code_waiting": "cw",
          "bank_consent": "bk"}
# crew gates and Code sessions already notify when they start waiting (the crew runner, the Code approvals), so
# they are listed but never pushed again from here.
PUSH_KINDS = ("approval", "failed_run", "connector", "bank_consent")
SOURCE_BUDGET_S = 1.5
HARD_MAX = 12
DAY = 86400.0
PUSH_REPEAT_S = DAY                         # the same item never pushes twice within a day (a flapping source)

TEXTS: Dict[str, Dict[str, str]] = {
    "approval": {"it": "{text}", "en": "{text}", "fr": "{text}"},
    "ask": {"it": "{who} aspetta la tua risposta in «{conv}» da {ago}: {text}",
            "en": "{who} has been waiting for your answer in «{conv}» for {ago}: {text}",
            "fr": "{who} attend votre réponse dans «{conv}» depuis {ago} : {text}"},
    "agent_proposal": {"it": "{agent} chiede: {text}", "en": "{agent} asks: {text}",
                       "fr": "{agent} demande : {text}"},
    "failed_run": {"it": "Attività non riuscita: {text}", "en": "Scheduled task failed: {text}",
                   "fr": "Tâche planifiée en échec : {text}"},
    "connector_auth": {"it": "«{text}» va ricollegato", "en": "«{text}» needs to be reconnected",
                       "fr": "«{text}» doit être reconnecté"},
    "connector_blocked": {"it": "«{text}» è bloccato: controlla l'indirizzo o i permessi",
                          "en": "«{text}» is blocked: check its address or permissions",
                          "fr": "«{text}» est bloqué : vérifiez son adresse ou ses autorisations"},
    "draft": {"it": "Bozza in attesa: {text}", "en": "Draft waiting: {text}",
              "fr": "Brouillon en attente : {text}"},
    "digest_one": {"it": "1 cosa da sapere dal riepilogo di oggi", "en": "1 thing to know from today's digest",
                   "fr": "1 chose à savoir du résumé du jour"},
    "digest_many": {"it": "{n} cose da sapere dal riepilogo di oggi",
                    "en": "{n} things to know from today's digest",
                    "fr": "{n} choses à savoir du résumé du jour"},
    "crew_gate": {"it": "{crew}: {slot} aspetta la tua revisione", "en": "{crew}: {slot} is waiting for your review",
                  "fr": "{crew} : {slot} attend votre relecture"},
    "code_waiting": {"it": "Sessione di codice in attesa della tua approvazione: {text}",
                     "en": "Code session waiting for your approval: {text}",
                     "fr": "Session de code en attente de votre approbation : {text}"},
    "bank_expiring": {"it": "Il consenso di «{text}» sta per scadere", "en": "The consent for «{text}» is about to expire",
                      "fr": "Le consentement pour «{text}» va expirer"},
    "bank_expired": {"it": "Il consenso di «{text}» è scaduto: ricollega la banca",
                     "en": "The consent for «{text}» has expired: link the bank again",
                     "fr": "Le consentement pour «{text}» a expiré : reliez à nouveau la banque"},
    "integration_reauth": {"it": "«{text}» va ricollegato", "en": "«{text}» needs to be reconnected",
                           "fr": "«{text}» doit être reconnecté"},
    "integration_sync": {"it": "«{text}» non si aggiorna: controlla il collegamento",
                         "en": "«{text}» is not updating: check the connection",
                         "fr": "«{text}» ne se met pas à jour : vérifiez la connexion"},
    "proposed_done": {"it": "Da verificare: {text}", "en": "To check: {text}", "fr": "À vérifier : {text}"},
}


def lang(want: Optional[str] = None) -> str:
    v = (want or default_lang()).strip().lower()[:2]
    return v if v in ("it", "en", "fr") else "en"


def t(key: str, lg: str, **kw: Any) -> str:
    return (TEXTS[key].get(lg) or TEXTS[key]["en"]).format(**kw)


# ── flags, read at call time ────────────────────────────────────────────────

def _flag(name: str) -> bool:
    return _inst.getenv(name, "0").strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    return _flag("NEEDS_YOU_ENABLED")


def brief_enabled() -> bool:
    return enabled() and _flag("NEEDS_YOU_BRIEF")


def push_enabled() -> bool:
    return enabled() and _flag("NEEDS_YOU_PUSH")


def max_items() -> int:
    """`NEEDS_YOU_MAX_ITEMS` can only LOWER the cap of 12."""
    try:
        n = int(os.getenv("NEEDS_YOU_MAX_ITEMS", "") or HARD_MAX)
    except ValueError:
        return HARD_MAX
    return max(1, min(HARD_MAX, n))


# ── titles ──────────────────────────────────────────────────────────────────

_SECRET = re.compile(r"(?i)(bearer\s+\S+|\bsk-[A-Za-z0-9_-]{8,}|\b[A-Fa-f0-9]{32,}\b|\b[A-Za-z0-9+/_-]{40,}={0,2}"
                     r"|\b(?:password|token|secret|apikey|api_key)\s*[=:]\s*\S+"
                     r"|\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b)")


def clean(text: Any, limit: int = 120) -> str:
    """A label as a title: one line, no credential-looking strings, clipped."""
    s = _SECRET.sub("«…»", " ".join(str(text or "").split()))
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _item(kind: str, src_id: str, title: str, since: float, target: str, *, severity: str = "normal",
          action_id: Optional[str] = None) -> Dict[str, Any]:
    return {"id": f"{PREFIX[kind]}:{src_id}", "kind": kind, "title": title, "since": int(since or 0),
            "action": {"type": "open", "target": target, "id": action_id if action_id is not None else src_id},
            "severity": severity}


# ── who is asking ───────────────────────────────────────────────────────────

class Scope:
    """The caller as the collectors need them: the person, the work space (None = personal), and
    whether this is a job reading for the person (the morning brief) rather than the person's own token."""

    def __init__(self, p: Any, lg: str, now: float, job: bool = False):
        from . import spaces
        self.p = p
        self.lang = lg
        self.now = now
        self.job = job
        self.person = spaces.person(p)
        self.space = spaces.space_id(p)

    @property
    def owner(self) -> str:
        return self.p.user_id


# ── collectors (sync, each in its own thread and budget) ────────────────────

def _approvals(sc: Scope) -> List[Dict[str, Any]]:
    from . import approvals as ap
    from . import authz
    if not ap.available():
        return []
    p = sc.p
    if not sc.job:
        pp = ap._as_person(p)
        if not (ap.can_approve(pp) or ap.web_approver(pp) or (ap.EXECUTORS and ap.is_approver_token(pp))):
            return []                       # this token cannot see approvals at all: the signal is absent
    ap.expire_old(sc.now)
    conv_of: Dict[str, str] = {}
    where, args = ap._mine_sql(p)
    rows = ap._rows(f"SELECT * FROM approvals WHERE {where} AND status='pending' ORDER BY created DESC LIMIT 50", args)
    out = []
    for r in rows:
        kind = r.get("kind") or "ops"
        if sc.job:                          # the brief: the same people as the cards, without a token to prove it
            if kind == "credential" or (kind == "ops" and not authz.is_owner(sc.person, "OPS_OWNERS")):
                continue
        elif not ap.viewer_can_approve(r, p):
            continue
        out.append(_item("approval", r["id"], t("approval", sc.lang, text=clean(ap._text(r))), r["created"],
                         "approvals"))
        conv_of[r["id"]] = str(r.get("conversation_id") or "")[:64]
    _point_at_conversations(sc, out, conv_of)
    return out


def _point_at_conversations(sc: Scope, items: List[Dict[str, Any]], conv_of: Dict[str, str]) -> None:
    """An approval raised inside a chat is decided in that chat (the in-chat approval card): the item opens
    that conversation (`action` conversation + its id) instead of the web-only `approvals` page, which a phone
    without a web address cannot open. Only a conversation the caller can SEE (same visibility as the chat list,
    archived ones included: the approval is still waiting there) is named: anything else keeps `approvals`,
    so the card never points a person at a chat that is not hers."""
    want = sorted({c for c in conv_of.values() if c})
    if not want or sc.space is not None:    # a work space keeps its own routing (visibility clause not applied here)
        return
    try:
        from .history import service as history
        visible = {c["id"] for c in history.store().list_conversations(sc.person, archived=None, ids=want,
                                                                       limit=len(want))}
    except Exception:  # noqa: BLE001 - a failed lookup keeps the old, safe target
        log.warning("needs-you: approval conversations not resolved", exc_info=True)
        return
    for it in items:
        cid = conv_of.get(it["id"][len(PREFIX["approval"]) + 1:], "")
        if cid and cid in visible:
            it["action"] = {"type": "open", "target": "conversation", "id": cid}


def ask_grace_s() -> float:
    """`NEEDS_YOU_ASK_GRACE_S` (default 900, min 0): a question younger than this is still on the person's
    screen as a live card, so it is not «waiting» yet."""
    try:
        return max(0.0, float(os.getenv("NEEDS_YOU_ASK_GRACE_S", "") or 900))
    except ValueError:
        return 900.0


def ask_window_days() -> float:
    """`NEEDS_YOU_ASK_DAYS` (default 7, 1..30): how far back a question is still worth asking about."""
    try:
        return max(1.0, min(30.0, float(os.getenv("NEEDS_YOU_ASK_DAYS", "") or 7)))
    except ValueError:
        return 7.0


def _ago(secs: float, lg: str) -> str:
    m = max(1, int(secs // 60))
    if m < 60:
        n, u = m, "min"
    elif m < 60 * 48:
        n, u = m // 60, "h"
    else:
        n, u = m // 1440, "d"
    return f"{n} {u}" if u != "d" else f"{n} " + {"it": "giorni", "fr": "jours"}.get(lg, "days")


def _ask(sc: Scope) -> List[Dict[str, Any]]:
    """Question cards (`ask_user`) still unanswered after `ask_grace_s()`: the person's conversations whose
    CURRENT branch ENDS on an assistant message carrying `ask` (the rule the clients use to show the card as
    answerable), asked within `ask_window_days()`. One indexed read (`unanswered_asks`), not a scan of the
    newest conversations. One item per conversation (stable id `ak:<conversation>`): it leaves the moment the
    person answers, because the branch then ends on her message. Personal space only."""
    if sc.space is not None:
        return []
    from .history import service as history
    st = history.store()
    found = st.unanswered_asks(sc.person, sc.now - ask_window_days() * DAY, sc.now - ask_grace_s())
    if not found:
        return []
    # the same visibility as the chat list (not archived, not another member's secretary chat)
    visible = {c["id"] for c in st.list_conversations(sc.person, archived=False, ids=[f["conversation_id"]
                                                                                       for f in found], limit=len(found))}
    out = []
    for f in found:
        if f["conversation_id"] not in visible:
            continue
        ask = f.get("ask")
        qs = (ask.get("questions") if isinstance(ask, dict) else ask) or []
        q = qs[0] if qs and isinstance(qs[0], dict) else {}
        text = q.get("question") or q.get("title") or ""
        out.append(_item("ask", f["conversation_id"],
                         t("ask", sc.lang, who=speaker_name(sc.person), text=clean(text, 90) or "…", conv=clean(f["title"], 40) or "…",
                           ago=_ago(sc.now - f["asked_at"], sc.lang)),
                         f["asked_at"], "conversation"))
    return out


def _proposals(sc: Scope) -> List[Dict[str, Any]]:
    from .agents import service as agent_service
    st = agent_service.store()
    rows = [r for r in st.proposals(owner=sc.owner, status="pending", limit=100)
            if (r.get("space_id") or None) == sc.space and (sc.space is None or r.get("person") == sc.person)]
    if not rows:
        return []
    names = {a["id"]: a["name"] for a in st.list([sc.owner], include_public=False, archived=None, space_id="*")}
    return [_item("agent_proposal", r["id"],
                  t("agent_proposal", sc.lang, agent=clean(names.get(r["agent_id"], "agent"), 40),
                    text=clean(r.get("label") or r.get("tool"))), r["created"], "agent_proposals")
            for r in rows]


def _failed_runs(sc: Scope) -> List[Dict[str, Any]]:
    """A schedule whose LAST run failed or was interrupted in the last 24 h: it leaves when the next run
    succeeds, when the person disables it, or after the day."""
    from .schedules import store
    cond = "owner=? AND enabled=1 AND last_status IN ('failed','interrupted') AND last_run_at>?"
    args: List[Any] = [sc.owner, sc.now - DAY]
    if sc.space is None:
        cond += " AND space_id IS NULL"
    else:
        cond += " AND space_id=? AND run_as=?"
        args += [sc.space, sc.person]
    rows = store.rows(f"SELECT * FROM schedules WHERE {cond} ORDER BY last_run_at DESC LIMIT 30", tuple(args))
    return [_item("failed_run", r["id"], t("failed_run", sc.lang, text=clean(r["name"], 80)), r["last_run_at"],
                  "schedule", severity="warning") for r in rows]


_AUTH_ERR = re.compile(r"(?i)(401|403|unauthori[sz]ed|forbidden|mcp\.secret|mcp_oauth\.|needs_reauth)")


def _connectors(sc: Scope) -> List[Dict[str, Any]]:
    """`mcp.blocked` and authentication failures of the connectors this person MANAGES. Read from
    `mcp_servers.last_error` (written by `registry.refresh` and `call_tool`) and the OAuth row; a
    per-person connection (`userconn`) deliberately never writes there, so it is not covered."""
    from .mcp_client import store
    from .mcp_client.routes import can_manage
    if not can_manage(sc.p):
        return []
    out = []
    for s in store.for_owners([sc.owner], sc.space):
        if not s.get("enabled"):
            continue
        err = str(s.get("last_error") or "")
        oauth = store.oauth_get(s["id"]) if s.get("auth_type") == "oauth" else None
        if oauth and oauth.get("status") == "needs_reauth":
            err = err or "mcp_oauth.needs_reauth"
        if err.startswith("mcp.blocked"):
            key = "connector_blocked"
        elif err and _AUTH_ERR.search(err):
            key = "connector_auth"
        else:
            continue
        out.append(_item("connector", s["id"], t(key, sc.lang, text=clean(s["name"], 60)),
                         s.get("updated_at") or sc.now, "connector", severity="warning"))
    return out


def _crew_gates(sc: Scope) -> List[Dict[str, Any]]:
    """Crew runs paused on a human gate (SPEC §854.11) that this person may see: the run's own owner, in the same
    space (`bgtasks.visible_to`, the rule of the gate route). The wait lives in memory, so the item leaves the moment
    the gate is answered, times out or the server restarts. Id `cg:<run>:<member>`."""
    from . import bgtasks
    from .crews import enabled as crews_on, gate
    if not crews_on():
        return []
    out = []
    for tid, info in gate.open_all():
        r = bgtasks.get(tid)
        if not bgtasks.visible_to(r, sc.p) or r.get("origin") != bgtasks.ORIGIN_CREW:
            continue
        slot = str(info.get("slot") or "")
        out.append(_item("crew_gate", f"{tid}:{slot}",
                         t("crew_gate", sc.lang, crew=clean(info.get("crew_name") or "crew", 40), slot=clean(slot, 40) or "…"),
                         info.get("since") or sc.now, "crew_run", action_id=tid))
    return out


def _code_waiting(sc: Scope) -> List[Dict[str, Any]]:
    """ERI Code sessions parked on an approval, among the ones this person sees (`session_store.sees`, the rule of
    the Code list). The item opens the session's chat when it has one."""
    from .code import session_store
    from .code.access import cfg
    if not os.path.exists(cfg()["store"]):    # no Code on this install: do not create its database by looking
        return []
    out = []
    for r in session_store.list_visible(sc.p, "waiting_approval", 20):
        cid = str(r.get("conversation_id") or "")
        out.append(_item("code_waiting", r["id"], t("code_waiting", sc.lang, text=clean(r.get("title") or r.get("path"), 80) or "…"),
                         r.get("updated") or sc.now, "conversation" if cid else "code_session", action_id=cid or r["id"],
                         severity="warning"))
    return out


async def _bank(sc: Scope) -> List[Dict[str, Any]]:
    """Bank feeds whose consent is about to end or has ended (ERI Finance `native/connections`, the same read the
    Connections page makes). Personal space only; a service token has no person. Only the bank's own name is used."""
    from .finance import view as finance_view
    if sc.space is not None or getattr(sc.p, "unrestricted", False) or not finance_view.enabled():
        return []
    d = await finance_view._call(sc.p, "native/connections", {})
    out = []
    for c in d.get("connections") or []:
        state = str((c.get("consent") or {}).get("state") or "")
        ref = str(c.get("ref") or "")
        if state not in ("expiring", "expired") or not ref:
            continue
        name = clean(c.get("bank") or c.get("institution_id"), 60) or "bank"
        out.append(_item("bank_consent", ref, t("bank_expired" if state == "expired" else "bank_expiring", sc.lang, text=name),
                         sc.now, "finance", severity="warning"))
    return out


_INTEGRATION_REASON = {"needs_reauth": "integration_reauth", "broken": "integration_reauth",
                       "token_failed": "integration_reauth", "sync_errors": "integration_sync",
                       "ingest_error": "integration_sync"}


async def _integrations(sc: Scope) -> List[Dict[str, Any]]:
    """The person's OWN connections that `/v1/integrations` reports as `needs_action` for a reason only she can fix
    (Google or GitHub to link again, a rejected forge token, a failed import). Tool servers are already listed by
    `_connectors`, server-level problems (missing fields, a dead add-on) are not hers. Shown as kind `connector`."""
    from . import integrations
    if sc.space is not None or getattr(sc.p, "unrestricted", False):
        return []
    d = await integrations.list_integrations(None, sc.p)
    out = []
    for it in d.get("items") or []:
        key = _INTEGRATION_REASON.get(str(it.get("reason") or ""))
        if it.get("state") != "needs_action" or it.get("kind") != "personal" or not key:
            continue
        out.append(_item("connector", "i-" + str(it.get("id")), t(key, sc.lang, text=clean(it.get("name"), 60)),
                         sc.now, "connector", severity="warning"))
    return out


def _proactive(sc: Scope) -> List[Dict[str, Any]]:
    """Reply drafts and reminders the person may accept (§164.3) and the day's digest (§164.4). Personal only.
    Server fixes (`fix`) are approvals and calendar `event` rows are information: not listed here."""
    if sc.space is not None:
        return []
    from .proactive import store
    evs = store.day_events(sc.person, sc.now - 7 * DAY, sc.now + 1, limit=200)
    out = []
    for e in evs:
        a = e.get("action") or {}
        if a.get("state") == "pending" and a.get("kind") not in ("fix", "event"):
            out.append(_item("draft", e["id"], t("draft", sc.lang, text=clean(e["title"])), e["created"],
                             "proactive"))
    today = time.strftime("%Y-%m-%d", time.localtime(sc.now))
    waiting = [e for e in evs if e["status"] == "digest" and not e.get("digested")
               and time.strftime("%Y-%m-%d", time.localtime(e["created"])) == today]
    if waiting:
        out.append(_item("digest", today, t("digest_one" if len(waiting) == 1 else "digest_many", sc.lang,
                                            n=len(waiting)), min(e["created"] for e in waiting),
                         "proactive", severity="info"))
    return out


# Source name -> collector. `proposed_done` (W3, agent tickets) registers here when it exists.
COLLECTORS: Dict[str, Callable[[Scope], List[Dict[str, Any]]]] = {
    "approvals": _approvals, "ask": _ask, "proposals": _proposals, "schedules": _failed_runs,
    "connectors": _connectors, "proactive": _proactive, "crew_gates": _crew_gates, "code_sessions": _code_waiting,
    "bank": _bank, "integrations": _integrations,
}


async def _safe(name: str, fn: Callable[[Scope], List[Dict[str, Any]]],
                sc: Scope) -> Tuple[List[Dict[str, Any]], bool]:
    try:
        if asyncio.iscoroutinefunction(fn):          # a source that needs the shared HTTP client runs on the loop
            return await asyncio.wait_for(fn(sc), SOURCE_BUDGET_S), False
        return await asyncio.wait_for(asyncio.to_thread(fn, sc), SOURCE_BUDGET_S), False
    except Exception as e:  # noqa: BLE001 - one source failing never drops the others
        log.warning("needs-you source %s unavailable (%s)", name, type(e).__name__)
        return [], True


async def collect(p: Any, *, lg: Optional[str] = None, now: Optional[float] = None,
                  job: bool = False) -> Dict[str, Any]:
    """The facts: `{"items": [...], "degraded": [source names]}` for this caller."""
    sc = Scope(p, lang(lg), now if now is not None else time.time(), job)
    names = list(COLLECTORS)
    res = await asyncio.gather(*[_safe(n, COLLECTORS[n], sc) for n in names])
    items: List[Dict[str, Any]] = []
    degraded = []
    for n, (got, bad) in zip(names, res):
        items += got
        if bad:
            degraded.append(n)
    return {"items": items, "degraded": degraded}


def build(facts: Dict[str, Any], now: float, cap: Optional[int] = None) -> Dict[str, Any]:
    """Pure: the endpoint's JSON from the collected facts. Stable ids, no duplicates, ordered by what the person
    decides first then by how long it has been waiting, capped (`count` stays the true number)."""
    seen: Dict[str, Dict[str, Any]] = {}
    for it in facts.get("items") or []:
        seen.setdefault(it["id"], it)
    items = sorted(seen.values(), key=lambda i: (_ORDER.get(i["kind"], 99), i["since"], i["id"]))
    out: Dict[str, Any] = {"generated_at": int(now), "count": len(items),
                           "degraded": sorted(facts.get("degraded") or []),
                           "items": items[:cap if cap is not None else max_items()]}
    if not items:
        out["card"] = None                  # clients draw nothing; never an empty card
    return out


async def view(p: Any, *, lg: Optional[str] = None, now: Optional[float] = None) -> Dict[str, Any]:
    n = now if now is not None else time.time()
    return build(await collect(p, lg=lg, now=n), n)


async def brief_lines(uid: str, now: float, limit: int = 6) -> List[str]:
    """`facts["serve_a_te"]` of the morning brief: the same wording as the titles, only when something waits."""
    from .agenda.brief import principal_for
    p = await principal_for(uid)
    v = build(await collect(p, now=now, job=True), now, limit)
    return [i["title"] for i in v["items"]]


BRIEF_HINT = (" `serve_a_te` lists what is waiting for the person: quote it as «waiting for you» (in <<language>>) and "
              "never add items of your own; do not repeat what `proposte_di_agenti_in_attesa` already says.")


# ── push: only a 0 -> >0 transition, never at the first sight ───────────────

_SEEN: Dict[str, int] = {}
_PUSHED: Dict[Tuple[str, str], float] = {}     # (person, item id) -> when it was last pushed


async def maybe_push(p: Any, v: Dict[str, Any]) -> bool:
    """`NEEDS_YOU_PUSH`: one notification when the count of approval / failed run / connector / bank consent items goes
    from 0 to more than 0 while the server is up. The first read after a restart only records the state. An item that
    already pushed in the last 24 h (a flapping connector, a consent that comes and goes) is not pushed again."""
    if not push_enabled() or getattr(p, "space", None) is not None:
        return False
    hot = [i for i in v["items"] if i["kind"] in PUSH_KINDS]
    uid = p.user_id
    before = _SEEN.get(uid)
    _SEEN[uid] = len(hot)
    if before is None or before > 0 or not hot:
        return False
    now = time.time()
    for k in [k for k, at in _PUSHED.items() if now - at > PUSH_REPEAT_S]:
        _PUSHED.pop(k, None)
    fresh = [i for i in hot if (uid, i["id"]) not in _PUSHED]
    if not fresh:
        return False
    for i in hot:
        _PUSHED[(uid, i["id"])] = now
    from . import notify
    res = await notify.notify(uid, {"title": fresh[0]["title"], "body": "", "deep_link": "brain://today"},
                              channel="push", category="alert", source="needs_you")
    return bool(res.delivered)
