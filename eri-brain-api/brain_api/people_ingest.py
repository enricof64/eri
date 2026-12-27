# SPDX-License-Identifier: MPL-2.0
"""Interactions from the person's own channels (roadmap C2 ingest): `POST /v1/people/ingest`, `POST /v1/people/photos/sync-all`.

A collector (brain-assist `people-ingest`) reads the messaging bridge and the mailbox and hands this route **day counts, never
text**: `{day, n_in, n_out}` per person or per address. The route matches an address to a contact **exactly** (an e-mail
address, a phone number written in full international form) and writes ONE interaction per person, source and day, through
eri-pim's own interaction route:

* the summary is language-neutral counts (`×3 (↓2 ↑1)`), the `external_ref` a hash (`ing:<source>:<day>:<h>`): no body, subject,
  address or name is written anywhere, and none is logged;
* it is idempotent on `(person, source, external_ref)`: a second run writes nothing; a day that grew gets its summary updated;
* an address that matches nobody is dropped (counted); an address that matches **several** contacts, or only by its national
  number, is **never guessed**: the answer says `candidate` with the contact ids and writes nothing, so the collector can ask the
  person (the "to confirm" list). Only a person's decision turns a candidate into a row (a later call names the `person_id`);
* photos are not copied or pointed at: `photos/sync-all` repeats the C4 counts-only sync for every linked contact;
* a SHORT SUMMARY of the day (`note`, at most 300 characters, written by the collector from messages it read and did not keep)
  may ride on an item, behind its own switch `PEOPLE_INGEST_SUMMARIES=on`. It goes into the row's `description` (the counts stay in
  `summary`), only for an item that matches ONE contact exactly (a candidate or an unmatched address never gets one). The route never sees the messages. A summary the person edited or cleared in the
  row is theirs: the collector says which text it wrote last (`prev_note_hash`), and a row that no longer holds it answers
  `pinned` and is left alone.

* a recorded call (or an after-call note) is ONE entry too: `POST /v1/people/call-entry` writes a `call_note` row (kind `call`) whose
  `external_ref` is a hash of the call id, so a retry writes nothing twice, and `POST /v1/people/call-entry/remove` takes it away again
  (the undo of a call). Behind its own switch `PEOPLE_INGEST_CALLS=on`. The transcript never travels here: only the call's short summary
  and its commitments and dates, cleaned like a day's summary.

Off unless `PEOPLE_INGEST=on` (read at every call). Needs the native backend (`CRM_BACKEND=pim`) and the service's own
`pim.interactions` switch (off: answers `inert`). NOTHING here can send: no import of an outbound module, no write to a mailbox or
a messaging account (a test reads the source for it).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import pim_client as _pim
from .identity import _guard_service

router = APIRouter()
log = logging.getLogger(__name__)

SOURCES = {"messaging": "message", "mail": "mail"}      # the C2 `source` and the `kind` its rows carry
MAX_ITEMS = 500
MAX_CONTACTS = 3000                                      # the index is built from the cards: a bigger book is refused, not cut
MAX_COUNT = 100_000
NOTE_MAX = 300
_PARALLEL = 8
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


def on() -> bool:
    return os.getenv("PEOPLE_INGEST", "off").strip().lower() in ("on", "1", "true", "yes")


# ── pure rules (no I/O, no clock) ─────────────────────────────────────────────────────────

def calls_on() -> bool:
    return on() and os.getenv("PEOPLE_INGEST_CALLS", "off").strip().lower() in ("on", "1", "true", "yes")


def summaries_on() -> bool:
    return on() and os.getenv("PEOPLE_INGEST_SUMMARIES", "off").strip().lower() in ("on", "1", "true", "yes")


_NOTE_EMAIL = re.compile(r"[^\s@<>]{1,64}@[^\s@<>]{1,190}")
_NOTE_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_NOTE_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{2,4}){3,8}\b")
_NOTE_DIGITS = re.compile(r"(?<![\d])\d(?:[\s.\-]?\d){8,}(?![\d])")      # 9 or more digits in a run: a phone, a card, an account
_NOTE_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})\b")         # a date is a fact worth keeping
_NOTE_QUOTES = str.maketrans({c: "" for c in '"«»“”„‟'})


def clean_note(v: Any) -> str:
    """The last gate before a summary is stored: one line, no control characters, no quotation marks (a summary does not quote), no
    address, link, account-like or phone-like run of digits; at most `NOTE_MAX` characters. Pure."""
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or ""))
    s = _NOTE_URL.sub("", s)
    s = _NOTE_EMAIL.sub("", s)
    s = _NOTE_IBAN.sub("", s)
    dates: List[str] = []
    s = _NOTE_DATE.sub(lambda m: dates.append(m.group(0)) or f"\x00{len(dates) - 1}\x00", s)
    s = _NOTE_DIGITS.sub("", s)
    s = re.sub(r"\x00(\d+)\x00", lambda m: dates[int(m.group(1))], s)
    s = " ".join(s.translate(_NOTE_QUOTES).split())
    return s[:NOTE_MAX].rstrip()


def note_hash(v: Any) -> str:
    return hashlib.sha256(str(v or "").encode("utf-8")).hexdigest()[:16]


def norm_email(v: Any) -> Optional[str]:
    s = str(v or "").strip().lower()
    return s if _EMAIL.match(s) else None


def norm_phone(v: Any) -> Optional[str]:
    """Digits of a phone number written in full international form (`+…` or `00…`), else None: a number without its country is
    not exact, so it is never matched by this function (see `phone_tail`)."""
    s = str(v or "").strip()
    d = re.sub(r"\D", "", s)
    if s.startswith("+"):
        pass
    elif d.startswith("00"):
        d = d[2:]
    else:
        return None
    return d if 7 <= len(d) <= 15 else None


def phone_tail(v: Any) -> Optional[str]:
    """The last nine digits of any phone number: a hint (the same line written nationally), never a match."""
    d = re.sub(r"\D", "", str(v or ""))
    return d[-9:] if len(d) >= 9 else None


def ref_of(source: str, day: str, key: str) -> str:
    return f"ing:{source}:{day}:" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def summary_of(n_in: int, n_out: int) -> str:
    return f"×{n_in + n_out} (↓{n_in} ↑{n_out})"


class Index:
    """Where an address lives: exact e-mail and international-phone matches, and a national-tail hint."""

    def __init__(self) -> None:
        self.exact: Dict[Tuple[str, str], Set[int]] = {}
        self.tail: Dict[str, Set[int]] = {}

    def add(self, pid: int, *, emails: List[str] = (), phones: List[str] = ()) -> None:
        for e in emails:
            n = norm_email(e)
            if n:
                self.exact.setdefault(("email", n), set()).add(pid)
        for p in phones:
            n = norm_phone(p)
            if n:
                self.exact.setdefault(("phone", n), set()).add(pid)
            t = phone_tail(p)
            if t:
                self.tail.setdefault(t, set()).add(pid)

    def match(self, kind: str, value: Any) -> Tuple[str, List[int]]:
        """`("one", [id])` (write), `("many", ids)` / `("near", ids)` (ask), `("none", [])` (drop)."""
        n = norm_email(value) if kind == "email" else norm_phone(value)
        if n:
            ids = self.exact.get((kind, n), set())
            if len(ids) == 1:
                return "one", sorted(ids)
            if len(ids) > 1:
                return "many", sorted(ids)
        if kind == "phone":
            t = phone_tail(value)
            ids = self.tail.get(t or "", set())
            if ids:
                return "near", sorted(ids)
        return "none", []


def merge_days(items: List["Item"]) -> List["Item"]:
    """One item per (target, day): two rooms of one person, two addresses of one card, on one day, are one row."""
    out: Dict[Tuple[str, str, str], Item] = {}
    for it in items:
        k = (it.target_key(), it.day, "")
        if k in out:
            if len(it.note) > len(out[k].note):
                out[k].note, out[k].prev_note_hash = it.note, it.prev_note_hash      # one summary per row: the fuller one
            out[k].n_in = min(MAX_COUNT, out[k].n_in + it.n_in)
            out[k].n_out = min(MAX_COUNT, out[k].n_out + it.n_out)
        else:
            out[k] = it.model_copy()
    return list(out.values())


# ── the route ─────────────────────────────────────────────────────────────────────────────

class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person_id: Optional[int] = None            # the collector already knows the contact (a bridged room of a card)
    email: Optional[str] = Field(default=None, max_length=320)
    phone: Optional[str] = Field(default=None, max_length=40)
    day: str = Field(max_length=10)
    tag: str = Field(default="", max_length=64)       # the collector's own opaque label, echoed back (it never carries an address)
    n_in: int = Field(default=0, ge=0, le=MAX_COUNT)
    n_out: int = Field(default=0, ge=0, le=MAX_COUNT)
    note: str = Field(default="", max_length=2000)    # the day's short summary (cleaned and cut to NOTE_MAX here); never a message
    prev_note_hash: Optional[str] = Field(default=None, max_length=32)   # the hash of the note the collector wrote last ("" = none yet)

    def target_key(self) -> str:
        if self.person_id is not None:
            return f"p{self.person_id}"
        return "e:" + (norm_email(self.email) or "") if self.email else "t:" + (norm_phone(self.phone) or str(self.phone))


class IngestReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    source: str
    dry_run: bool = False
    items: List[Item] = Field(default_factory=list, max_length=MAX_ITEMS)


def _needs() -> None:
    if not on():
        raise HTTPException(404, "people ingest is off", headers={"X-Error-Code": "people.ingest_off"})
    if not _pim.on("crm"):
        raise HTTPException(503, "people ingest needs the pim backend (CRM_BACKEND=pim)",
                            headers={"X-Error-Code": "people.pim_required"})


async def build_index(act: Any, uid: str, *, with_emails: bool) -> Index:
    """The phone index is one call; e-mails live on the cards (one call each, only when an e-mail item needs them)."""
    ix = Index()
    ph = await _pim.call(act, "GET", "/v1/crm/phone-index", params={"user_id": uid})
    for e in (ph or {}).get("entries") or []:
        if isinstance(e.get("contact_id"), int):
            ix.add(e["contact_id"], phones=[e.get("phone")])
    if with_emails:
        lst = await _pim.call(act, "GET", "/v1/crm/contacts", params={"user_id": uid})
        ids = [c.get("id") for c in (lst or {}).get("contacts") or [] if isinstance(c.get("id"), int)]
        if len(ids) > MAX_CONTACTS:
            raise HTTPException(413, "the address book is too big to index in one go",
                                headers={"X-Error-Code": "people.ingest_book_too_big"})
        sem = asyncio.Semaphore(_PARALLEL)

        async def card(pid: int) -> None:
            async with sem:
                try:
                    d = await _pim.call(act, "GET", f"/v1/crm/contacts/{pid}", params={"user_id": uid})
                except HTTPException as e:
                    if e.status_code in (403, 404):
                        return
                    raise
                ix.add(pid, emails=[f.get("value") for f in (d or {}).get("fields") or [] if f.get("type") == "email"])

        await asyncio.gather(*(card(i) for i in ids))
    return ix


async def _write(act: Any, uid: str, source: str, pid: int, it: Item, note: str = "") -> Tuple[str, Dict[str, str]]:
    """`(status, note result)`. status: `written` | `existing` | `updated`: one interaction of the day, a pointer made of a hash and
    counts. The note result (only when a note rode on the item): `{"status": written|updated|unchanged|pinned, "hash": ...}`."""
    key = it.target_key()
    body = {"user_id": uid, "summary": summary_of(it.n_in, it.n_out), "kind": SOURCES[source], "source": source,
            "date": it.day, "external_ref": ref_of(source, it.day, key)}
    if note:
        body["description"] = note                    # used only when the row is created here
    row = await _pim.call(act, "POST", f"/v1/pim/people/{pid}/interactions", body=body)
    created = bool((row or {}).get("created"))
    if created:
        status = "written"
    elif (row or {}).get("summary") != body["summary"] and (row or {}).get("id") is not None:
        await _pim.call(act, "PATCH", f"/v1/pim/interactions/{int(row['id'])}", params={"user_id": uid},
                         body={"summary": body["summary"]})
        status = "updated"
    else:
        status = "existing"
    if not note:
        return status, {}
    cur = str((row or {}).get("description") or "")
    if created or cur == note:
        return status, {"status": "written" if created else "unchanged", "hash": note_hash(note)}
    prev = it.prev_note_hash
    if (cur == "" and prev is None) or (cur != "" and prev is not None and note_hash(cur) == prev):
        if (row or {}).get("id") is None:
            return status, {"status": "pinned", "hash": note_hash(cur)}
        await _pim.call(act, "PATCH", f"/v1/pim/interactions/{int(row['id'])}", params={"user_id": uid}, body={"description": note})
        return status, {"status": "updated" if cur else "written", "hash": note_hash(note)}
    return status, {"status": "pinned", "hash": note_hash(cur)}      # the person edited or cleared it (or we lost track): theirs now


@router.post("/v1/people/ingest")
async def people_ingest(req: IngestReq, act=Depends(any_actor)):
    uid = _guard_service(act, req.user_id)
    _needs()
    if req.source not in SOURCES:
        raise HTTPException(422, "unknown source", headers={"X-Error-Code": "people.ingest_bad_source"})
    for it in req.items:
        try:
            date.fromisoformat(it.day)
        except ValueError:
            raise HTTPException(422, "day must be YYYY-MM-DD", headers={"X-Error-Code": "people.ingest_bad_day"}) from None
        if (it.person_id is None) == (not (it.email or it.phone)) or (it.email and it.phone):
            raise HTTPException(422, "each item names a person_id or one address",
                                headers={"X-Error-Code": "people.ingest_bad_item"})
    for it in req.items:
        if it.note:
            it.note = clean_note(it.note) if summaries_on() else ""
    items = merge_days(req.items)
    need_email = any(i.email for i in items)
    need_phone = any(i.phone for i in items)
    ix = await build_index(act, uid, with_emails=need_email) if (need_email or need_phone) else Index()
    results: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for it in items:
        if it.person_id is not None:
            verdict, ids = "one", [it.person_id]
        elif it.email:
            verdict, ids = ix.match("email", it.email)
        else:
            verdict, ids = ix.match("phone", it.phone)
        r: Dict[str, Any] = {"day": it.day, "tag": it.tag}
        if verdict == "one":
            if req.dry_run:
                r["status"] = "would_write"
            else:
                try:
                    r["status"], nres = await _write(act, uid, req.source, ids[0], it, it.note)
                    if nres:
                        r["note"], r["note_hash"] = nres["status"], nres["hash"]
                except HTTPException as e:
                    if e.status_code == 404 and e.detail == "pim.interactions_disabled":
                        return {"user_id": uid, "inert": True, "results": []}
                    if e.status_code in (403, 404):
                        r["status"] = "refused"
                    else:
                        raise
            r["person_id"] = ids[0]
        elif verdict in ("many", "near"):
            r["status"] = "candidate"
            r["why"] = verdict
            r["person_ids"] = ids
        else:
            r["status"] = "unmatched"
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        results.append(r)
    log.info("people ingest: %s", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "nothing")   # counts only
    return {"user_id": uid, "source": req.source, "dry_run": req.dry_run, "counts": counts, "results": results}


class SyncAllReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""


@router.post("/v1/people/photos/sync-all")
async def photos_sync_all(req: SyncAllReq, act=Depends(any_actor)):
    """The C4 photo-day sync for every contact that has a link (the periodic sync C4 listed as not done). Counts only, like the
    one-contact sync it calls; a contact whose sync is refused is counted, not named."""
    from . import people_photos
    uid = _guard_service(act, req.user_id)
    _needs()
    d = await _pim.call(act, "GET", "/v1/pim/photo-links", params={"user_id": uid})
    pids = sorted({l["person_id"] for l in (d or {}).get("links") or [] if isinstance(l.get("person_id"), int)})
    done = failed = 0
    for pid in pids:
        try:
            await people_photos.sync_photo_days(pid, people_photos.SyncReq(user_id=uid), act)
            done += 1
        except HTTPException:
            failed += 1
    log.info("people photos sync-all: synced=%d failed=%d", done, failed)
    return {"user_id": uid, "linked": len(pids), "synced": done, "failed": failed}


# ── calls: one entry per call ─────────────────────────────────────────────────────────────

CALL_TEXT_MAX = 300


def call_ref(call_id: str) -> str:
    return "call:" + hashlib.sha256(str(call_id).encode("utf-8")).hexdigest()[:16]


class CallEntryReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    person_id: int = Field(ge=1)
    call_id: str = Field(min_length=1, max_length=80)
    day: str = Field(max_length=10)
    summary: str = Field(default="", max_length=2000)       # the call's short summary (cleaned and cut here)
    details: str = Field(default="", max_length=2000)       # commitments and dates, one line (cleaned and cut here)


class CallRemoveReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    person_id: int = Field(ge=1)
    call_id: str = Field(min_length=1, max_length=80)


def _needs_calls() -> None:
    _needs()
    if not calls_on():
        raise HTTPException(404, "call entries are off", headers={"X-Error-Code": "people.calls_off"})


@router.post("/v1/people/call-entry")
async def call_entry(req: CallEntryReq, act=Depends(any_actor)):
    """One timeline entry for a call, idempotent by call id: `written` | `existing`. `summary` is the entry's text, `details` its
    description. Never a transcript; a person who edits the row owns it (a second call with the same id changes nothing)."""
    uid = _guard_service(act, req.user_id)
    _needs_calls()
    try:
        date.fromisoformat(req.day)
    except ValueError:
        raise HTTPException(422, "day must be YYYY-MM-DD", headers={"X-Error-Code": "people.ingest_bad_day"}) from None
    text = clean_note(req.summary)
    if not text:
        raise HTTPException(422, "a call entry needs a summary", headers={"X-Error-Code": "people.calls_need_summary"})
    body = {"user_id": uid, "summary": text, "description": clean_note(req.details), "kind": "call", "source": "call_note",
            "date": req.day, "external_ref": call_ref(req.call_id)}
    try:
        row = await _pim.call(act, "POST", f"/v1/pim/people/{req.person_id}/interactions", body=body)
    except HTTPException as e:
        if e.status_code == 404 and e.detail == "pim.interactions_disabled":
            return {"user_id": uid, "inert": True}
        if e.status_code in (403, 404):
            return {"user_id": uid, "status": "refused"}
        raise
    status = "written" if (row or {}).get("created") else "existing"
    log.info("people call entry: %s", status)
    return {"user_id": uid, "status": status, "person_id": req.person_id}


@router.post("/v1/people/call-entry/remove")
async def call_entry_remove(req: CallRemoveReq, act=Depends(any_actor)):
    """The undo of a call: takes its entry off the timeline (`removed` | `none`). Looks only at the person's `call_note` rows."""
    uid = _guard_service(act, req.user_id)
    _needs_calls()
    try:
        d = await _pim.call(act, "GET", f"/v1/pim/people/{req.person_id}/interactions",
                            params={"user_id": uid, "source": "call_note", "limit": 500})
    except HTTPException as e:
        if e.status_code in (403, 404):
            return {"user_id": uid, "status": "none"}
        raise
    ref = call_ref(req.call_id)
    n = 0
    for r in (d or {}).get("interactions") or []:
        if r.get("external_ref") == ref and isinstance(r.get("id"), int):
            await _pim.call(act, "DELETE", f"/v1/pim/interactions/{r['id']}", params={"user_id": uid})
            n += 1
    return {"user_id": uid, "status": "removed" if n else "none"}
