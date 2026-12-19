# SPDX-License-Identifier: MPL-2.0
"""Live Brain View routes (SPEC §221): the SSE stream and the memory -> node resolver.

Served and authorized by brain-assist exactly like the chat: the dashboard calls
them through nginx's `/assist/v1/` allowlist, which forwards the signed-in
identity (`principal_from_headers`). The browser never talks to eri-brain-api.
Everything is DISABLED unless `BRAIN_LIVE=on` (then `live` and `resolve` are
404, `status` says so).
"""
from __future__ import annotations

import json
import re
from typing import AsyncIterator, Dict, List

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import brain, spaces
from . import livebus
from ..auth import Principal, require_principal
from ..errors import ApiError

router = APIRouter()

_MEMID = re.compile(r"^[0-9A-Fa-f\-]{8,40}$")


def _require_enabled() -> None:
    if not livebus.enabled():
        raise ApiError(404, "not_found", "not found")


@router.get("/v1/brain/live/status")
async def live_status(p: Principal = Depends(require_principal)) -> Dict[str, object]:
    """Whether the live view is switched on on this install (no stream, no data)."""
    return {"enabled": livebus.enabled(), "v": livebus.SCHEMA_VERSION}


def _sse(ev: dict) -> bytes:
    return ("event: brain\ndata: " + json.dumps(ev, separators=(",", ":")) + "\n\n").encode()


@router.get("/v1/brain/live")
async def live(p: Principal = Depends(require_principal)) -> StreamingResponse:
    """SSE stream of the events of the CALLER's own turns (`spaces.person`, the
    `turns.watching()` rule): another member of a work space sees nothing."""
    _require_enabled()
    person = spaces.person(p)
    if livebus.at_capacity(person):
        raise ApiError(429, "live.too_many", "too many open live views")

    async def gen() -> AsyncIterator[bytes]:
        # subscribe INSIDE the generator: if the response never starts, nothing leaks
        try:
            sub = livebus.subscribe(person)
        except livebus.TooMany:
            return
        try:
            for ev in livebus.late_join(person):
                sub.push(ev)
            yield b"retry: 3000\n\n"
            while True:
                ev = await sub.next(livebus.HEARTBEAT_S)
                yield b": hb\n\n" if ev is None else _sse(ev)
        finally:                                # also on a client disconnect (cancellation)
            livebus.unsubscribe(sub)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class ResolveReq(BaseModel):
    memory_ids: List[str] = Field(default_factory=list, max_length=livebus.MAX_ITEMS)
    user_id: str = ""


@router.post("/v1/brain/resolve")
async def resolve(req: ResolveReq, p: Principal = Depends(require_principal)) -> Dict[str, Dict[str, List[str]]]:
    """Memory ids -> graph node ids (entity names) of the CALLER's own scope. The
    names travel only in this response to the browser that owns them, never in
    the live stream."""
    _require_enabled()
    if getattr(p, "space", None) is not None:
        return {"memories": {}}                 # a work space has no personal graph
    user = p.ensure(req.user_id)
    ids = [i for i in dict.fromkeys(req.memory_ids) if _MEMID.match(i)][:livebus.MAX_ITEMS]
    if not ids:
        return {"memories": {}}
    d = await brain._req("POST", brain._m("/v1/graph/memory-entities"), params={"user_id": user},
                         json={"memory_ids": ids}, timeout=10)
    mem = d.get("memories") if isinstance(d, dict) else None
    out = {k: [str(x) for x in v][:8] for k, v in (mem or {}).items()
           if k in ids and isinstance(v, list)}
    return {"memories": out}
