# SPDX-License-Identifier: MPL-2.0
"""Monica CRM proxy (/v1/crm)."""

import asyncio
import httpx
import os
import re
from brain_core.auth.deps import require_actor as any_actor
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional
from brain_core import crm_facts
from .config import DEFAULT_USER, MONICA_OWNER, MONICA_TOKEN, MONICA_URL
# In THIS module every `_guard_scope(act, user_id)` is the rule for a person's SERVICES (live
# Monica): the person, their groups, administrators and service credentials, never a mere
# `reader` grant (README: access to a person's services is not a grant). The data-level
# `identity._guard_scope` stays for memories, journal and documents.
from .identity import _guard_service as _guard_scope, service_config
from .swr import invalidate as _swr_invalidate, swr as _swr
from . import birthday_events as _birthday_events
from . import pim_client as _pim

router = APIRouter()

_MONICA_ENV_FALLBACK = {MONICA_OWNER: MONICA_TOKEN,
                        **{k.removeprefix("MONICA_TOKEN_").lower(): v
                           for k, v in os.environ.items()
                           if k.startswith("MONICA_TOKEN_") and v}}

def _monica_token_for(user: str) -> str:
    u = (user or "").strip().lower()
    return service_config(u, "monica").get("token") or _MONICA_ENV_FALLBACK.get(u, "")

def _monica_headers(user: str = DEFAULT_USER) -> dict:
    return {"Authorization": f"Bearer {_monica_token_for(user)}", "Accept": "application/json"}

# ── Monica CRM proxy (people, relationships, reminders) ──────────────────────
# Read+write access to the personal CRM, exposed through the brain MCP so
# any AI model can look up contacts and log interactions/reminders.

class CrmNote(BaseModel):
    contact_id: int
    body: str
    user_id: str = ""

class CrmNotePatch(BaseModel):
    """Edit one note. `text` and/or `tags`; the fact header (marker, fact_id,
    source, date) is re-rendered by the server, so it survives the edit and the
    note becomes `manual` (the Monica sync never overwrites it again)."""
    text: Optional[str] = None
    tags: Optional[List[str]] = None
    user_id: str = ""


class CrmReminder(BaseModel):
    contact_id: int
    title: str
    initial_date: str                  # YYYY-MM-DD (Monica field name)
    frequency_type: str = "one_time"   # one_time | week | month | year
    frequency_number: int = 1
    user_id: str = ""

class CrmActivity(BaseModel):
    contact_id: int
    summary: str
    description: str = ""
    happened_at: Optional[str] = None  # YYYY-MM-DD, default today
    user_id: str = ""

def _via_pim() -> bool:
    return _pim.on("crm")


def _crm_ready(user: str = DEFAULT_USER):
    if not _monica_token_for(user):
        raise HTTPException(503, f"CRM not configured for profile '{user}'")

def _crm_slim(x: dict) -> dict:
    career = ((x.get("information") or {}).get("career") or {})
    return {"id": x.get("id"), "name": x.get("complete_name"),
            "complete_name": x.get("complete_name"),
            "first_name": x.get("first_name"), "last_name": x.get("last_name"),
            "job": career.get("job"), "company": career.get("company"),
            "description": x.get("description"),
            "last_updated": x.get("updated_at")}

@router.get("/v1/crm/contacts")
async def crm_list_contacts(query: str = "", limit: int = 0, user_id: str = "",
                            act = Depends(any_actor)):
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "GET", "/v1/crm/contacts", params={"query": query, "limit": limit or None, "user_id": user_id})
    _crm_ready(user_id)
    async with httpx.AsyncClient(timeout=60) as c:
        if query:
            # Server-side search passthrough (Monica searches names + fields).
            r = await c.get(f"{MONICA_URL}/api/contacts",
                            params={"query": query, "limit": min(limit, 100) if limit > 0 else 100},
                            headers=_monica_headers(user_id))
            r.raise_for_status()
            j = r.json()
            data = j.get("data", [])
            total = (j.get("meta") or {}).get("total", len(data))
        elif limit and limit > 0:
            # Backward-compatible bounded listing.
            r = await c.get(f"{MONICA_URL}/api/contacts?limit={min(limit,100)}",
                            headers=_monica_headers(user_id))
            r.raise_for_status()
            j = r.json()
            data = j.get("data", [])
            total = (j.get("meta") or {}).get("total", len(data))
        else:
            # Fetch ALL contacts by paging Monica (100/page, bounded 20 pages).
            data, total, page = [], 0, 1
            while page <= 20:
                r = await c.get(f"{MONICA_URL}/api/contacts?limit=100&page={page}",
                                headers=_monica_headers(user_id))
                r.raise_for_status()
                j = r.json()
                data.extend(j.get("data", []))
                meta = j.get("meta") or {}
                total = meta.get("total", len(data))
                if page >= int(meta.get("last_page", 1) or 1):
                    break
                page += 1
        return {"contacts": [_crm_slim(x) for x in data], "total": total}

