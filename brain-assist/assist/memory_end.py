# SPDX-License-Identifier: MPL-2.0
"""End-of-conversation memory (P9 §4.6, replaces the old harness's distillation).

When a conversation ends, ERI writes to the Second Brain:
- ONE journal entry with a short summary (tag `assist-chat`);
- the DURABLE facts that emerged, with `fact_key` for single-valued ones
  (address, job, salary...), so that eri-brain-api's supersession replaces the old
  value instead of accumulating contradictions.

«One channel, one write path»: this module takes the place of the old harness's
memory provider and its nightly crons (removed).

When a conversation is «finished»
- idle for `MEMORY_END_SESSION_IDLE_S` (default 20 min; WhatsApp has its own
  threshold `MEMORY_END_SESSION_IDLE_WA_S`, same default);
- or the app says so (`POST /v1/assist/end`, or `{"type":"end_session"}` on the
  WebSocket: «Nuova conversazione»).
Transcript: since SPEC §16 there is ONE transcript store, the conversation
history (`assist/history`). This module keeps only the bookkeeping of the
"episode" still to distill (`memory_episodes`: conversation, first and last
message `seq`, status) and reads the messages from the history when it
processes it. A restart loses nothing: episodes and messages are on disk and
the sweeper resumes them. A conversation continued after its episode was
processed opens a new episode from the next message.

What is written, and for whom
- user_id = the OWNER of the conversation the turn was recorded in: the
  token's primary user (owner, partner).
- Conversations of a SHARED account (`family`: a member continuing one, the
  couple group, a group token) produce NO end-of-conversation memory
  (multi-user audit 2026-10-11, finding 14): the extraction would turn what
  one person said into "family" facts every member reads. Facts the members
  want shared they save explicitly (`remember` with the shared scope).
- The secretary (strangers on WhatsApp) NEVER produces memories: its only traces are the
  `leave_message` messages, which already exist. The transcript is not saved either.
- Conversations without substance are skipped: they need at least 2 non-trivial
  user turns, or an action that counts (remember, task, journal, calendar). A
  timer or a light turned on is not a conversation worth remembering.
- No duplicates: facts saved DURING the conversation with `remember` are
  passed to the model as already saved and filtered afterwards too; each new
  fact is compared against a mem0 search before it is written.
- Privacy: what reaches the extraction model has no images (only their
  label), no raw tool results (the history stores tool NAMES only) and no
  mail bodies (a turn that used `mail_*` tools is passed without its answer).
  Everything is truncated.
- Health (ERI Health, 2026-10-13): a conversation with an agent that has
  health tools (`oapi__health__*`, the therapy tools) or in which any turn
  used one produces NO end-of-conversation memory at all: no journal entry,
  no extracted fact (`skipped_sensitive`). Lab values, symptoms, medicines
  are the most sensitive data in the system: they reach the Brain only when
  the person explicitly asks (`remember`, saved during the conversation).
  Pattern: `MEMORY_END_SENSITIVE_TOOLS` (regex, default below).
  How long the transcript is kept is the history's
  retention (`CHAT_HISTORY_RETENTION_DAYS`, per-user setting), not this
  module's: deleting a conversation also drops its pending episode.

Switches
- `MEMORY_END_SESSION=on|off` (default on): off = no episodes (the
  conversation history keeps recording).
- `MEMORY_END_SESSION_MODE=dry_run|live` (default dry_run): in trial mode
  EVERYTHING is done except the writes (the anti-duplicate search is, being a read),
  and what would have been written is logged. Counters in `/v1/internal/status`.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import brain, job_models, llm, skills, workers
from .lang import localize
from .skills import learn
from .config import settings
from .errors import ApiError
from .history import service as history
from brain_core import categories as _categories
from brain_core.llm_text import completion_text
from . import instance as _inst

log = logging.getLogger("brain-assist.memory_end")

# One install setting, ERI_CATEGORIES (brain_core/categories.py); unset = five generic buckets. Read per call: a category
# outside the list lands in the fallback bucket, never in a made-up one.
def valid_categories():
    return set(_categories.categories())
# Actions that make a conversation worth remembering even if short.
SUBSTANTIVE_TOOLS = {"remember", "journal_note", "task_add", "task_update", "calendar_list",
                     "delegate_task"}
_SUBSTANTIVE_DEVICE = re.compile(r"calendar|event|reminder|promemoria|agenda", re.I)
# "Remote control" tools: a turn that uses only these is a command.
TRIVIAL_TOOLS = {"home_control", "home_state", "weather", "camera_look", "camera_privacy"}
# Tools whose content must not end up in the Brain (mail bodies).
PRIVATE_TOOLS = re.compile(r"^mail_")
# Health: the whole episode is skipped (see the module doc).
SENSITIVE_TOOLS_DEFAULT = r"^(oapi__health__|terapia_|aderenza_terapia$)"


def _sensitive_rx() -> "re.Pattern[str]":
    raw = (os.getenv("MEMORY_END_SENSITIVE_TOOLS") or SENSITIVE_TOOLS_DEFAULT).strip()
    try:
        return re.compile(raw)
    except re.error:
        return re.compile(SENSITIVE_TOOLS_DEFAULT)


def sensitive_episode(row: Dict[str, Any], turns: List[Dict[str, Any]]) -> bool:
    """True when the conversation touched health data: a turn used a health
    tool, or the conversation's agent has health tools (a turn that only
    described symptoms, without tools, is health data too)."""
    rx = _sensitive_rx()
    if any(rx.search(n or "") for t in turns for n in t.get("tools", [])):
        return True
    try:
        conv = history.store().get_conversation(row["conversation_id"]) or {}
        aid = (conv.get("meta") or {}).get("agent_id")
        if aid:
            from .agents import service as agents
            a = agents.store().get(aid) or {}
            return any(rx.search(str(x)) for x in (a.get("tools") or []))
    except Exception:  # noqa: BLE001 - when in doubt about health, write nothing
        log.exception("memoria di fine conversazione: agente non verificabile, episodio saltato")
        return True
    return False
MSG_CHARS = 1200          # per messaggio in trascrizione
MAX_TURNS = 40            # turns kept per conversation (the latest ones)
PROMPT_CHARS = 12000      # trascrizione passata al modello (la coda)

STATS: Dict[str, int] = {
    "recorded_turns": 0, "processed": 0, "skipped_trivial": 0, "skipped_role": 0,
    "skipped_shared": 0, "skipped_sensitive": 0,
    "facts_written": 0, "facts_would_write": 0, "facts_duplicate": 0, "facts_unverified": 0,
    "journal_written": 0, "journal_would_write": 0, "errors": 0, "nothing_to_write": 0,
    # how many conversations the extraction saw only the last PROMPT_CHARS characters of, and how much it never saw
    "transcripts": 0, "transcripts_clipped": 0, "transcript_chars_dropped": 0}
LAST: List[Dict[str, Any]] = []


def _cfg() -> Dict[str, Any]:
    e = os.environ

    def num(name: str, default: float) -> float:
        try:
            return float(e.get(name, default))
        except ValueError:
            return default
    idle = num("MEMORY_END_SESSION_IDLE_S", 1200)
    mode = (_inst.getenv("MEMORY_END_SESSION_MODE", "dry_run") or "dry_run").strip().lower()
    return {
        "enabled": (e.get("MEMORY_END_SESSION", "on") or "on").strip().lower()
        not in ("off", "0", "false", "no"),
        "mode": "live" if mode == "live" else "dry_run",
        "idle": idle,
        "idle_wa": num("MEMORY_END_SESSION_IDLE_WA_S", idle),
        "model": settings().batch_model,      # built-in default; Settings > Models > Background jobs decides (SPEC 840)
        "max_tokens": int(num("MEMORY_END_SESSION_MAX_TOKENS", 1500)),
        "max_facts": int(num("MEMORY_END_SESSION_MAX_FACTS", 6)),
        "dedup_score": num("MEMORY_END_SESSION_DEDUP_SCORE", 0.9),
        "dedup_text": num("MEMORY_END_SESSION_DEDUP_TEXT", 0.85),
        "attempts": int(num("MEMORY_END_SESSION_MAX_ATTEMPTS", 3)),
        "interval": num("MEMORY_END_SESSION_SWEEP_S", 60),
        # The journal entry also carries the `digest` tag: the 03:00 consolidation
        # skips it, otherwise it would re-extract from the summary the same facts
        # that are already written here, but WITHOUT fact_key (that is how the 34
        # memories about salary came about).
        "skip_consolidation": e.get("MEMORY_END_SESSION_SKIP_CONSOLIDATION", "1")
        not in ("0", "false", "no"),
    }


def enabled() -> bool:
    return _cfg()["enabled"]


# ── episodes (bookkeeping only; the transcript is the conversation history) ──

def _exec(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    return history.store().execute(sql, args)


def _open_row(session_id: str) -> Optional[Dict[str, Any]]:
    rows = _exec("SELECT * FROM memory_episodes WHERE session_id=? AND status='open' "
                 "ORDER BY created DESC LIMIT 1", (session_id,))
    return rows[0] if rows else None


# ── turn bookkeeping (called by the orchestrator) ───────────────────────────

def channel_of(session_id: str, channel: Optional[Dict[str, Any]]) -> str:
    ch = ((channel or {}).get("channel") or "").strip().lower()
    if ch:
        return ch
    if session_id.startswith("wa-"):
        return "whatsapp"
    if session_id.startswith("oa-"):
        return "api"
    return "app"


def _clip(s: str, n: int = MSG_CHARS) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def turn_record(user_text: str, answer: str, calls: List[Tuple[str, Dict[str, Any]]],
                device_tools: Optional[set] = None) -> Dict[str, Any]:
    """The turn as it reaches the extraction model: user text, answer,
    NAMES of the tools (never their results) and the facts passed to `remember`."""
    names = [n for n, _ in calls if n]
    remembered = [_clip(str(a.get("fact") or ""), 300) for n, a in calls
                  if n == "remember" and str(a.get("fact") or "").strip()]
    return _record_of(user_text, answer, names, sorted(set(names) & set(device_tools or ())),
                      remembered)


def _record_of(user_text: str, answer: str, names: List[str], device: List[str],
               remembered: List[str], skills_used: Optional[List[str]] = None,
               voice: bool = False, speaker: str = "") -> Dict[str, Any]:
    private = any(PRIVATE_TOOLS.match(n) for n in names)
    out = {"user": _clip(user_text),
           "answer": "(ha consultato la posta: contenuto non conservato)" if private
           else _clip(answer),
           "tools": names, "device": device, "remembered": [_clip(r, 300) for r in remembered]}
    if skills_used:
        out["skills"] = list(skills_used)       # SPEC §159: the skills the turn loaded
    if voice:
        # a spoken turn: the "user" is whoever the microphone heard, unless the phone's speaker check
        # said it was the person (`meta.speaker`, sent with `audio_end`)
        out["voice"] = True
        out["speaker"] = speaker
    return out


def _shared_owner(owner: str, p) -> bool:
    """True when `owner` is a shared account (registry kind `shared`; with a
    cold registry, any owner other than the person, or BRAIN_SHARED_SCOPE)."""
    if getattr(p, "space", None) is not None and owner == p.user_id:
        # SPEC §53: a work-space conversation feeds the SPACE's memory (its
        # owner is the work scope), never the person's.
        return False
    if getattr(p, "speaker", "") or owner != p.user_id:
        return True
    users = brain._REG.get("users") or {}
    if users:
        return (users.get(owner) or {}).get("kind") == "shared"
    return owner == (os.getenv("BRAIN_SHARED_SCOPE") or "family").strip().lower()


def note_turn(p, sess, rec: Optional["history.Recorded"],
              channel: Optional[Dict[str, Any]] = None) -> None:
    """Open (or extend) the episode of the conversation the turn was recorded
    in. Never raises: the memory must not be able to fail a turn."""
    try:
        if rec is None or not _cfg()["enabled"] or getattr(sess, "ephemeral", False):
            return          # SPEC §713: a temporary chat never feeds the memory
        role = ((channel or {}).get("role") or "").strip().lower()
        if role == "secretary" or p.user_id == "secretary" or not p.user_id:
            return          # the secretary never feeds the memory
        if _shared_owner(rec.owner or p.user_id, p):
            STATS["skipped_shared"] += 1
            return          # shared conversations never feed the memory
        sp = getattr(p, "space", None)
        if sp is not None and (sp.selected or (history.conversation_row(rec.conversation_id)
                                               or {}).get("visibility") == "private"):
            # SPEC §54.4: a private work chat stays its author's (its facts do
            # not become the space's), and a project-scoped member's writes
            # would need a project tag that episodes do not carry yet
            STATS["skipped_shared"] += 1
            return
        now = time.time()
        # the newest open episode is extended, or one is opened: two statements queued in order on the
        # history store's thread, not waited for (an error was only ever logged, see below)
        with history.deferred(history.store(), "memoria di fine conversazione: turno non registrato"):
            _exec("UPDATE memory_episodes SET last=?, session_id=? WHERE id=(SELECT id FROM memory_episodes "
                  "WHERE conversation_id=? AND status='open' ORDER BY created DESC LIMIT 1)",
                  (now, sess.id, rec.conversation_id))
            _exec("INSERT INTO memory_episodes (id, conversation_id, session_id, user_id, token_name, "
                  "role, channel, from_seq, created, last, status) SELECT ?,?,?,?,?,?,?,?,?,?,'open' "
                  "WHERE NOT EXISTS (SELECT 1 FROM memory_episodes WHERE conversation_id=? AND status='open')",
                  (uuid.uuid4().hex, rec.conversation_id, sess.id, rec.owner or p.user_id,
                   p.token_name,
                   role or None, channel_of(sess.id, channel), rec.user_seq, now, now,
                   rec.conversation_id))
        STATS["recorded_turns"] += 1
    except Exception:  # noqa: BLE001
        log.exception("memoria di fine conversazione: turno non registrato")


def episode_turns(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The episode's turns, rebuilt from the history messages: one per user
    message, with the LAST answer given to it (regenerations included)."""
    st = history.store()
    msgs = st.messages_in_range(row["conversation_id"], int(row["from_seq"]), row.get("to_seq"))
    users: Dict[str, Dict[str, Any]] = {}
    answers: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for m in msgs:
        if m["role"] == "user":
            users[m["id"]] = m
            order.append(m["id"])
        elif m["role"] == "assistant" and m.get("parent_id"):
            if (m.get("meta") or {}).get("kind"):
                continue                     # notes (background reports): not a turn
            answers[m["parent_id"]] = m
            if m["parent_id"] not in users:
                um = st.get_message(m["parent_id"])
                if um is not None and um["role"] == "user":
                    users[um["id"]] = um
                    order.append(um["id"])
    turns = []
    for uid in order:
        um, am = users[uid], answers.get(uid)
        meta = (am or {}).get("meta") or {}
        umeta = um.get("meta") or {}
        turns.append(_record_of(um.get("content") or "", (am or {}).get("content") or "",
                                list(meta.get("tools") or []), list(meta.get("device_tools") or []),
                                list(meta.get("remembered") or []), list(meta.get("skills") or []),
                                voice=umeta.get("input") == "voice", speaker=str(umeta.get("speaker") or "")))
    return turns[-MAX_TURNS:]


