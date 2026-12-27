# SPDX-License-Identifier: MPL-2.0
"""Public web search after a private read: the query privacy gate and the limits.

Once a turn has read the person's private data, `web_search` is refused for the rest of the turn (`egress`): the
query string leaves the house and could carry a name, an address or a number out of a document. That guard stays.
`public_web_search` is the narrow way through, and it only works because the query is checked by CODE before it
leaves:

- **Clean room by construction.** The tool runs no model and gets no tool, mail, memory, document or conversation:
  its handler receives one string and calls the search service with it. What comes back is untrusted data
  (`untrusted.wrap_untrusted`), and nothing here touches `ctx.private_read`, so the other egress tools stay refused.
- **Hard rejects** (never sent, never offered for approval): addresses, phone-, card- and account-like numbers, long digit
  runs, anything the secret detectors know, links with a query string or credentials, blobs, over-long text.
- **Allowed without asking** when every proper-noun-like term and every number of the query also appears in the
  owner's OWN messages of this conversation (user turns only: never a tool result, a document or the assistant).
- **Otherwise `needs_approval`**: nothing is sent; the exact text is shown to the person, and only a LATER message
  that is a clear yes sends exactly that text (the same two-step as `mail_send`).

Because the model chooses letter case, words that the turn's private-read tools returned are checked too (`vocab_of`).
Residual risk, said plainly: a word from context that reached the model without a tool call (prefetched memories, agent
knowledge) is caught only if capitalised; the limits (length, word count, searches per turn and per day) bound that.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("brain-assist.public_search")

# Decisions and reason codes (the audit row carries only these, a hash and a length).
ALLOWED, NEEDS_APPROVAL, REJECTED = "allowed", "needs_approval", "rejected"
R_OWNER_TERMS = "owner_terms"
R_APPROVED = "approved"
R_EMAIL, R_PHONE, R_NUMBER, R_SECRET, R_URL, R_BLOB, R_LONG, R_EMPTY = (
    "email", "phone", "number", "secret", "url", "blob", "too_long", "empty")
R_UNKNOWN_TERMS = "terms_not_from_owner"
R_PER_TURN, R_PER_DAY, R_OFF = "per_turn_limit", "per_day_limit", "disabled"

MAX_CHARS = 160
MAX_WORDS = 14
DRAFT_TTL_S = 600.0


def enabled() -> bool:
    """Kill switch `PUBLIC_SEARCH_SUBAGENT` (default OFF: the old behaviour stays)."""
    return os.environ.get("PUBLIC_SEARCH_SUBAGENT", "").strip().lower() in ("1", "true", "yes", "on")


TOOL = "public_web_search"


def offer(names: List[str]) -> List[str]:
    """The tool list with `public_web_search` LAST when the switch is on and web search is offered at all (it
    is never in CANONICAL: with the switch off the prompt prefix does not change by a byte)."""
    names = [n for n in names if n != TOOL]
    if enabled() and "web_search" in names:
        names.append(TOOL)
    return names


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def per_turn() -> int:
    return _int_env("PUBLIC_SEARCH_PER_TURN", 3)


def per_day() -> int:
    return _int_env("PUBLIC_SEARCH_PER_DAY", 30)


# ── normalisation ───────────────────────────────────────────────────────────

def _ascii_digits(s: str) -> str:
    """Every decimal digit of every script becomes 0-9 (a lookalike digit must not slip under a digit rule)."""
    out = []
    for c in s:
        if c.isdigit() and not c.isascii():
            try:
                out.append(str(unicodedata.decimal(c)))
                continue
            except ValueError:
                pass
        out.append(c)
    return "".join(out)


def normalise(text: str) -> str:
    """NFKC (full-width digits and at-signs, circled numbers, compatibility forms), format characters removed
    (zero-width spaces split nothing any more), digits of any script as 0-9, whitespace collapsed."""
    t = unicodedata.normalize("NFKC", str(text or ""))
    t = "".join(c for c in t if unicodedata.category(c) not in ("Cf", "Cc") or c in "\t\n ")
    t = _ascii_digits(t)
    return " ".join(t.split())


def _fold(s: str) -> str:
    d = unicodedata.normalize("NFKD", s.casefold())
    return "".join(c for c in d if unicodedata.category(c) != "Mn")


def query_hash(q: str) -> str:
    return hashlib.sha256(normalise(q).encode("utf-8")).hexdigest()[:12]


# ── hard rejects ────────────────────────────────────────────────────────────

_AT_WORD = r"(?:at|@|chez|arobase|chiocciola)"
_DOT_WORD = r"(?:dot|point|punto)"
_BR_O, _BR_C = r"[\(\[\{<]?\s*", r"\s*[\)\]\}>]?"
# "name at example dot org", "name (at) example (dot) org": the spelled-out form of an address
_EMAIL_SPELLED = re.compile(
    rf"[\w.+-]{{2,}}\s*{_BR_O}{_AT_WORD}{_BR_C}\s*[\w-]{{2,}}(?:\s*{_BR_O}{_DOT_WORD}{_BR_C}\s*[\w-]{{2,}})+", re.I)
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_URL_BAD = re.compile(r"[?#@]|%[0-9a-f]{2}|[=&;]", re.I)
_DATE = re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b")
_DIGIT_GROUP = re.compile(r"\+?\d(?:[\d\s().-]{6,}\d)")
_LONG_RUN = re.compile(r"\d{7,}")
_BLOB_TOKEN = re.compile(r"[A-Za-z0-9+/_=-]{20,}")
_IBANISH = re.compile(r"\b[A-Za-z]{2}\s?\d{2}(?:\s?[A-Za-z0-9]{3,4}){3,}\b")


def _ibanish(text: str) -> bool:
    return any(sum(c.isdigit() for c in m.group(0)) >= 8 for m in _IBANISH.finditer(text))


def _is_blob(tok: str) -> bool:
    classes = sum(bool(x) for x in (re.search(r"[a-z]", tok), re.search(r"[A-Z]", tok), re.search(r"\d", tok)))
    return classes >= 2 or "=" in tok or ("/" in tok and classes >= 1)


def hard_reject(q: str) -> Optional[str]:
    """Reason code when the (normalised) query must never leave, else None. Deterministic; no model involved."""
    if not q:
        return R_EMPTY
    if len(q) > MAX_CHARS or len(q.split()) > MAX_WORDS:
        return R_LONG
    if "@" in q or _EMAIL_SPELLED.search(q):
        return R_EMAIL
    for m in _URL.finditer(q):
        if _URL_BAD.search(m.group(0)) or len(m.group(0)) > 80:
            return R_URL
    no_urls = _URL.sub(" ", q)
    # a secret the existing detectors know (tokens, keys, IBANs, card-like numbers, long hex, base64-ish, key=value)
    from .agents import notes
    if notes.redact(no_urls)[1] or _ibanish(no_urls):
        return R_SECRET
    for tok in _BLOB_TOKEN.findall(no_urls):
        if _is_blob(tok):
            return R_BLOB
    no_dates = _DATE.sub(" ", no_urls)
    if _LONG_RUN.search(no_dates):
        return R_NUMBER
    for m in _DIGIT_GROUP.finditer(no_dates):
        if sum(c.isdigit() for c in m.group(0)) >= 8:
            return R_PHONE
    return None


# ── terms and the owner's own words ─────────────────────────────────────────

_VOCAB_MAX_CHARS = 200_000
_MIN_PRIVATE_WORD = 3


def vocab_of(text: Any) -> set:
    """The folded words (3+ letters) of what a private-read tool returned: the turn's «what only a document said» set."""
    n = normalise(str(text or "")[:_VOCAB_MAX_CHARS])
    return {f for f in (_fold(w) for w in _WORD.findall(n)) if len(f) >= _MIN_PRIVATE_WORD and not f.isdigit()}


