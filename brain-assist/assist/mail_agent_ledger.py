# SPDX-License-Identifier: MPL-2.0
"""The ledger of what the agents' mailboxes did with each mail (SPEC §941.5F): ONE row per handled mail, so the owner can see it.

Why it exists. The jobs that run an agent's address (`mail_profile_run`, `mail_autoreply`, `mail_intake`) decide, per mail, a
kind, some actions, a reply, a draft, a filed document, a proposed transaction: and then THROW THAT AWAY (the audit file keeps
event codes and counts, the state keeps only «seen»). This module keeps the outcome, nothing else changes: the jobs call
`record_items` once per run with the `item` dicts they already build.

What a row holds: codes, ids, counters, the tool NAMES that were called, the sender's DOMAIN, a reference to the message in
its mailbox (read back live when the owner opens the entry), and two texts the agent itself wrote, SEALED under a key derived
from the mail store's key file (AES-256-GCM): its one-paragraph summary of the mail and the reply it wrote (for a draft, the
pending text; for a sent reply, an excerpt). **Never the subject, the sender's address or the body of the mail.** Without a
mail store key file the two texts are simply not kept (the row says so), everything else is. Rows live 30 days and at most
`MAIL_AGENT_LEDGER_MAX` (default 5000) are kept; one row per message: a dry run that sees the same mail again updates its
row (a shadow row never multiplies), and the live run that handles it later replaces the shadow outcome.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("brain-assist.mail-agent-ledger")

RETENTION_S = 30 * 86400
SOURCES = ("profile", "assistant", "agent")
# primary outcome, best first: what the owner filters by
OUTCOMES = ("proposed", "filed", "drafted", "replied", "task", "notified", "received", "discarded", "deferred", "shadow", "failed")
WOULD = (("would_reply_to", "reply"), ("would_task", "task"), ("would_notify", "notify"), ("would_archive", "archive"), ("would_propose", "propose"))
_LOCK = threading.Lock()
_READY: set = set()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS entry (
  key TEXT PRIMARY KEY, owner TEXT NOT NULL, source TEXT NOT NULL, agent TEXT NOT NULL, account TEXT NOT NULL,
  ref TEXT NOT NULL DEFAULT '', from_domain TEXT NOT NULL DEFAULT '', ts_first REAL NOT NULL, ts_last REAL NOT NULL,
  shadow INTEGER NOT NULL DEFAULT 0, outcome TEXT NOT NULL, category TEXT NOT NULL DEFAULT '', via TEXT NOT NULL DEFAULT '',
  actions TEXT NOT NULL DEFAULT '[]', would TEXT NOT NULL DEFAULT '[]', tools TEXT NOT NULL DEFAULT '[]', tools_denied INTEGER NOT NULL DEFAULT 0,
  reply_mode TEXT NOT NULL DEFAULT '', replied INTEGER NOT NULL DEFAULT 0, draft_id TEXT NOT NULL DEFAULT '', filed TEXT NOT NULL DEFAULT '{}',
  proposed TEXT NOT NULL DEFAULT '', approval TEXT NOT NULL DEFAULT '', task TEXT NOT NULL DEFAULT '', notified INTEGER NOT NULL DEFAULT 0, trusted INTEGER NOT NULL DEFAULT 0,
  reason TEXT NOT NULL DEFAULT '', warning TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
  summary BLOB, reply BLOB
);
CREATE INDEX IF NOT EXISTS ix_entry_agent ON entry(agent, ts_last DESC);
CREATE INDEX IF NOT EXISTS ix_entry_owner ON entry(owner, ts_last DESC);
"""


def path() -> str:
    return os.getenv("MAIL_AGENT_LEDGER", "/data/mail_agent_ledger.sqlite")


def max_rows() -> int:
    try:
        return max(100, min(100000, int(os.getenv("MAIL_AGENT_LEDGER_MAX") or 5000)))
    except ValueError:
        return 5000


# structured decision record (added after the first release: an older file gets the columns on first open)
_EXTRA_COLS = (("reason_code", "TEXT NOT NULL DEFAULT ''"), ("reason_human", "TEXT NOT NULL DEFAULT ''"), ("decision", "TEXT NOT NULL DEFAULT ''"),
               ("spam", "TEXT NOT NULL DEFAULT ''"), ("trust", "TEXT NOT NULL DEFAULT ''"))


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    c.row_factory = sqlite3.Row
    if p not in _READY:
        c.executescript(_SCHEMA)
        have = {r["name"] for r in c.execute("PRAGMA table_info(entry)")}
        for col, ddl in _EXTRA_COLS:
            if col not in have:
                c.execute(f"ALTER TABLE entry ADD COLUMN {col} {ddl}")
        c.execute("CREATE INDEX IF NOT EXISTS ix_entry_ref ON entry(account, ref)")
        c.commit()
        _READY.add(p)
    return c


