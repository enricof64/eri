# SPDX-License-Identifier: MPL-2.0
"""The agents' mailboxes, READ ONLY (SPEC §941.5F): which agent mailboxes a person may see, a timeline of what each did with the mail it
received, and one entry in full.

Not an inbox the agents write to: it reads what the mail jobs already decide and now keep, in `mail_agent_ledger` (one row per handled mail:
the profile mailboxes of §845, the assistant's own address, the owner's document intake of §858, the mail trigger of an agent's own address
of §426), the pending reply drafts and the audit rows of `mail_profile_run` / `mail_profiles` (to say whether a draft is still waiting, was
sent or was rejected). The mail itself is read live from the mailbox with `himalaya message read --preview` (it does not mark anything read)
and shown as TEXT ONLY: cleaned by the §940 cleaner, control and bidi characters stripped, no HTML, no image, no link that can be followed,
never stored here.

Who sees what: the person whose agent it is (`owner` of the ledger row), the feature owners of the mail profiles (the people who may edit
them: `mail_profiles.OWNER_VARS`) for profile mailboxes, and an administrator. Anyone else gets a 404, exactly as for another person's
mailbox. No function here writes anything, sends anything or deletes anything.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

from .. import authz, himalaya, mail_agent_ledger as ledger, mail_autoreply as ma, mail_profile_run, mail_profiles as mp, mail_rules, mail_text

log = logging.getLogger("brain-assist.mailclient.agents")
FILTERS = ("pending", "shadow", "replied", "drafted", "filed", "proposed", "task", "notified", "received", "discarded", "deferred", "failed")
_BIDI = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200e\u200f\ufeff"


# ── who may see what ────────────────────────────────────────────────────────

class Scope:
    """What one person may see: computed once per request."""

    def __init__(self, uid: str, admin: bool, profile_owner: bool):
        self.uid, self.admin, self.profile_owner = uid, admin, profile_owner

    def may(self, source: str, owner: str, agent: str = "") -> bool:
        """The row's person and an administrator always; the profile owners for the profile mailboxes, but NOT for the document intake of a
        person (it is that person's own forwarding address: its rows are theirs, whatever job wrote them)."""
        if self.admin or (bool(owner) and owner == self.uid):
            return True
        return source == "profile" and self.profile_owner and not agent.startswith("intake:")


async def scope_of(p: Any, uid: str) -> Scope:
    return Scope(uid, await authz.is_admin(p), authz.is_owner(uid, *mp.OWNER_VARS))


# ── the agents ──────────────────────────────────────────────────────────────

def _mode() -> str:
    return "live" if ma.mode() == "live" else "dry_run"


def _agent_name(aid: str) -> str:
    try:
        from ..agents.service import store as agent_store
        a = agent_store().get(aid)
        return str((a or {}).get("name") or "") or aid
    except Exception:  # noqa: BLE001 - the agent store unavailable: the id is a fine label
        return aid


async def agents_for(sc: Scope) -> List[Dict[str, Any]]:
    """Every agent mailbox this person may see, with its counts. Empty = the install has no agent mail for them (the API answers 404)."""
    seen = await asyncio.to_thread(ledger.distinct_agents)
    visible = {a: (s, ac, o) for a, s, ac, o in seen if sc.may(s, o, a)}
    out: List[Dict[str, Any]] = []
    doc = mp.load()
    for pid, prof in sorted(doc["profiles"].items()):
        aid = f"profile:{pid}"
        if sc.admin or sc.profile_owner or aid in visible:
            out.append({"id": aid, "kind": "profile", "label": prof["label"], "address": prof["address"], "account": prof["account"],
                        "preset": prof["preset"], "reply_mode": prof["reply_mode"], "enabled": prof["enabled"],
                        "project_id": prof.get("project_id"), "mode": _mode()})
    have = {a["id"] for a in out}
    profiled = {p["account"] for p in doc["profiles"].values() if p["account"]}
    for acct in himalaya.autoreply_accounts():                       # the assistant's own address, single-address job (only while no profile runs it)
        aid = f"assistant:{acct}"
        if aid in have or (mp.active() and acct in profiled) or not sc.may("assistant", _cfg_owner(), aid):
            continue
        acc = himalaya.account(acct)
        out.append({"id": aid, "kind": "assistant", "label": acct, "address": getattr(acc, "email", "") or "", "account": acct, "preset": "",
                    "reply_mode": "auto" if ma.mode() == "live" else "dry_run", "enabled": True, "project_id": None, "mode": _mode()})
        have.add(aid)
    for aid, (source, acct, owner) in sorted(visible.items()):       # everything else the ledger knows: intake, agent triggers, a profile since removed
        if aid in have:
            continue
        kind = aid.split(":", 1)[0]
        label = _agent_name(aid.split(":", 1)[1]) if kind == "agent" else ("intake" if kind == "intake" else aid.split(":", 1)[1])
        out.append({"id": aid, "kind": kind, "label": label, "address": "", "account": acct, "preset": "", "reply_mode": "", "enabled": kind != "profile",
                    "project_id": None, "mode": _mode() if kind != "agent" else "live", "gone": kind == "profile"})
        have.add(aid)
    counts = await asyncio.to_thread(ledger.counts, [a["id"] for a in out], sc.may)
    pend = await asyncio.to_thread(_pending_drafts)
    for a in out:
        c = counts.get(a["id"]) or {}
        a["counts"] = {k: v for k, v in c.items() if not k.startswith("_")}
        a["last_ts"] = c.get("_last")
        a["pending"] = len([d for d in pend if d.get("profile") == a["id"].split(":", 1)[1]]) if a["kind"] == "profile" else 0
    return out


def _cfg_owner() -> str:
    try:
        return str(ma._cfg().get("owner") or "")
    except Exception:  # noqa: BLE001
        return ""


def _pending_drafts() -> List[Dict[str, Any]]:
    try:
        return mail_profile_run.list_drafts()
    except Exception:  # noqa: BLE001
        return []


# ── the timeline ────────────────────────────────────────────────────────────

def _draft_state(draft_id: str, pending: Dict[str, Dict[str, Any]], audit: List[Dict[str, Any]]) -> str:
    if draft_id in pending:
        return "pending"
    for r in audit:                                                 # newest first
        if r.get("draft") == draft_id:
            return {"draft.approve": "sent", "draft.reject": "rejected"}.get(str(r.get("event")), "expired")
    return "expired"


def _public(e: Dict[str, Any], pending: Dict[str, Dict[str, Any]], audit: List[Dict[str, Any]]) -> Dict[str, Any]:
    d = {k: e[k] for k in ("id", "agent", "ts", "shadow", "outcome", "category", "via", "actions", "would", "tools", "tools_denied", "reply_mode",
                          "replied", "filed", "proposed", "task", "notified", "trusted", "reason", "warning", "error", "from_domain", "source")}
    d["drafted"] = bool(e["draft_id"])
    d["pending"] = False
    if e["draft_id"]:
        d["draft"] = {"id": e["draft_id"], "state": _draft_state(e["draft_id"], pending, audit)}
        d["pending"] = d["draft"]["state"] == "pending"
    if e["approval"]:                                                # the approval card of a proposed transaction: its state is looked up, not stored
        d["proposal"] = {"state": _approval_state(e["approval"])}
        d["pending"] = d["pending"] or d["proposal"]["state"] == "pending"
    return d


def _approval_state(aid: str) -> str:
    """`pending | approved | executed | failed | denied | expired | unknown` of one approval card (the row says nothing else about it)."""
    try:
        from ..approvals_pkg import store as astore
        r = astore.get(aid)
    except Exception:  # noqa: BLE001
        return "unknown"
    st = str((r or {}).get("status") or "")
    return st if st in ("pending", "approved", "executed", "failed", "denied", "expired") else "unknown"


def timeline(sc: Scope, agent_ids: List[str], *, outcome: str = "", before: Optional[float] = None, limit: int = 50) -> Dict[str, Any]:
    """Newest first. `outcome` is one of FILTERS (`pending` = a reply draft still waiting for the owner; `shadow` = what a dry run would have done)."""
    pend = {d["id"]: d for d in _pending_drafts()}
    audit = mp.audit_tail(500)
    limit = max(1, min(100, limit))
    outs = None if outcome in ("", "pending") else [outcome]
    rows = ledger.entries(agents=agent_ids, outcomes=outs, before=before, limit=limit * 4 if outcome == "pending" else limit)
    items = [_public(e, pend, audit) for e in rows if sc.may(e["source"], e["owner"], e["agent"])]      # a row of someone else under a shared id stays unseen
    if outcome == "pending":
        items = [i for i in items if i["pending"]][:limit]
    return {"items": items, "next_before": items[-1]["ts"] if len(items) >= limit else None}


# ── one entry, with the mail read live ──────────────────────────────────────

async def entry_view(sc: Scope, entry_id: str) -> Optional[Dict[str, Any]]:
    """None = not found OR not this person's (the caller answers 404 for both: nothing tells the two apart)."""
    e = await asyncio.to_thread(ledger.get, entry_id)
    if e is None or not sc.may(e["source"], e["owner"], e["agent"]):
        return None
    pend = {d["id"]: d for d in await asyncio.to_thread(_pending_drafts)}
    audit = await asyncio.to_thread(mp.audit_tail, 500)
    out = _public(e, pend, audit)
    out.update(summary=e["summary"], texts_kept=e["texts_kept"], reply_text=e["reply_text"], account=e["account"])
    if e["draft_id"] and e["draft_id"] in pend:                      # a pending draft: the text the owner would approve, as it is now
        d = pend[e["draft_id"]]
        out["reply_text"] = mail_rules.clean_text(d.get("reply") or "", 2000) or out["reply_text"]
        out["draft"].update(subject=mail_rules.clean_text(d.get("subject") or "", 200), to_domain=d.get("to_domain") or "")
    out["message"] = await _message(e)
    return out


_URL = re.compile(r"https?://([^\s/<>\"')\]]+)[^\s<>\"')\]]*", re.I)


def safe_text(raw: str, n: int = 6000) -> str:
    """Mail text for a screen that will put it in with `textContent`: the §940 cleaner, links reduced to «[link: host]» (nothing to click or
    to paste), then control and bidi characters out."""
    t = _URL.sub(lambda m: f"[link: {m.group(1)[:60]}]", mail_text.body_text(raw or ""))
    t = "".join(ch for ch in t if ch in "\n\t" or (ord(ch) >= 32 and ch not in _BIDI and not 0x7F <= ord(ch) <= 0x9F))
    return t[:n]


async def _message(e: Dict[str, Any]) -> Dict[str, Any]:
    """The mail as TEXT: the agent's own mailbox, read with `--preview` (nothing is marked read), no HTML, no link to follow."""
    if not e["ref"] or not e["account"] or not himalaya.configured():
        return {"available": False}
    try:
        msg = await himalaya.read_message(e["account"], e["ref"])
    except Exception:  # noqa: BLE001 - MailError (moved, deleted, unreachable) or anything else: the row still tells what happened
        return {"available": False, "gone": True}                    # moved or deleted since: the row still tells what happened
    h = msg.headers
    return {"available": True, "from": mail_rules.clean_text(h.get("from", ""), 200), "to": mail_rules.clean_text(h.get("to", ""), 200),
            "subject": mail_rules.clean_text(h.get("subject", ""), 200), "date": mail_rules.clean_text(h.get("date", ""), 60),
            "text": safe_text(msg.body), "attachments": [mail_rules.clean_text(a, 120) for a in (msg.attachments or [])[:20]]}


# ── «what the agent did» for the messages of one conversation of an agent's mailbox ─────────────────────────────────────────────

_MID = re.compile(r"^h\.[0-9a-f]{8}\.[0-9]{1,12}$")
SNIP = 200


def _audit_public(e: Dict[str, Any], pend: Dict[str, Dict[str, Any]], audit: List[Dict[str, Any]], *, texts: bool) -> Dict[str, Any]:
    """One ledger row as the panel shows it: the decision record, no mail text. `summary` is the agent's own one-line summary of the mail
    (sealed in the ledger, absent without the key file); `answered` is the start of the reply it wrote."""
    pub = _public(e, pend, audit)
    needs = bool(pub["pending"]) or e["decision"] == "escalated" or e["reason_code"] == "held_for_review"
    out = {"handled": True, "entry_id": e["id"], "agent": e["agent"], "ts": e["ts"], "shadow": e["shadow"], "outcome": e["outcome"],
           "decision": e["decision"], "reason_code": e["reason_code"], "reason": e["reason_human"], "spam": e["spam"], "trust": e["trust"],
           "category": e["category"], "needs_you": needs, "replied": e["replied"], "would": e["would"],
           "draft": pub.get("draft"), "proposal": pub.get("proposal"), "warning": e["warning"], "error": e["error"]}
    if texts:
        out["summary"] = mail_rules.clean_text(e.get("summary") or "", 300)
        out["answered"] = mail_rules.clean_text(e.get("reply_text") or "", SNIP)
    return out


async def audit_view(sc: Scope, box: Any, envs: List[Any]) -> Dict[str, Any]:
    """`{mid: audit}` for the INBOX mails of a conversation (the ledger keys a mail by the id the job read it with), plus, for a mail the agent
    answered, `reply_id`: the first later message of the conversation that sits in a sent folder. A mail with no row says so (`handled: false`)
    instead of staying silent. Read only; rows of someone else's agent are not shown."""
    from .adapters.himalaya_agent import HimalayaReadAdapter, _role
    ad = HimalayaReadAdapter(box.acc)
    inbox_refs: Dict[str, str] = {}
    sent: List[Any] = []
    for e in envs:
        m = _MID.match(e.id)
        if not m:
            continue
        folder, uid = await ad._resolve(e.id)
        if folder.upper() == "INBOX":
            inbox_refs[e.id] = uid
        elif _role(folder) == "sent":
            sent.append(e)
    rows = await asyncio.to_thread(ledger.by_ref, box.acc.name, list(inbox_refs.values()))
    pend = {d["id"]: d for d in await asyncio.to_thread(_pending_drafts)}
    aud = await asyncio.to_thread(mp.audit_tail, 500)
    out: Dict[str, Any] = {}
    for e in envs:
        uid = inbox_refs.get(e.id)
        if uid is None:
            continue
        row = rows.get(uid)
        if row is None or not sc.may(row["source"], row["owner"], row["agent"]):
            out[e.id] = {"handled": False, "decision": "unseen", "reason_code": "not_processed", "reason": "Not looked at by the agent yet.", "needs_you": False}
            continue
        a = _audit_public(row, pend, aud, texts=True)
        later = [x for x in sent if x.date >= e.date]
        if row["replied"] and later:
            a["reply_id"] = sorted(later, key=lambda x: x.date)[0].id
        out[e.id] = a
    return out
