# SPDX-License-Identifier: MPL-2.0
"""Request models shared by several routers, and small metadata helpers."""

import os
import re
from brain_core import compat_env
import rest_auth
from . import provenance as _prov
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional

# Technical terms recognized as entities even if not capitalized. The list
# is generic (public self-hosted products); whoever wants to add their own
# (a bank, a supplier, a project) puts them in ERI_TECH_TERMS, comma-separated,
# without touching the code: personal names are not in the repository.
_DEFAULT_TECH_TERMS = (
    "Unraid", "ERI", r"RTX\s*\d+\w*", "Nextcloud", "Paperless", "AFFiNE", "LibreChat", "Ollama", "Docker",
    "Gemma", "pgvector", "Kuzu", "Tailscale", "Cloudflare", "Forgejo", "Immich", "Authentik", "Vaultwarden",
    "n8n", "Actual", "Ghostfolio",
)


def _tech_terms_pattern(extra: str = "") -> "re.Pattern[str]":
    """The known technical terms: the generic list plus `extra` (comma
    separated, literal; a space also matches no space: "Acme Bank" ~ "AcmeBank")."""
    terms = list(_DEFAULT_TECH_TERMS)
    for t in (extra or "").split(","):
        t = t.strip()
        if t:
            terms.append(r"\s*".join(re.escape(w) for w in t.split()))
    return re.compile(r"\b(" + "|".join(terms) + r")\b", re.IGNORECASE)


_TECH_TERMS = _tech_terms_pattern(compat_env.get("ERI_TECH_TERMS", "MEM0_TECH_TERMS", default=""))  # compat:old-name


# Extract simple entities from the text (proper names, technical systems)
def extract_entities(text: str) -> List[str]:
    # Nomi propri capitalizzati (non inizio frase)
    words = re.findall(r'(?<=[^.!?\s])\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)', text)
    # Termini tecnici noti (elenco generico + ERI_TECH_TERMS)
    tech = _TECH_TERMS.findall(text)
    # Single capitalized proper names in the middle of the sentence
    proper = re.findall(r'\b([A-Z][a-z]{2,})\b', text)
    all_ents = list(set([w.strip() for w in words + tech + proper if len(w.strip()) > 2]))
    # Filtra stopwords comuni
    stopwords = {'User','The','This','That','With','From','Into','Upon','When','Where','Which','Their','There','These','Those','Has','Have','Had','Was','Were','Been','Being','Will','Would','Could','Should','Shall','May','Might','Must','Can','Did','Does','Both','Each','More','Most','Such','Also','Than','Then','Only','Very','Just','Even','Still','About','After','Before','Between','Through','During','Against','Within','Without'}
    return [e for e in all_ents if e not in stopwords][:10]

class AddRequest(BaseModel):
    messages: List[Dict[str, str]] = Field(min_length=1, max_length=100)
    user_id: str = Field(default="", max_length=80)
    metadata: Optional[Dict[str, Any]] = None
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    project: Optional[str] = None
    infer: bool = True            # False = store verbatim, skip LLM fact extraction

class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    user_id: str = Field(default="", max_length=80)
    limit: int = Field(default=10, ge=1, le=100)
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    project: Optional[str] = None
    type: Optional[str] = None    # e.g. "coding_session"

class PatchRequest(BaseModel):
    memory: str = Field(min_length=1, max_length=100_000)
    # SPEC §166: «Correggi» from the review UI — the person wrote this text, so
    # it becomes stated by them and confirmed (an agent's edit leaves it alone)
    confirm: bool = False

class RiassegnaFactKey(BaseModel):
    """Moves a memory under another fact key.

    It serves the opposite case of supersession: not «these are the same fact,
    keep one» but «these are NOT the same fact, separate them». The fact_key backfill
    of 27/07 merged too much — `bank_iban` covered three different accounts,
    `payment_day_of_month` two distinct payments — and without a way to
    separate them the only alternative was leaving them contradictory forever.
    """
    id: str
    fact_key: str = Field(min_length=1, max_length=64)

class RiassegnaRequest(BaseModel):
    assegnazioni: List[RiassegnaFactKey] = Field(min_length=1, max_length=50)

class JournalRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    date: Optional[str] = None    # YYYY-MM-DD, default today
    tags: Optional[List[str]] = None
    user_id: str = ""
    source_ui: str = "unknown"