MONICA_MAX_PAGES = 20   # 2000 entries per list: beyond that it is an anomalous contact, not a use case


async def _monica_all_pages(c, url: str, headers: dict, max_pages: int = MONICA_MAX_PAGES) -> list:
    """All pages of a Monica list (notes, activities, fields...).

    The API paginates (15 entries if nothing else is requested, 100 at most) and sorts by
    `created_at` ASCENDING. Reading only the first page — as the contact
    detail did until 2026-10-07, with `limit=50` — keeps the OLDEST entries
    and silently discards the most recent: HTTP 200, no error, and the
    app showing a plausible card but stuck in the past.
    """
    out: list = []
    sep = "&" if "?" in url else "?"
    page = 1
    while page <= max_pages:
        r = await c.get(f"{url}{sep}limit=100&page={page}", headers=headers)
        r.raise_for_status()
        j = r.json()
        out.extend(j.get("data") or [])
        last = int(((j.get("meta") or {}).get("last_page")) or 1)
        if page >= last:
            break
        page += 1
    return out


def sensitive_ok(act, user_id: str, include_sensitive: bool, assist: bool = False) -> bool:
    """SPEC §190.4: notes tagged `sensibile` leave this API only to the owner of
    that CRM (a signed-in person, or the assistant's dedicated credential), in the personal space, and only when the caller asks explicitly
    (`include_sensitive=true`). The caller (brain-assist) asks only from a
    private 1:1 owner context; everything else gets the default: no sensitive note."""
    if not include_sensitive:
        return False
    if getattr(act, "space", None) is not None:
        return False
    # Who is asking: a signed-in person (own session, no impersonation) or the assistant's dedicated credential. The shared
    # service token, the MCP preset tokens and personal MCP tokens are never "a person asking".
    person = (getattr(act, "via", "") == "oidc" and not getattr(act, "impersonator", "")
              and not getattr(act, "service", False))
    if not (person or assist):
        return False
    return (user_id or "").strip().lower() == (MONICA_OWNER or "").strip().lower()


def _is_assist(request, act) -> bool:
    from .identity import is_assist_credential
    return is_assist_credential(request, act)


def shape_notes(notes: list, include_sensitive: bool) -> list:
    out = []
    for n in notes:
        body = n.get("body")
        p = crm_facts.parse_note(str(body or ""))
        sens = bool(p) and crm_facts.SENSITIVE_TAG in p["tags"]
        if sens and not include_sensitive:
            continue
        row = {"id": n.get("id"), "body": body, "created_at": n.get("created_at"),
               "updated_at": n.get("updated_at")}
        if p:
            row["fact"] = {"fact_id": p["fid"], "tags": p["tags"], "source": p["source"],
                           "date": p["date"], "manual": p["manual"], "text": p["text"]}
        out.append(row)
    return sorted(out, key=lambda n: n.get("created_at") or "", reverse=True)