def _member_of(user_id: str, owner: str) -> bool:
    """`user_id` is a member of the shared account `owner` (the episode of a
    shared conversation continued by a member is the shared account's)."""
    from types import SimpleNamespace
    acc = history.cached_access(SimpleNamespace(user_id=user_id, unrestricted=True, scopes=()))
    return acc.can_read(owner)


def end_session(session_id: str, user_id: str, token_name: str, by: str = "app") -> bool:
    """Explicit close («Nuova conversazione»): the conversation goes
    straight into the queue. Only the token that opened it can close it."""
    if not enabled():
        return False
    row = _open_row(session_id)
    if (row is None or (row["token_name"] or "") != (token_name or "")
            or (row["user_id"] != user_id and not _member_of(user_id, row["user_id"]))):
        return False
    _exec("UPDATE memory_episodes SET status='pending', ended_by=? WHERE id=?", (by, row["id"]))
    wake()
    return True


# ── decision: is it worth it? ─────────────────────────────────────────────────

def _substantive_turn(t: Dict[str, Any]) -> bool:
    return any(n in SUBSTANTIVE_TOOLS or (n in t.get("device", []) and _SUBSTANTIVE_DEVICE.search(n))
               for n in t.get("tools", []))


def _trivial_turn(t: Dict[str, Any]) -> bool:
    tools = [n for n in t.get("tools", []) if n]
    if not tools:
        return False
    return all(n in TRIVIAL_TOOLS or (n in t.get("device", []) and not _SUBSTANTIVE_DEVICE.search(n))
               for n in tools)


