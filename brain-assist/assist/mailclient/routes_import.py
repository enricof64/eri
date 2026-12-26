# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/import/…` (ERI Mail, «mail from a file»): a resumable chunked upload into the person's own staging folder, a dry run that
answers with counts only, an explicit confirmation, progress, cancel. Contract: docs/dev/eri-mail-import.md.

Person-only like every mail route, and OFF (404 `import.disabled`) unless `MAIL_IMPORT_ENABLED` is on next to `MAIL_CLIENT_ENABLED`. An upload
or a job of another person is a 404. Nothing here writes to a provider; no mail text, file name or path is in a response, an error or a log line.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import crypto, filemail as F
from .routes_common import _person, _rate, with_extra

router = APIRouter(prefix="/import")


def _gate(p: Principal) -> str:
    uid = _person(p)
    if not F.enabled():
        raise ApiError(404, "import.disabled", "importing mail from a file is not enabled on this server")
    return uid


async def _do(fn, *a, shape=None):
    """Run a blocking `filemail` call off the loop. A refusal that carries data (the real offset, the job already running) answers with
    the usual error body plus those keys; `shape` turns the result into the response."""
    try:
        got = await asyncio.to_thread(fn, *a)
    except F.ImportErr as e:
        if e.extra:
            return with_extra(e.status, e.code, str(e), **e.extra)
        raise ApiError(e.status, e.code, str(e)) from None
    except crypto.StoreUnavailable:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available") from None
    return shape(got) if shape else got


def _view(uid: str, **extra: Any):
    return lambda m: dict(F.public(uid, m), **extra)


@router.get("")
async def overview(p: Principal = Depends(require_principal)):
    """Is it on, the limits, and the person's own imports (newest first). Counts and states only."""
    uid = _gate(p)
    _rate(uid, "list", 120)
    await _do(F.sweep, uid)
    return await _do(F.list_jobs, uid, shape=lambda jobs: {"enabled": True, "limits": F.limits(), "imports": [F.public(uid, m) for m in jobs]})


class UploadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(..., max_length=255)          # only its extension is read: the name is never stored or logged
    size: int = Field(..., ge=1)


@router.post("/uploads")
async def create_upload(req: UploadIn, p: Principal = Depends(require_principal)):
    uid = _gate(p)
    _rate(uid, "import", 20)
    return await _do(F.create_upload, uid, req.filename, req.size, shape=_view(uid, chunk_bytes=F.CHUNK_BYTES, offset=0))


@router.get("/uploads/{upload}")
async def get_upload(upload: str, p: Principal = Depends(require_principal)):
    uid = _gate(p)
    _rate(uid, "list", 240)
    return await _do(F.get, uid, upload, shape=lambda m: dict(F.public(uid, m), chunk_bytes=F.CHUNK_BYTES, offset=m["received"]))


@router.put("/uploads/{upload}/chunk")
async def put_chunk(upload: str, request: Request, offset: int = Query(..., ge=0), p: Principal = Depends(require_principal)):
    """One chunk of the file, as the raw body, at `offset` (it must be the number of bytes the server already holds: a 409 says the real
    one, so an interrupted upload continues from there). At most `chunk_bytes` per call."""
    uid = _gate(p)
    _rate(uid, "import-chunk", 900)
    buf = bytearray()
    async for part in request.stream():
        buf += part
        if len(buf) > F.CHUNK_BYTES:
            raise ApiError(413, "import.chunk_too_big", "a chunk is at most %d bytes" % F.CHUNK_BYTES)
    return await _do(F.append_chunk, uid, upload, offset, bytes(buf), shape=lambda m: dict(F.public(uid, m), offset=m["received"]))


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mailbox: Optional[str] = Field(None, max_length=40)      # an existing file mailbox to add to; none = a new one
    include_junk: bool = False
    keep_raw: bool = True
    max_message_mb: Optional[int] = Field(None, ge=1, le=100)


@router.post("/uploads/{upload}/plan")
async def plan(upload: str, req: PlanIn, p: Principal = Depends(require_principal)):
    """The dry run: reads the whole file, writes nothing, ends in `phase: planned` with a counts-only `report` and a `confirm_token`.
    Poll the upload to follow it."""
    uid = _gate(p)
    _rate(uid, "import", 20)
    return await _do(F.plan, uid, upload, req.mailbox, req.model_dump(exclude={"mailbox"}), shape=_view(uid))


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_token: str = Field(..., max_length=2000)
    label: str = Field("", max_length=60)                    # the new archive's name (ignored when adding to an existing one)


@router.post("/uploads/{upload}/start")
async def start(upload: str, req: StartIn, p: Principal = Depends(require_principal)):
    """Run the import the person confirmed (the token of the check, for this file and these options). Idempotent: running it again
    over the same file stores nothing twice."""
    uid = _gate(p)
    _rate(uid, "import", 20)
    return await _do(F.start, uid, upload, req.confirm_token, req.label, shape=_view(uid))


@router.post("/uploads/{upload}/cancel")
async def cancel(upload: str, p: Principal = Depends(require_principal)):
    """Stop the check or the import at its next batch. What was stored stays; running it again continues."""
    uid = _gate(p)
    _rate(uid, "import", 60)
    return await _do(F.cancel, uid, upload, shape=_view(uid))


@router.delete("/uploads/{upload}")
async def discard(upload: str, p: Principal = Depends(require_principal)):
    """Throw the staged file away. Mail already imported stays in its archive."""
    uid = _gate(p)
    _rate(uid, "import", 60)
    return await _do(F.discard, uid, upload, shape=lambda _x: {"deleted": True})