class SessionRequest(BaseModel):
    project: str
    summary: str
    decisions: Optional[List[str]] = None
    files_changed: Optional[List[str]] = None
    next_steps: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    user_id: str = ""
    source_ui: str = "unknown"
    # Claude session UUID — same key agentmemory uses, links the two stores
    session_id: Optional[str] = None
    # What kind of session it is, when it is not a code one.
    #
    # WHY it exists: the optional agent plugin has always sent it
    # (`session_type: "hermes_chat"`), but not being declared here pydantic
    # silently dropped it — verified on 2026-08-01, zero rows out of 143
    # carried it. The plugin believed it was marking WhatsApp conversations and
    # marked nothing, so they were indistinguishable from code sessions
    # and came out of `recall_coding_sessions`: ten thousand characters of chat about
    # limoncello at the top of the context of every development session.
    #
    # The filter today lives in the MCP and relies on `source_ui`/`project`, which
    # work but are hints. This is the field that says the thing
    # directly, and the one to rely on for the upstream filter when
    # all consumers are ready.
    session_type: str = "coding_session"

class KnowledgeSearchRequest(BaseModel):
    query: str
    notebook: Optional[str] = None   # notebook id; default = all
    limit: int = 10

class KnowledgeNoteRequest(BaseModel):
    path: str            # es. "/idee/homelab"
    markdown: str
    notebook: Optional[str] = None   # default: SIYUAN_DEFAULT_NOTEBOOK (per nome)

class KnowledgeAppendRequest(BaseModel):
    parent_id: str
    markdown: str

class ProjectDocRequest(BaseModel):
    markdown: str

class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    list_id: Optional[str] = None       # None = the person's default list
    notes: str = ""
    due: Optional[str] = None           # YYYY-MM-DD, or ISO datetime with offset
    priority: int = Field(0, ge=0, le=3)  # 0 none, 1 low, 2 medium, 3 high
    labels: Optional[List[str]] = None
    project_id: Optional[str] = None    # a shared project (brain_projects.id); the task stays personal
    user_id: str = ""

class TaskUpdateRequest(BaseModel):
    """Only the fields sent change (`due: null` clears it); `list_id` moves."""
    title: Optional[str] = None
    done: Optional[bool] = None
    due: Optional[str] = None
    notes: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=3)
    labels: Optional[List[str]] = None
    list_id: Optional[str] = None
    project_id: Optional[str] = None    # `null` clears it
    user_id: str = ""

class KnowledgeDocUpdateRequest(BaseModel):
    markdown: str

# The repeat rules the calendar writes: FREQ first, then INTERVAL (1-99), BYDAY (weekly), COUNT (1-999) or UNTIL (a date). The service
# checks the rest (each once, never COUNT and UNTIL together). BYDAY and UNTIL need the native calendar (CALENDAR_BACKEND=pim).
_RRULE_PART = r"INTERVAL=\d{1,2}|COUNT=\d{1,3}|UNTIL=\d{8}"
_RRULE_DAYS = r"BYDAY=(?:MO|TU|WE|TH|FR|SA|SU)(?:,(?:MO|TU|WE|TH|FR|SA|SU)){0,6}"
RRULE_BODY = rf"(?:FREQ=(?:YEARLY|MONTHLY|DAILY)(?:;(?:{_RRULE_PART}))*|FREQ=WEEKLY(?:;(?:{_RRULE_PART}|{_RRULE_DAYS}))*)"
RRULE_PATTERN = rf"^{RRULE_BODY}$"

class CalendarGuest(BaseModel):
    """One guest of an event. A guest is data until `send_invitations` says otherwise (docs/dev/eri-pim-contract.md, 3.2)."""
    email: str = Field(..., max_length=254)
    name: Optional[str] = Field(None, max_length=120)

class CalendarLinkedPerson(BaseModel):
    """A contact the event is ABOUT ("lunch with Dora"). Never invited: the name is ignored, the contact is looked up by id."""
    id: int
    name: Optional[str] = Field(None, max_length=200)

