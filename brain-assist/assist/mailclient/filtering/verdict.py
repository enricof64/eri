# SPDX-License-Identifier: MPL-2.0
"""The ONE verdict pipeline of the mail filter, pure functions: facts in, a verdict out. No network, no store, no clock.

It does not rebuild any layer. Layers 0-2 are `mail_triage.classify` (owner feedback, provider labels and bulk headers, the sender's
relationship); the phishing prefilter and the clamp are the M6 triage's (`ai/triage.py`); what this module adds is what neither used
to consume together: the mail server's OWN spam verdict (`X-Spam-Status` flag and score) and SPF/DKIM/DMARC from the
`Authentication-Results` the server stamped (only when `mail_rules.ar_provenance_reason` says the header is the server's own).

Order, first answer wins, and a mail can never talk itself into or out of a label:
  0 owner feedback: a blocked sender is `spam`; an allowed one is kept (`fyi`, counted as a known person)
  1 phishing: failed authentication AND a lure for credentials or money, from nobody the person knows -> `phishing_suspected`
  2 the server's spam flag or score, failed authentication without a lure, the provider's spam folder
  3 relationship: contact, written to before, thread with an owner message -> `fyi` with the signal `known`
  4 provider labels and bulk headers -> newsletter, promotions, updates
  5 nothing decided -> `None`: only now the local model is asked (`ai/triage.py`), and its answer is clamped by the same code rules.
The text of the mail is read only for the lure test and, in step 5, by the model inside a DATA block. A sender cannot influence steps
0-4 with words, only with headers the server itself wrote.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from ... import mail_rules, mail_triage
from ..ai import triage as TR

#: Labels the filter speaks: the M6 labels plus `spam` (only layers 0-2 give it; the model never does).
LABELS = TR.LABELS + ("spam",)
BUCKET = {"spam": "spam", "phishing_suspected": "phishing", "promotions": "promotions", "newsletter": "newsletter", "updates": "updates"}
JUNK = ("spam", "promotions", "newsletter", "updates")
_SCORE = re.compile(r"\bscore\s*=\s*(-?\d+(?:\.\d+)?)", re.I)
_AR = {k: re.compile(rf"\b{k}\s*=\s*([a-z]+)", re.I) for k in ("spf", "dkim", "dmarc")}


def spam_score_max() -> float:
    try:
        return float(os.getenv("MAIL_FILTER_SPAM_SCORE") or 8.0)
    except ValueError:
        return 8.0


def min_sort_conf() -> float:
    try:
        return max(0.5, min(1.0, float(os.getenv("MAIL_FILTER_MIN_CONF") or 0.7)))
    except ValueError:
        return 0.7


@dataclass
class FV:
    label: str
    conf: float
    reason: str                         # a short code, never content
    layer: int                          # 0 owner, 1 rules and headers and relationship, 2 model (the M6 numbering)
    signals: Tuple[str, ...] = ()

    @property
    def bucket(self) -> str:
        return BUCKET.get(self.label, "keep")

    def known(self) -> bool:
        return "known" in self.signals or "owner_allow" in self.signals


def header_facts(headers: Dict[str, str]) -> Dict[str, Any]:
    """What the headers say, fail closed: an `Authentication-Results` that is not provably the receiving server's own is ABSENT."""
    ar_ok = mail_rules.ar_provenance_reason(headers) is None
    ar = (headers.get("authentication-results") or "").split("\n", 1)[0] if ar_ok else ""
    auth = {}
    for k, rx in _AR.items():
        m = rx.search(ar)
        v = m.group(1).lower() if m else "none"
        auth[k] = "fail" if v in ("fail", "softfail") else ("pass" if v == "pass" else "none")
    status = headers.get("x-spam-status") or ""
    sc = _SCORE.search(status) or re.match(r"\s*(-?\d+(?:\.\d+)?)", headers.get("x-spam-score") or "")
    try:
        score: Optional[float] = float(sc.group(1)) if sc else None
    except ValueError:
        score = None
    return {"auth": auth, "auth_fail": ar_ok and mail_rules.auth_fail(headers), "auth_seen": bool(ar), "spam_flag": mail_rules.spam_flag(headers),
            "spam_score": score, "list": bool(headers.get("list-id") or headers.get("list-unsubscribe")),
            "reply_to": mail_rules.addr_of(headers.get("reply-to", ""))}


