# SPDX-License-Identifier: MPL-2.0
"""Deterministic mail rules: cheap triage and locks.

Everything here is code, not model: it decides BEFORE the LLM (triage) or INSTEAD
OF the model (may I send? did the user confirm? is it an automatic mail
that must not be replied to?). The model cannot talk a regex into anything.
"""
from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

CATEGORIES = ("spam", "important", "personal", "newsletter", "notification", "work")
LABELS = {"spam": "spam", "important": "importanti", "personal": "personali",
          "newsletter": "newsletter", "notification": "notifiche", "work": "lavoro",
          "unknown": "da guardare"}

_AUTOMATED_LOCAL = re.compile(
    r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|ne[-_.]?pas[-_.]?repondre|"
    r"mailer[-_.]?daemon|postmaster|bounces?|notifications?|notify|alerts?|"
    r"news(?:letter)?|info(?:rmations)?|marketing|automat\w*|system|daemon|root)(?:[+._-].*)?$",
    re.I)
_NOTIF_LOCAL = re.compile(r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|notifications?|"
                          r"notify|alerts?|ne[-_.]?pas[-_.]?repondre|mailer[-_.]?daemon|postmaster)",
                          re.I)


def _h(headers: Dict[str, str], name: str) -> str:
    return (headers.get(name.lower()) or "").strip()


def addr_of(v: str) -> str:
    m = re.search(r"<([^>]+)>", v or "")
    a = (m.group(1) if m else (v or "")).strip().strip('"').lower()
    return a.split()[0] if a else ""


def auth_fail(headers: Dict[str, str]) -> bool:
    """SPF and DKIM both failed, or DMARC failed, according to the server that
    received the mail (Authentication-Results)."""
    ar = _h(headers, "Authentication-Results").split("\n", 1)[0].lower()      # the topmost header only (see `ar_provenance_reason`)
    if not ar:
        return False
    if re.search(r"\bdmarc=fail\b", ar):
        return True
    return bool(re.search(r"\bspf=(?:fail|softfail)\b", ar) and re.search(r"\bdkim=(?:fail|none)\b", ar))


def _aligned(a: str, b: str) -> bool:
    """Relaxed DMARC-style alignment: same domain, or one is a subdomain of the other."""
    a, b = (a or "").strip().lower().strip("."), (b or "").strip().lower().strip(".")
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


ORDER_KEY = "x-eri-order"        # set by `himalaya.parse_read` ONLY: the header names in the order the message has them, space separated
_SUBMISSION = re.compile(r"\besmtpsa\b|\bauthenticated\b|\bsmtp-auth\b|\bsubmissions?\b|\bauth=", re.I)


def ar_provenance_reason(headers: Dict[str, str]) -> Optional[str]:
    """Why an Authentication-Results header must be treated as ABSENT, or None when it may be read (fail closed).

    Our server writes ONE trace block at the top of mail it receives: its `Received:` and, right after it, its own
    `Authentication-Results:` (then Received-SPF, spam headers). Anything the sender wrote sits further down. So the header may be read
    only when (a) at least one `Received:` exists, (b) the topmost `Received:` comes first and the topmost Authentication-Results follows
    it with NO other `Received:` between them (same block, added by our MX), (c) the topmost `Received:` shows no submission marker
    (ESMTPSA, authenticated, submission: a message handed in with a mailbox login carries whatever the sender wrote), and (d) no
    Authentication-Results sits ABOVE that `Received:`. The authserv-id check is separate (`auth_reason`). Limit, by design: if our own
    header is missing and a sender-written one sits directly after our `Received:` block with our id, it cannot be told apart; the server
    must strip sender-supplied Authentication-Results, this check is the second lock. Without header order (a hand-built dict) only
    (a) and (c) apply."""
    rec = (headers.get("received") or "").strip()
    if not rec:
        return "no Received header: cannot tell where the message entered"
    if _SUBMISSION.search(rec.split("\n", 1)[0]):
        return "authenticated submission (a local mailbox login), not mail received from outside"
    order = (headers.get(ORDER_KEY) or "").split()
    if order and "authentication-results" in order and "received" in order:
        r0, a0 = order.index("received"), order.index("authentication-results")
        if a0 < r0:
            return "Authentication-Results above our first Received header (not written by our server)"
        if "received" in order[r0 + 1:a0]:
            return "another Received header sits between our Received and the Authentication-Results (not one trace block)"
    return None