@router.get("/v1/crm/contacts/{contact_id}")
async def crm_get_contact(contact_id: int, user_id: str = "", include_sensitive: bool = False,
                          act = Depends(any_actor), request: Request = None):
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "GET", f"/v1/crm/contacts/{contact_id}", params={"user_id": user_id, "include_sensitive": "true" if sensitive_ok(act, user_id, include_sensitive, _is_assist(request, act)) else None})
    _crm_ready(user_id)
    include_sensitive = sensitive_ok(act, user_id, include_sensitive, _is_assist(request, act))
    notes_failed = []
    async with httpx.AsyncClient(timeout=30) as c:
        async def _sub(path: str):
            try:
                return await _monica_all_pages(
                    c, f"{MONICA_URL}/api/contacts/{contact_id}/{path}", _monica_headers(user_id))
            except Exception:
                if path == "notes":
                    notes_failed.append(True)      # an empty list that is NOT "no notes"
                return []
        base_r, fields, activities, notes, reminders = await asyncio.gather(
            c.get(f"{MONICA_URL}/api/contacts/{contact_id}", headers=_monica_headers(user_id)),
            _sub("contactfields"), _sub("activities"), _sub("notes"), _sub("reminders"))
        base_r.raise_for_status()
        base = base_r.json().get("data", {})
        return {
            "contact": base,
            "fields": [{"type": ((f.get("contact_field_type") or {}).get("type")
                                 or (f.get("contact_field_type") or {}).get("name") or "other"),
                        "label": ((f.get("contact_field_type") or {}).get("name") or ""),
                        "value": f.get("content")} for f in fields if f.get("content")],
            "addresses": base.get("addresses") or [],
            "activities": sorted(
                [{"id": a.get("id"), "summary": a.get("summary"),
                  "description": a.get("description"),
                  "happened_at": a.get("happened_at")} for a in activities],
                key=lambda a: a.get("happened_at") or "", reverse=True)[:50],
            # ALL the notes, uncapped: there are few per contact and it is
            # exactly what the app shows in full.
            "notes": shape_notes(notes, include_sensitive),
            # True = the notes read FAILED: `notes: []` then means "unknown", never
            # "deleted" (the Monica sync must not tombstone on it).
            "notes_error": bool(notes_failed),
            "reminders": [{"id": rm.get("id"), "title": rm.get("title"),
                           "initial_date": rm.get("initial_date"),
                           "next_expected_date": rm.get("next_expected_date"),
                           "frequency_type": rm.get("frequency_type")} for rm in reminders][:50],
            "tags": [t.get("name") for t in (base.get("tags") or []) if t.get("name")],
        }

_LEGACY_MONICA_ID = re.compile(r"(?:^|:)crm:(\d+)$")


def _legacy_monica_ids(user_id: str, person_id: int) -> Dict[str, Any]:
    """Which old-CRM contact id(s) a person of eri-pim came from (`pim.person.legacy_ref` = `<source>:crm:<id>`). A person
    created in eri-pim has none. A read of the single writer's table, never a write."""
    from .store import get_pg_conn
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT legacy_ref FROM pim.person WHERE id = %s AND owner_scope = %s", (person_id, user_id))
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        return {"found": False, "monica_ids": []}
    m = _LEGACY_MONICA_ID.search(row[0] or "")
    return {"found": True, "monica_ids": [int(m.group(1))] if m else []}


@router.get("/v1/crm/contacts/{contact_id}/legacy-ids")
async def crm_contact_legacy_ids(contact_id: int, user_id: str = "", act = Depends(any_actor)):
    """The ids under which the indexed documents of this contact are keyed. Document ids are `monica:<old CRM id>` (a frozen copy
    of the old CRM) and `pim:<id>` (eri-pim's own source). With the external CRM the id is the old one; with eri-pim it is the
    NEW id and the old one is `legacy_ref`: deleting `monica:<new id>` could hit another contact's document."""
    user_id = _guard_scope(act, user_id)
    if not _via_pim():
        return {"backend": "external", "pim_id": None, "found": True, "monica_ids": [contact_id]}
    out = await asyncio.to_thread(_legacy_monica_ids, user_id, contact_id)
    return {"backend": "pim", "pim_id": contact_id, **out}


@router.post("/v1/crm/notes")
async def crm_add_note(req: CrmNote, act = Depends(any_actor)):
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        return await _pim.call(act, "POST", "/v1/crm/notes", body=req.model_dump(exclude_none=True))
    _crm_ready(req.user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{MONICA_URL}/api/notes",
            json={"contact_id": req.contact_id, "body": req.body, "is_favorited": 0},
            headers=_monica_headers(req.user_id))
        r.raise_for_status()
        return r.json().get("data", {})

