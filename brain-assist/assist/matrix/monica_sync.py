# SPDX-License-Identifier: AGPL-3.0-only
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
- only a fact classified "ok" (neutral and durable) at HIGH confidence, past
  a keyword safety net, is written straight to Monica; everything else
  (lower confidence, a sensitive category, a keyword hit, a classifier
  failure) goes to the DA-DECIDERE queue in brain-assist's OWN `/data`
  (never Monica, never mem0/RAG — rule below);
- one note per contact, idempotent via a body marker (`MARKER`), rewritten
  (delete + recreate — Monica's API has no note PATCH) rather than piled up;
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

SCOPE CUT, written down rather than hidden: no contradiction detection (the
one-shot pipeline could compare a whole person's history at once; a nightly
delta cannot, without re-reading everything it just chose not to re-read),
and no promotion of a "seen twice" medium-confidence fact (same reason — it
needs cross-run bookkeeping that has no real traffic yet to validate against).
Both are candidates for a later round once this has run for real.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import brain, brain_app, datadir, llm, owner
from ..lang import localize
from ..calls import lookup, match_key, phone_index
from ..config import settings
from ..errors import ApiError
from ..untrusted import wrap_untrusted
from . import client as mx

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
    return env("MODEL", settings().model_default)


# ── state (brain-assist's own /data — never Monica, never mem0) ────────────

def _db_path() -> str:
    return env("STATE_DB", "") or os.path.join(datadir.data_dir(), "matrix_monica.db")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_db_path())
    c.execute("""CREATE TABLE IF NOT EXISTS room_cursor (
        room_id TEXT PRIMARY KEY, token TEXT, baseline_done INTEGER NOT NULL DEFAULT 0,
        updated_at REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS pending (
        id INTEGER PRIMARY KEY AUTOINCREMENT, room_id TEXT, event_id TEXT, contact_id TEXT,
        category TEXT, confidence TEXT, text TEXT, reason TEXT, created_at REAL)""")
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


def _queue_pending(c: sqlite3.Connection, room_id: str, event_id: str, contact_id: str,
                   category: str, confidence: str, text: str, reason: str) -> None:
    c.execute("INSERT INTO pending(room_id, event_id, contact_id, category, confidence, text, "
             "reason, created_at) VALUES (?,?,?,?,?,?,?,?)",
             (room_id, event_id, contact_id, category, confidence, text, reason, time.time()))


def pending_count() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM pending").fetchone()[0]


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


# ── extraction + classification (ports wa-analisi's rules, not its code) ───

# Generic safety net, IT/FR/EN (the owner's own languages): anything matching
# routes a fact to DA-DECIDERE regardless of what the classifier said. Not a
# verbatim copy of wa-analisi's `PAROLE` (private tuning history, different
# repo) — an independently written equivalent over the same categories.
SENSITIVE_WORDS = re.compile(
    r"ospedal|malatt|diagnos|terapi|farmac|chirurg|tumor|cancro|depress|ansia|"
    r"psicolog|gravidanz|incint|aborto|ricover|allerg|patolog|febbre|sintom|"
    r"h[oô]pital|maladie|diagnostic|chirurgie|enceinte|hospital|diagnosis|surgery|pregnant|"
    r"stipend|salari|debit|prestit|mutuo|iban|partita iva|codice fiscale|tasse|soldi|"
    r"salaire|dette|cr[ée]dit|imp[ôo]ts|argent|salary|debt|mortgage|"
    r"sessual|intim|tradiment|amante|divorzi|separazion|gelosi|ex fidanzat|ex ragazz|"
    r"sexuel|infidélit|divorce|s[ée]paration|jaloux|"
    r"causa|legal|avvocat|tribunal|denunc|multa|polizia|droga|"
    r"avocat|tribunal|plainte|police|drogue|lawsuit|lawyer|police|"
    r"licenzi|disoccupat|dimess|lay-?off|chômage|unemployed|"
    r"mort[oae]\b|morte\b|decedut|defunt|lutto|d[ée]c[èe]s|death\b|"
    r"passaporto|carta d.identit|permesso di soggiorno|passeport|permis de s[ée]jour|"
    r"\+?\d[\d ]{8,}|password|\beur[oi]?\b|€|\$",
    re.I)

