# SPDX-License-Identifier: AGPL-3.0-only
"""Ticket notifications (SPEC §59, design work-phase2 §2 «Notifications»).

mem0-api has no way to push to the phones (brain-assist owns push), so
brain-assist reads every work space's ticket events through the service-only
``GET /v1/internal/tickets/events?after=`` and notifies the people concerned:

- **assigned to you** — a ticket created with you as assignee, or assigned
  to you later;
- **new comment** — on a ticket you reported or are assigned to;
- **closed** — a ticket you reported moved to done / cancelled.

Never for what you did yourself. Each recipient is re-checked NOW against
the space (``/v1/internal/spaces/{id}/context``): a person who left the
space, or a project-scoped member outside that project, gets nothing. Work
notifications carry the space and never go to WhatsApp (``notify(space=)``,
SPEC §54.6).

The cursor (the last event seq handled) lives in a small JSON file next to
the chat history (``TICKETS_NOTIFY_STATE``). On the first run the worker
starts from the current end of the log: no history replay. Delivery is
at-most-once: the cursor moves after each batch, a crash in the middle may
skip, never repeat, a notification. ``TICKETS_NOTIFY=0`` turns it off.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from .. import brain, notify, spaces, workers
from ..errors import ApiError

log = logging.getLogger("brain-assist.tickets")

BATCH = 200
#: Ordered by importance: one notification per person and event, the first wins.
KINDS = ("assigned", "closed", "comment")


def enabled() -> bool:
    return spaces.enabled() and os.getenv("TICKETS_NOTIFY", "1").strip().lower() not in (
        "0", "false", "no", "off")


def state_path() -> str:
    explicit = os.getenv("TICKETS_NOTIFY_STATE", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "tickets_notify.json")


def load_cursor() -> Optional[int]:
    try:
        with open(state_path(), encoding="utf-8") as f:
            v = json.load(f).get("after")
        return int(v) if v is not None else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def save_cursor(after: int) -> None:
    path = state_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"after": int(after)}, f)
        os.replace(tmp, path)
    except OSError:
        log.exception("tickets: cursor not saved")


def recipients(e: Dict[str, Any]) -> List[Tuple[str, str]]:
    """[(person, kind)] for one event, never the actor, one kind per person."""
    actor = str(e.get("actor") or "")
    diff = e.get("diff") or {}
    kind = e.get("kind")
    found: Dict[str, str] = {}

    def add(who: Any, k: str) -> None:
        u = str(who or "").strip().lower()
        if not u or u == actor or ":" in u:        # sync:github and other non-persons
            return
        if u not in found or KINDS.index(k) < KINDS.index(found[u]):
            found[u] = k

    if kind == "created":
        add(e.get("assignee"), "assigned")
    if kind in ("field", "status"):
        if "assignee" in (diff.get("fields") or []) and diff.get("assignee"):
            add(diff["assignee"], "assigned")
        if diff.get("status_category") in ("done", "cancelled"):
            add(e.get("reporter"), "closed")
    if kind == "comment":
        add(e.get("reporter"), "comment")
        add(e.get("assignee"), "comment")
    return sorted(found.items())


async def still_reads(e: Dict[str, Any], who: str) -> bool:
    """Is `who` a member of the event's space who can read its project, now?"""
    try:
        d = await spaces.context_of(str(e.get("space_id") or ""), who)
    except ApiError:
        return False
    if d.get("project_scope") == "selected":
        return str(e.get("project_id") or "") in set(d.get("project_ids") or ())
    return True


def message(e: Dict[str, Any], kind: str) -> Dict[str, Any]:
    key = e.get("key") or ""
    title = {"assigned": f"{key} assegnato a te", "comment": f"Nuovo commento su {key}",
             "closed": f"{key} chiuso"}[kind]
    if kind == "closed" and e.get("status_category") == "cancelled":
        title = f"{key} annullato"
    body = str(e.get("title") or "")[:200]
    if e.get("project_name"):
        body = f"{body} · {e['project_name']}"
    return {"title": title, "body": body, "type": "ticket",
            "deep_link": f"brain://work/tickets/{e.get('ticket_id')}"}


async def tick() -> int:
    """One batch: returns the notifications sent."""
    if not enabled():
        return 0
    after = load_cursor()
    if after is None:
        d = await brain._req("GET", brain._m("/v1/internal/tickets/events"), params={"after": -1},
                             timeout=10)
        save_cursor(int((d or {}).get("next") or 0))
        return 0
    d = await brain._req("GET", brain._m("/v1/internal/tickets/events"),
                         params={"after": after, "limit": BATCH}, timeout=15)
    sent = 0
    for e in (d or {}).get("events") or []:
        for who, kind in recipients(e):
            if not await still_reads(e, who):
                continue
            await notify.notify(who, message(e, kind), category="message", source="tickets",
                                app="brain", space={"id": e.get("space_id"),
                                                    "name": e.get("space_name") or ""})
            sent += 1
    nxt = int((d or {}).get("next") or after)
    if nxt != after:
        save_cursor(nxt)
    return sent


_LOOP: Optional[asyncio.Task] = None


async def _loop() -> None:
    try:
        tick_s = max(5.0, float(os.getenv("TICKETS_NOTIFY_TICK_S", "30")))
    except ValueError:
        tick_s = 30.0
    while True:
        workers.beat("tickets_notify")
        try:
            await tick()
        except ApiError as e:
            if e.code != "not_found":           # flag off upstream: 404, quietly
                log.warning("tickets: notifications skipped (%s)", e.code)
        except Exception:  # noqa: BLE001 — the loop must not die
            log.exception("tickets: notifications tick failed")
        await asyncio.sleep(tick_s)


def start_worker() -> None:
    global _LOOP
    if not enabled() or (_LOOP is not None and not _LOOP.done()):
        return
    try:
        _LOOP = workers.supervise("tickets_notify", _loop, stale_after=600, critical=False)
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
