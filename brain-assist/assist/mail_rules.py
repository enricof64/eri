# SPDX-License-Identifier: MPL-2.0
"""Deterministic mail rules: cheap triage and locks.

Everything here is code, not model: it decides BEFORE the LLM (triage) or INSTEAD
OF the model (may I send? did the user confirm? is it an automatic mail
that must not be replied to?). The model cannot talk a regex into anything.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Dict, List, Optional, Tuple

from . import instance as _inst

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


def _strip_comments(s: str) -> str:
    """RFC 5322 CFWS comments (nested, with backslash escapes) removed from `s`; quoted strings are kept as they are."""
    out, depth, quoted, esc = [], 0, False, False
    for ch in s:
        if esc:
            esc = False
            if depth == 0:
                out.append(ch)
            continue
        if ch == "\\":
            esc = True
            if depth == 0:
                out.append(ch)
            continue
        if quoted:
            out.append(ch)
            if ch == '"':
                quoted = False
            continue
        if ch == '"' and depth == 0:
            quoted = True
            out.append(ch)
        elif ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0:
                out.append(" ")
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _split_unquoted(s: str, sep: str) -> list:
    parts, cur, quoted = [], [], False
    for ch in s:
        if ch == '"':
            quoted = not quoted
        if ch == sep and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([^\s=;"]+)|(=)')
_METHOD = re.compile(r"^[a-z][a-z0-9_-]*$")
_PTYPE_PROP = re.compile(r"^[a-z][a-z0-9_-]*\.[a-z0-9_-]+$")


def parse_authres(value: str) -> Tuple[str, list]:
    """Authentication-Results (RFC 8601) read by its grammar, never by searching free text:
    `authserv-id [version] *( ";" method "=" result [reason] *( ptype "." property "=" value ) )`.
    Returns (authserv-id lowercase, [(method, result, {"ptype.property": value})]). Comments are removed first, quoted values are one token,
    a result is accepted only as the first `=` pair of its clause (so `dkim=pass` inside a comment or a property value is never a result).
    Anything that does not fit the grammar yields no result for that clause."""
    clauses = _split_unquoted(_strip_comments((value or "").split("\n", 1)[0]), ";")
    head = clauses[0].split()
    rest_clauses = clauses[1:]
    if head and "=" in head[0]:                              # no authserv-id at all (not RFC 8601): the first clause is already a result
        serv, rest_clauses = "", clauses
    else:
        serv = head[0].strip().lower() if head else ""
    res = []
    for cl in rest_clauses:
        toks = []
        for m in _TOKEN.finditer(cl):
            toks.append(("=", "=") if m.group(3) else (("q", m.group(1)) if m.group(1) is not None else ("t", m.group(2))))
        if len(toks) < 3 or toks[1][1] != "=" or toks[0][0] != "t" or toks[2][0] != "t":
            continue
        method, result = toks[0][1].lower(), toks[2][1].lower()
        if not _METHOD.match(method) or not re.match(r"^[a-z]+$", result):
            continue
        props, i = {}, 3
        while i < len(toks):
            if (i + 2 < len(toks) + 0 and toks[i][0] == "t" and toks[i + 1][1] == "=" and toks[i + 1][0] == "=" and _PTYPE_PROP.match(toks[i][1].lower())):
                props.setdefault(toks[i][1].lower(), toks[i + 2][1])
                i += 3
            else:
                i += 1                                     # `reason="..."` and anything else that is not ptype.property
        res.append((method, result, props))
    return serv, res


def _prop_domain(v: str) -> str:
    v = (v or "").strip().strip("<>").strip('"')
    return v.rpartition("@")[2].strip(".").lower()


def mailbox_key(v: str) -> str:
    """The mailbox behind an address, for per-sender counters: case folded and the `+tag` of the local part dropped, so `Nova+a@example.org`
    and `nova+b@example.org` are one sender. The reply itself still goes to the address as written."""
    a = addr_of(v)
    local, at, dom = a.rpartition("@")
    return f"{local.split('+', 1)[0]}{at}{dom}" if at else a


def auth_fail(headers: Dict[str, str]) -> bool:
    """SPF and DKIM both failed, or DMARC failed, according to the server that
    received the mail (Authentication-Results)."""
    ar = _h(headers, "Authentication-Results").split("\n", 1)[0]      # the topmost header only (see `ar_provenance_reason`)
    if not ar.strip():
        return False
    _serv, res = parse_authres(ar)
    got = {}
    for m_, r_, _p in res:
        got.setdefault(m_, set()).add(r_)
    if "fail" in got.get("dmarc", ()):
        return True
    return bool(got.get("spf", set()) & {"fail", "softfail"} and got.get("dkim", set()) & {"fail", "none"})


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


def mx_hosts() -> Tuple[str, ...]:
    """`MAIL_AUTOREPLY_MX_HOSTS`: the host name(s) our own receiving server writes after `by` in the `Received:` line it adds (comma separated).
    Empty by default, which means: the topmost hop is NOT known to be ours (see `hop_reason`)."""
    return tuple(x for x in (h.strip().lower() for h in re.split(r"[,\s]+", _inst.getenv("MAIL_AUTOREPLY_MX_HOSTS", "") or "")) if x)


# Where a message CONNECTED from, as our MX saw it, must be outside the install's own networks for the privileged levels: a LAN host or
# a container that hands mail to the MX directly can write any stamp it likes below our `Received:`.
_INTERNAL = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "::/128", "::1/128", "fc00::/7", "fe80::/10"))


def trusted_relays() -> Tuple[ipaddress._BaseNetwork, ...]:
    """`MAIL_AUTOREPLY_TRUSTED_RELAYS`: addresses or CIDR ranges of OUR OWN edge (a reverse proxy or port forward that makes real internet mail
    look like it came from a private address) that may stand as the connecting address of a privileged mail. Empty by default."""
    out = []
    for x in re.split(r"[,\s]+", _inst.getenv("MAIL_AUTOREPLY_TRUSTED_RELAYS", "") or ""):
        try:
            out.append(ipaddress.ip_network(x, strict=False)) if x else None
        except ValueError:
            continue
    return tuple(out)


def _connecting_ip(received_line: str) -> Optional[ipaddress._BaseAddress]:
    """The connecting address OUR MX recorded in its `Received:` line: after the `from` token, the FIRST balanced parenthesised group at
    top level, and in it the LAST `[ip]` that sits directly at that group's own level (not inside a nested comment such as an ASN/GeoIP
    note, and never from a later group such as `using TLS`). Nested comments, backslash escapes and folded whitespace are handled;
    `[IPv6:...]` literals are read. Unbalanced parentheses or anything unparsable give None (fail closed); never raises."""
    try:
        line = " ".join((received_line or "").split())
        depth, quoted, esc = 0, False, False
        seen_from, grp_open, grp_done = False, False, False
        word: List[str] = []
        cur: List[str] = []          # text of the target group at its own level (nested comments cut out)
        for ch in line:
            if depth == 0:
                if esc:
                    esc = False
                    word.append(ch)
                    continue
                if quoted:
                    if ch == "\\":
                        esc = True
                    elif ch == '"':
                        quoted = False
                    continue
                if ch == '"':
                    quoted = True
                    word.clear()
                    continue
                if ch != "(":
                    if ch.isspace():
                        if "".join(word).lower() == "from":
                            seen_from = True
                        word.clear()
                    elif ch == ")":
                        return None
                    else:
                        word.append(ch)
                    continue
                if "".join(word).lower() == "from":
                    seen_from = True
                word.clear()
                depth = 1
                if seen_from and not grp_done:
                    grp_open = True
                continue
            # inside a comment
            if esc:
                esc = False
                continue
            if ch == "\\":
                esc = True
                continue
            if ch == "(":
                depth += 1
                continue
            if ch == ")":
                depth -= 1
                if depth == 0 and grp_open:
                    grp_open, grp_done = False, True
                continue
            if depth == 1 and grp_open:
                cur.append(ch)
        if depth != 0 or quoted or not grp_done:
            return None
        br = re.findall(r"\[([^\[\]]+)\]", "".join(cur))
        if not br:
            return None
        return ipaddress.ip_address(re.sub(r"^ipv6:", "", br[-1].strip(), flags=re.I))
    except Exception:  # noqa: BLE001 - a header parser must never raise
        return None


def hop_reason(headers: Dict[str, str]) -> Optional[str]:
    """Why the topmost `Received:` cannot be taken as the entry of a message from OUTSIDE through OUR server, or None. Needed for the
    privileged levels (owner / partner). The line must name one of `MAIL_AUTOREPLY_MX_HOSTS` after `by` (comments, which the sending side can
    fill, are ignored), and the address it says the message connected from must parse and lie outside the install's own networks (loopback,
    private, link-local, ULA, CGNAT) unless listed in `MAIL_AUTOREPLY_TRUSTED_RELAYS`. Not configured = fail closed."""
    hosts = mx_hosts()
    if not hosts:
        return "MAIL_AUTOREPLY_MX_HOSTS is not set: cannot tell that the topmost Received line was written by our own server"
    line = (headers.get("received") or "").split("\n", 1)[0]
    rec = _strip_comments(line)
    m = re.search(r"\bby\s+([A-Za-z0-9._-]+)", rec, re.I)
    if not m or m.group(1).strip(".").lower() not in hosts:
        return "the topmost Received line was not written by our own server (a hop we do not control, or no stamp of ours)"
    ip = _connecting_ip(line)
    if ip is None:
        return "the topmost Received line does not say where the message connected from"
    if any(ip in n for n in _INTERNAL) and not any(ip in n for n in trusted_relays()):
        return "the message connected from one of our own networks (a host that can write a stamp of its own): MAIL_AUTOREPLY_TRUSTED_RELAYS names the edge, if any"
    return None


def auth_reason(headers: Dict[str, str], require: bool = True, authserv: str = "", *, strict_hop: bool = False) -> Optional[str]:
    """FAIL-CLOSED sender verification, from the Authentication-Results our own MX stamped.

    Returns the reason NOT to trust the sender, or None when the mail is positively authenticated:
    at least one `dkim=pass` or `spf=pass` whose domain property (header.d / smtp.mailfrom) is present AND aligned with the From domain,
    and no `dmarc=fail`. A missing header is a rejection unless `require` is false (then only an explicit failure rejects, the pre-2026-12
    behaviour). The header is read by the RFC 8601 grammar (`parse_authres`), not by searching text.
    With `require` on, `authserv` MUST be set: without our authserv-id nothing proves who wrote the header, so no pass is believed (fail
    closed; the old behaviour of silently skipping the provenance check is gone). The header must start with that id and pass
    `ar_provenance_reason`. `strict_hop` (owner / partner levels) additionally needs `hop_reason` to be clean."""
    if require and not authserv:
        return "authserv-id not configured (MAIL_AUTOREPLY_AUTHSERV_ID): a pass cannot be attributed to our server"
    ar = _h(headers, "Authentication-Results")
    if authserv and ar:
        bad = ar_provenance_reason(headers)
        if bad:
            return f"Authentication-Results not trusted: {bad}"
        if strict_hop:
            bad = hop_reason(headers)
            if bad:
                return f"Authentication-Results not trusted: {bad}"
    if authserv:
        # Repeated headers are joined with a newline by `himalaya.parse_read`: with a pinned authserv-id only the TOPMOST one
        # (stamped by our MX) counts, a second header the sender added can never contribute a `dkim=pass`.
        ar = ar.split("\n", 1)[0].strip()
    if not ar:
        return "autenticazione assente (nessun Authentication-Results)" if require else None
    serv, results = parse_authres(ar)
    if authserv and serv != authserv.strip().lower():
        return "Authentication-Results not from our server"
    if auth_fail(headers):
        return "SPF/DKIM/DMARC falliti"
    if not require:
        return None
    frm_dom = addr_of(_h(headers, "From")).rpartition("@")[2]
    ok = False
    for method, result, props in results:
        if method == "dmarc" and result not in ("pass", "none"):
            return "DMARC failed"
        if method in ("spf", "dkim") and result == "pass":
            dom = _prop_domain(props.get("header.d") or props.get("header.i") if method == "dkim" else props.get("smtp.mailfrom"))
            if dom and _aligned(dom, frm_dom):               # a pass that names no domain cannot be aligned: it does not count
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