PROMPT = """You are the privacy filter for a personal CRM. You will read a short batch of
chat messages between the owner and ONE contact ("{name}"), already bridged from WhatsApp or
SMS/RCS. Extract ONLY durable facts about {name} worth remembering in their contact card —
never about the owner, never about anyone else mentioned in passing.

Answer ONLY a JSON object:
{{"facts": [{{"text": "<self-contained sentence in <<LANGUAGE>>, third person, no quotes of what was
               actually said>",
             "category": "<ok|health|money|intimate|third_party|contact_info|owner>",
             "confidence": "<high|medium|low>"}}]}}

Categories: "ok" = neutral and durable (job, city, family in general terms, tastes, travel,
pets, how they met, life events already public between the parties). "health" = illness,
hospital, therapy, mental health, pregnancy (theirs or a relative's). "money" = salary, debt,
mortgage, bank/tax data, amounts. "intimate" = sexual or romantic life, break-ups, affairs.
"third_party" = gossip or private facts about someone OTHER than {name}. "contact_info" = an
email, phone number, precise address or credential. "owner" = the fact is really about the
device's owner, not {name}.
When in doubt between "ok" and anything else, pick the anything else.
"confidence": "high" only for something {name} stated plainly and unambiguously about
themselves; "medium"/"low" for anything inferred, implied, or stated by the owner about them.
If nothing durable: {{"facts": []}}.

Messages ({name} is "B", the owner is "A"):
{batch}
"""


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
        out.append({"text": text,
                   "category": str(it.get("category") or "ok").strip().lower(),
                   "confidence": str(it.get("confidence") or "low").strip().lower()})
    return out


async def classify_batch(contact_name: str, batch_text: str) -> List[Dict[str, str]]:
    wrapped = wrap_untrusted(f"matrix: chat with {contact_name or 'contact'}", batch_text)
    try:
        r = await llm.chat([{"role": "system", "content": localize(PROMPT).format(name=contact_name or "the contact",
                                                                       batch=wrapped)},
                           {"role": "user", "content": "Extract the facts now."}],
                          None, _model(), 700)
    except ApiError as e:
        log.warning("matrix-monica: classification call failed (%s)", e.code)
        return []
    msg = r.get("message") or {}
    content = msg.get("content") or msg.get("reasoning_content") or ""
    return _parse_facts(content)


def gate(fact: Dict[str, str]) -> bool:
    """True = write straight to Monica. Everything else queues."""
    if fact["category"] != "ok" or fact["confidence"] != "high":
        return False
    return not SENSITIVE_WORDS.search(fact["text"])


# ── writing (idempotent note; the queue stays in /data) ─────────────────────

