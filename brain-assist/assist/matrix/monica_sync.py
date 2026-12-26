# SPDX-License-Identifier: MPL-2.0
"""Job `matrix-monica`: durable facts from Matrix-bridged 1:1 chats into
Monica, extending the SAME rules the private `wa-analisi` pipeline used once
(2026-09/10, over a static WhatsApp backup) — not a second pipeline. That
pipeline lived outside this repo and outside any service (one-shot scripts,
`finalizza.py --classifica|--piano|--scrivi`, a human-reviewed Markdown file);
it already finished and is left untouched. What is ported here are its
RULES, run incrementally inside brain-assist instead of once over a dump:

- a contact is matched by PHONE, never by name (`calls.phone_index`/`lookup`,
  the exact "last 9 digits" key `wa-analisi` used, already built for P7
  Chiamate — reused, not reimplemented a third time);
- since 2026-12-02 (SPEC §190.4) the policy is BLOCK / TAG / QUEUE, not "drop
  anything sensitive": credentials and document/payment numbers are blocked
  (counted, never stored), sensitive facts the contact told the owner are
  written as ONE attributed note per fact tagged `#sensibile`, and ambiguous
  ones go to the review queue in brain-assist's OWN `/data`;
- one note per FACT (header with a stable fact_id), tombstones for what the
  owner deleted, `manual` for what he edited (`crm_fact_state`, history DB);
- nothing before this feature's own activation is read: a room seen for the
  first time gets a BASELINE run (its current end-of-timeline token is
  stored, nothing is processed) — same shape as `mail_autoreply`'s first run,
  so turning this on never re-processes years of chat history.

PRIVACY (non-negotiable, SPEC and the task that added this module agree):
raw message text is read into memory for ONE extraction call and then
dropped. It is never written to the DA-DECIDERE queue (which holds the
model's distilled candidate fact + category + confidence + a `room_id`/
`event_id` POINTER, never a quote), never into a Monica note body beyond the
same distilled text, and never logged. `wrap_untrusted` marks it as data, not
instructions, before it reaches the model — these are messages from
strangers over a bridge, exactly the case `untrusted.py` exists for.

SCOPE CUT, written down rather than hidden: no "seen twice" promotion of a
medium-confidence fact (it needs cross-run bookkeeping with no real traffic to
validate against) and `last_talked_to` is not written (eri-brain-api's contact PATCH
cannot carry it). Contradiction detection is limited to job/company against
Monica's own career fields.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from brain_core import crm_facts

from .. import brain, brain_app, crm_fact_state, datadir, llm, owner
from ..lang import default_lang, localize, person_language
from ..calls import lookup, match_key, phone_index
from ..config import settings
from ..errors import ApiError
from ..speaker import fill
from ..untrusted import wrap_untrusted
from . import client as mx
from brain_core import llm_guard
from brain_core.llm_text import completion_text

log = logging.getLogger("brain-assist.matrix.monica_sync")

PREFIX = "MATRIX_MONICA_"
MARKER = "[eri-messaggi]"
MAX_EVENTS_PER_ROOM_RUN = 400     # one run's cap; the rest waits for the next run
MAX_PAGES_PER_ROOM_RUN = 20
EXTRACT_BATCH_CHARS = 6000        # keeps one LLM call well inside a small model's context


def env(key: str, default: str = "") -> str:
    return os.environ.get(PREFIX + key, default)


def mode() -> str:
    return (env("MODE", "dry_run") or "dry_run").strip().lower()


def owner_mxid() -> str:
    """Who brain-assist accepts room invites from. Empty (the default) means
    invites are left pending — someone with the Matrix UI still has to
    accept them by hand. No name is hardcoded (SPEC: `owner.py`'s rule);
    the deployment sets this to the person's own `@localpart:server`."""
    return env("OWNER_MXID", "").strip()


def _model() -> str:
    return env("MODEL", settings().batch_model)


# ── state (brain-assist's own /data — never Monica, never mem0) ────────────

def _db_path() -> str:
    return env("STATE_DB", "") or os.path.join(datadir.data_dir(), "matrix_monica.db")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_db_path())
    c.execute("""CREATE TABLE IF NOT EXISTS room_cursor (
        room_id TEXT PRIMARY KEY, token TEXT, baseline_done INTEGER NOT NULL DEFAULT 0,
        updated_at REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS review (
        id INTEGER PRIMARY KEY AUTOINCREMENT, run_at REAL, mode TEXT, user_id TEXT, contact_id TEXT,
        contact_name TEXT, room_id TEXT, pointer TEXT, action TEXT, reason TEXT, fact_id TEXT,
        tags TEXT, text TEXT, date TEXT, status TEXT)""")
    return c