@router.patch("/v1/crm/notes/{note_id}")
async def crm_patch_note(note_id: int, req: CrmNotePatch, act = Depends(any_actor), request: Request = None):
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        return await _pim.call(act, "PATCH", f"/v1/crm/notes/{note_id}", body=req.model_dump(exclude_none=True))
    _crm_ready(req.user_id)
    if req.text is None and req.tags is None:
        raise HTTPException(400, "nothing to change: pass text and/or tags")
    if req.text is not None and not req.text.strip():
        raise HTTPException(400, "empty text: delete the note instead")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{MONICA_URL}/api/notes/{note_id}", headers=_monica_headers(req.user_id))
        if r.status_code == 404:
            raise HTTPException(404, "note not found")
        r.raise_for_status()
        cur = r.json().get("data", {})
        old = str(cur.get("body") or "")
        was_sensitive = crm_facts.is_sensitive(old)
        if was_sensitive and not sensitive_ok(act, req.user_id, True, _is_assist(request, act)):
            raise HTTPException(403, "sensitive note: owner in a personal context only")
        body = crm_facts.edit_note(old, text=req.text, tags=req.tags)
        cid = (cur.get("contact") or {}).get("id") or cur.get("contact_id")
        r = await c.put(f"{MONICA_URL}/api/notes/{note_id}",
                        json={"body": body, "contact_id": cid, "is_favorited": int(bool(cur.get("is_favorited")))},
                        headers=_monica_headers(req.user_id))
        if r.status_code >= 400:
            raise HTTPException(502, f"Monica update note: HTTP {r.status_code}")
        d = r.json().get("data", {})
        return {"id": d.get("id", note_id), "body": body, "fact_id": (crm_facts.parse_note(body) or {}).get("fid")}

@router.post("/v1/crm/activities")
async def crm_add_activity(req: CrmActivity, act = Depends(any_actor)):
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        return await _pim.call(act, "POST", "/v1/crm/activities", body=req.model_dump(exclude_none=True))
    _crm_ready(req.user_id)
    from datetime import date as _date
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{MONICA_URL}/api/activities",
            json={"summary": req.summary, "description": req.description,
                  "happened_at": req.happened_at or _date.today().isoformat(),
                  "contacts": [req.contact_id]},
            headers=_monica_headers(req.user_id))
        r.raise_for_status()
        return r.json().get("data", {})

# ── P7 Calls (brain-assist): number index and undo ───────────────────────────
# The app shows the caller card from a number→contact index kept on the
# phone; brain-assist builds it from here. One request per page with
# `with=contactfields` (Monica 4.x includes contact details in the contact, verified
# on 2026-10-07): ~7 calls for 629 contacts instead of one per contact.

@router.get("/v1/crm/phone-index")
async def crm_phone_index(user_id: str = "", act = Depends(any_actor)):
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "GET", "/v1/crm/phone-index", params={"user_id": user_id})
    _crm_ready(user_id)
    entries: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=60) as c:
        page = 1
        while page <= 20:
            r = await c.get(f"{MONICA_URL}/api/contacts?limit=100&page={page}&with=contactfields",
                            headers=_monica_headers(user_id))
            r.raise_for_status()
            j = r.json()
            for x in j.get("data", []):
                info = x.get("information") or {}
                career = info.get("career") or {}
                bd = (((info.get("dates") or {}).get("birthdate") or {}).get("date") or "")[:10] or None
                tags = [t.get("name") for t in (x.get("tags") or []) if t.get("name")]
                for f in x.get("contactFields") or []:
                    if ((f.get("contact_field_type") or {}).get("type") or "") != "phone":
                        continue
                    phone = (f.get("content") or "").strip()
                    if not phone:
                        continue
                    entries.append({"contact_id": x.get("id"), "name": x.get("complete_name"),
                                    "phone": phone, "description": x.get("description"),
                                    "job": career.get("job"), "company": career.get("company"),
                                    "birthdate": bd, "tags": tags})
            if page >= int((j.get("meta") or {}).get("last_page", 1) or 1):
                break
            page += 1
    return {"entries": entries, "total": len(entries)}