def _existing_note(contact: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for n in contact.get("notes") or []:
        if str(n.get("body") or "").startswith(MARKER):
            return n
    return None


async def _write_facts(user_id: str, contact_id: str, room_id: str,
                       accepted: List[Tuple[Dict[str, str], str]], dry_run: bool) -> Dict[str, Any]:
    """`accepted`: [(fact, event_id), ...]. One note per contact, rewritten.
    A dry run reports what it WOULD write without touching Monica."""
    if not accepted:
        return {"note": "unchanged"}
    detail = await brain.contact(user_id, int(contact_id))
    existing = _existing_note(detail)
    lines = [existing["body"]] if existing else [MARKER]
    for fact, event_id in accepted:
        lines.append(f"- {fact['text']} (fonte: {room_id} / {event_id})")
    body = "\n".join(lines)
    if dry_run:
        return {"note": "would_write", "body_preview": body[-800:], "existing_note_id": existing.get("id") if existing else None}
    if existing:
        try:
            await brain_app.contact_note_delete(user_id, int(existing["id"]))
        except ApiError as e:
            log.warning("matrix-monica: could not delete old note %s (%s)", existing.get("id"), e.code)
    res = await brain_app.contact_note(user_id, int(contact_id), body)
    return {"note": "written", "note_id": res.get("id") if isinstance(res, dict) else None}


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


async def _process_room(c: mx.MatrixClient, db: sqlite3.Connection, room_id: str, self_mxid: str,
                        users: List[str], dry_run: bool) -> Dict[str, Any]:
    state = await c.room_state(room_id)
    match = await eligible_contact(room_id, state, self_mxid, users, owner_mxid_=owner_mxid())
    if match is None or match[1] is None:
        # No Monica contact to write a note on — relevant only to the other
        # consumer of `eligible_contact` (messaging.pending_replies, which
        # can show a room-displayname fallback instead of a Monica name).
        # This job has nowhere to write a fact without a contact_id.
        return {"room": room_id, "status": "not_eligible"}
    user_id, contact_id = match

    row = _room_cursor(db, room_id)
    if row is None or not row["baseline_done"]:
        # First time this room is visible to the job: baseline only, no
        # backlog read (rule 3 — nothing before activation).
        page = await c.room_messages(room_id, direction="b", limit=1)
        token = page.get("start") or ""
        if not dry_run:
            _set_room_cursor(db, room_id, token, True)
        return {"room": room_id, "status": "baseline", "contact_id": contact_id}

    events, new_token = await _collect_new_events(c, room_id, row["token"] or "")
    texts = [t for ev in events if (t := _text_of(ev, self_mxid))]
    if not texts:
        if not dry_run:
            _set_room_cursor(db, room_id, new_token, True)
        return {"room": room_id, "status": "no_new_messages", "contact_id": contact_id}

    detail = await brain.contact(user_id, int(contact_id))
    contact_name = detail.get("contact", {}).get("complete_name") or "contact"
    event_ids = [ev.get("event_id") for ev in events if _text_of(ev, self_mxid)]
    batch = "\n".join(f"B: {t}" for t in texts)[:EXTRACT_BATCH_CHARS]
    facts = await classify_batch(contact_name, batch)

    # The classifier reads the whole batch at once (one call per room per
    # run, not one per message): a fact's pointer is the batch's event
    # range, not the single message it came from. Precise enough to find
    # the conversation again; not precise enough to cite the exact line.
    pointer = event_ids[-1] if len(event_ids) <= 1 or not event_ids else f"{event_ids[0]}..{event_ids[-1]}"
    accepted: List[Tuple[Dict[str, str], str]] = []
    queued = 0
    for fact in facts:
        if gate(fact):
            accepted.append((fact, pointer))
        else:
            queued += 1
            if not dry_run:
                _queue_pending(db, room_id, pointer, contact_id, fact["category"],
                              fact["confidence"], fact["text"],
                              "sensitive_word" if SENSITIVE_WORDS.search(fact["text"]) else "low_confidence_or_category")

    write_res = await _write_facts(user_id, contact_id, room_id, accepted, dry_run)
    if not dry_run:
        _set_room_cursor(db, room_id, new_token, True)
    return {"room": room_id, "status": "ok", "contact_id": contact_id, "messages_read": len(texts),
           "facts_written": len(accepted), "facts_queued": queued, **write_res}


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

async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """`POST /v1/internal/jobs/matrix-monica` (host cron, nightly — SPEC: the
    Matrix read-token is a dedicated, non-admin, non-owner account). Default
    `MATRIX_MONICA_MODE=dry_run`: nothing is written to Monica, no invite is
    joined, no cursor advances — the response shows what WOULD happen."""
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
        results = []
        for room_id in rooms:
            try:
                results.append(await _process_room(c, db, room_id, self_mxid, users, dry_run))
            except ApiError as e:
                log.warning("matrix-monica: room %s failed (%s)", room_id, e.code)
                results.append({"room": room_id, "status": "error", "detail": e.code})
        db.commit()
    finally:
        db.close()
    eligible = [r for r in results if r["status"] in ("ok", "baseline", "no_new_messages")]
    written = sum(r.get("facts_written", 0) for r in results)
    queued = sum(r.get("facts_queued", 0) for r in results)
    errors = [r for r in results if r["status"] == "error"]
    return {"status": "error" if errors else "ok", "delivered": 1 if not errors else 0,
           "dry_run": dry_run, "rooms_total": len(rooms), "rooms_eligible": len(eligible),
           "facts_written": written, "facts_queued": queued, "invites_joined": joined,
           "pending_total": pending_count(), "detail": f"{len(errors)} room(s) failed" if errors else None,
           "results": results}
