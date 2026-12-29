# SPDX-License-Identifier: MPL-2.0
"""ERI Note's server-side pushes (SPEC §188.2): the two producers of `app=notes`.

1. **«Changed on another phone»** — when a note is created, changed or deleted
   through `/v1/notes`, the person's OTHER ERI Note devices get one data-only
   `{"type": "refresh"}` push (§177's type: never shown, never archived): the
   app syncs and redraws its widget. The phone that made the change says who it
   is with `X-Push-Device` (its push device id) and is left out. Several changes
   in a row become one push per [REFRESH_MIN_S] (the later ones are coalesced
   into one delayed push). No fallback to ERI Brain: a refresh for an app that
   is not registered is pointless.
2. **Note reminders («Ricordamelo»)** — `POST /v1/note-reminders {note_id,
   title, at}`; at `at` the person gets ONE notification through `notify()`
   (category `reminder`, so the channel follows their notification
   preferences; app `notes`, link `brain://notes/note/<id>`; no ERI Brain
   fallback: with ERI Note's push off nothing is sent). A reminder fires once and is
   then forgotten. The loop runs every [TICK_S] (`NOTE_REMINDERS_WORKER=0`
   turns it off; tests call `sweep()`).

Store: one JSON file, `NOTE_REMINDERS_STORE` (default `/data/note_reminders.json`).
Only the note's id and the title the phone sent are kept, never the content.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from . import notify, push, workers
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.notes_push")

APP = "notes"
REFRESH_MIN_S = float(os.getenv("NOTES_REFRESH_MIN_S", "15") or 15)
TICK_S = 30.0
PER_PERSON_MAX = 100
AHEAD_MAX_S = 366 * 86400
TITLE_MAX = 200
_DEVICE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


# ── 1. refresh of the other phones ──────────────────────────────────────────

_last: Dict[str, float] = {}
_waiting: Dict[str, Set[str]] = {}       # person -> origins of the coalesced changes
_tasks: Set[asyncio.Task] = set()


def clean_device(value: Optional[str]) -> Optional[str]:
    v = (value or "").strip()
    return v if _DEVICE.match(v) else None


async def note_devices(user_id: str) -> List[str]:
    """The person's ERI Note devices with a usable registration."""
    st = push.store()
    async with st.lock:
        regs = [r for r in st.load() if r.get("user_id") == user_id and push.app_of(r) == APP
                and not r.get("stale") and r.get("device_id")]
    out: List[str] = []
    for r in regs:
        if r["device_id"] not in out:
            out.append(r["device_id"])
    return out


async def send_refresh(user_id: str, origins: Set[str]) -> int:
    """One `refresh` to every ERI Note device of the person except the origin
    (left out only when every coalesced change came from the same phone)."""
    skip = next(iter(origins)) if len(origins) == 1 else None
    sent = 0
    for dev in await note_devices(user_id):
        if dev == skip:
            continue
        try:
            r = await notify.send_data(user_id, {"type": "refresh", "title": "ERI Note", "body": ""},
                                       device_id=dev, app=APP)
            sent += int(r.get("sent") or 0)
        except Exception:  # noqa: BLE001 - a refresh is best effort
            log.exception("notes: refresh to a device of %s failed", user_id)
    return sent


def plan(user_id: str, origin: Optional[str], now: float) -> Optional[float]:
    """When to send for this change: 0 = now, > 0 = after that many seconds
    (a push is already waiting, or one went out less than REFRESH_MIN_S ago),
    None = coalesced into a push already waiting."""
    origins = _waiting.get(user_id)
    if origins is not None:
        origins.add(origin or "")
        return None
    _waiting[user_id] = {origin or ""}
    wait = REFRESH_MIN_S - (now - _last.get(user_id, 0.0))
    return max(0.0, wait)


async def _flush(user_id: str, delay: float) -> None:
    if delay > 0:
        await asyncio.sleep(delay)
    origins = _waiting.pop(user_id, set())
    _last[user_id] = time.time()
    await send_refresh(user_id, origins)


def changed(user_id: str, origin: Optional[str]) -> None:
    """A note of `user_id` changed through the API (fire and forget)."""
    delay = plan(user_id, clean_device(origin), time.time())
    if delay is None:
        return
    try:
        task = asyncio.get_running_loop().create_task(_flush(user_id, delay))
    except RuntimeError:
        _waiting.pop(user_id, None)
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def reset() -> None:
    _last.clear()
    _waiting.clear()


# ── 2. reminders ────────────────────────────────────────────────────────────

_LOCK = asyncio.Lock()