_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.U)
_DOMAIN = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b")
# Words an ordinary query starts with; capitalised only because it starts a sentence. Not names.
_OPENERS = frozenset((
    "search find look show tell give get list latest recent current how what when where who which why is are can does do "
    "will should explain compare define "
    "cerca trova mostra dimmi come cosa quando dove chi quale perche perché quanto "  # i18n:allow multilingual query openers
    "qual quali cherche trouve montre comment quoi quand ou où qui quel quelle pourquoi combien").split())
# Domain labels that say nothing about the person.
_GENERIC_LABELS = frozenset(("www", "com", "org", "net", "gov", "edu", "eu", "int", "info", "io", "co", "fr", "it",
                             "de", "es", "uk", "us", "ch", "be", "nl", "pt", "wiki", "html", "php", "pdf", "site"))


def _terms(q: str) -> List[str]:
    """The tokens that could carry something specific: capitalised or all-caps words, anything with a digit
    (years and numbers up to three digits excepted), and the labels of a domain name."""
    out: List[str] = []
    domain_labels = {lab.casefold() for m in _DOMAIN.finditer(q) for lab in m.group(0).split(".")
                     if lab.casefold() not in _GENERIC_LABELS}
    for i, w in enumerate(_WORD.findall(q)):
        f = _fold(w)
        if any(ch.isdigit() for ch in w):
            digits = re.sub(r"\D", "", w)
            if w.isdigit() and (len(digits) <= 3 or (len(digits) == 4 and 1900 <= int(digits) <= 2100)):
                continue
            out.append(f)
        elif w[0].isupper():
            if i == 0 and f in _OPENERS:
                continue
            out.append(f)
        elif f in domain_labels:
            out.append(f)
    seen: set = set()
    return [t for t in out if not (t in seen or seen.add(t))]


# A reply quote or a system note is not the person's own typing.
_QUOTE_LINE = re.compile(r"^\((?:in reply to|replying to): .*?\)\n?", re.S)
_NOTE_PREFIX = ("[",)


