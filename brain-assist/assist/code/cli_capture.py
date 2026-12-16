# SPDX-License-Identifier: MPL-2.0
"""SPEC §810: the eri CLI (QuERI) reports its sessions to the capture store, through a narrow window.

The CLI holds a device token, not a capture token, and never talks to eri-brain-api: this window checks the token's
person (`principal.user_id`, never a body field: `extra="forbid"`), forces `client = "queri"`, rate-limits, and
forwards to eri-brain-api `/v1/capture/*` with the service credential naming that person. Off unless
`CODE_CLI_CAPTURE` (on unless `0`). The CLI sends events (prompts, tool names with in-project paths, assistant text, already redacted
on the device) and a close: the server summarises, the CLI never sends a summary of its own.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from typing import Annotated, Any, Deque, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

router = APIRouter()
RATE_PER_MIN = 60
_hits: Dict[str, Deque[float]] = defaultdict(deque)
_SLUG = r"^[a-z0-9][a-z0-9._-]{0,63}$"
_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"


def enabled() -> bool:
    """On by default (SPEC §810); `CODE_CLI_CAPTURE=0` switches the server window off."""
    return os.environ.get("CODE_CLI_CAPTURE", "1").strip().lower() not in ("0", "false", "no", "off")


def reset() -> None:
    _hits.clear()


def _person(p: Principal) -> str:
    if not enabled():
        raise ApiError(404, "cli_capture.disabled", "session capture from the CLI is not enabled on this server")
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "cli_capture.personal_only", "session capture from the CLI is the personal space only")
    svc.require_code(p)
    key = f"{p.user_id}\0{p.token_name or ''}"
    now = time.monotonic()
    q = _hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        raise ApiError(429, "cli_capture.rate", "too many requests: wait a minute")
    q.append(now)
    return p.user_id


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=_ID)
    ts: Optional[str] = Field(None, max_length=40)
    kind: str = Field("note", max_length=12)
    text: str = Field("", max_length=4000)
    tool: Optional[str] = Field(None, max_length=64)
    files: List[Annotated[str, Field(max_length=300)]] = Field(default_factory=list, max_length=20)


class EventsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=_ID)
    project: str = Field(pattern=_SLUG)
    events: List[EventIn] = Field(max_length=100)


class EndIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=_ID)
    project: str = Field(pattern=_SLUG)
    reason: str = Field("", max_length=40)


@router.get("/v1/code/cli/capture")
async def manifest(p: Principal = Depends(require_principal)):
    _person(p)
    return {"enabled": True, "limits": {"events_per_batch": 100, "rate_per_min": RATE_PER_MIN}}


@router.post("/v1/code/cli/capture/events")
async def events(req: EventsIn, p: Principal = Depends(require_principal)):
    who = _person(p)
    body: Dict[str, Any] = {**req.model_dump(exclude_none=True), "client": "queri", "user_id": who}
    return await brain._req("POST", brain._m("/v1/capture/events"), json=body, timeout=20.0)


@router.post("/v1/code/cli/capture/end")
async def end(req: EndIn, p: Principal = Depends(require_principal)):
    who = _person(p)
    body = {**req.model_dump(), "client": "queri", "user_id": who}
    return await brain._req("POST", brain._m("/v1/capture/end"), json=body, timeout=20.0)