_AR_RES = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([a-z]+)([^;]*)", re.I)
_AR_PROP = re.compile(r"(?:header\.d|header\.from|smtp\.mailfrom)\s*=\s*\"?<?(?:[^@\s;\">]*@)?([a-z0-9.-]+)", re.I)


def auth_reason(headers: Dict[str, str], require: bool = True, authserv: str = "") -> Optional[str]:
    """FAIL-CLOSED sender verification, from the Authentication-Results our own MX stamped.

    Returns the reason NOT to trust the sender, or None when the mail is positively authenticated:
    at least one `dkim=pass` or `spf=pass` whose domain (header.d / smtp.mailfrom, when stated) is
    aligned with the From domain, and no `dmarc=fail`. A missing header is a rejection unless
    `require` is false (then only an explicit failure rejects, the pre-2026-12 behaviour).
    `authserv`, when set, must be the authserv-id the header starts with: a forged header added
    by the sender does not carry our MX's id (a sender-supplied line is never at the top)."""
    ar = _h(headers, "Authentication-Results")
    if authserv and ar:
        bad = ar_provenance_reason(headers)
        if bad:
            return f"Authentication-Results not trusted: {bad}"
    if authserv:
        # Repeated headers are joined with a newline by `himalaya.parse_read`: with a pinned authserv-id only the TOPMOST one
        # (stamped by our MX) counts, a second header the sender added can never contribute a `dkim=pass`.
        ar = ar.split("\n", 1)[0].strip()
    if not ar:
        return "autenticazione assente (nessun Authentication-Results)" if require else None
    if authserv and ar.split(";", 1)[0].strip().lower() != authserv.strip().lower():
        return "Authentication-Results not from our server"
    if auth_fail(headers):
        return "SPF/DKIM/DMARC falliti"
    if not require:
        return None
    frm_dom = addr_of(_h(headers, "From")).rpartition("@")[2]
    ok = False
    for method, result, rest in _AR_RES.findall(ar):
        method, result = method.lower(), result.lower()
        if method == "dmarc" and result != "pass" and result != "none":
            return "DMARC failed"
        if method in ("spf", "dkim") and result == "pass":
            m = _AR_PROP.search(rest)
            if m is None or _aligned(m.group(1), frm_dom):
                ok = True
    return None if ok else "SPF/DKIM not verified or not aligned with the sender"


def addr_matches(addr: str, patterns) -> bool:
    """`addr` against a list of rules: `user@host` (exact) or `domain` / `@domain` / `*.domain`
    (that domain and its subdomains)."""
    addr = (addr or "").strip().lower()
    dom = addr.rpartition("@")[2]
    for p in patterns or ():
        p = p.strip().lower()
        if not p:
            continue
        if "@" in p and not p.startswith("@"):
            if addr == p:
                return True
            continue
        p = p.lstrip("@").lstrip("*").lstrip(".")
        if p and (dom == p or dom.endswith("." + p)):
            return True
    return False


_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069]+")


def strip_ctrl(s: str, limit: int) -> str:
    """Control characters (CR/LF included) and bidi tricks to a space; length capped. Keeps URLs."""
    return re.sub(r"\s+", " ", _CTRL.sub(" ", str(s or ""))).strip()[:limit]


def clean_text(s: str, limit: int) -> str:
    """Attacker-controlled text for a human-facing notification: control characters (CR/LF
    included) and bidi tricks become a space, URLs are neutralised, length is capped."""
    s = _URL.sub("[link]", str(s or ""))
    s = _CTRL.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def spam_flag(headers: Dict[str, str]) -> bool:
    return (_h(headers, "X-Spam-Flag").upper().startswith("YES")
            or _h(headers, "X-Spam-Status").lower().startswith("yes"))


def is_list(headers: Dict[str, str]) -> bool:
    prec = _h(headers, "Precedence").lower()
    return bool(_h(headers, "List-Unsubscribe") or _h(headers, "List-Id")
                or prec in ("bulk", "list", "junk"))