def has_substance(turns: List[Dict[str, Any]]) -> bool:
    if any(_substantive_turn(t) for t in turns):
        return True
    return sum(1 for t in turns if t.get("user") and not _trivial_turn(t)) >= 2


def with_categories(prompt: str) -> str:
    """The install's category list in the extraction prompt (`<personal|work|...>`)."""
    return prompt.replace("<<categories>>", _categories.pipe())


# ── estrazione ──────────────────────────────────────────────────────────────

PROMPT = """You are the memory of a personal assistant. Read the conversation below
(between {who} and the assistant) and answer ONLY with a JSON object:

{{"summary": "<summary in <<language>>, 1-3 sentences, third person, no ephemeral details>",
  "facts": [{{"text": "<durable fact, a self-contained sentence in <<language>> in the third person>",
             "fact_key": "<snake_case slug of the SUBJECT if the fact has a single value, otherwise null>",
             "category": "<<<categories>>>",
             "evidence": "<the EXACT words of {who} (copied from a line starting with «{who}:») that state this fact>"}}],
  "people": ["<names of the people mentioned>"]}}

DURABLE facts: decisions, purchases, life changes, stable preferences, deadlines,
personal data. NOT facts: questions, small talk, smart-home commands, weather,
timers, web searches, things that only hold for today.
fact_key identifies WHAT the fact is about, not the fact itself: two statements
about the home address have the same fact_key ("home_address"), so the new one
replaces the old one. Use null for facts that legitimately accumulate.
A fact comes from what {who} says or confirms, not from what the assistant
answered: numbers, amounts, dates, durations and clauses the assistant read in a
document or calculated are NOT facts to save (they may be wrong, and the
document stays available), unless {who} confirmed them.
SOURCE RULE: the lines starting with «assistente:» are CONTEXT ONLY, to understand
what {who} means. NEVER take a fact about {who} (a preference, a habit, a like or
dislike, a trait, "always"/"never") from an assistant line, even if the assistant
says «I know that you prefer...» and even if {who} does not object. A preference
is a fact only if {who} says it about themselves in the first person («I hate
cilantro», «I prefer...»). A question or a doubt from {who} («what do you mean I
don't want...?») is NOT a statement: no fact. If {who} contests or corrects what
the assistant said, save nothing about the contested claim. When unsure whether
{who} really said it, leave the fact out. Every fact needs "evidence": the exact
words of {who}; without evidence do not output the fact.
Canonical keys: home_address (where they live now), employer, job_title,
salary_net_monthly, salary_gross_annual, work_address, marital_status.
Reuse a key already in use ONLY if it is about exactly the same subject:
a key that names a specific place or object (e.g. casa_<city>) holds only
for that one, and a new home address stays home_address.
{keys}{already}
"summary" is an EMPTY string if there is nothing personal to remember
(service questions: time, date, weather, calculations, smart-home commands). NEVER
write a summary saying there is nothing to remember: in that
case "summary" is "".
If there are no durable facts: "facts": [].
"people" does not contain {who} themselves nor the assistant.

Conversation:
{conversation}
"""