def _get_meta(c: sqlite3.Connection, key: str) -> Optional[str]:
    row = c.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(c: sqlite3.Connection, key: str, value: str) -> None:
    c.execute("INSERT INTO sync_state(key, value) VALUES (?, ?) "
             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def _room_cursor(c: sqlite3.Connection, room_id: str) -> Optional[sqlite3.Row]:
    c.row_factory = sqlite3.Row
    return c.execute("SELECT * FROM room_cursor WHERE room_id=?", (room_id,)).fetchone()


def _set_room_cursor(c: sqlite3.Connection, room_id: str, token: Optional[str], baseline_done: bool) -> None:
    c.execute("INSERT INTO room_cursor(room_id, token, baseline_done, updated_at) VALUES (?,?,?,?) "
             "ON CONFLICT(room_id) DO UPDATE SET token=excluded.token, "
             "baseline_done=excluded.baseline_done, updated_at=excluded.updated_at",
             (room_id, token, 1 if baseline_done else 0, time.time()))


def pending_count() -> int:
    """Facts waiting for the owner's review (ambiguous attribution, low confidence, contradiction)."""
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM review WHERE status='open'").fetchone()[0]


# ── eligibility: 1:1 bridged portal, contact already in Monica ─────────────

_BOT_HINTS = re.compile(r"bot$", re.I)
_LID_SUFFIX = re.compile(r"@(lid|s\.whatsapp\.net|g\.us|broadcast|newsletter)$", re.I)


def _digits(s: str) -> str:
    return "".join(ch for ch in str(s or "") if ch.isdigit())


def _bridge_event(state: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for ev in state:
        if ev.get("type") == "m.bridge":
            return ev
    return None


def _member_events(state: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [ev for ev in state if ev.get("type") == "m.room.member"]


def extract_phone(bridge_event: Dict[str, Any]) -> str:
    """Digits of the ghost's real-world phone, from the `m.bridge` state
    event (verified live 2026-11-10 on a WhatsApp LID portal: the ghost's
    MXID carries no phone at all — `@whatsapp_lid-…` — but
    `content.channel.displayname` does, as `"+<digits> (WA)"`). Falls back to
    `channel.id` ONLY when it is not an opaque internal id (not `@lid`,
    `@s.whatsapp.net` connector ids are the phone already; gmessages ids are
    the phone too). Empty string = no phone could be read; the caller skips
    the room rather than guess."""
    content = (bridge_event or {}).get("content") or {}
    channel = content.get("channel") or {}
    name = str(channel.get("displayname") or "")
    d = _digits(name)
    if len(d) >= 8:
        return d
    cid = str(channel.get("id") or "")
    if cid and not _LID_SUFFIX.search(cid):
        d = _digits(cid)
        if len(d) >= 8:
            return d
    return ""


def _is_newsletter(bridge_event: Dict[str, Any]) -> bool:
    channel_id = str(((bridge_event or {}).get("content") or {}).get("channel", {}).get("id") or "")
    return channel_id.lower().endswith("@newsletter")


# ── self-ghost detection: an "own number" message landing on a ghost ────────
# Ports `RoomAccumulator.isOwnGhost` from the Android app (apps/brain-android,
# `app-messaggi/.../domain/RoomAccumulator.kt`) onto the Python side: verified
# live 2026-11-10/11, a handful of bridged 1:1 portals land the owner's own
# WhatsApp-sent messages (sent from HIS OWN phone, not through Matrix) on a
# *ghost* of his own number (e.g. `@whatsapp_lid-…`) instead of
# double-puppeting them onto his bot mxid. Double puppeting itself works for
# the vast majority of rooms — this is a narrow, still-active bridge gap in a
# few specific 1:1s, not a missing/disabled configuration overall. A plain
# `sender == owner_mxid` string compare (the ONLY check `select_pending` used
# to have) never catches this: the sender is a different mxid that is also,
# in fact, the owner.
#
# Same key as Android: strip the bridge's "(WA)"/"(SMS)"/"(RCS)" suffix off
# the member's own displayname, then `calls.match_key` (the last-9-digits key
# `wa-analisi`/this module's own phone matching already uses — reused, not
# reinvented a third time), compared against the room's own bridge login
# number (`m.bridge.content.channel["fi.mau.receiver"]`, the SAME field
# Android's `RoomState.loginId` reads). Known limitation, same as Android: a
# ghost whose displayname is a push name rather than a phone-shaped string is
# not caught by this (no number to match against).
_BRIDGE_SUFFIX = re.compile(r"\s*\((WA|SMS|RCS)\)\s*$", re.I)


def _own_login_key(bridge_event: Optional[Dict[str, Any]]) -> Optional[str]:
    """`calls.match_key` of THIS room's own bridge login number, or None when
    the room's `m.bridge` event doesn't carry `fi.mau.receiver` (per
    ChatModels.kt's own doc on the Android side: omitted when the bridge has
    only a single login) or it has no phone-shaped digits. Callers needing
    the single-login case too should also pass `own_login_keys_union`'s own
    result, gathered across every room scanned in the same run."""
    content = (bridge_event or {}).get("content") or {}
    channel = content.get("channel") or {}
    receiver = channel.get("fi.mau.receiver")
    return match_key(str(receiver)) if receiver else None


def own_login_keys_union(states: List[Optional[List[Dict[str, Any]]]]) -> set:
    """The union of `_own_login_key` across several rooms' own state (each a
    `room_state`-shaped list of events, or None for a room whose state
    couldn't be read) — the fix for the single-login gap `_own_login_key`'s
    own doc names: some rooms omit `fi.mau.receiver` while others, on the
    SAME bridge/login, carry it. Callers gather every joined room's state
    once (already needed for eligibility/candidate building) and pass them
    all here, rather than trusting any one room alone."""
    keys = set()
    for state in states:
        if not state:
            continue
        k = _own_login_key(_bridge_event(state))
        if k:
            keys.add(k)
    return keys


def is_own_sender(mxid: str, state: List[Dict[str, Any]], owner_mxid_: str,
                  own_login_keys: Optional[set] = None) -> bool:
    """True when `mxid` is the owner — either literally (`owner_mxid_`, his
    bridge-bot session mxid) or one of his own WhatsApp-login ghosts
    reflecting a message he sent from his own phone (see this section's own
    doc). `own_login_keys` (optional): the cross-room union from
    `own_login_keys_union`, for the single-login case where THIS room's own
    bridge event doesn't carry `fi.mau.receiver` but another one of the
    owner's rooms does."""
    if not mxid:
        return False
    if mxid == owner_mxid_:
        return True
    name = member_displayname(state, mxid)
    if not name:
        return False
    key = match_key(_BRIDGE_SUFFIX.sub("", name).strip())
    if not key:
        return False
    if key == _own_login_key(_bridge_event(state)):
        return True
    return bool(own_login_keys) and key in own_login_keys


def phone_key_for_room(state: List[Dict[str, Any]]) -> Optional[str]:
    """`calls.match_key` of this room's own contact phone (`extract_phone`),
    or None. Used to merge two bridged rooms of the SAME contact (e.g. two of
    the owner's own numbers both member of a group with them) that have no
    Monica `contact_id` to merge on."""
    return match_key(extract_phone(_bridge_event(state)))


def human_members(state: List[Dict[str, Any]], self_mxid: str) -> List[str]:
    """Joined members that are neither the bridge bot nor brain-assist
    itself. A 1:1 portal has exactly two once brain-assist is also in the
    room: the real person's own account and the contact's ghost. NOTE: this
    does NOT collapse the owner's own literal mxid with one of his self-ghosts
    (see `is_own_sender`) — a caller that needs "how many DISTINCT people
    are in this room" (not "how many joined non-bot mxids") must do that
    collapsing itself, e.g. `distinct_person_count` below."""
    bot_ids = set()
    be = _bridge_event(state)
    if be:
        creator = (be.get("content") or {}).get("creator")
        if creator:
            bot_ids.add(str(creator))
    out = []
    for ev in _member_events(state):
        if (ev.get("content") or {}).get("membership") != "join":
            continue
        mxid = str(ev.get("state_key") or "")
        local = mxid.split(":", 1)[0].lstrip("@")
        if not mxid or mxid == self_mxid or mxid in bot_ids or _BOT_HINTS.search(local):
            continue
        out.append(mxid)
    return out


def distinct_person_count(state: List[Dict[str, Any]], self_mxid: str, owner_mxid_: str,
                          own_login_keys: Optional[set] = None) -> int:
    """How many DISTINCT people `human_members` actually represents, collapsing
    the owner's own literal mxid and any of his self-ghosts (see
    `is_own_sender`) into ONE. Without this, a 1:1 hit by the double-puppet
    gap — the owner's literal mxid AND his own-number ghost BOTH joined,
    plus the real contact's ghost — counts as 3 "humans" and `eligible_contact`
    silently drops it as "a group", even though it is really still just one
    other person. A room whose only two humans are both the owner's own
    identities (collapsed count 1) is a self-room, correctly made
    ineligible by the `!= 2` check this feeds."""
    count = 0
    owner_seen = False
    for mxid in human_members(state, self_mxid):
        if is_own_sender(mxid, state, owner_mxid_, own_login_keys):
            if owner_seen:
                continue
            owner_seen = True
        count += 1
    return count


def member_displayname(state: List[Dict[str, Any]], mxid: str) -> Optional[str]:
    """`content.displayname` of `mxid`'s own `m.room.member` state event in
    this room, or None if there isn't one / it's blank. Used as the
    fallback name for a room `eligible_contact` accepted without a Monica
    match (no phone, or no single match)."""
    for ev in _member_events(state):
        if str(ev.get("state_key") or "") == mxid:
            name = str((ev.get("content") or {}).get("displayname") or "").strip()
            return name or None
    return None


async def eligible_contact(room_id: str, state: List[Dict[str, Any]], self_mxid: str,
                           users: List[str], owner_mxid_: str = "",
                           own_login_keys: Optional[set] = None) -> Optional[Tuple[str, Optional[str]]]:
    """(user_id, contact_id) if `room_id` is a 1:1 bridged portal — else None.

    When the other side already has a Monica contact with a matching phone,
    `contact_id` is that contact's id (never a guess: ambiguous — >1 contact
    with the same last-9-digit key — is treated as "no match"). When there is
    no phone to check (a pure WhatsApp LID ghost, e.g. `253...@lid` with no
    digits anywhere) or a phone that matches zero/more-than-one contact,
    `contact_id` is `None` instead of the whole room being dropped: the room
    is still eligible, just nameless from Monica's point of view (callers
    fall back to the room's own member displayname — see
    `member_displayname`). An explicit Monica exclusion tag (`excluded`,
    e.g. "privato") is NOT relaxed this way: that is a deliberate opt-out, so
    it still makes the whole room ineligible (`None`), never a fallback.

    `owner_mxid_`/`own_login_keys` (optional, default "no collapsing"):
    passed through to `distinct_person_count` so a 1:1 hit by the
    double-puppet gap (the owner's literal mxid AND a self-ghost of his own
    number BOTH joined, alongside the real contact) is still recognised as
    one-other-person, not silently dropped as "a group" — see
    `distinct_person_count`'s own doc. A caller that has no owner mxid to
    give (e.g. a test exercising only the Monica-matching branch) keeps the
    old, un-collapsed behaviour."""
    if distinct_person_count(state, self_mxid, owner_mxid_, own_login_keys) != 2:
        return None
    be = _bridge_event(state)
    if be is None:
        return None  # not a bridged portal at all (a native Matrix room)
    if _is_newsletter(be):
        return None
    phone = extract_phone(be)
    excluded_hit = False
    index_error_hit = False
    if phone:
        for uid in users:
            try:
                idx = await phone_index(uid)
            except ApiError as e:
                log.warning("matrix-monica: phone index unavailable for %s (%s)", uid, e.code)
                index_error_hit = True
                continue
            matches = lookup(idx, phone)
            if len(matches) != 1:
                continue
            m = matches[0]
            if m.get("excluded"):
                excluded_hit = True
                continue
            return uid, str(m["contact_id"])
    if excluded_hit or index_error_hit or not users:
        return None
    return users[0], None


# ── extraction + classification (SPEC §190.4: block / tag / queue) ──────────
#
# Policy (owner decision, 2026-12-02: it is the owner's personal CRM and the people told him
# these things themselves):
#   BLOCK (never stored, not even in the review queue; only counted):
#         credentials, API keys, card / IBAN numbers, ID / passport / tax-code
#         numbers, one-time codes; anything about someone who is NOT the
#         counterpart unless the counterpart said it about someone close
#         (partner, child, parent: then it is attributed); facts about the
#         owner himself.
#   TAG:  legal trouble, health, pregnancy, children, family events, money,
#         intimate life, addresses ... are WRITTEN as a neutral attributed note
#         with `#sensibile` (+ a sub-tag) so they can be kept out of any shared
#         context (`crm_privacy`).
#   QUEUE for review: ambiguous attribution (whose pregnancy, whose child),
#         confidence below high, a contradiction with what Monica already holds.

BLOCK_REASONS = ("secret", "third_party", "owner_fact")

_KW_SECRET = re.compile(
    r"password|passwd|mot de passe|passphrase|api[ _-]?key|secret key|private key|bearer\b|credenzial|"
    r"chiave (?:api|segreta|privata)", re.I)
_KW_TOKEN_ASSIGN = re.compile(r"\b(?:token|secret|pwd|pin)\b\s*[:=]\s*\S+", re.I)
_KEYSHAPE = re.compile(r"\b(?:sk|pk|ghp|gho|xox[bp]|AKIA)[-_A-Za-z0-9]{12,}|[A-Za-z0-9+/_\-]{32,}")
_OTP = re.compile(
    r"(?:\botp\b|one[- ]time|\b2fa\b|codice (?:di )?(?:verifica|conferma|sicurezza|accesso)|"
    r"code de (?:v[ée]rification|s[ée]curit[ée])|verification code|security code)\D{0,30}\d{4,8}\b", re.I)
_TAXCODE = re.compile(r"\b[A-Z]{6}\d{2}[A-EHLMPR-T]\d{2}[A-Z]\d{3}[A-Z]\b", re.I)
_NIR = re.compile(r"\b[12]\s?\d{2}\s?(?:0[1-9]|1[0-2])\s?\d{2}\s?\d{3}\s?\d{3}(?:\s?\d{2})?\b")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}\s?[A-Z0-9]{1,4}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_ID_DOC = re.compile(
    r"(?:passaporto|passport|passeport|carta d.identit|identity card|carte d.identit|permesso di soggiorno|"
    r"titre de s[ée]jour|patente|driving licen[cs]e|numero (?:di )?documento)"
    r"[^\n]{0,40}?\b(?=[A-Z0-9]*\d)[A-Z0-9]{6,12}\b", re.I)


def _luhn(digits: str) -> bool:
    d = [int(c) for c in digits][::-1]
    return len(d) >= 13 and (sum(d[0::2]) + sum(sum(divmod(2 * x, 10)) for x in d[1::2])) % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = re.sub(r"\s", "", raw).upper()
    if not 15 <= len(s) <= 34:
        return False
    num = "".join(str(int(ch, 36)) for ch in s[4:] + s[:4])
    return int(num) % 97 == 1


def blocked_reason(text: str) -> Optional[str]:
    """`secret` when `text` carries a credential or a document / payment number
    (deterministic: the model's own judgement is not trusted for this)."""
    t = str(text or "")
    if (_KW_SECRET.search(t) or _KW_TOKEN_ASSIGN.search(t) or _KEYSHAPE.search(t) or _OTP.search(t)
            or _TAXCODE.search(t) or _NIR.search(t) or _ID_DOC.search(t)):
        return "secret"
    for m in _IBAN.finditer(t):
        if _iban_ok(m.group(0)):
            return "secret"
    for m in _CARD.finditer(t):
        if _luhn(re.sub(r"\D", "", m.group(0))):
            return "secret"
    return None


_TAG_WORDS = {
    "salute": re.compile(
        r"ospedal|malatt|diagnos|terapi|farmac|chirurg|tumor|cancro|depress|ansia|psicolog|ricover|allerg|"
        r"patolog|febbre|sintom|\bfum[ao]\b|fumator|sigarett|h[oô]pital|maladie|hospital|surgery|illness|"
        r"cancer|therapy", re.I),
    "legale": re.compile(
        r"\bcausa\b|legal|avvocat|tribunal|denunc|\bmulta|polizia|droga|licenzi|disoccupat|sfratt|condann|"
        r"arrest|divorzi|separazion|avocat|plainte|police|drogue|lawsuit|lawyer|divorce|s[ée]paration|"
        r"ch[ôo]mage|unemployed|lay-?off", re.I),
    "famiglia": re.compile(
        r"gravidanz|incint|aborto|enceinte|pregnan|\bfigli[oae]?\b|\bbimb[oai]\b|\bnat[oa]\b|nascit|"
        r"matrimonio|\bsposa|fidanzat|compagn[oa]|lutto|decedut|\bmort[oae]\b|d[ée]c[èe]s|enfant|"
        r"mari[ée]|naissance|\bchild|\bbaby|wedding|funeral|\bmadre\b|\bpadre\b|\bfratell|\bsorell", re.I),
    "denaro": re.compile(
        r"stipend|salari|debit|prestit|mutuo|\btasse\b|\bsoldi\b|\bdette\b|cr[ée]dit|salary|debt|mortgage|€", re.I),
    "intimo": re.compile(r"sessual|intim|tradiment|amante|gelosi|sexuel|infid[ée]|affair", re.I),
    "indirizzo": re.compile(
        r"\b(?:via|viale|piazza|corso|rue|avenue|boulevard)\s+\w+[^\n]{0,30}\d|abita in (?:via|viale|rue)|"
        r"indirizzo|\bcap\s*\d{5}", re.I),
}
_CATEGORY_TAG = {"health": "salute", "legal": "legale", "family": "famiglia", "money": "denaro",
                 "intimate": "intimo", "address": "indirizzo"}
_PREGNANCY = re.compile(r"gravidanz|incint|enceinte|pregnan", re.I)
_ABOUT_OK = ("self", "partner", "child", "parent")
_CLOSE_NOTE = {"partner": "partner", "child": "child", "parent": "parent"}


def tags_for(fact: Dict[str, str]) -> List[str]:
    """Sub-tags (salute/legale/famiglia/...) from the model's category and the
    keyword net; the keyword net can only ADD a tag, never remove one."""
    out: List[str] = []
    cat = _CATEGORY_TAG.get(fact.get("category", ""))
    if cat:
        out.append(cat)
    for name, rx in _TAG_WORDS.items():
        if name not in out and rx.search(fact.get("text", "")):
            out.append(name)
    return out


PROMPT = """You are the extraction step of a personal CRM that belongs to the owner ("A"). You read a short
batch of chat messages between the owner (A) and ONE contact ("{name}", "B"), bridged from WhatsApp or
SMS/RCS. The contact told the owner these things themselves, so durable facts about {name} and their close
family (partner, children, parents) are worth recording, sensitive ones included (health, legal trouble,
pregnancy, children, family events, addresses, jobs): they are tagged afterwards, not dropped.

Answer ONLY a JSON object:
{{"facts": [{{"text": "<a clause in <<LANGUAGE>> that continues «{name} told me that …», lower case, no quotes of
               what was actually said, e.g. «has a son called …» or «her partner is expecting a baby»>",
             "about": "<self|partner|child|parent|other|unclear>",
             "category": "<ok|health|legal|family|money|intimate|address|secret|owner>",
             "topic": "<job|company|city|partner|children|other>",
             "confidence": "<high|medium|low>"}}]}}

"about": whom the fact concerns. "self" = {name}; "partner"/"child"/"parent" = that close relative, said by {name};
"other" = any other third person (friend, colleague, sibling, stranger, gossip); "unclear" = you cannot tell
(for instance whose pregnancy or whose child). When the clause concerns a relative, SAY which one in the clause.
"category": "ok" = neutral (job, city, tastes, travel, pets); "health"; "legal" = legal trouble;
"family" = pregnancy, children (names, birth dates), marriages, deaths, family events; "money"; "intimate";
"address" = a precise postal address; "secret" = a password, key, card/IBAN, ID or tax number, one-time code;
"owner" = the fact is really about A, not about {name}.
Only lines that start with "B:" are {name}'s own words. Lines starting with "A:" are the owner's: never extract
a fact from them (use them only to understand what B answers).
"confidence": "high" only for something {name} stated plainly about themselves or a close relative.
If nothing durable: {{"facts": []}}.

Messages:
{batch}
"""

_ABOUT = ("self", "partner", "child", "parent", "other", "unclear")


def _parse_facts(raw: str) -> List[Dict[str, str]]:
    if not raw or not raw.strip():
        return []
    txt = raw.strip()
    if txt.startswith("```"):
        txt = txt.strip("`")
        txt = txt[4:] if txt.lower().startswith("json") else txt
    if not txt.lstrip().startswith("{"):
        a, b = txt.find("{"), txt.rfind("}")
        txt = txt[a:b + 1] if a >= 0 and b > a else ""
    try:
        d = json.loads(txt)
    except ValueError:
        return []
    out = []
    for it in (d.get("facts") if isinstance(d, dict) else None) or []:
        if not isinstance(it, dict):
            continue
        text = str(it.get("text") or "").strip()[:300]
        if not text:
            continue
        about = str(it.get("about") or "unclear").strip().lower()
        out.append({"text": text,
                   "category": str(it.get("category") or "ok").strip().lower(),
                   "about": about if about in _ABOUT else "unclear",
                   "topic": str(it.get("topic") or "other").strip().lower(),
                   "confidence": str(it.get("confidence") or "low").strip().lower()})
    return out


async def classify_batch(contact_name: str, batch_text: str, lang: Optional[str] = None) -> List[Dict[str, str]]:
    wrapped = wrap_untrusted(f"matrix: chat with {contact_name or 'contact'}", batch_text)
    try:
        r = await llm.chat([{"role": "system", "content": localize(PROMPT, lang).format(name=contact_name or "the contact",
                                                                       batch=wrapped)},
                           {"role": "user", "content": "Extract the facts now."}],
                          None, _model(), 700, template_kwargs=llm_guard.no_thinking())
    except ApiError as e:
        log.warning("matrix-monica: classification call failed (%s)", e.code)
        return []
    msg = r.get("message") or {}
    content = completion_text(msg)
    return _parse_facts(content)


class Decision:
    __slots__ = ("action", "reason", "tags", "fid")

    def __init__(self, action: str, reason: str = "", tags: Optional[List[str]] = None, fid: str = ""):
        self.action, self.reason, self.tags, self.fid = action, reason, tags or [], fid


def decide(fact: Dict[str, str], contact_id: Any, detail: Optional[Dict[str, Any]] = None,
           known: Optional[Dict[str, Dict[str, Any]]] = None) -> Decision:
    """`write` (tags empty = ordinary note, else `sensibile` + sub-tags) | `queue` | `block`.
    `known`: {fact_id: parsed fact note} of the contact's existing fact notes."""
    text = fact.get("text", "")
    if fact.get("category") == "secret" or blocked_reason(text):
        return Decision("block", "secret")
    if fact.get("category") == "owner":
        return Decision("block", "owner_fact")
    about = fact.get("about", "unclear")
    if about == "other":
        return Decision("block", "third_party")
    fid = crm_facts.fact_id(contact_id, text)
    tags = tags_for(fact)
    if about == "unclear":
        return Decision("queue", "attribution", tags, fid)
    if _PREGNANCY.search(text) and about not in ("self", "partner"):
        return Decision("queue", "attribution", tags, fid)
    if fact.get("confidence") != "high":
        return Decision("queue", "low_confidence", tags, fid)
    clash = _contradiction(fact, detail or {}, known or {}, fid)
    if clash:
        return Decision("queue", clash, tags, fid)
    return Decision("write", "", (["sensibile"] + tags) if tags else [], fid)


def _contradiction(fact: Dict[str, str], detail: Dict[str, Any], known: Dict[str, Dict[str, Any]], fid: str) -> str:
    """A job / company the model reads as `self` that differs from what Monica already holds."""
    topic = fact.get("topic")
    if topic not in ("job", "company", "city", "partner"):
        return ""
    if fact.get("about") != "self" and topic != "partner":
        return ""
    career = ((detail.get("contact") or {}).get("information") or {}).get("career") or {}
    have = (career.get("job") if topic == "job" else career.get("company") if topic == "company" else "") or ""
    if have and crm_facts.normalize(have) not in crm_facts.normalize(fact.get("text", "")):
        return "contradiction"
    return ""


def legacy_plan(detail: Dict[str, Any]) -> Dict[str, int]:
    """DRY-RUN PLANNER ONLY, writes nothing: how many old one-note-per-contact
    bullet notes (`[wa-analisi …]`, `[eri-messaggi]`) would split into one fact
    note each. Never applied automatically: the old notes stay untouched."""
    notes = detail.get("notes") or []
    legacy = [n for n in notes if str(n.get("body") or "").lstrip().startswith(("[wa-analisi", "[eri-messaggi"))]
    lines = sum(1 for n in legacy for ln in str(n.get("body") or "").splitlines() if ln.lstrip().startswith("- "))
    return {"legacy_notes": len(legacy), "bullet_lines": lines}


# ── writing: ONE fact = ONE note (stable fact_id), tombstones, manual edits ─

_SOURCE = {"whatsapp": "whatsapp-1:1", "gmessages": "sms-1:1"}


def source_label(bridge_event: Optional[Dict[str, Any]]) -> str:
    proto = str((((bridge_event or {}).get("content") or {}).get("protocol") or {}).get("id") or "").lower()
    return _SOURCE.get(proto, "chat-1:1")


# The note's sentence the owner reads (SPEC «Language policy»): in the PERSON's language. Machine tags
# (#sensibile, #salute…), the header keys (fonte=, data=) and the fact_id are NOT part of it and never change.
ATTRIBUTION = {
    "it": "Mi ha detto il {date} che {text}.",
    "en": "Told me on {date} that {text}.",
    "fr": "M'a dit le {date} que {text}.",
}


def attributed(text: str, date: str, lang: Optional[str] = None) -> str:
    t = text.strip().rstrip(".")
    return ATTRIBUTION.get(lang or default_lang(), ATTRIBUTION["en"]).format(date=date, text=t)


def _known_facts(detail: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for n in detail.get("notes") or []:
        p = crm_facts.parse_note(str(n.get("body") or ""))
        if p and p.get("fid"):
            out[p["fid"]] = {**p, "note_id": n.get("id"), "body": n.get("body")}
    return out


def reconcile(user_id: str, contact_id: str, detail: Dict[str, Any]) -> Dict[str, int]:
    """Owner edits/deletes made outside brain-assist, found by comparing the
    state table with the notes Monica returns NOW. A deleted fact note becomes a
    tombstone (never re-added); an edited one becomes `manual` (never
    overwritten). Does nothing when the notes read failed (`notes_error`): an
    empty list then means "unknown", not "everything deleted"."""
    out = {"tombstoned": 0, "manual": 0}
    if detail.get("notes_error"):
        return out
    live = {int(n["id"]): n for n in detail.get("notes") or [] if n.get("id") is not None}
    for row in crm_fact_state.for_contact(user_id, contact_id):
        if row["state"] not in ("active", "manual") or row["note_id"] is None:
            continue
        n = live.get(int(row["note_id"]))
        if n is None:
            crm_fact_state.tombstone(user_id, contact_id, row["fact_id"])
            out["tombstoned"] += 1
        elif row["state"] == "active" and crm_facts.body_hash(str(n.get("body") or "")) != row["body_hash"]:
            crm_fact_state.record(user_id, contact_id, row["fact_id"], row["note_id"], "manual",
                                  crm_facts.body_hash(str(n.get("body") or "")))
            out["manual"] += 1
    return out


async def _write_fact(user_id: str, contact_id: str, fid: str, text: str, tags: List[str],
                      source: str, date: str, lang: Optional[str] = None) -> Optional[int]:
    """`fid` is computed from the fact BEFORE any wording: the display language never reaches it."""
    body = crm_facts.format_note(fid, attributed(text, date, lang), tags, source, date)
    res = await brain_app.contact_note(user_id, int(contact_id), body)
    note_id = res.get("id") if isinstance(res, dict) else None
    crm_fact_state.record(user_id, contact_id, fid, note_id, "active", crm_facts.body_hash(body))
    return note_id


# ── review store (brain-assist's own /data, owner-only, 0600) ───────────────

def _review_add(db: sqlite3.Connection, *, mode_: str, user_id: str, contact_id: str, contact_name: str,
                room_id: str, pointer: str, action: str, reason: str, fid: str, tags: List[str],
                text: str, date: str) -> bool:
    dup = db.execute("SELECT 1 FROM review WHERE user_id=? AND contact_id=? AND fact_id=? "
                     "AND status IN ('open','dry','written')", (user_id, contact_id, fid)).fetchone()
    if dup:
        return False
    db.execute("INSERT INTO review(run_at, mode, user_id, contact_id, contact_name, room_id, pointer, action, "
               "reason, fact_id, tags, text, date, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (time.time(), mode_, user_id, contact_id, contact_name, room_id, pointer, action, reason, fid,
                " ".join(tags), text, date,
                "open" if action == "queue" else ("dry" if mode_ == "dry_run" else "written")))
    return True


def review_rows(status: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
    with _conn() as c:
        c.row_factory = sqlite3.Row
        q = "SELECT * FROM review" + (" WHERE status=?" if status else "") + " ORDER BY id DESC LIMIT ?"
        rows = c.execute(q, ((status, limit) if status else (limit,))).fetchall()
    return [dict(r) for r in rows]


def write_review_file(path: Optional[str] = None) -> str:
    """Markdown the owner can open: every dry-run / written / queued fact with its tags.
    PRIVATE (it holds the distilled facts): mode 0600, never sent anywhere."""
    path = path or os.path.join(os.path.dirname(_db_path()), "matrix_monica_review.md")
    rows = review_rows(limit=2000)
    lines = ["# Fatti dai contatti: revisione (privato)", ""]
    for r in rows:
        lines.append(f"- [{r['status']}] {r['contact_name'] or r['contact_id']} ({r['date']}) "
                     f"{('#' + r['tags'].replace(' ', ' #')) if r['tags'] else ''} "
                     f"{('[' + r['reason'] + '] ') if r['reason'] else ''}{r['text']}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)
    return path


# ── per-room processing ──────────────────────────────────────────────────────

async def _collect_new_events(c: mx.MatrixClient, room_id: str, from_token: str) -> Tuple[List[Dict[str, Any]], str]:
    """Pages FORWARD from `from_token` to "now". Returns (text events in
    chronological order, new end token). Capped per run (`MAX_EVENTS_PER_ROOM_RUN`
    / `MAX_PAGES_PER_ROOM_RUN`): a room that goes quiet for a long time still
    catches up, just over more than one nightly run."""
    events: List[Dict[str, Any]] = []
    token = from_token
    for _ in range(MAX_PAGES_PER_ROOM_RUN):
        page = await c.room_messages(room_id, from_token=token, direction="f", limit=100)
        chunk = page.get("chunk") or []
        events.extend(chunk)
        token = page.get("end") or token
        if len(chunk) < 100 or len(events) >= MAX_EVENTS_PER_ROOM_RUN or not page.get("end"):
            break
    return events[:MAX_EVENTS_PER_ROOM_RUN], token


def _text_of(ev: Dict[str, Any], self_mxid: str) -> Optional[str]:
    if ev.get("type") != "m.room.message":
        return None
    content = ev.get("content") or {}
    if content.get("msgtype") != "m.text":
        return None
    body = str(content.get("body") or "").strip()
    if not body or ev.get("sender") == self_mxid:
        return None
    return body


def contact_side(state: List[Dict[str, Any]], self_mxid: str, owner_mxid_: str,
                 own_login_keys: Optional[set]) -> Optional[str]:
    """The ONE human in a 1:1 room who is not the owner (or one of his ghosts), or
    None when that cannot be told (owner mxid unknown, several candidates): then
    nothing is extracted, because every line would be attributed to the wrong person."""
    if not owner_mxid_:
        return None
    others = [m for m in human_members(state, self_mxid)
              if not is_own_sender(m, state, owner_mxid_, own_login_keys)]
    return others[0] if len(others) == 1 else None


def _labelled(events: List[Dict[str, Any]], self_mxid: str, contact_mxid: str) -> List[Tuple[str, str, Dict[str, Any]]]:
    """[(label, text, event)]: `B` only for the counterpart's own messages, `A` for everything else."""
    out = []
    for ev in events:
        t = _text_of(ev, self_mxid)
        if t:
            out.append(("B" if ev.get("sender") == contact_mxid else "A", t, ev))
    return out


def _event_date(events: List[Dict[str, Any]]) -> str:
    ts = max((int(e.get("origin_server_ts") or 0) for e in events), default=0)
    if ts:
        return time.strftime("%Y-%m-%d", time.gmtime(ts / 1000))
    return time.strftime("%Y-%m-%d")


def _cursor_key(room_id: str, dry_run: bool) -> str:
    # dry-run keeps its OWN cursor: it never touches the live one, so the first live run
    # still starts from its own baseline (SPEC §190.4).
    return ("dry:" if dry_run else "") + room_id


async def _process_room(c: mx.MatrixClient, db: sqlite3.Connection, room_id: str, self_mxid: str,
                        users: List[str], dry_run: bool, state: Optional[List[Dict[str, Any]]] = None,
                        own_login_keys: Optional[set] = None) -> Dict[str, Any]:
    state = state if state is not None else await c.room_state(room_id)
    owner_ = owner_mxid()
    match = await eligible_contact(room_id, state, self_mxid, users, owner_mxid_=owner_, own_login_keys=own_login_keys)
    if match is None or match[1] is None:
        # No Monica contact to write a note on — relevant only to the other
        # consumer of `eligible_contact` (messaging.pending_replies, which
        # can show a room-displayname fallback instead of a Monica name).
        return {"room": room_id, "status": "not_eligible"}
    user_id, contact_id = match
    ckey = _cursor_key(room_id, dry_run)

    row = _room_cursor(db, ckey)
    if row is None or not row["baseline_done"]:
        # First time this room is visible to the job (in this mode): baseline only,
        # no backlog read — nothing before activation.
        page = await c.room_messages(room_id, direction="b", limit=1)
        _set_room_cursor(db, ckey, page.get("start") or "", True)
        return {"room": room_id, "status": "baseline", "contact_id": contact_id}

    contact_mxid = contact_side(state, self_mxid, owner_, own_login_keys)
    if contact_mxid is None:
        return {"room": room_id, "status": "owner_side_unknown", "contact_id": contact_id}

    detail = await brain.contact(user_id, int(contact_id), include_sensitive=True)
    rec = {"tombstoned": 0, "manual": 0} if dry_run else reconcile(user_id, contact_id, detail)

    events, new_token = await _collect_new_events(c, room_id, row["token"] or "")
    lines = _labelled(events, self_mxid, contact_mxid)
    if not any(lab == "B" for lab, _, _ in lines):
        _set_room_cursor(db, ckey, new_token, True)
        return {"room": room_id, "status": "no_new_messages", "contact_id": contact_id, **{f"reconciled_{k}": v for k, v in rec.items()}}

    contact_name = detail.get("contact", {}).get("complete_name") or "contact"
    batch = "\n".join(f"{lab}: {t}" for lab, t, _ in lines)[:EXTRACT_BATCH_CHARS]
    plang = person_language(user_id)          # the note's wording and the extracted clause: the person's language
    facts = await classify_batch(contact_name, batch, plang)
    date = _event_date([ev for _, _, ev in lines])
    event_ids = [ev.get("event_id") for _, _, ev in lines]
    # One extraction call reads the whole batch: a fact points at the batch's event range.
    pointer = event_ids[-1] if len(event_ids) <= 1 else f"{event_ids[0]}..{event_ids[-1]}"
    source = source_label(_bridge_event(state))
    known = _known_facts(detail)

    n = {"new": 0, "tagged": 0, "queued": 0, "blocked": 0, "skipped": 0}
    for fact in facts:
        d = decide(fact, contact_id, detail, known)
        if d.action == "block":
            n["blocked"] += 1                  # counted only: not stored anywhere
            continue
        st = crm_fact_state.get(user_id, contact_id, d.fid)
        if d.fid in known or (st and st["state"] in ("tombstone", "manual", "active")):
            n["skipped"] += 1                  # already there / owner deleted it / owner edited it
            continue
        if d.action == "queue":
            if _review_add(db, mode_="dry_run" if dry_run else "live", user_id=user_id, contact_id=contact_id,
                           contact_name=contact_name, room_id=room_id, pointer=pointer, action="queue",
                           reason=d.reason, fid=d.fid, tags=d.tags, text=attributed(fact["text"], date, plang), date=date):
                n["queued"] += 1
            else:
                n["skipped"] += 1
            continue
        if not _review_add(db, mode_="dry_run" if dry_run else "live", user_id=user_id, contact_id=contact_id,
                           contact_name=contact_name, room_id=room_id, pointer=pointer, action="write",
                           reason="", fid=d.fid, tags=d.tags, text=attributed(fact["text"], date, plang), date=date):
            n["skipped"] += 1
            continue
        if not dry_run:
            await _write_fact(user_id, contact_id, d.fid, fact["text"], d.tags, source, date, plang)
        n["tagged" if d.tags else "new"] += 1
    _set_room_cursor(db, ckey, new_token, True)
    return {"room": room_id, "status": "ok", "contact_id": contact_id, "messages_read": len(lines),
            "facts_written": n["new"] + n["tagged"], "facts_new": n["new"], "facts_tagged": n["tagged"],
            "facts_queued": n["queued"], "facts_blocked": n["blocked"], "facts_skipped": n["skipped"],
            **{f"reconciled_{k}": v for k, v in rec.items()}}


# ── invites: accept only from the configured owner mxid ────────────────────

async def _accept_owner_invites(c: mx.MatrixClient, db: sqlite3.Connection, self_mxid: str) -> int:
    owner_id = owner_mxid()
    if not owner_id:
        return 0
    since = _get_meta(db, "sync_since")
    try:
        d = await c.sync_once(since=since)
    except ApiError as e:
        log.warning("matrix-monica: sync for invites failed (%s)", e.code)
        return 0
    joined = 0
    for room_id, room in ((d.get("rooms") or {}).get("invite") or {}).items():
        events = ((room.get("invite_state") or {}).get("events") or [])
        invite_ev = next((e for e in events if e.get("type") == "m.room.member"
                          and e.get("state_key") == self_mxid and e.get("content", {}).get("membership") == "invite"), None)
        sender = (invite_ev or {}).get("sender")
        if not sender or sender != owner_id:
            continue
        try:
            await c.join_room(room_id)
            joined += 1
        except ApiError as e:
            log.warning("matrix-monica: could not join %s (%s)", room_id, e.code)
    next_batch = d.get("next_batch")
    if next_batch:
        _set_meta(db, "sync_since", next_batch)
    return joined


# ── job entrypoint ───────────────────────────────────────────────────────────

REPORT = {   # the daily report to the owner, in their language (counts only)
    "it": {"dry": "Prova a vuoto", "live": "Oggi", "title": "{name} · Fatti dai contatti",
           "body": "{lead}: {new} fatti nuovi, {tagged} sensibili, {queued} in coda, {blocked} bloccati ({rooms} chat).",
           "failed": " Qualche chat non letta."},
    "en": {"dry": "Dry run", "live": "Today", "title": "{name} · Facts from contacts",
           "body": "{lead}: {new} new facts, {tagged} sensitive, {queued} queued, {blocked} blocked ({rooms} chats).",
           "failed": " Some chats could not be read."},
    "fr": {"dry": "À blanc", "live": "Aujourd'hui", "title": "{name} · Faits des contacts",
           "body": "{lead} : {new} nouveaux faits, {tagged} sensibles, {queued} en attente, {blocked} bloqués ({rooms} chats).",
           "failed": " Certaines conversations n'ont pas pu être lues."},
}


def _report_text(totals: Dict[str, int], dry_run: bool, rooms: int, lang: Optional[str] = None) -> str:
    """Counts only: no name, no room, no fact (the details are in the private review)."""
    r = REPORT.get(lang or default_lang(), REPORT["en"])
    return r["body"].format(lead=r["dry" if dry_run else "live"], new=totals["new"], tagged=totals["tagged"],
                            queued=totals["queued"], blocked=totals["blocked"], rooms=rooms)


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """`POST /v1/internal/jobs/matrix-monica` (host cron, daily — SPEC: the Matrix
    read-token is a dedicated, non-admin, non-owner account). Default
    `MATRIX_MONICA_MODE=dry_run`: nothing is written to Monica and no invite is
    joined; the run still keeps its OWN cursor and review rows (so a week of daily
    reports shows real counts), and goes live later from its own baseline."""
    if not mx.configured():
        return {"status": "error", "delivered": 0,
               "detail": "MATRIX_HOMESERVER / MATRIX_TOKEN(_FILE) not configured"}
    dry_run = bool(params.get("dry_run")) or mode() != "live"
    users = params.get("users") if isinstance(params.get("users"), list) else [owner.user_id()]
    users = [str(u).strip().lower() for u in users if str(u).strip()]
    c = mx.MatrixClient()
    db = _conn()
    try:
        self_mxid = await c.whoami()
        joined = 0 if dry_run else await _accept_owner_invites(c, db, self_mxid)
        rooms = await c.joined_rooms()
        states: Dict[str, Optional[List[Dict[str, Any]]]] = {}
        for room_id in rooms:
            try:
                states[room_id] = await c.room_state(room_id)
            except ApiError:
                states[room_id] = None
        own_keys = own_login_keys_union(list(states.values()))
        results = []
        for room_id in rooms:
            try:
                results.append(await _process_room(c, db, room_id, self_mxid, users, dry_run,
                                                   state=states.get(room_id), own_login_keys=own_keys))
            except ApiError as e:
                log.warning("matrix-monica: room %s failed (%s)", room_id, e.code)
                results.append({"room": room_id, "status": "error", "detail": e.code})
        db.commit()
    finally:
        db.close()
    eligible = [r for r in results if r["status"] in ("ok", "baseline", "no_new_messages")]
    totals = {"new": sum(r.get("facts_new", 0) for r in results),
              "tagged": sum(r.get("facts_tagged", 0) for r in results),
              "queued": sum(r.get("facts_queued", 0) for r in results),
              "blocked": sum(r.get("facts_blocked", 0) for r in results)}
    errors = [r for r in results if r["status"] == "error"]
    review_file = ""
    try:
        review_file = write_review_file()
    except OSError as e:
        log.warning("matrix-monica: review file not written (%s)", type(e).__name__)
    notified = await _notify_report(totals, dry_run, len(eligible), bool(errors), params)
    return {"status": "error" if errors else "ok", "delivered": 1 if not errors else 0,
           "dry_run": dry_run, "rooms_total": len(rooms), "rooms_eligible": len(eligible),
           "facts_new": totals["new"], "facts_tagged": totals["tagged"], "facts_queued": totals["queued"],
           "facts_blocked": totals["blocked"], "facts_written": totals["new"] + totals["tagged"],
           "invites_joined": joined, "pending_total": pending_count(), "report_sent": notified,
           "review_file": review_file, "detail": f"{len(errors)} room(s) failed" if errors else None,
           "results": results}


async def _notify_report(totals: Dict[str, int], dry_run: bool, rooms: int, failed: bool,
                         params: Dict[str, Any]) -> bool:
    """The daily short report to the owner (ntfy/push via `notify.notify`). Counts only.
    Never fails the job."""
    if params.get("notify") is False:
        return False
    try:
        from .. import notify
        plang = person_language(owner.user_id())
        r = REPORT.get(plang, REPORT["en"])
        body = _report_text(totals, dry_run, rooms, plang) + (r["failed"] if failed else "")
        res = await notify.notify(owner.user_id(), {"title": fill(r["title"], owner.user_id()), "body": body,
                                                    "deep_link": "brain://contacts"},
                                  category="job", source="job:matrix-monica",
                                  dedupe_key="matrix-monica:" + time.strftime("%Y-%m-%d"))
        return bool(getattr(res, "delivered", False))
    except Exception as e:  # noqa: BLE001 - a report must never break the job
        log.warning("matrix-monica: report not sent (%s)", type(e).__name__)
        return False