def item_of(*, mid: str, from_name: str, from_addr: str, subject: str, snippet: str, hf: Dict[str, Any], list_id: str = "", known: bool = False) -> Dict[str, Any]:
    """The M6 triage item built from stored facts (what `ai/triage.py` takes)."""
    return {"id": mid, "from_name": from_name, "from_addr": from_addr, "subject": subject, "text": snippet, "snippet": snippet,
            "list_id": list_id or ("list" if hf.get("list") else ""), "list_unsubscribe": "", "auth": hf.get("auth") or {},
            "reply_to": hf.get("reply_to") or "", "is_contact": bool(known), "replied_before": False}


def decide(item: Dict[str, Any], hf: Dict[str, Any], legacy: Optional[mail_triage.Verdict]) -> Optional[FV]:
    """Steps 0-4 above. `legacy` is `mail_triage.classify`'s answer (it already ran the owner's feedback first)."""
    sig = TR.signals(item)
    if hf.get("auth_fail"):                                    # the provenance guard of `header_facts` decides what counts
        sig["auth_fail"] = True
    elif not hf.get("auth_seen"):
        sig["auth_fail"] = False
    flags = tuple(k for k in ("auth_fail", "reply_mismatch", "lure", "known", "bulk", "steering") if sig.get(k))
    if legacy is not None and legacy.layer == 0 and legacy.label == "spam":
        return FV("spam", 1.0, legacy.reason, 0, ("owner_block",))
    pre = TR.prefilter(sig)
    if pre:
        return FV(pre[0], pre[1], pre[2], 1, flags)
    if legacy is not None and legacy.layer == 0:
        return FV("fyi", 1.0, legacy.reason, 0, ("owner_allow", "known"))
    known = sig["known"]
    if hf.get("spam_flag"):
        return FV("fyi", 0.5, "server_spam_flag_known_sender", 1, flags + ("server_spam",)) if known else FV("spam", 0.9, "server_spam_flag", 1, flags + ("server_spam",))
    sc = hf.get("spam_score")
    if sc is not None and sc >= spam_score_max():
        return FV("fyi", 0.5, "server_spam_score_known_sender", 1, flags + ("server_spam",)) if known else FV("spam", 0.75, "server_spam_score", 1, flags + ("server_spam",))
    if legacy is None:
        return None
    if legacy.label == "spam":
        return FV("spam", legacy.confidence, legacy.reason, 1, flags)
    if legacy.label == "people":
        return FV("fyi", legacy.confidence, legacy.reason, 1, tuple(sorted(set(flags) | {"known"})))
    if known and not sig["bulk"]:
        return FV("fyi", 0.6, "known_sender", 1, tuple(sorted(set(flags) | {"known"})))
    mapped = {"newsletter": "newsletter", "promo": "promotions", "transactional": "updates", "notification": "updates"}.get(legacy.label)
    if mapped:
        return FV(mapped, legacy.confidence, legacy.reason, 1, flags)
    return None


def from_model(label: str, conf: float, reason: str, flags: Tuple[str, ...]) -> FV:
    return FV(label, conf, reason, 2, flags)


def decided_dict(fv: FV) -> Dict[str, Any]:
    return {"label": fv.label, "confidence": fv.conf, "reason": fv.reason, "layer": fv.layer, "signals": list(fv.signals)}


# ── what a verdict means for a push ─────────────────────────────────────────

def worth_a_push(label: Optional[str], signals: Tuple[str, ...] = ()) -> str:
    """`important_only`: `yes` (needs_reply, important, a known person), `no` (everything else, phishing never), `unknown` (no verdict yet)."""
    if label is None:
        return "unknown"
    if label == "phishing_suspected":
        return "no"
    if label in ("needs_reply", "important"):
        return "yes"
    if label == "fyi" and ("known" in signals or "owner_allow" in signals):
        return "yes"
    return "no"