def reset() -> None:
    _READY.clear()


# ── sealing: derived from the mail store's key file, absent without it ──────

def _key() -> Optional[bytes]:
    try:
        from .mailclient import crypto
        m = crypto.load_master()
    except Exception:  # noqa: BLE001 - no key file, an unreadable one: the texts are not kept
        return None
    return hmac.new(m.wrap_key, b"eri-mail-agent-ledger/v1", hashlib.sha256).digest()


def _seal(k: Optional[bytes], row: str, field: str, text: str) -> Optional[bytes]:
    if not k or not text:
        return None
    from .mailclient import crypto
    return crypto.seal(k, "agent-ledger", f"{row}|{field}", text.encode("utf-8"))


def _open(k: Optional[bytes], row: str, field: str, blob: Optional[bytes]) -> Optional[str]:
    if not k or not blob:
        return None
    from .mailclient import crypto
    try:
        return crypto.open_sealed(k, "agent-ledger", f"{row}|{field}", bytes(blob)).decode("utf-8")
    except Exception:  # noqa: BLE001 - another key file: unreadable, not an error
        return None


def key(account: str, message_key: str) -> str:
    """The row id of one mail of one mailbox (a hash: it names neither the mailbox nor the message)."""
    return hashlib.sha256(f"agent-ledger|{account}|{message_key}".encode()).hexdigest()[:24]


# ── what a job's item says, as an outcome ───────────────────────────────────

def outcome_of(item: Dict[str, Any], shadow: bool) -> str:
    act = item.get("action")
    if act == "baseline":
        return "baseline"
    if act == "deferred":
        return "deferred"
    if act == "skip" or (item.get("reason") and act not in ("handled", "replied", "intake")):
        return "discarded"
    if act == "send_failed" or item.get("error"):
        return "failed"
    if shadow:
        return "shadow"
    if item.get("proposed"):
        return "proposed"
    if item.get("filed"):
        return "filed"
    if item.get("drafted"):
        return "drafted"
    if item.get("replied"):
        return "replied"
    if item.get("task"):
        return "task"
    if item.get("notified"):
        return "notified"
    return "received"


# ── the decision record: a code, a short human reason, a spam verdict, a trust level. Never the chain of thought ────────────────────

DECISIONS = ("replied", "drafted", "ignored", "escalated", "filed", "proposed", "task", "notified", "received", "deferred", "failed", "would")
# (pattern over the job's own short reason, code, canned human reason). First match wins; the human text is neutral and carries no mail content.
_REASONS = (
    (re.compile(r"prompt_injection|instruct", re.I), "prompt_injection", "The text tried to give orders to the assistant: set aside."),
    (re.compile(r"spam", re.I), "spam", "Looked like unsolicited bulk mail: ignored."),
    (re.compile(r"automat|noreply|no-reply|newsletter|bulk|\blist\b", re.I), "automated", "Automatic or bulk mail: not answered."),
    (re.compile(r"spf|dkim|dmarc|auth|verific", re.I), "sender_unverified", "The sender could not be verified: not answered."),
    (re.compile(r"blocco|block|deny", re.I), "blocked_sender", "The sender is on the block list."),
    (re.compile(r"allow", re.I), "not_allowed", "The sender is not on the allow list."),
    (re.compile(r"già vista|already seen", re.I), "already_seen", "Already handled before."),  # i18n:allow matches the jobs' own Italian reason text
    (re.compile(r"già risposta|recent", re.I), "recently_answered", "This conversation was answered a short time ago."),  # i18n:allow matches the jobs' own Italian reason text
    (re.compile(r"troppe|per sender|too many", re.I), "sender_rate_limit", "Too many replies to this sender today."),
    (re.compile(r"limite|ceiling|limit", re.I), "rate_limit", "A sending limit was reached: retried later."),
    (re.compile(r"ambiguous|unsure|review|stranger", re.I), "held_for_review", "Not sure who or what this is: held for review."),
    (re.compile(r"question|domand", re.I), "question", "A question was asked."),
)
_HUMAN = {"no_question": "No question or request: nothing to answer.", "question": "A question was asked.", "replied": "Answered the sender.",
          "drafted": "A reply was written and waits for approval.", "filed": "Filed the document.", "proposed": "Proposed an action for approval.",
          "task": "Made a task from it.", "notified": "Told the owner about it.", "dry_run": "Dry run: shows what would have happened.",
          "error": "Something failed while handling it.", "deferred": "Postponed to the next run.", "no_action": "Nothing needed doing."}
