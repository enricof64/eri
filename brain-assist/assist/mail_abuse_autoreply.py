# SPDX-License-Identifier: MPL-2.0
"""The ONE fixed automatic reply of a report-intake mailbox (the abuse@ address).

Why here and not in the mail server: a server-side vacation action sends with a null envelope sender, which an outbound relay
may refuse. The assistant's mail job sends through the mailbox's own account instead, so the envelope sender is the mailbox itself.

What goes out is a FIXED text (no model, nothing quoted from the incoming mail, subject = `Re: <fixed subject>`), and only when
every one of these holds:

- the feature flag `MAIL_ABUSE_AUTOREPLY` is on (default OFF) and the job is live (not a dry run);
- the verdict is `abuse_report` or `other` (never `prompt_injection` or `spam`);
- the sender is a real external person: nothing automatic (Auto-Submitted other than `no`, Precedence bulk|list|junk, List-Id,
  List-Unsubscribe, X-Auto-Response-Suppress, null Return-Path, delivery reports, auto-reply subjects, no-reply / mailer-daemon /
  postmaster style senders) and nothing from our own domain;
- the sender has not had a reply in the last 7 days (persisted store keyed by a hash of the lower-cased address, pruned after 7 days);
- the global hourly cap is not reached.

The store and the audit rows carry hashes, counts and codes: never an address, a subject or a body.

Configuration (no secrets here: the mailbox credential stays in the mail config, referenced by account name):
  MAIL_ABUSE_AUTOREPLY            on|off, default off
  MAIL_ABUSE_AUTOREPLY_TEXT_FILE  path to a JSON file {"subject": "...", "body": "..."}: the real wording lives in the private
                                  deployment config. Missing or invalid file -> the generic default below.
  MAIL_ABUSE_AUTOREPLY_STATE      de-dup store, default /data/mail_abuse_autoreply.json
  MAIL_ABUSE_AUTOREPLY_MAX_PER_HOUR  global cap, default 10
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import mail_rules

log = logging.getLogger("assist.mail_abuse_autoreply")

WINDOW_S = 7 * 86400
ELIGIBLE = ("abuse_report", "other")
DEFAULT_SUBJECT = "Your report has been received"
DEFAULT_BODY = (
    "Hello,\n\n"
    "this is an automatic message: your report was received and has been passed on to the person in charge. "
    "It will be looked at, but this address does not send individual answers and nothing is promised by this message.\n\n"
    "Please do not reply to this message; one automatic message is sent per sender per week at most.\n"
)
_AUTO_SUBJECT = re.compile(r"^\s*(?:auto(?:matic)?\s*(?:reply|response)?\s*:|automatic reply|out of office|undeliverable|"
                           r"delivery status|returned mail|mail delivery failed|failure notice)", re.I)
_LOCAL_EXTRA = re.compile(r"^(?:mailer[-_.]?daemon|postmaster|no[-_.]?reply|do[-_.]?not[-_.]?reply|abuse|bounces?)(?:[+._-].*)?$", re.I)


def enabled() -> bool:
    return os.getenv("MAIL_ABUSE_AUTOREPLY", "").strip().lower() in ("1", "true", "yes", "on")


def _state_path() -> str:
    return os.getenv("MAIL_ABUSE_AUTOREPLY_STATE", "/data/mail_abuse_autoreply.json")


def _max_per_hour() -> int:
    try:
        return max(1, int(os.getenv("MAIL_ABUSE_AUTOREPLY_MAX_PER_HOUR", "10")))
    except ValueError:
        return 10


def text() -> Tuple[str, str]:
    """(subject, body) of the fixed reply. A single line subject, a plain body; anything wrong with the file -> the default."""
    path = os.getenv("MAIL_ABUSE_AUTOREPLY_TEXT_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            s, b = str(d.get("subject") or "").strip(), str(d.get("body") or "").strip()
            if s and b and not any(c in s for c in "\r\n") and len(s) <= 150 and len(b) <= 4000:
                return s, b + "\n"
            log.warning("abuse autoreply text file is invalid: using the default text")
        except (OSError, ValueError, AttributeError):
            log.warning("abuse autoreply text file is unreadable: using the default text")
    return DEFAULT_SUBJECT, DEFAULT_BODY


def sender_key(addr: str) -> str:
    return hashlib.sha256((addr or "").strip().lower().encode("utf-8")).hexdigest()


def _load() -> Dict[str, Any]:
    try:
        with open(_state_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("senders"), dict):
            return {"senders": {str(k): float(v) for k, v in d["senders"].items()},
                    "sent": [float(t) for t in d.get("sent") or []]}
    except (OSError, ValueError, TypeError):
        pass
    return {"senders": {}, "sent": []}


def _save(st: Dict[str, Any]) -> bool:
    p = _state_path()
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        os.replace(tmp, p)
        return True
    except OSError:
        log.warning("abuse autoreply store not writable")
        return False


def _prune(st: Dict[str, Any], now: float) -> None:
    st["senders"] = {k: t for k, t in st["senders"].items() if now - t < WINDOW_S}
    st["sent"] = [t for t in st["sent"] if now - t < 3600]


def _domain(addr: str) -> str:
    return addr.rpartition("@")[2].lower()


def skip_reason(headers: Dict[str, str], subject: str, sender: str, own: Tuple[str, ...], own_domains: Tuple[str, ...]) -> Optional[str]:
    """Why this mail must NOT get the reply (a code), or None. Fail closed: anything doubtful is a reason."""
    h = {k.lower(): (v or "").strip() for k, v in (headers or {}).items()}
    if not sender or "@" not in sender or not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+", sender):
        return "no_sender"
    frm = mail_rules.addr_of(h.get("from", ""))
    if frm and frm != sender:
        return "sender_mismatch"
    if "return-path" in h and h["return-path"] in ("<>", ""):
        return "null_return_path"
    auto = h.get("auto-submitted", "").lower()
    if auto and auto != "no":
        return "auto_submitted"
    if h.get("precedence", "").lower() in ("bulk", "list", "junk", "auto_reply"):
        return "precedence"
    if h.get("list-id") or h.get("list-unsubscribe") or h.get("list-post"):
        return "list"
    if h.get("x-auto-response-suppress") or h.get("x-autoreply") or h.get("x-autorespond") or h.get("x-autogenerated"):
        return "auto_marker"
    ct = h.get("content-type", "").lower()
    if "multipart/report" in ct or "delivery-status" in ct:
        return "delivery_report"
    if _AUTO_SUBJECT.match(subject or ""):
        return "auto_subject"
    local = sender.split("@")[0]
    if _LOCAL_EXTRA.match(local) or mail_rules._AUTOMATED_LOCAL.match(local):
        return "automated_sender"
    if sender in own or _domain(sender) in own_domains:
        return "own_domain"
    return None


def decide(verdict: str, headers: Dict[str, str], subject: str, sender: str, own: Tuple[str, ...], own_domains: Tuple[str, ...],
           now: Optional[float] = None) -> Tuple[bool, str]:
    """(send?, code). Does NOT record anything; call `reserve` right before sending."""
    if verdict not in ELIGIBLE:
        return False, "verdict"
    why = skip_reason(headers, subject, sender, own, own_domains)
    if why:
        return False, why
    now = now if now is not None else time.time()
    st = _load()
    _prune(st, now)
    if sender_key(sender) in st["senders"]:
        return False, "already_replied"
    if len(st["sent"]) >= _max_per_hour():
        return False, "hourly_cap"
    return True, "ok"


def reserve(sender: str, now: Optional[float] = None) -> bool:
    """Record the reply BEFORE it is sent (a crash or a failed send never causes a second reply). False if it could not be persisted."""
    now = now if now is not None else time.time()
    st = _load()
    _prune(st, now)
    st["senders"][sender_key(sender)] = now
    st["sent"].append(now)
    return _save(st)


def build(acc: Any, sender: str, headers: Dict[str, str], build_message) -> Any:
    """The outgoing message: fixed subject and body, threading headers, RFC 3834 markers. `build_message` is himalaya.build_message."""
    subject, body = text()
    mid = (headers.get("message-id") or "")[:300]
    m = build_message(acc, [sender], f"Re: {subject}", body, in_reply_to=mid, references=(headers.get("references") or "")[:600],
                      auto_reply=True)
    m["Precedence"] = "bulk"
    return m
