"""The event funnel's classification layer (SPEC §226): pure functions, no I/O,
no model, no clock. Stage 0 stays in `rules.py` (header evidence, owner lists);
this module adds on top of it the SENDER CLASS (a coarse label, never the
address) and, from phase 2, the promotion path.

Everything a decision produces is a class id or a number, never text taken
from a message: that is what lets the audit trail, the shadow counters and the
golden set exist without keeping any mail content.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Sequence

from .. import mail_rules
from . import rules

# stage-0 verdicts (rules.py) -> funnel verdicts (design §3.2); `vip` is an
# urgent mail whose reason is the owner's list
VERDICT = {"drop": "drop", "digest": "digest", "triage": "batch", "vip": "urgent"}

SENSITIVE = ("automated-security", "automated-financial", "automated-health", "automated-travel",
             "automated-delivery")
_TOKEN = re.compile(r"[^a-z0-9]+")

# Prefixes of the words of an address (local part and domain). Generic words only:
# a class is a hint for the audit and the score, never an identity.
_CLASS_WORDS = (
    ("automated-security", ("security", "sicurezza", "securite", "fraud", "antifrod", "verify", "2fa")),
    ("automated-financial", ("banc", "bank", "banque", "card", "carta", "credit", "pay", "assicur", "insur",
                             "assuran", "financ", "invest", "broker", "mutuo", "loan", "fisc", "impot", "pension")),
    ("automated-health", ("clinic", "medic", "health", "salut", "sanit", "ospedal", "hospital", "hopital",
                          "pharma", "farmac", "dent", "doctor", "dottor")),
    ("automated-travel", ("airline", "airway", "aere", "volo", "flight", "travel", "viagg", "voyage", "train",
                          "trenit", "sncf", "rail", "hotel", "booking")),
    ("automated-delivery", ("corrier", "courier", "colis", "parcel", "deliver", "spedizion", "shipping", "poste")),
)


def _tokens(addr: str) -> list:
    return [t for t in _TOKEN.split((addr or "").lower()) if t]


def sender_class(headers: Dict[str, str], prefs: Dict[str, Any], own: Sequence[str] = (),
                 known: bool = False) -> str:
    """vip | person | list | automated-security | -financial | -health | -travel |
    -delivery | -other | unknown. Header and list reads only (no body)."""
    frm = mail_rules.addr_of(headers.get("from") or "")
    if not frm or "@" not in frm:
        return "unknown"
    if rules._matches(frm, prefs.get("vip_senders") or []):
        return "vip"
    if known:
        return "person"
    if mail_rules.is_list(headers):
        return "list"
    auto = bool(mail_rules.automated_reason(headers, tuple(own))) or \
        (headers.get("auto-submitted") or "").strip().lower() not in ("", "no")
    if not auto:
        return "unknown"
    toks = _tokens(frm)
    for cls, words in _CLASS_WORDS:
        if any(t.startswith(w) for t in toks for w in words):
            return cls
    return "automated-other"


def classify_mail(headers: Dict[str, str], prefs: Dict[str, Any], own: Sequence[str] = (),
                  folder: str = "INBOX", known: bool = False) -> Dict[str, Any]:
    """Stage 0 plus the sender class. `known` = the sender is one of the
    person's contacts. Returns class ids and numbers only (see module doc)."""
    v0, rule, sev = rules.mail(headers, prefs, own, folder, known_sender=known)
    sc = sender_class(headers, prefs, own, known)
    return {"verdict": VERDICT[v0], "stage0": v0, "rule": rule, "severity": sev, "sender_class": sc,
            "why": {"s0": v0, "rule": rule[:80], "sc": sc, "known": bool(known)}}


def verdict_of_document(doc: Dict[str, Any]) -> Dict[str, Any]:
    v, rule, sev = rules.document(doc)
    return {"verdict": "drop" if v == "drop" else "batch", "stage0": v, "rule": rule, "severity": sev,
            "sender_class": "document", "why": {"s0": v, "rule": rule[:80], "sc": "document"}}

