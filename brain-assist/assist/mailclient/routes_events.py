# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/mail/events`: the server-sent event stream of the person's own mailboxes (ERI Mail M3, docs/dev/eri-mail-m3-plan.md).
404 unless `MAIL_EVENTS_ENABLED`. Counts only: no subject, sender or id ever travels on it."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import events, service as V, store as S
from .routes_common import _person, _rate

router = APIRouter()
BOXES_EVERY_S = 60.0


@router.get("/events")
async def mail_events(request: Request, p: Principal = Depends(require_principal),
                      last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID")):
    uid = _person(p)
    if not events.enabled():
        raise ApiError(404, "mail.events_disabled", "mail events are not switched on on this server")
    _rate(uid, "events", 12)
    cache: Dict[str, Any] = {"at": -1e9, "boxes": []}

    async def stores() -> Dict[str, Any]:
        import time
        if time.monotonic() - cache["at"] > BOXES_EVERY_S:
            cache["boxes"] = [b for b in await V.boxes_of(uid) if b.supported and V.mode_of(b)[0] in ("index", "full")]
            cache["at"] = time.monotonic()
        out: Dict[str, Any] = {}
        for b in cache["boxes"]:
            if (uid, b.id) in V._STORES or await asyncio.to_thread(S.exists, uid, b.id):    # never create a store to listen to it
                try:
                    out[b.id] = await asyncio.to_thread(V.store_for, b)
                except Exception:  # noqa: BLE001 - one mailbox that cannot open does not end the stream
                    continue
        return out

    sig_cache: Dict[str, Any] = {"at": -1e9, "sig": None}

    async def signature() -> Any:
        """(how many mailboxes, a digest of who they are): re-read at most once a minute. The digest never leaves this function."""
        import hashlib
        import time
        if time.monotonic() - sig_cache["at"] > BOXES_EVERY_S:
            boxes = await V.boxes_of(uid)
            from .routes import _box_json
            desc = sorted(f"{j['id']}|{j['label']}|{j['address']}|{j['owner_kind']}|{j.get('kind')}" for j in map(_box_json, boxes))
            sig_cache.update(at=time.monotonic(), sig=(len(boxes), hashlib.sha1("\n".join(desc).encode()).hexdigest()))
        return sig_cache["sig"]

    async def gone() -> bool:
        return await request.is_disconnected()

    return StreamingResponse(events.stream(uid, stores, events.decode_id(last_event_id), gone=gone, signature=signature), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})