def _path() -> str:
    return os.getenv("NOTE_REMINDERS_STORE", "/data/note_reminders.json")


def _load() -> List[Dict[str, Any]]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        rows = data.get("reminders") if isinstance(data, dict) else None
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.exception("note reminders unreadable: %s", _path())
        return []


def _save(rows: List[Dict[str, Any]]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"reminders": rows}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def public(r: Dict[str, Any]) -> Dict[str, Any]:
    return {k: r.get(k) for k in ("id", "note_id", "title", "at", "created")}


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "notes.person_only", "note reminders work on a person's own token")
    return p.user_id


async def add(user_id: str, note_id: int, title: str, at: int, now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    if at < now + 30:
        raise ApiError(422, "notes.reminder_past", "the reminder must be in the future")
    if at > now + AHEAD_MAX_S:
        raise ApiError(422, "notes.reminder_far", "at most one year ahead")
    row = {"id": uuid.uuid4().hex[:16], "user_id": user_id, "note_id": int(note_id),
           "title": " ".join(str(title or "").split())[:TITLE_MAX], "at": int(at), "created": int(now)}
    async with _LOCK:
        rows = _load()
        if sum(1 for r in rows if r.get("user_id") == user_id) >= PER_PERSON_MAX:
            raise ApiError(409, "notes.reminders_full", f"at most {PER_PERSON_MAX} reminders")
        rows.append(row)
        _save(rows)
    return public(row)


def mine(user_id: str, note_id: Optional[int] = None) -> List[Dict[str, Any]]:
    rows = [r for r in _load() if r.get("user_id") == user_id
            and (note_id is None or r.get("note_id") == note_id)]
    return [public(r) for r in sorted(rows, key=lambda r: r.get("at") or 0)]


async def remove(user_id: str, rid: str) -> bool:
    async with _LOCK:
        rows = _load()
        keep = [r for r in rows if not (r.get("id") == rid and r.get("user_id") == user_id)]
        if len(keep) == len(rows):
            return False
        _save(keep)
    return True


def message(r: Dict[str, Any]) -> Dict[str, Any]:
    """The notification of a reminder (Italian: it is shown to the person)."""
    return {"title": "Promemoria", "body": r.get("title") or "Una tua nota",
            "category": "reminder", "deep_link": f"brain://notes/note/{int(r['note_id'])}", "app": APP}


async def sweep(now: Optional[float] = None) -> int:
    """Fire the reminders that are due: claimed (removed) first, then notified,
    so a crash in between never fires one twice."""
    now = time.time() if now is None else now
    async with _LOCK:
        rows = _load()
        due = [r for r in rows if (r.get("at") or 0) <= now]
        if not due:
            return 0
        _save([r for r in rows if (r.get("at") or 0) > now])
    for r in due:
        try:
            await notify.notify(str(r.get("user_id")), message(r), source="note-reminder", app=APP, app_fallback=False)
        except Exception:  # noqa: BLE001 - one failure must not stop the others
            log.exception("notes: reminder %s not notified", r.get("id"))
    return len(due)


_LOOP: Optional[asyncio.Task] = None


async def _loop() -> None:
    while True:
        workers.beat("note-reminders")
        try:
            await sweep()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("notes: reminder sweep failed")
        await asyncio.sleep(TICK_S)


def start_worker() -> None:
    global _LOOP
    if os.getenv("NOTE_REMINDERS_WORKER", "1") in ("0", "false", "no"):
        return
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("note-reminders", _loop, stale_after=TICK_S * 4 + 60)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None


# ── API ─────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/note-reminders")


class ReminderIn(BaseModel):
    note_id: int = Field(gt=0, lt=10**15)
    title: str = Field("", max_length=TITLE_MAX * 2)
    at: int = Field(gt=0)


@router.get("")
async def list_reminders(note_id: Optional[int] = Query(None, gt=0, lt=10**15),
                         p: Principal = Depends(require_principal)):
    return {"reminders": mine(_person(p), note_id)}


@router.post("", status_code=201)
async def create_reminder(req: ReminderIn, p: Principal = Depends(require_principal)):
    return await add(_person(p), req.note_id, req.title, req.at)


@router.delete("/{rid}", status_code=204)
async def delete_reminder(rid: str, p: Principal = Depends(require_principal)):
    from fastapi.responses import Response
    if not re.fullmatch(r"[0-9a-f]{16}", rid or "") or not await remove(_person(p), rid):
        raise ApiError(404, "notes.reminder_not_found", "reminder not found")
    return Response(status_code=204)