_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")


def decision_of(item: Dict[str, Any], outcome: str, shadow: bool) -> Dict[str, str]:
    """The structured record of one handled mail: `{decision, reason_code, reason_human, spam, trust}`. Derived from what the job already
    decides (its outcome, its short reason, its flags): a code and canned neutral wording, never mail text or the model's reasoning."""
    reason = str(item.get("reason") or "")
    code = str(item.get("reason_code") or "")
    code = code if _CODE.fullmatch(code) else ""
    human = ""
    if not code and reason:
        for rx, c, h in _REASONS:
            if rx.search(reason):
                code, human = c, h
                break
        else:
            code, human = "other", "Set aside by the mailbox rules."
    elif code:
        human = next((h for rx, c, h in _REASONS if c == code), "") or _HUMAN.get(code, "")
    if outcome == "discarded":
        decision = "ignored"
        if code in ("held_for_review",):
            decision = "escalated"
    elif outcome == "shadow":
        decision = "would"
    elif outcome in ("proposed", "filed", "drafted", "replied", "task", "notified", "deferred", "failed"):
        decision = outcome
    else:
        decision = "received"
    if not code:
        code = {"replied": "replied", "drafted": "drafted", "filed": "filed", "proposed": "proposed", "task": "task", "notified": "notified",
                "would": "dry_run", "failed": "error", "deferred": "deferred"}.get(decision, "no_question" if decision == "received" else "no_action")
        human = _HUMAN.get(code, "")
    if decision == "notified" and item.get("kind") == "unsure":
        decision = "escalated"
    if not human:
        human = "Set aside by the mailbox rules." if decision == "ignored" else _HUMAN.get(decision, "")
    kind = str(item.get("kind") or "")
    spam = "spam" if code == "spam" or kind == "spam" else "suspect" if code in ("prompt_injection",) or kind == "prompt_injection" else \
        "unverified" if code == "sender_unverified" else ("clean" if kind or decision in ("replied", "drafted", "filed", "task") else "")
    trust = "trusted" if item.get("trusted") else "blocked" if code == "blocked_sender" else "owner" if item.get("via") == "intake" else "unknown"
    return {"decision": decision, "reason_code": code, "reason_human": human, "spam": spam, "trust": trust}