# Source nature (fence-removal plan): a conversation held inside a project is about that project. Without a project the prompt is
# unchanged (the language tests pin PROMPT byte for byte, so the note is inserted after formatting).
_PROJECT_NOTE = ("SOURCE NATURE: this conversation took place inside {kind} named «{name}». Keep at most two facts about it: "
                 "that {who} works on it and what it is for. Never keep purely technical content of the project (stack, files, "
                 "versions, settings, steps): it stays in the project. Facts about {who} themselves, said in the first "
                 "person, follow the normal rules.\n")


def source_note(who: str, project: Optional[Dict[str, Any]]) -> str:
    """The SOURCE NATURE line for a conversation of a project (`{"name", "shared"}`), else an empty string."""
    name = " ".join(str((project or {}).get("name") or "").split())[:120]
    if not name:
        return ""
    kind = "a shared project" if (project or {}).get("shared") else "a personal project"
    return _PROJECT_NOTE.format(kind=kind, name=name, who=who)


def with_source_note(prompt: str, note: str) -> str:
    """The SOURCE NATURE line goes right before the «summary» rules; no note, the prompt is returned as it is."""
    marker = '\n"summary" is an EMPTY'
    return prompt.replace(marker, "\n" + note.rstrip("\n") + marker, 1) if note and marker in prompt else prompt


def _project_of_episode(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    conv = history.conversation_row(row.get("conversation_id") or "") or {}
    pid = conv.get("project_id")
    if not pid:
        return None
    try:
        pr = history.store().get_project(pid) or {}
    except Exception:  # noqa: BLE001
        return None
    # a project of a work space may have other readers: say «shared» unless it is a plain personal folder
    return {"name": pr.get("name") or "", "shared": bool(pr.get("space_id"))}


# SPEC §163: a number the assistant wrote and the person never did. Wrong
# memories were born this way (an amount misread from a contract, a duration
# that was really the instalments left): the end-of-conversation extraction
# turned ERI's own answer into a "fact", and the next chat trusted it over the
# document. A fact carrying such a number is not written.
_NUMBER = re.compile(r"\d(?:[\d.,'\u202f\u00a0 ]*\d)?")


def _numbers(text: str) -> set:
    """Digit strings of `text` (separators removed, leading zeros dropped),
    at least 3 digits: «7.149 €» -> 7149, «3,23 %» -> 323, «266» -> 266."""
    out = set()
    for m in _NUMBER.finditer(text or ""):
        d = re.sub(r"\D", "", m.group(0)).lstrip("0")
        if len(d) >= 3:
            out.add(d)
    return out


def assistant_numbers(fact: str, turns: List[Dict[str, Any]]) -> List[str]:
    """Numbers of `fact` that only the assistant wrote: in one of its answers
    and in none of the person's messages (or things saved on request)."""
    nums = _numbers(fact)
    if not nums:
        return []
    said = set()
    told = set()
    for t in turns:
        said |= _numbers(t.get("user") or "")
        for r in t.get("remembered") or []:
            said |= _numbers(r)
        told |= _numbers(t.get("answer") or "")
    return sorted(n for n in nums if n in told and n not in said)


_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.S)
_KEY = re.compile(r"[^a-z0-9_]+")