def automated_reason(headers: Dict[str, str], own: Tuple[str, ...] = ()) -> Optional[str]:
    """Reason NOT to auto-reply, or None. Order: anti-loop
    first of all (ourselves, automatic replies), then lists and spam."""
    frm = addr_of(_h(headers, "From"))
    rto = addr_of(_h(headers, "Reply-To"))
    if not frm or "@" not in frm:
        return "mittente mancante"
    if frm in own or (rto and rto in own):
        return "mandata da una nostra casella"
    auto = _h(headers, "Auto-Submitted").lower()
    if auto and auto != "no":
        return "risposta automatica (Auto-Submitted)"
    if _h(headers, "X-Auto-Response-Suppress"):
        return "chiede di non rispondere (X-Auto-Response-Suppress)"
    if _h(headers, "Return-Path") == "<>":
        # Empty Return-Path = bounce/delivery notification (RFC 5321). Entirely
        # absent is not a clue.
        return "rimbalzo (Return-Path vuoto)"
    ct = _h(headers, "Content-Type").lower()
    if "multipart/report" in ct or "delivery-status" in ct:
        return "rapporto di consegna"
    if is_list(headers):
        return "lista o newsletter"
    local = frm.split("@")[0]
    if _AUTOMATED_LOCAL.match(local):
        return "indirizzo automatico"
    if spam_flag(headers) or auth_fail(headers):
        return "probabile spam"
    return None


def heuristic_category(headers: Dict[str, str], *, known_sender: bool = False,
                       folder: str = "INBOX") -> Tuple[Optional[str], str]:
    """(categoria, motivo) dalle sole intestazioni; categoria None = decide l'LLM."""
    if "junk" in folder.lower() or "spam" in folder.lower():
        return "spam", "cartella spam"
    if spam_flag(headers):
        return "spam", "segnato dal filtro antispam"
    if auth_fail(headers) and not known_sender:
        return "spam", "SPF/DKIM/DMARC falliti"
    frm = addr_of(_h(headers, "From"))
    local = frm.split("@")[0] if "@" in frm else frm
    auto = _h(headers, "Auto-Submitted").lower()
    if auto and auto != "no":
        return "notification", "generata automaticamente"
    if is_list(headers) and not known_sender:
        if _NOTIF_LOCAL.match(local) and _h(headers, "List-Id"):
            return "notification", "mittente automatico"       # a service's own events (CI, alerts) carry List-Id but are not a newsletter
        return "newsletter", "lista/disiscrizione"
    if _NOTIF_LOCAL.match(local):
        return "notification", "mittente automatico"
    if known_sender:
        return "personal", "mittente in rubrica"
    return None, ""


# ── serrature dell'invio ────────────────────────────────────────────────────

# EXPLICIT order to send in the user's message of THIS turn.
SEND_ORDER = re.compile(
    r"(?<![a-zà-ù])(?:invia|inviala|invialo|inviagli|inviale|manda|mandala|mandalo|mandagli|"
    r"mandale|spedisci|spediscila|rispondi|rispondigli|rispondile|scrivi|scrivigli|scrivile|"
    r"inoltra|inoltrala|send|reply|envoie|envoyer|réponds|repond|répondre|écris)", re.I)

# Confirmation in the turn FOLLOWING the draft: it must begin with a yes.
CONFIRM = re.compile(
    r"^\s*(?:s[iì]+|ok(?:ay)?|va bene|conferm\w*|invia\w*|manda\w*|procedi|vai|certo|esatto|"
    r"yes|oui|d'accord|go)\b", re.I)
NEGATION = re.compile(r"(?<![a-zà-ù])(?:no|non|annulla|aspetta|ferma|stop|cambia|modifica|"
                      r"correggi|lascia perdere|non inviare|pas|attends|annule)(?![a-zà-ù])", re.I)


def explicit_send_order(user_text: str) -> bool:
    return bool(SEND_ORDER.search(user_text or ""))


def is_confirmation(user_text: str) -> bool:
    t = (user_text or "").strip()
    return bool(t) and len(t) <= 120 and bool(CONFIRM.match(t)) and not NEGATION.search(t)