_ADDR = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _clip(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def _scrub(v: Any, n: int) -> str:
    """A text that may carry an address (a provider's error message): addresses become «[address]»."""
    return _ADDR.sub("[address]", _clip(v, n * 2))[:n]


def record_items(source: str, owner: str, account: str, items: Iterable[Dict[str, Any]], *, shadow: bool, now: Optional[float] = None) -> int:
    """Upsert the run's items. An item without a `lk` (ledger key) is skipped. Never raises: the job must not fail because the
    ledger could not be written."""
    now = time.time() if now is None else now
    n = 0
    try:
        k = _key()
        with _LOCK:
            c = _db()
            try:
                for it in items:
                    lk = it.get("lk")
                    if not lk:
                        continue
                    out = outcome_of(it, shadow)
                    if out == "baseline":
                        continue                                   # a mark, not mail: never stored, and never allowed to replace a dry run's row
                    would = [w for f, w in WOULD if it.get(f)]
                    old = c.execute("SELECT ts_first, shadow, outcome FROM entry WHERE key=?", (lk,)).fetchone()
                    if old is not None and shadow and not old["shadow"]:
                        continue                                   # a dry run never overwrites what a live run already did
                    agent = it.get("agent") or (f"profile:{it['profile']}" if it.get("profile") else
                                                f"intake:{account}" if it.get("via") == "intake" else f"assistant:{account}")
                    row = {"key": lk, "owner": str(it.get("person") or owner), "source": source, "agent": agent, "account": account, "ref": _clip(it.get("id"), 80),
                           "from_domain": _clip(it.get("from_domain"), 80), "ts_first": old["ts_first"] if old else now, "ts_last": now,
                           "shadow": int(shadow), "outcome": out, "category": _clip(it.get("kind"), 40), "via": _clip(it.get("via"), 12),
                           "actions": json.dumps([_clip(a, 40) for a in (it.get("actions") or [])][:10]), "would": json.dumps(would),
                           "tools": json.dumps([_clip(t, 40) for t in (it.get("tools_used") or [])][:10]), "tools_denied": int(it.get("tools_denied") or 0),
                           "reply_mode": _clip(it.get("reply_mode"), 12), "replied": int(bool(it.get("replied"))), "draft_id": _clip(it.get("drafted"), 32),
                           "filed": json.dumps({str(a)[:20]: int(b) for a, b in (it.get("filed") or {}).items()}), "proposed": _clip(it.get("proposed"), 20), "approval": _clip(it.get("approval"), 40),
                           "task": _clip(it.get("task"), 60), "notified": int(bool(it.get("notified"))), "trusted": int(bool(it.get("trusted"))),
                           "reason": _scrub(it.get("reason"), 120), "warning": _scrub(it.get("warning"), 120), "error": _scrub(it.get("error"), 120),
                           **decision_of(it, out, shadow),
                           "summary": _seal(k, lk, "summary", _clip(it.get("summary"), 400)),
                           "reply": _seal(k, lk, "reply", str(it.get("reply_text") or it.get("reply") or "")[:2000])}
                    cols = list(row)
                    c.execute(f"INSERT OR REPLACE INTO entry ({', '.join(cols)}) VALUES ({', '.join(':' + x for x in cols)})", row)
                    n += 1
                c.commit()
                purge(c, now)
            finally:
                c.close()
    except Exception as e:  # noqa: BLE001
        log.warning("mail agent ledger not written (%s)", type(e).__name__)
    return n


def purge(c: Optional[sqlite3.Connection] = None, now: Optional[float] = None) -> int:
    own = c is None
    c = c or _db()
    try:
        now = time.time() if now is None else now
        d = c.execute("DELETE FROM entry WHERE ts_last < ?", (now - RETENTION_S,)).rowcount
        extra = c.execute("SELECT COUNT(*) FROM entry").fetchone()[0] - max_rows()
        if extra > 0:
            d += c.execute("DELETE FROM entry WHERE key IN (SELECT key FROM entry ORDER BY ts_last ASC LIMIT ?)", (extra,)).rowcount
        c.commit()
        return d
    finally:
        if own:
            c.close()


# ── reading ─────────────────────────────────────────────────────────────────

def _row(r: sqlite3.Row, k: Optional[bytes], texts: bool) -> Dict[str, Any]:
    d = {"id": r["key"], "owner": r["owner"], "source": r["source"], "agent": r["agent"], "account": r["account"], "ref": r["ref"],
         "from_domain": r["from_domain"], "ts": r["ts_last"], "first_seen": r["ts_first"], "shadow": bool(r["shadow"]), "outcome": r["outcome"],
         "category": r["category"], "via": r["via"], "actions": json.loads(r["actions"]), "would": json.loads(r["would"]),
         "tools": json.loads(r["tools"]), "tools_denied": r["tools_denied"], "reply_mode": r["reply_mode"], "replied": bool(r["replied"]),
         "draft_id": r["draft_id"], "filed": json.loads(r["filed"]), "proposed": r["proposed"], "approval": r["approval"], "task": r["task"], "notified": bool(r["notified"]),
         "trusted": bool(r["trusted"]), "reason": r["reason"], "warning": r["warning"], "error": r["error"],
         "decision": r["decision"], "reason_code": r["reason_code"], "reason_human": r["reason_human"], "spam": r["spam"], "trust": r["trust"],
         "texts_kept": bool(r["summary"] or r["reply"])}
    if texts:
        d["summary"] = _open(k, r["key"], "summary", r["summary"]) or ""
        d["reply_text"] = _open(k, r["key"], "reply", r["reply"]) or ""
    return d


def entries(*, agents: Optional[List[str]] = None, owner: Optional[str] = None, outcomes: Optional[List[str]] = None,
            before: Optional[float] = None, limit: int = 50, texts: bool = False) -> List[Dict[str, Any]]:
    w, a = ["1=1"], []                                             # type: List[str], List[Any]
    if agents is not None:
        if not agents:
            return []
        w.append("agent IN (%s)" % ",".join("?" * len(agents)))
        a += agents
    if owner is not None:
        w.append("owner=?")
        a.append(owner)
    if outcomes:
        w.append("outcome IN (%s)" % ",".join("?" * len(outcomes)))
        a += outcomes
    if before is not None:
        w.append("ts_last < ?")
        a.append(before)
    a.append(max(1, min(200, limit)))
    k = _key() if texts else None
    with _LOCK:
        c = _db()
        try:
            return [_row(r, k, texts) for r in c.execute(f"SELECT * FROM entry WHERE {' AND '.join(w)} AND outcome<>'baseline' ORDER BY ts_last DESC LIMIT ?", a)]
        finally:
            c.close()


def by_ref(account: str, refs: List[str], *, texts: bool = True) -> Dict[str, Dict[str, Any]]:
    """{ref: the newest row} for the mails of one mailbox (the ref is the id the job read the mail with)."""
    if not refs:
        return {}
    k = _key() if texts else None
    out: Dict[str, Dict[str, Any]] = {}
    with _LOCK:
        c = _db()
        try:
            for r in c.execute("SELECT * FROM entry WHERE account=? AND ref IN (%s) AND outcome<>'baseline' ORDER BY ts_last ASC" % ",".join("?" * len(refs)),
                               [account, *refs]):
                out[r["ref"]] = _row(r, k, texts)
        finally:
            c.close()
    return out


def get(entry_id: str, *, texts: bool = True) -> Optional[Dict[str, Any]]:
    k = _key() if texts else None
    with _LOCK:
        c = _db()
        try:
            r = c.execute("SELECT * FROM entry WHERE key=?", (entry_id,)).fetchone()
            return _row(r, k, texts) if r else None
        finally:
            c.close()


def counts(agents: List[str], allow: Optional[Any] = None) -> Dict[str, Dict[str, int]]:
    """{agent: {outcome: n, "_last": ts}} over the retained rows. `allow(source, owner, agent)` keeps out the rows of someone else under a shared
    agent id (the document intake of two people, say)."""
    if not agents:
        return {}
    out: Dict[str, Dict[str, Any]] = {a: {} for a in agents}
    with _LOCK:
        c = _db()
        try:
            for r in c.execute("SELECT agent, source, owner, outcome, COUNT(*) n, MAX(ts_last) t FROM entry WHERE agent IN (%s) AND outcome<>'baseline' "
                               "GROUP BY agent, source, owner, outcome" % ",".join("?" * len(agents)), agents):
                if allow is not None and not allow(r["source"], r["owner"], r["agent"]):
                    continue
                out[r["agent"]][r["outcome"]] = out[r["agent"]].get(r["outcome"], 0) + r["n"]
                out[r["agent"]]["_last"] = max(out[r["agent"]].get("_last", 0), r["t"])
        finally:
            c.close()
    return out


def distinct_agents(owner: Optional[str] = None) -> List[Tuple[str, str, str, str]]:
    """[(agent, source, account, owner)] seen in the ledger."""
    with _LOCK:
        c = _db()
        try:
            q = "SELECT DISTINCT agent, source, account, owner FROM entry" + (" WHERE owner=?" if owner is not None else "")
            return [(r["agent"], r["source"], r["account"], r["owner"]) for r in c.execute(q, (owner,) if owner is not None else ())]
        finally:
            c.close()


def record_trigger(hook: Dict[str, Any], message_id: str, result: Dict[str, Any], sender_domain: str = "", *, now: Optional[float] = None) -> None:
    """A mail that was handed to an agent's mail trigger (SPEC §426): what the trigger decided, as a ledger row of the agent. `result` is
    the `accept()` answer: `refused` (+ a reason code), `shadow`, `queued`, `coalesced`. No mail text is involved: the trigger sees headers
    and a clipped body that it passes to the agent as data, and neither is stored here."""
    st = str(result.get("status") or "")
    item: Dict[str, Any] = {"lk": key("hook:" + str(hook.get("id")), message_id), "agent": "agent:" + str(hook.get("agent_id")), "via": "trigger",
                            "from_domain": sender_domain, "kind": "trigger"}
    if st == "refused":
        item.update(action="skip", reason=str(result.get("reason") or "refused"))
    elif st == "queued" and result.get("deferred"):
        item.update(action="deferred", reason=str(result.get("deferred")))
    item["notified"] = False
    record_items("agent", str(hook.get("owner") or ""), "", [item], shadow=(st == "shadow"), now=now)