def render(turns: List[Dict[str, Any]], who: str = "utente") -> str:
    return full_transcript(turns, who)[-PROMPT_CHARS:]


def full_transcript(turns: List[Dict[str, Any]], who: str = "utente") -> str:
    righe = []
    for t in turns:
        if t.get("user"):
            righe.append(f"{who}: {t['user']}")
        if t.get("remembered"):
            righe.append("(salvato in memoria: " + "; ".join(t["remembered"]) + ")")
        if t.get("answer"):
            righe.append(f"assistente: {t['answer']}")
    return "\n".join(righe)


def _pick_content(message: Dict[str, Any]) -> str:
    v = completion_text(message)
    return v if v.strip() else ""


def parse(raw: str, max_facts: int = 6) -> Dict[str, Any]:
    """Model JSON -> {summary, facts[], people[]}. Tolerant: broken JSON
    means «nothing to write», not an error."""
    out: Dict[str, Any] = {"summary": "", "facts": [], "people": []}
    if not raw or not raw.strip():
        return out
    txt = raw.strip()
    m = _FENCE.search(txt)
    if m:
        txt = m.group(1)
    if not txt.startswith("{"):
        a, b = txt.find("{"), txt.rfind("}")
        txt = txt[a:b + 1] if a >= 0 and b > a else ""
    try:
        d = json.loads(txt)
    except ValueError:
        return out
    if not isinstance(d, dict):
        return out
    out["summary"] = _clip(str(d.get("summary") or ""), 800)
    for it in d.get("facts") or []:
        if not isinstance(it, dict):
            continue
        text = _clip(str(it.get("text") or ""), 300)
        if not text:
            continue
        key = it.get("fact_key")
        key = _KEY.sub("_", str(key).strip().lower()).strip("_")[:64] if key else ""
        if key in ("null", "none"):
            key = ""
        cat = str(it.get("category") or "personal").strip().lower()
        out["facts"].append({"text": text, "fact_key": key or None,
                             "category": cat if cat in valid_categories() else _categories.fallback(),
                             "evidence": _clip(str(it.get("evidence") or ""), 300)})
        if len(out["facts"]) >= max_facts:
            break
    out["people"] = [_clip(str(x), 60) for x in (d.get("people") or [])
                     if isinstance(x, str) and x.strip()][:10]
    return out


# Summaries that describe the absence of content («no details were provided»,
# «no durable fact»): seen in the 2026-10-08 trial, they are noise in the
# journal. They are discarded in code, the prompt alone is not enough.
_EMPTY_SUMMARY = re.compile(
    r"non (?:sono|e') stat[oiae] (?:fornit|condivis|menzionat)|nessun (?:fatto|dettaglio|"
    r"informazione|dato) (?:durevol|personal|rilevant|da ricordare)|fatti durevoli|"
    r"nulla (?:di personale )?da ricordare|no durable facts|nothing to remember", re.I)


def clean(data: Dict[str, Any], who: str, user_id: str = "") -> Dict[str, Any]:
    """Cleanup after the model: no «empty» summaries, and the list of
    people does not include the speaker (nor the assistant)."""
    if data.get("summary") and _EMPTY_SUMMARY.search(data["summary"]):
        data["summary"] = ""
    me = {_norm(who), _norm(user_id), "assistente", "assistant", "eri"}
    data["people"] = [p for p in data.get("people") or [] if _norm(p) not in me]
    return data


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", (s or "").lower()).strip()


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


CANONICAL_KEYS = ("home_address", "employer", "job_title", "salary_net_monthly",
                  "salary_gross_annual", "work_address", "marital_status")


async def _fact_keys(user_id: str, conversation: str = "", limit: int = 60) -> List[str]:
    """Keys in use to propose to the model, so that it converges instead of
    inventing new ones. NOT just the first N: measured on 2026-10-07,
    alice has 371 and the first 60 (by frequency, then alphabetical) did not
    contain `home_address` but `casa_<citta'>`, and the model put the
    NEW home address under `casa_<citta'>`. Hence: the canonical ones if in
    use, then those with words present in the conversation, then the most used."""
    try:
        d = await brain._req("GET", brain._m("/v1/memories/fact-keys"), timeout=5,
                             params={"user_id": user_id, "limit": 1000})
    except ApiError:
        return []
    # class names only (SPEC §287): a key with a discriminator (`bank_account:h...`, `payslip_net:2026-09`) in this list
    # would be copied onto another account or month
    keys = list(dict.fromkeys(k["key"].split(":", 1)[0] for k in d.get("fact_keys") or [] if k.get("key")))
    words = {w for w in re.findall(r"[a-z]{4,}", conversation.lower())}
    canon = [k for k in CANONICAL_KEYS if k in keys]
    related = [k for k in keys if any(p in words for p in re.split(r"[_\-]", k) if len(p) >= 4)]
    out = list(dict.fromkeys(canon + related[:30] + keys))
    return out[:limit]


async def is_duplicate(fact: Dict[str, Any], user_id: str, remembered: List[str],
                       cfg: Dict[str, Any]) -> Optional[str]:
    """Reason not to write the fact, or None.

    The mem0 search score is NOT enough on its own: measured on
    2026-10-07, «Alice è celibe.» against the identical memory «Alice è
    celibe» gives 0.51 (the search is hybrid), while a paraphrase gives 0.76.
    Hence the text comparison on the top results is used TOO."""
    for r in remembered:
        if similar(fact["text"], r) >= cfg["dedup_text"]:
            return "remembered_in_session"
    try:
        res = await brain.search_memories(fact["text"], user_id, limit=3)
    except ApiError:
        return None     # search down: better a duplicate than losing a fact
    for m in res:
        mem = m.get("memory") or ""
        key = (m.get("metadata") or {}).get("fact_key")
        if similar(fact["text"], mem) >= cfg["dedup_text"]:
            return "same_text"
        if (m.get("score") or 0) >= cfg["dedup_score"] and (
                not fact.get("fact_key") or key == fact.get("fact_key")):
            return "high_score"
    return None