class CalendarEventCreate(BaseModel):
    summary: str
    start: str                      # ISO: YYYY-MM-DD (all-day) o YYYY-MM-DDTHH:MM
    end: Optional[str] = None       # default: start+1h (or same day if all-day)
    all_day: bool = False
    location: str = ""
    description: str = ""
    calendar: Optional[str] = None  # display name; default: primo calendario
    # WHICH calendar to write to. Without this field creation always ended up
    # on the compose's CalDAV account, whoever pressed the button.
    user_id: str = ""
    # Event reminder (VALARM DISPLAY), minutes BEFORE the start: 0 = at the event
    # time. None = no alarm (previous behavior).
    alarm_minutes: Optional[int] = Field(None, ge=0, le=10080)
    # «Show as: Free» (TRANSP:TRANSPARENT). False = busy, as before.
    transparent: bool = False
    # Recurrence, a restricted RRULE: `FREQ=YEARLY` (+ `;INTERVAL=n`, `;COUNT=n`). None = a single event.
    rrule: Optional[str] = Field(None, pattern=RRULE_PATTERN)
    # Which agenda the named calendar belongs to (`owner` of /v1/calendar/calendars). Two agendas can have calendars with
    # the same display name; without this the first one that has the name wins. With it, only that agenda is searched.
    calendar_owner: Optional[str] = Field(None, max_length=64)
    # The VEVENT UID, when the caller needs to know it before the write (idempotent retries, an .ics that must carry the
    # same UID). Absent = a fresh one, as before. A UID that already exists in the calendar is refused (409), never overwritten.
    uid: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9@._-]{8,200}$")
    # Guests and linked people (the native calendar only, CALENDAR_BACKEND=pim). Absent: none. New guests are written HELD and are
    # invited only when `send_invitations` is true; the answer echoes it. `organizer` is the address invitations come from.
    attendees: Optional[List[CalendarGuest]] = Field(None, max_length=200)
    linked_people: Optional[List[CalendarLinkedPerson]] = Field(None, max_length=100)
    send_invitations: Optional[bool] = None
    organizer: Optional[str] = Field(None, max_length=254)

class CalendarEventUpdate(BaseModel):
    summary: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    all_day: Optional[bool] = None
    location: Optional[str] = None
    description: Optional[str] = None
    user_id: str = ""
    # A list REPLACES the guests (or the linked people); [] clears them; absent leaves them alone. See CalendarEventCreate.
    attendees: Optional[List[CalendarGuest]] = Field(None, max_length=200)
    linked_people: Optional[List[CalendarLinkedPerson]] = Field(None, max_length=100)
    send_invitations: Optional[bool] = None
    organizer: Optional[str] = Field(None, max_length=254)
    # «Show as: Free» (true) or busy (false); absent leaves it alone. Native calendar only.
    transparent: Optional[bool] = None
    # The series' repeat rule: a rule replaces it, "" removes it, absent leaves it alone. Native calendar only.
    rrule: Optional[str] = Field(None, pattern=rf"^(?:|{RRULE_BODY})$")
    # Which occurrences the edit is for: "all" (the series, the default) or "this" (the occurrence named by `recurrence_id`, as the
    # list prints it: an override with that RECURRENCE-ID is written). "this_and_following" is refused (422).
    scope: Optional[str] = Field(None, max_length=32)
    recurrence_id: Optional[str] = Field(None, max_length=40)

def _build_metadata(req: AddRequest) -> Dict[str, Any]:
    meta = dict(req.metadata or {})
    if req.tags:     meta["tags"] = [t.strip().lower() for t in req.tags if t.strip()]
    if not rest_auth.first_party_writer():
        # a client token cannot write the labels that make a memory read as «stated» or «confirmed» by the person
        meta = _prov.strip_reserved(meta, rest_auth.current_token_name())
    if req.category: meta["category"] = req.category.strip().lower()
    if req.project:  meta["project"] = req.project.strip().lower()
    # bi-temporality: every fact carries when it became true (Graphiti-style
    # validity window; valid_to is implicit = superseded_at on replacement)
    meta.setdefault("valid_from", datetime.now(timezone.utc).date().isoformat())
    if meta.get("kind") == "belief":
        # SPEC 807 M4: an inference never carries a fact_key, so it cannot enter supersession or retire a fact
        meta.pop("fact_key", None)
    return meta

def _match_meta(meta: Any, tags=None, category=None, project=None, mtype=None) -> bool:
    if not isinstance(meta, dict): meta = {}
    if category and meta.get("category") != category.strip().lower(): return False
    if project and meta.get("project") != project.strip().lower(): return False
    if mtype and meta.get("type") != mtype: return False
    if tags:
        have = set(meta.get("tags") or [])
        if not have.intersection(t.strip().lower() for t in tags): return False
    return True
