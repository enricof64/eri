# SPDX-License-Identifier: AGPL-3.0-only
"""Stage 1 of the triage (SPEC §164.2): deterministic rules, no LLM.

Every function here is pure: headers, prefs and a clock in, a decision out.
A decision is `(verdict, rule, severity)` with `verdict`:

- `drop`   — not worth anything (spam, newsletter, promotion, our own mail,
             a denied sender, a positive outcome): counted in the digest only;
- `digest` — low value but worth a line in the day's digest (noreply
             notifications, image updates, known-benign alerts);
- `triage` — survives to stage 2 (one batched LLM call later);
- `vip`    — survives and is looked at sooner (a VIP sender).

`rule` is the name the log page shows («scartata dalla regola X»).
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, time as dtime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .. import mail_rules

Decision = Tuple[str, str, str]

_PROMO = re.compile(
    r"(?<![a-zà-ù])(?:sconto|sconti|offerta|offerte|promo\w*|saldi|coupon|codice sconto|"
    r"black friday|cyber monday|newsletter|webinar|% ?off|sale|deal|deals|soldes|r[ée]duction|"
    r"gratuit\w*|omaggio|ultimi giorni|last chance|solo oggi)(?![a-zà-ù])", re.I)


def _matches(addr: str, items: Sequence[str]) -> bool:
    a = (addr or "").lower()
    dom = a.split("@")[-1] if "@" in a else ""
    for it in items or ():
        it = it.strip().lower()
        if not it:
            continue
        if it.startswith("@") and dom and (dom == it[1:] or dom.endswith("." + it[1:])):
            return True
        if "@" in it and a == it:
            return True
        if "@" not in it and dom and (dom == it or dom.endswith("." + it)):
            return True
    return False


def _has_word(text: str, words: Sequence[str]) -> Optional[str]:
    t = (text or "").lower()
    for w in words or ():
        w = w.strip().lower()
        if w and re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", t):
            return w
    return None


def mail(headers: Dict[str, str], prefs: Dict[str, Any], own: Sequence[str] = (),
         folder: str = "INBOX", known_sender: bool = False) -> Decision:
    """A new mail of the person's mailbox. `known_sender` (the sender is one of
    the person's contacts, SPEC §226.5) makes the mail undroppable by header
    heuristics and promotion words: only the owner's deny list, an antispam
    flag or the spam folder still drop it."""
    frm = mail_rules.addr_of(headers.get("from") or "")
    subj = headers.get("subject") or ""
    if not frm or "@" not in frm:
        return "drop", "mittente mancante", "info"
    if frm in own:
        return "drop", "mandata da una nostra casella", "info"
    if _matches(frm, prefs.get("deny_senders") or []):
        return "drop", "mittente bloccato", "info"
    if _matches(frm, prefs.get("vip_senders") or []):
        return "vip", "mittente importante (VIP)", "warning"
    if _matches(frm, prefs.get("digest_senders") or []) and not _has_word(subj, prefs.get("important_keywords") or []):
        return "digest", "mittente spostato nel riepilogo (un tuo consiglio accettato)", "info"
    if known_sender:
        cat, why = mail_rules.heuristic_category(headers, known_sender=True, folder=folder)
        if cat == "spam":
            return "drop", f"spam ({why})", "info"
        kw = _has_word(subj, prefs.get("important_keywords") or [])
        if cat == "notification":              # automated even though saved as a contact (a shop, a bank)
            return ("triage", f"notifica con parola importante «{kw}»", "info") if kw else \
                   ("digest", "notifica automatica", "info")
        if mail_rules.is_list(headers) and not kw:
            return "digest", "contatto in rubrica con intestazioni di lista (mai scartata)", "info"
        return "triage", "mittente in rubrica", "info"
    cat, why = mail_rules.heuristic_category(headers, folder=folder)
    if cat == "spam":
        return "drop", f"spam ({why})", "info"
    if cat == "newsletter":
        return "drop", "newsletter o lista", "info"
    if _PROMO.search(subj) and not _has_word(subj, prefs.get("important_keywords") or []):
        return "drop", "promozione", "info"
    if cat == "notification":
        kw = _has_word(subj, prefs.get("important_keywords") or [])
        if kw:
            return "triage", f"notifica con parola importante «{kw}»", "info"
        return "digest", "notifica automatica", "info"
    if mail_rules.automated_reason(headers, tuple(own)):
        return "digest", "messaggio automatico", "info"
    kw = _has_word(subj, prefs.get("important_keywords") or [])
    return "triage", (f"parola importante «{kw}»" if kw else "mail da una persona"), "info"


def thread_key(headers: Dict[str, str], fallback: str) -> str:
    """One thread = one event: the root of References, then In-Reply-To, then
    the own Message-ID, then sender + subject without «Re:»."""
    refs = re.findall(r"<[^>]+>", headers.get("references") or "")
    if refs:
        return refs[0]
    irt = re.findall(r"<[^>]+>", headers.get("in-reply-to") or "")
    if irt:
        return irt[0]
    mid = (headers.get("message-id") or "").strip()
    if mid:
        return mid[:300]
    subj = re.sub(r"^(?:\s*(?:re|r|fwd?|tr|aw)\s*:\s*)+", "", headers.get("subject") or "", flags=re.I)
    return "s:" + hashlib.sha1(f"{mail_rules.addr_of(headers.get('from') or '')}|{subj.strip().lower()}|"
                               f"{fallback}".encode("utf-8", "replace")).hexdigest()[:20]


# ── infra alerts ────────────────────────────────────────────────────────────

_OK = {"ok", "success", "succeeded", "up", "resolved", "info", ""}
_NUM = re.compile(r"\d+")


def _norm(text: str) -> str:
    """Numbers out (a disk at 91 % and at 92 % is the same alert)."""
    return _NUM.sub("#", " ".join((text or "").lower().split()))[:200]


def infra(payload: Dict[str, Any], prefs: Dict[str, Any]) -> Dict[str, Any]:
    """A body of the infra push webhook → `{verdict, rule, severity, key,
    title, body}`. `verdict` adds `resolve` (a Healthchecks «up» or a success
    of the same job: the waiting «down» is closed without any LLM)."""
    def s(k: str, n: int = 600) -> str:
        return str(payload.get(k) or "").strip()[:n]
    from ..internal import infra_message
    text, title = infra_message(payload)
    prio = str(payload.get("priority_hint") or payload.get("priority") or "").lower()
    if "event_type" in payload:
        key = "hc:" + (s("job", 120) or "?").lower()
        kind = "up" if s("event_type").lower() != "down" else "down"
    elif s("message"):
        key = "msg:" + hashlib.sha1(_norm(s("title", 120) or s("message", 200)).encode()).hexdigest()[:16]
        kind = "fail"
    else:
        name, status = s("name", 120).lower() or "job", s("status", 40).lower()
        key = "job:" + name
        kind = "update" if s("source", 40).lower() == "diun" else ("up" if status in _OK else "down")
        if kind == "update":
            key = "diun:" + hashlib.sha1(_norm(s("output", 200)).encode()).hexdigest()[:16]
    out = {"key": key, "title": title or "Infrastruttura", "body": text or "", "severity": "warning"}
    if kind == "up" or text is None and kind != "update":
        return {**out, "verdict": "resolve", "rule": "esito positivo: chiude l'avviso in attesa",
                "severity": "info"}
    blob = f"{title}\n{text}"
    if prio in ("critical", "urgent", "max", "5") or _has_sub(blob, prefs.get("infra_critical") or []):
        out["severity"] = "critical"
    if kind == "update":
        return {**out, "verdict": "digest", "rule": "aggiornamento disponibile", "severity": "info"}
    benign = _has_sub(blob, prefs.get("infra_benign") or [])
    if benign and out["severity"] != "critical":
        return {**out, "verdict": "digest", "rule": f"avviso noto come innocuo «{benign}»", "severity": "info"}
    return {**out, "verdict": "triage", "rule": "guasto da analizzare"}


def _has_sub(text: str, items: Iterable[str]) -> Optional[str]:
    t = (text or "").lower()
    for it in items or ():
        it = (it or "").strip().lower()
        if it and it in t:
            return it
    return None


# ── documents and calendar ──────────────────────────────────────────────────

def document(doc: Dict[str, Any]) -> Decision:
    tags = [str(t).lower() for t in doc.get("tags") or []]
    if "nobrain" in tags:
        return "drop", "documento escluso (tag nobrain)", "info"
    return "triage", "documento nuovo", "info"


def _dt(v: str, tz: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=tz) if d.tzinfo is None else d.astimezone(tz)


def conflicts(events: List[Dict[str, Any]], tz: Any) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Pairs of timed events that overlap (all-day events never conflict)."""
    timed = []
    for ev in events or []:
        if ev.get("all_day"):
            continue
        a = _dt(ev.get("start") or "", tz)
        if a is None:
            continue
        b = _dt(ev.get("end") or "", tz) or a + timedelta(hours=1)
        if b > a:
            timed.append((a, b, ev))
    timed.sort(key=lambda x: x[0])
    out = []
    for i, (a1, b1, e1) in enumerate(timed):
        for a2, b2, e2 in timed[i + 1:]:
            if a2 >= b1:
                break
            out.append((e1, e2))
    return out


# ── time windows ────────────────────────────────────────────────────────────

def _hm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def in_quiet(now: datetime, start: str, end: str) -> bool:
    a, b, t = _hm(start), _hm(end), now.time()
    if a == b:
        return False
    return (a <= t < b) if a < b else (t >= a or t < b)


def quiet_end(now: datetime, start: str, end: str) -> datetime:
    """The next end of the quiet hours after `now` (when `now` is inside them)."""
    b = _hm(end)
    cand = now.replace(hour=b.hour, minute=b.minute, second=0, microsecond=0)
    return cand if cand > now else cand + timedelta(days=1)