# SPEC §728: a fact about the person must come from the person's own words. A
# preference («prefers», «hates», «never», «always»...) needs a first-person,
# non-question sentence of the USER as evidence; assistant answers are context.
_PREF_FACT = re.compile(
    r"\b(prefer\w*|ama|amano|adora|odia|detesta|apprezza|evita|piace|piacciono|non (?:vuole|sopporta|mette|usa|"
    r"mangia|beve)|vuole|sempre|mai|soltanto|solo|abitudine|likes?|loves?|hates?|dislikes?|avoids?|never|always|"
    r"only|aime|d[ée]teste|jamais|toujours)\b", re.I)
_PREF_SAY = re.compile(
    r"\b(preferisco|prefer|amo|adoro|odio|detesto|evito|apprezzo|mi piace\w*|non mi piace\w*|non sopporto|non voglio|"
    r"voglio|sempre|mai|soltanto|solo|i (?:\w+ )?(?:like|love|hate|prefer|avoid|never|always|only|don'?t|do not)|"
    r"j'aime|je d[ée]teste|je pr[ée]f[èe]re|jamais|toujours)\b", re.I)
_QUESTION = re.compile(r"\?|^\s*(?:in che senso|che significa|perch[ée]|davvero|ma |what do you mean|why |really)", re.I)


def is_preference(text: str) -> bool:
    return bool(_PREF_FACT.search(text or ""))


def user_evidence(fact: Dict[str, Any], turns: List[Dict[str, Any]]) -> str:
    """The fact's `evidence` (normalised) if it is part of a sentence of a USER
    message that is not a question or doubt; otherwise ''. Assistant lines never count."""
    ev = _norm(str(fact.get("evidence") or ""))
    if len(ev.split()) < 2:
        return ""
    for t in turns:
        # the quote may span several consecutive sentences of one message (models copy a whole passage); it still
        # must not touch a question or a doubt, so match inside runs of consecutive statement sentences
        run: List[str] = []
        for sent in re.split(r"(?<=[.!?\n])\s*", t.get("user") or "") + [None]:
            if sent is not None and sent.strip() and not _QUESTION.search(sent):
                run.append(sent)
                continue
            if run and ev in _norm(" ".join(run)):
                return ev
            if sent is not None and sent.strip():
                run = []
                if ev in _norm(sent):
                    return ""                       # inside a question or doubt
            elif sent is None:
                run = []
    return ""


def _voice_unverified(ev: str, turns: List[Dict[str, Any]]) -> bool:
    """True when the quoted words were heard by a microphone and the phone's speaker check did not say it was
    the person (a TV, a guest, a call on speaker). Such a fact is not «said by the person»: it waits in
    «Da rivedere». Typed turns are never affected."""
    def ok(t: Dict[str, Any]) -> bool:
        return not t.get("voice") or t.get("speaker") == "user"
    holders = [t for t in turns if ev in _norm(t.get("user") or "")]
    if holders:
        return not any(ok(t) for t in holders)
    return not all(ok(t) for t in turns)


def grounding(fact: Dict[str, Any], turns: List[Dict[str, Any]]) -> Optional[str]:
    """None = can be written (and sets `said_by` = 'person' when the user's own
    words back it); otherwise the reason it is discarded (SPEC §728)."""
    ev = user_evidence(fact, turns)
    if fact.get("evidence") and not ev:
        return "evidence_not_from_user"      # taken from the assistant, a question, or invented
    if is_preference(fact["text"]):
        if not ev:
            return "preference_without_user_statement"
        if not _PREF_SAY.search(ev):
            return "preference_not_first_person"
    fact["said_by"] = "person" if ev and not _voice_unverified(ev, turns) else None
    return None