@router.delete("/v1/crm/notes/{note_id}")
async def crm_delete_note(note_id: int, user_id: str = "", act = Depends(any_actor)):
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "DELETE", f"/v1/crm/notes/{note_id}", params={"user_id": user_id})
    _crm_ready(user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.delete(f"{MONICA_URL}/api/notes/{note_id}", headers=_monica_headers(user_id))
        if r.status_code == 404:
            raise HTTPException(404, "note not found")
        r.raise_for_status()
        return {"deleted": note_id}

@router.delete("/v1/crm/activities/{activity_id}")
async def crm_delete_activity(activity_id: int, user_id: str = "", act = Depends(any_actor)):
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "DELETE", f"/v1/crm/activities/{activity_id}", params={"user_id": user_id})
    _crm_ready(user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.delete(f"{MONICA_URL}/api/activities/{activity_id}", headers=_monica_headers(user_id))
        if r.status_code == 404:
            raise HTTPException(404, "activity not found")
        r.raise_for_status()
        return {"deleted": activity_id}

class CrmBirthdayNotify(BaseModel):
    enabled: bool
    user_id: str = ""


# ── Cache of the CRM crawls behind the home page ─────────────────────────────
# Birthdays and reminders have no server-side filter in Monica's API, so each
# call crawled every contact page (7 pages x 0.3 s sequentially, 4.5 s under
# load). The crawl now (a) fetches pages 2..N in parallel after page 1 and
# (b) is kept per person: the RAW index is cached and the day filter is applied
# at read time, so midnight needs no refresh. Writes made through this API drop
# the person's entries; edits made straight in Monica (or by vdirsyncer) show
# up when the TTL runs out (birthdays 15 min, reminders 5 min).
_BDAY_TTL, _REM_TTL = 900.0, 300.0

def _crm_key(user: str, what: str) -> str:
    return f"crm:{(user or '').strip().lower()}:{what}"

def crm_invalidate(user: str) -> None:
    """Drop one person's cached CRM lists (called after a write through us)."""
    _swr_invalidate(_crm_key(user, ""))

async def _monica_pages(path: str, user: str, max_pages: int, timeout: float) -> List[dict]:
    """All rows of a paginated Monica list: page 1, then the others at once."""
    hdr = _monica_headers(user)
    sep = "&" if "?" in path else "?"
    async with httpx.AsyncClient(timeout=timeout) as c:
        gate = asyncio.Semaphore(3)       # Monica is PHP: be gentle, don't open 20 at once

        async def _get(p: int) -> dict:
            async with gate:
                r = await c.get(f"{MONICA_URL}{path}{sep}limit=100&page={p}", headers=hdr)
                r.raise_for_status()
                return r.json()
        first = await _get(1)
        rows = list(first.get("data", []))
        last = min(int(((first.get("meta") or {}).get("last_page", 1)) or 1), max_pages)
        if last > 1:
            for j in await asyncio.gather(*[_get(p) for p in range(2, last + 1)]):
                rows.extend(j.get("data", []))
    return rows

async def _birthday_index(user: str) -> List[dict]:
    """Every contact with a known birthdate: id, names, tags, birthdate."""
    async def _produce():
        out = []
        for x in await _monica_pages("/api/contacts", user, 20, 60):
            bd = ((((x.get("information") or {}).get("dates") or {})
                   .get("birthdate") or {}).get("date")) or ""
            if len(bd) < 10:
                continue
            out.append({"id": x.get("id"), "name": x.get("complete_name"),
                        "first_name": x.get("first_name"), "nickname": x.get("nickname"),
                        "bd": bd[:10], "description": x.get("description"),
                        "tags": [t.get("name") for t in (x.get("tags") or []) if t.get("name")]})
        return out
    return await _swr(_crm_key(user, "bday"), _BDAY_TTL, _produce, max_stale=86400.0)

BIRTHDAY_NOTIFY_TAG = "notifica-compleanno"

@router.post("/v1/crm/contacts/{contact_id}/birthday-notify")
async def crm_birthday_notify(contact_id: int, req: CrmBirthdayNotify, act = Depends(any_actor)):
    """Turns the Monica tag 'notifica-compleanno' on/off on a contact.
    Monica 4.x: POST /api/contacts/{id}/setTags {"tags": ["name"]} adds
    (creating the tag if needed); POST /api/contacts/{id}/unsetTag {"tags": [id]}
    removes by numeric id (verified empirically)."""
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        out = await _pim.call(act, "POST", f"/v1/crm/contacts/{contact_id}/birthday-notify", body=req.model_dump(exclude_none=True))
        if _birthday_events.enabled() and isinstance(out, dict):
            # the yearly event in the person's calendar follows the switch (best effort: the toggle itself is already done)
            out["calendar"] = await _birthday_events.reconcile(act, req.user_id, only_id=contact_id)
        return out
    _crm_ready(req.user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        if req.enabled:
            r = await c.post(f"{MONICA_URL}/api/contacts/{contact_id}/setTags",
                             json={"tags": [BIRTHDAY_NOTIFY_TAG]},
                             headers=_monica_headers(req.user_id))
            r.raise_for_status()
        else:
            rt = await c.get(f"{MONICA_URL}/api/tags?limit=100",
                             headers=_monica_headers(req.user_id))
            rt.raise_for_status()
            ids = [t.get("id") for t in (rt.json().get("data") or [])
                   if t.get("name") == BIRTHDAY_NOTIFY_TAG
                   or t.get("name_slug") == BIRTHDAY_NOTIFY_TAG]
            if ids:
                r = await c.post(f"{MONICA_URL}/api/contacts/{contact_id}/unsetTag",
                                 json={"tags": ids},
                                 headers=_monica_headers(req.user_id))
                r.raise_for_status()
    crm_invalidate(req.user_id)
    return {"contact_id": contact_id, "tag": BIRTHDAY_NOTIFY_TAG, "enabled": req.enabled}

@router.post("/v1/crm/birthday-events/sync")
async def crm_birthday_events_sync(user_id: str = "", act = Depends(any_actor)):
    """Make the yearly birthday events of the person's calendar match the contacts that asked for a reminder (idempotent; the
    daily `compleanni` job calls it). `status: disabled` while `BIRTHDAY_CALENDAR_EVENTS` is off: nothing is written."""
    user_id = _guard_scope(act, user_id)
    return await _birthday_events.reconcile(act, user_id)

@router.get("/v1/crm/birthdays-today")
async def crm_birthdays_today(user_id: str = "", tag: str = BIRTHDAY_NOTIFY_TAG, all: str = "",
                              act = Depends(any_actor)):
    """Contacts tagged `tag` whose birthday (month+day) is today.
    Used by the birthday-greetings job and by the morning briefing."""
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "GET", "/v1/crm/birthdays-today", params={"user_id": user_id, "tag": tag, "all": all})
    _crm_ready(user_id)
    from datetime import date as _date
    today = _date.today()
    out = []
    for x in await _birthday_index(user_id):
        if tag and tag not in x["tags"]:
            continue
        bd = x["bd"]
        try:
            m, d = int(bd[5:7]), int(bd[8:10])
        except ValueError:
            continue
        if m == today.month and d == today.day:
            age = None
            try:
                y = int(bd[0:4])
                if 1900 < y <= today.year:
                    age = today.year - y
            except ValueError:
                pass
            out.append({"id": x["id"], "name": x["name"], "first_name": x["first_name"],
                        "nickname": x["nickname"], "birthdate": bd, "age": age,
                        "description": x["description"], "tags": x["tags"]})
    return {"date": today.isoformat(), "tag": tag, "count": len(out), "birthdays": out}

@router.get("/v1/crm/export")
async def crm_export(user_id: str = "", format: str = "", act = Depends(any_actor)):
    """ALL the person's contacts as standard files, to keep a copy that any contacts app can import: a vCard 4.0 text and a CSV
    text (names, nickname, phones, emails, addresses, birthday, confirmed notes, relations; no image). `format=vcf` or `csv`
    answers the file itself (a download); without it a JSON with both texts and the counts. Native backend only."""
    user_id = _guard_scope(act, user_id)
    if not _via_pim():
        raise HTTPException(503, "the contacts export needs the native contacts backend (CRM_BACKEND=pim)",
                            headers={"X-Error-Code": "contacts.pim_required"})
    d = await _pim.call(act, "GET", "/v1/crm/contacts-export", params={"user_id": user_id})
    fmt = (format or "").strip().lower()
    if fmt in ("vcf", "csv") and isinstance(d, dict):
        day = str(d.get("generated_on") or "")
        who = "".join(ch for ch in user_id if ch.isalnum() or ch in "-_") or "me"
        if fmt == "vcf":
            body, mime = d.get("vcf") or "", "text/vcard; charset=utf-8"
        else:
            body, mime = d.get("csv") or "", "text/csv; charset=utf-8"
        return Response(content=body, media_type=mime, headers={
            "Content-Disposition": f'attachment; filename="contacts-{who}-{day}.{fmt}"', "Cache-Control": "no-store"})
    return d

@router.post("/v1/crm/reminders")
async def crm_add_reminder(req: CrmReminder, act = Depends(any_actor)):
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        return await _pim.call(act, "POST", "/v1/crm/reminders", body=req.model_dump(exclude_none=True))
    _crm_ready(req.user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{MONICA_URL}/api/reminders",
            json={"contact_id": req.contact_id, "title": req.title,
                  "initial_date": req.initial_date,
                  "frequency_type": req.frequency_type,
                  "frequency_number": req.frequency_number},
            headers=_monica_headers(req.user_id))
        r.raise_for_status()
        crm_invalidate(req.user_id)
        return r.json().get("data", {})

@router.get("/v1/crm/reminders")
async def crm_list_reminders(user_id: str = "", days: int = 30,
                             act = Depends(any_actor)):
    """Reminders with next due date within `days` days (for home/CRM tab)."""
    user_id = _guard_scope(act, user_id)
    if _via_pim():
        return await _pim.call(act, "GET", "/v1/crm/reminders", params={"user_id": user_id, "days": days})
    _crm_ready(user_id)
    from datetime import date as _date
    horizon = (_date.today() + timedelta(days=days)).isoformat()
    out = []

    async def _produce():
        return await _monica_pages("/api/reminders", user_id, 10, 30)

    for rm in await _swr(_crm_key(user_id, "rem"), _REM_TTL, _produce, max_stale=3600.0):
        nxt = (rm.get("next_expected_date") or "")[:10]
        if not nxt or nxt > horizon:
            continue
        contact = rm.get("contact") or {}
        out.append({"id": rm.get("id"), "title": rm.get("title"),
                    "next_expected_date": nxt,
                    "frequency_type": rm.get("frequency_type"),
                    "contact_id": contact.get("id"),
                    "contact_name": contact.get("complete_name")})
    out.sort(key=lambda x: x["next_expected_date"])
    return {"days": days, "count": len(out), "reminders": out}

class CrmAddress(BaseModel):
    street: Optional[str] = Field(None, max_length=300)
    city: Optional[str] = Field(None, max_length=300)
    postal_code: Optional[str] = Field(None, max_length=300)
    country: Optional[str] = Field(None, max_length=300)


class CrmContactCreate(BaseModel):
    first_name: str
    last_name: str = ""
    nickname: str = ""
    description: str = ""
    gender: Optional[str] = None      # nome genere Monica; default: primo disponibile
    birthdate: Optional[str] = None   # YYYY-MM-DD
    email: Optional[str] = None
    phone: Optional[str] = None
    # native address book only (CRM_BACKEND=pim): organisation, title and whole lists (a list REPLACES the stored one)
    organisation: Optional[str] = Field(None, max_length=300)
    title: Optional[str] = Field(None, max_length=300)
    phones: Optional[List[str]] = Field(None, max_length=20)
    emails: Optional[List[str]] = Field(None, max_length=20)
    addresses: Optional[List[CrmAddress]] = Field(None, max_length=20)
    user_id: str = ""

class CrmContactUpdate(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    nickname: Optional[str] = None
    description: Optional[str] = None
    birthdate: Optional[str] = None   # YYYY-MM-DD
    # native address book only (CRM_BACKEND=pim): organisation, title and whole lists (a list REPLACES the stored one)
    organisation: Optional[str] = Field(None, max_length=300)
    title: Optional[str] = Field(None, max_length=300)
    phones: Optional[List[str]] = Field(None, max_length=20)
    emails: Optional[List[str]] = Field(None, max_length=20)
    addresses: Optional[List[CrmAddress]] = Field(None, max_length=20)
    user_id: str = ""

async def _monica_gender_id(c: httpx.AsyncClient, user: str, name: Optional[str]) -> Optional[int]:
    try:
        r = await c.get(f"{MONICA_URL}/api/genders", headers=_monica_headers(user))
        r.raise_for_status()
        genders = r.json().get("data") or []
        if name:
            for g in genders:
                if (g.get("name") or "").lower() == name.lower():
                    return g.get("id")
        return genders[0].get("id") if genders else None
    except Exception:
        return None

def _monica_birthdate_fields(bd: Optional[str]) -> Dict[str, Any]:
    if not bd or len(bd) < 10:
        return {"is_birthdate_known": False}
    y, m, d = int(bd[0:4]), int(bd[5:7]), int(bd[8:10])
    return {"is_birthdate_known": True, "birthdate_is_age_based": False,
            "birthdate_day": d, "birthdate_month": m, "birthdate_year": y}

@router.post("/v1/crm/contacts")
async def crm_create_contact(req: CrmContactCreate, act = Depends(any_actor)):
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        return await _pim.call(act, "POST", "/v1/crm/contacts", body=req.model_dump(exclude_none=True))
    _crm_ready(req.user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        payload: Dict[str, Any] = {
            "first_name": req.first_name, "last_name": req.last_name or None,
            "nickname": req.nickname or None, "description": req.description or None,
            "gender_id": await _monica_gender_id(c, req.user_id, req.gender),
            "is_partial": False, "is_deceased": False, "is_deceased_date_known": False,
            **_monica_birthdate_fields(req.birthdate)}
        r = await c.post(f"{MONICA_URL}/api/contacts", json=payload,
                         headers=_monica_headers(req.user_id))
        if r.status_code >= 400:
            raise HTTPException(502, f"Monica create contact: HTTP {r.status_code} {r.text[:300]}")
        contact = r.json().get("data", {})
        cid = contact.get("id")
        # email/telefono sono contact fields separati in Monica
        if cid and (req.email or req.phone):
            try:
                rt = await c.get(f"{MONICA_URL}/api/contactfieldtypes",
                                 headers=_monica_headers(req.user_id))
                rt.raise_for_status()
                types = {(t.get("type") or t.get("name") or "").lower(): t.get("id")
                         for t in rt.json().get("data") or []}
                for kind, value in (("email", req.email), ("phone", req.phone)):
                    tid = types.get(kind)
                    if tid and value:
                        await c.post(f"{MONICA_URL}/api/contactfields",
                            json={"contact_id": cid, "contact_field_type_id": tid, "data": value},
                            headers=_monica_headers(req.user_id))
            except Exception as e:
                print(f"crm_create_contact fields: {e}")
        crm_invalidate(req.user_id)
        return contact

@router.patch("/v1/crm/contacts/{contact_id}")
async def crm_update_contact(contact_id: int, req: CrmContactUpdate, act = Depends(any_actor)):
    """Monica usa PUT full-body: leggi il contatto, mergia i campi, riscrivi."""
    req.user_id = _guard_scope(act, req.user_id)
    if _via_pim():
        return await _pim.call(act, "PATCH", f"/v1/crm/contacts/{contact_id}", body=req.model_dump(exclude_none=True))
    _crm_ready(req.user_id)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{MONICA_URL}/api/contacts/{contact_id}",
                        headers=_monica_headers(req.user_id))
        r.raise_for_status()
        cur = r.json().get("data", {})
        bd_cur = ((((cur.get("information") or {}).get("dates") or {})
                   .get("birthdate") or {}).get("date") or "")[:10]
        gender_name = (cur.get("information") or {}).get("gender") or cur.get("gender")
        payload: Dict[str, Any] = {
            "first_name": req.first_name if req.first_name is not None else cur.get("first_name"),
            "last_name": req.last_name if req.last_name is not None else cur.get("last_name"),
            "nickname": req.nickname if req.nickname is not None else cur.get("nickname"),
            "description": req.description if req.description is not None else cur.get("description"),
            "gender_id": await _monica_gender_id(c, req.user_id, gender_name),
            "is_partial": False, "is_deceased": bool(cur.get("is_dead")),
            "is_deceased_date_known": False,
            **_monica_birthdate_fields(req.birthdate if req.birthdate is not None else (bd_cur or None))}
        r = await c.put(f"{MONICA_URL}/api/contacts/{contact_id}", json=payload,
                        headers=_monica_headers(req.user_id))
        if r.status_code >= 400:
            raise HTTPException(502, f"Monica update contact: HTTP {r.status_code} {r.text[:300]}")
        crm_invalidate(req.user_id)
        return r.json().get("data", {})


class CrmImport(BaseModel):
    user_id: str = ""
    vcf: str = Field(..., min_length=1, max_length=16_000_000)    # the text of a vCard file (one or many cards)
    apply: bool = False                                           # false: the preview only, nothing is written


@router.post("/v1/crm/import")
async def crm_import(req: CrmImport, act = Depends(any_actor)):
    """The contacts of a vCard file, with a PREVIEW first: without `apply` nothing is written and the answer counts what would
    happen (new, duplicates by phone or email and of whom, repeats in the file, invalid, groups). With `apply: true` only the new
    cards are added (no image comes in). Native contacts backend only."""
    req.user_id = _guard_scope(act, req.user_id)
    if not _via_pim():
        raise HTTPException(503, "importing contacts needs the native contacts backend (CRM_BACKEND=pim)",
                            headers={"X-Error-Code": "contacts.pim_required"})
    out = await _pim.call(act, "POST", "/v1/crm/contacts-import", body=req.model_dump())
    if isinstance(out, dict) and out.get("created"):
        crm_invalidate(req.user_id)
    return out