def owner_texts(ctx: Any) -> List[str]:
    """The person's OWN messages of this conversation: this turn's text and the earlier user turns of the session.
    Tool results, documents, mail and the assistant's words never count; the system notes written on the user side
    (an approval's outcome, a finished job) start with a bracket and are skipped, and so is a turn that is one."""
    texts: List[str] = []
    cur = str(getattr(ctx, "user_text", "") or "")
    hist = getattr(getattr(ctx, "session", None), "history", None) or []
    for m in hist:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(p.get("text", "")) for p in c if isinstance(p, dict) and p.get("type") == "text")
        if not isinstance(c, str):
            continue
        c = _QUOTE_LINE.sub("", c.strip())
        if c and not c.startswith(_NOTE_PREFIX):
            texts.append(c)
    if cur.strip() and not cur.strip().startswith(_NOTE_PREFIX):
        texts.append(_QUOTE_LINE.sub("", cur.strip()))
    return texts


def _owner_vocab(texts: Iterable[str]) -> set:
    v: set = set()
    for t in texts:
        n = normalise(t)
        v.update(_fold(w) for w in _WORD.findall(n))
        for m in _DOMAIN.finditer(n):
            v.update(_fold(x) for x in m.group(0).split("."))
    return v


@dataclass
class Verdict:
    decision: str
    reason: str
    query: str                          # the normalised text that would be sent
    unknown: List[str] = field(default_factory=list)


def check(raw_query: str, owner: Iterable[str], private_words: Iterable[str] = ()) -> Verdict:
    """The gate. `owner`: the person's own messages (see `owner_texts`). `private_words`: the words the turn's
    private-read tools returned (`vocab_of`): a word of the query that is there and that the person did not write
    needs approval whatever its case (the model chooses the case, so capitals alone prove nothing). Pure."""
    from .searchcore import _STOP
    q = normalise(raw_query)
    why = hard_reject(q)
    if why:
        return Verdict(REJECTED, why, q)
    vocab = _owner_vocab(owner)
    unknown = [t for t in _terms(q) if t not in vocab]
    private = set(private_words)
    if private:
        for w in _WORD.findall(q):
            f = _fold(w)
            if (len(f) >= _MIN_PRIVATE_WORD and f in private and f not in vocab and f not in _STOP
                    and f not in _OPENERS and f not in unknown):
                unknown.append(f)
    if unknown:
        return Verdict(NEEDS_APPROVAL, R_UNKNOWN_TERMS, q, unknown)
    return Verdict(ALLOWED, R_OWNER_TERMS, q)


# ── limits ──────────────────────────────────────────────────────────────────

def _day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _store():
    from . import searchcore
    return searchcore.CapTracker(searchcore.JsonFileStore(
        os.environ.get("PUBLIC_SEARCH_STORE", "/data/public_search_daily.json")), lambda: _day())


def day_used(user: str) -> int:
    return _store().used(user or "-")


def count_day(user: str) -> None:
    _store().count(user or "-")


# ── approval drafts (the two-step) ──────────────────────────────────────────

@dataclass
class Draft:
    id: str
    user_id: str
    token_name: str
    session_id: str
    turn_id: str
    query: str
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def new_draft(ctx: Any, query: str) -> Draft:
    _purge()
    p = ctx.principal
    sid = getattr(ctx.session, "id", "")
    for k in [k for k, d in DRAFTS.items() if d.user_id == p.user_id and d.session_id == sid]:
        DRAFTS.pop(k, None)             # one open request per conversation: a new one replaces the old
    d = Draft(id=uuid.uuid4().hex[:8], user_id=p.user_id, token_name=p.token_name,
              session_id=sid, turn_id=ctx.turn_id, query=query)
    DRAFTS[d.id] = d
    return d


def take_draft(ctx: Any, cid: str) -> Tuple[Optional[Draft], str]:
    """(draft, "") when the approval is valid, else (None, why). Same turn = refused; the message must be a yes."""
    from . import mail_rules
    _purge()
    d = DRAFTS.get(cid)
    p = ctx.principal
    if (d is None or d.user_id != p.user_id or d.token_name != p.token_name
            or d.session_id != getattr(ctx.session, "id", "")):
        return None, "Unknown or expired request (10 minutes): prepare a new one."
    if d.turn_id == ctx.turn_id:
        return None, ("Not done: the approval must come from the person in their NEXT message. Show them the exact "
                      "text and ask whether to search it.")
    if not mail_rules.is_confirmation(ctx.user_text):
        return None, ("Not done: the person's message is not an explicit yes. If they want a different search, call "
                      "the tool again with the new query; otherwise ask again.")
    DRAFTS.pop(cid, None)               # one request, one search
    return d, ""


def audit(ctx: Any, decision: str, reason: str, query: str) -> None:
    """One audit line: who, what was decided and why, a hash and a length. Never the text."""
    log.info("PUBLIC_SEARCH user=%s turn=%s decision=%s reason=%s q=%s len=%d",
             getattr(getattr(ctx, "principal", None), "user_id", "-"), getattr(ctx, "turn_id", "-") or "-",
             decision, reason, query_hash(query), len(query))