def fact_payload(fact: Dict[str, Any], user_id: str, channel: str,
                 conversation_id: Optional[str] = None, project: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """SAME shape as the optional memory plugin (client.add_memory), so that
    eri-brain-api's supersession by fact_key works: `messages` (not `text`),
    `infer: False` (the fact is already distilled), `fact_key` and `source_ui`
    inside `metadata`. SPEC §166: `provenance` names the conversation; who
    said it is not known here (None), so the fact waits in «Da rivedere»."""
    body: Dict[str, Any] = {
        "messages": [{"role": "user", "content": fact["text"]}],
        "user_id": user_id, "infer": False,
        "metadata": {"source_ui": channel,
                     "provenance": {"kind": "conversation", "channel": channel,
                                    "conversation_id": conversation_id, "said_by": None}},
        "category": fact["category"],
        "tags": ["brain-assist", "fine-conversazione"]}
    if fact.get("said_by") == "person":
        # the person's own words back it (SPEC §728): stated by them
        body["metadata"]["provenance"] = {"kind": "stated", "via": "conversation-end", "channel": channel,
                                          "conversation_id": conversation_id, "said_by": "person"}
    if fact.get("fact_key"):
        body["metadata"]["fact_key"] = fact["fact_key"]
    name = " ".join(str((project or {}).get("name") or "").split())[:120]
    if name:
        body["metadata"]["source_project"] = {"name": name}      # fence-removal plan: where the fact came from
    return body


def journal_payload(summary: str, people: List[str], user_id: str, channel: str,
                    date: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    text = summary.strip()
    if people:
        text += "\nPersone: " + ", ".join(people)
    tags = ["assist-chat", channel] + (["digest"] if cfg["skip_consolidation"] else [])
    return {"text": text, "user_id": user_id, "tags": tags, "source_ui": channel, "date": date}


# ── elaborazione ────────────────────────────────────────────────────────────

async def process(row: Dict[str, Any]) -> Dict[str, Any]:
    """A finished conversation -> journal + facts (or their log in trial mode)."""
    cfg = _cfg()
    live = cfg["mode"] == "live"
    uid, ch = row["user_id"], row["channel"]
    turns = episode_turns(row)
    res: Dict[str, Any] = {"id": row["id"], "user_id": uid, "channel": ch, "mode": cfg["mode"],
                           "turns": len(turns)}
    if (row.get("role") or "") == "secretary" or uid == "secretary":
        STATS["skipped_role"] += 1
        return {**res, "status": "skipped", "reason": "secretary"}
    reg = await brain.registry()
    kind = (reg.get("users", {}).get(uid) or {}).get("kind")
    if reg.get("users") and kind is None:
        STATS["skipped_role"] += 1
        return {**res, "status": "skipped", "reason": "unknown_user"}
    if kind == "agent":
        STATS["skipped_role"] += 1
        return {**res, "status": "skipped", "reason": "agent_user"}
    if kind == "shared":
        # episodes opened before this rule (or by an older version)
        STATS["skipped_shared"] += 1
        return {**res, "status": "skipped", "reason": "shared_account"}
    if not turns:
        STATS["skipped_trivial"] += 1
        return {**res, "status": "skipped", "reason": "empty"}
    # SPEC §159: a conversation may hold a procedure without holding a fact
    may_learn = learn.worth_review(turns) is not None
    if not has_substance(turns) and not may_learn:
        STATS["skipped_trivial"] += 1
        return {**res, "status": "skipped", "reason": "trivial"}
    if sensitive_episode(row, turns):
        STATS["skipped_sensitive"] += 1
        return {**res, "status": "skipped", "reason": "sensitive_health"}
    who = ((reg.get("users", {}).get(uid) or {}).get("display_name") or uid)
    skill = await _learn(row, uid, turns, who) if may_learn else None
    if skill is not None:
        res["skill"] = skill
    if not has_substance(turns):
        STATS["skipped_trivial"] += 1
        return {**res, "status": "skipped", "reason": "trivial"}

    remembered = [r for t in turns for r in t.get("remembered", [])]
    full = full_transcript(turns, who)
    conversation = full[-PROMPT_CHARS:]
    STATS["transcripts"] += 1
    if len(full) > PROMPT_CHARS:
        # a counter, not a change: the extraction still reads only the tail (design doc 2026-12, point 4)
        STATS["transcripts_clipped"] += 1
        STATS["transcript_chars_dropped"] += len(full) - PROMPT_CHARS
        log.info("memory_end: transcript of %d chars clipped to the last %d (%d clipped so far of %d)",
                 len(full), PROMPT_CHARS, STATS["transcripts_clipped"], STATS["transcripts"])
    keys = await _fact_keys(uid, conversation)
    proj = _project_of_episode(row)
    prompt = with_categories(localize(PROMPT)).format(
        who=who, conversation=conversation,
        keys=("Keys already in use: " + ", ".join(keys[:60]) + "\n") if keys else "",
        already=("Already saved during the conversation (do NOT repeat them): "
                 + "; ".join(remembered) + "\n") if remembered else "")
    prompt = with_source_note(prompt, source_note(who, proj))
    # End-of-session memory extraction goes through the background lane (2026-10-25).
    with llm.background():
        out = await job_models.chat("memory_end", cfg["model"], [{"role": "user", "content": prompt}],
                                    cfg["max_tokens"])
    data = clean(parse(_pick_content(out.get("message") or {}), cfg["max_facts"]), who, uid)
    if not data["summary"] and not data["facts"]:
        STATS["nothing_to_write"] += 1
    day = datetime.fromtimestamp(row["last"], ZoneInfo(settings().timezone)).date().isoformat()
    written, would, dups = [], [], []
    unverified = []
    for f in data["facts"]:
        only_ours = assistant_numbers(f["text"], turns)
        if only_ours:
            STATS["facts_unverified"] += 1
            unverified.append({"text": f["text"], "numbers": only_ours})
            log.info("memoria scartata: numeri solo dell'assistente (%d numeri, %d caratteri)",
                     len(only_ours), len(f["text"]))        # never the fact itself (audit P-8)
            continue
        bad = grounding(f, turns)
        if bad:
            STATS["facts_unverified"] += 1
            unverified.append({"text": f["text"], "reason": bad})
            log.info("memoria scartata: %s (%d caratteri)", bad, len(f["text"]))
            continue
        why = await is_duplicate(f, uid, remembered, cfg)
        if why:
            STATS["facts_duplicate"] += 1
            dups.append({"text": f["text"], "reason": why})
            continue
        body = fact_payload(f, uid, ch, row.get("conversation_id"), proj)
        if live:
            await brain._req("POST", brain._m("/v1/memories/"), timeout=60, json=body)
            STATS["facts_written"] += 1
            written.append(f)
        else:
            STATS["facts_would_write"] += 1
            would.append(f)
            log.info("DRY-RUN memoria uid=%s ch=%s fact_key=%s cat=%s: %s",
                     uid, ch, f.get("fact_key"), f["category"], f["text"])
    journal = None
    if data["summary"]:
        jb = journal_payload(data["summary"], data["people"], uid, ch, day, cfg)
        if live:
            await brain._req("POST", brain._m("/v1/journal/"), json=jb)
            STATS["journal_written"] += 1
        else:
            STATS["journal_would_write"] += 1
            log.info("DRY-RUN journal uid=%s ch=%s date=%s tags=%s: %s",
                     uid, ch, day, jb["tags"], jb["text"])
        journal = len(jb["text"])
    STATS["processed"] += 1
    return {**res, "status": "done", "facts": len(written), "facts_would": len(would),
            "duplicates": len(dups), "unverified": len(unverified), "journal_chars": journal,
            "fact_keys": [f.get("fact_key") for f in written + would if f.get("fact_key")]}


async def _learn(row: Dict[str, Any], uid: str, turns: List[Dict[str, Any]], who: str
                 ) -> Optional[Dict[str, Any]]:
    """SPEC §159: the procedure review of an ended conversation. The skill is
    the PERSON's: in a work space the chat's author (scope work), never the
    space's scope. Dry run (MEMORY_END_SESSION_MODE): nothing reviewed."""
    if _cfg()["mode"] != "live":
        return None
    conv = history.conversation_row(row["conversation_id"]) or {}
    meta = conv.get("meta") or {}
    if conv.get("space_id"):
        person, scope = conv.get("author") or "", skills.SCOPE_WORK
    else:
        person, scope = uid, skills.SCOPE_PERSONAL
    if not person:
        return None
    return await learn.review_episode(person, turns, who=who, scope=scope,
                                      ctx={"conversation_id": row["conversation_id"],
                                           "agent_id": meta.get("agent_id")})


def due(now: Optional[float] = None) -> List[Dict[str, Any]]:
    cfg = _cfg()
    now = now or time.time()
    return _exec(
        "SELECT * FROM memory_episodes WHERE status='pending' OR (status='open' AND ("
        "(channel='whatsapp' AND last < ?) OR (channel<>'whatsapp' AND last < ?))) "
        "ORDER BY last LIMIT 20", (now - cfg["idle_wa"], now - cfg["idle"]))


async def sweep(now: Optional[float] = None) -> int:
    """Processes the finished conversations. One at a time: there is only one GPU."""
    cfg = _cfg()
    n = 0
    for row in due(now):
        # The episode ends HERE: later turns open a new one.
        to_seq = row.get("to_seq") or history.store().max_seq(row["conversation_id"])
        _exec("UPDATE memory_episodes SET status='processing', attempts=attempts+1, to_seq=? "
              "WHERE id=?", (to_seq, row["id"]))
        row = {**row, "to_seq": to_seq}
        try:
            res = await process(row)
        except Exception as e:  # noqa: BLE001
            STATS["errors"] += 1
            err = f"{type(e).__name__}: {getattr(e, 'code', '')} {str(e)[:200]}"
            log.warning("memoria di fine conversazione %s fallita: %s", row["id"], err)
            final = row["attempts"] + 1 >= cfg["attempts"]
            # Retry at the next sweep (pending); give up after N attempts.
            _exec("UPDATE memory_episodes SET status=?, error=?, "
                  "finished=CASE WHEN ? THEN ? ELSE finished END WHERE id=?",
                  ("error" if final else "pending", err, final, time.time(), row["id"]))
            continue
        _exec("UPDATE memory_episodes SET status=?, result=?, finished=?, error=NULL "
              "WHERE id=?", (res["status"], json.dumps(res, ensure_ascii=False), time.time(),
                             row["id"]))
        LAST.append(res)
        del LAST[:-10]
        log.info("fine conversazione %s: %s", row["id"], {k: v for k, v in res.items() if k != "id"})
        n += 1
    return n


def recover() -> int:
    """All'avvio: quelle rimaste a meta' («processing») tornano in coda."""
    if not enabled():
        return 0
    rows = _exec("SELECT id FROM memory_episodes WHERE status='processing'")
    for r in rows:
        _exec("UPDATE memory_episodes SET status='pending' WHERE id=?", (r["id"],))
    # Closed episodes older than 30 days are of no use (the messages stay).
    _exec("DELETE FROM memory_episodes WHERE status NOT IN ('open','pending','processing') "
          "AND finished < ?", (time.time() - 30 * 86400,))
    return len(rows)


def counts() -> Dict[str, Any]:
    cfg = _cfg()
    out: Dict[str, Any] = {"enabled": cfg["enabled"], "mode": cfg["mode"],
                           "idle_s": cfg["idle"], "idle_wa_s": cfg["idle_wa"],
                           "stats": dict(STATS), "last": list(LAST[-5:])}
    try:
        rows = _exec("SELECT status, COUNT(*) AS n FROM memory_episodes GROUP BY status")
        out["by_status"] = {r["status"]: r["n"] for r in rows}
    except Exception as e:  # noqa: BLE001
        out["by_status"] = {"error": type(e).__name__}
    return out


# ── worker ──────────────────────────────────────────────────────────────────

_WAKE: Optional[asyncio.Event] = None
_WORKER: Optional[asyncio.Task] = None


def wake() -> None:
    if _WAKE is not None:
        _WAKE.set()


async def _worker() -> None:
    while True:
        workers.beat("memory_end")
        try:
            await sweep()
        except Exception:  # noqa: BLE001
            log.exception("sweeper della memoria di fine conversazione")
        try:
            assert _WAKE is not None
            await asyncio.wait_for(_WAKE.wait(), timeout=_cfg()["interval"])
        except asyncio.TimeoutError:
            pass
        if _WAKE is not None:
            _WAKE.clear()


def start_worker() -> None:
    """Started in the lifespan. `MEMORY_END_WORKER=0` turns it off (tests)."""
    global _WORKER, _WAKE
    if not enabled() or os.getenv("MEMORY_END_WORKER", "1") in ("0", "false", "no"):
        return
    if _WORKER is not None and not _WORKER.done():
        return
    _WAKE = asyncio.Event()
    _WORKER = workers.supervise("memory_end", _worker, stale_after=_cfg()["interval"] * 3 + 900)


async def stop_worker() -> None:
    global _WORKER
    if _WORKER is not None:
        _WORKER.cancel()
        try:
            await _WORKER
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _WORKER = None


def reset_state() -> None:
    for k in STATS:
        STATS[k] = 0
    LAST.clear()
