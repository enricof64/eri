# SPDX-License-Identifier: MPL-2.0
"""The person's COPY of a mailbox (SPEC §941.3-§941.4, §941.8): settings and mode switch (plan then confirm), estimate, the backfill
job and its controls, export, delete everything. Person-only like every route of ERI Mail; nothing here writes to the provider."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import backend as B
from . import crypto, filemail, manage, settings as cfg, service as V
from .routes_common import _box, _guard, _person, _rate, with_extra

router = APIRouter()


async def _run(coro):
    try:
        return await _guard(coro)
    except manage.ManageError as e:
        raise ApiError(e.status, e.code, str(e)) from None


class LimitsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rate_per_s: Optional[int] = None
    max_bytes: Optional[int] = None
    max_message_mb: Optional[int] = None
    since: Optional[str] = Field(None, max_length=10)
    daily_byte_cap: Optional[int] = None
    keep_deleted_days: Optional[int] = None
    containers: Optional[Dict[str, Any]] = None


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Optional[str] = Field(None, max_length=8)
    confirm_token: Optional[str] = Field(None, max_length=1000)
    write_enabled: Optional[bool] = None
    send_enabled: Optional[bool] = None
    signature: Optional[str] = Field(None, max_length=1500)
    aliases: Optional[List[str]] = Field(None, max_length=10)
    undo_s: Optional[int] = Field(None, ge=5, le=30)
    limits: Optional[LimitsIn] = None


@router.patch("/mailboxes/{mailbox}")
async def patch_mailbox(mailbox: str, req: SettingsIn, p: Principal = Depends(require_principal)):
    """Settings, mode, limits. A mode change is a PLAN first: `409 mail.confirm_required {plan, confirm_token}`; the same call with
    the token applies exactly that plan (§941.3.5). Nothing here starts a download by itself."""
    uid = _person(p)
    _rate(uid, "settings", 30)
    box = await _box(uid, mailbox)
    if box.is_file and (req.mode is not None or req.write_enabled or req.send_enabled or req.signature is not None or req.aliases is not None or req.limits is not None):
        raise ApiError(409, "mail.file_readonly", "an archive from a file is read only: it has no mode, no writing and no sending to set")
    out: Dict[str, Any] = {}
    try:
        if req.mode is not None:
            if req.mode not in cfg.MODES:
                raise ApiError(422, "mail.bad_mode", "mode is live, index or full")
            if req.mode != V.mode_of(box)[0] or req.confirm_token:
                if not req.confirm_token:
                    pl = await _run(manage.plan(box, req.mode))
                    if pl.get("changes"):
                        return with_extra(409, "mail.confirm_required", "confirm this change", plan=pl["plan"], confirm_token=pl["confirm_token"])
                else:
                    out["switch"] = await _run(manage.commit(box, req.mode, req.confirm_token))
        patch: Dict[str, Any] = {}
        if req.write_enabled is not None:
            patch["write_enabled"] = req.write_enabled
        for k in ("send_enabled", "signature", "aliases", "undo_s"):
            if getattr(req, k) is not None:
                patch[k] = getattr(req, k)
        if req.limits is not None:
            patch["limits"] = req.limits.model_dump(exclude_none=True)
        if patch:
            await asyncio.to_thread(lambda: cfg.put(uid, mailbox, **patch))
    except crypto.StoreUnavailable:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available") from None
    box = await _box(uid, mailbox)
    out["mode"] = V.mode_of(box)[0]
    out["settings"] = cfg.get(uid, mailbox)
    return out


@router.get("/mailboxes/{mailbox}/estimate")
async def get_estimate(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _run(manage.estimate(await _box(uid, mailbox)))


class BackfillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    since: Optional[str] = Field(None, max_length=10)
    rate_per_s: Optional[int] = Field(None, ge=1, le=50)
    max_bytes: Optional[int] = Field(None, ge=0)
    start: bool = False


@router.post("/mailboxes/{mailbox}/backfill")
async def create_backfill(mailbox: str, req: BackfillIn, p: Principal = Depends(require_principal)):
    """Create the job PAUSED (or started when the person says so): `{job_id, estimate}`; one live job per mailbox (409 mail.job_exists)."""
    uid = _person(p)
    _rate(uid, "backfill", 20)
    box = await _box(uid, mailbox)
    if box.is_file:
        raise ApiError(409, "mail.file_readonly", "an archive from a file has no provider to download from")
    try:
        return await manage.create_job(box, since=req.since, rate_per_s=req.rate_per_s, max_bytes=req.max_bytes, start=req.start)
    except manage.ManageError as e:
        return with_extra(e.status, e.code, str(e), **e.extra)
    except B.MailError as e:
        raise ApiError(502, e.code, "the provider could not be asked") from None
    except crypto.StoreUnavailable:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available") from None


@router.get("/mailboxes/{mailbox}/archive")
async def get_archive(mailbox: str, p: Principal = Depends(require_principal)):
    """Counts, dates, search coverage and backfill pace (with Gmail quota units): no subject, no address, no text."""
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _run(manage.archive_view(await _box(uid, mailbox)))


@router.post("/mailboxes/{mailbox}/reindex")
async def reindex_search(mailbox: str, p: Principal = Depends(require_principal)):
    """Refill the search rows a mailbox's index lacks (derived data: no message changes, nothing is asked of the provider).
    Idempotent; counts only: `{added, search:{index, in_step}}`. The sync does the same in steps of 5,000; this is the whole run."""
    uid = _person(p)
    _rate(uid, "backfill", 20)
    box = await _box(uid, mailbox)
    if box.is_file:
        raise ApiError(409, "mail.file_readonly", "an archive from a file keeps its index as imported")
    try:
        st = await asyncio.to_thread(V._open_store, box)
        if st is None:
            raise ApiError(409, "mail.no_store", "this mailbox keeps no stored copy")
        if st.fts is None:
            raise ApiError(409, "mail.no_index", "this mailbox has no search index")
        added = await asyncio.to_thread(st.reindex)
        a = await asyncio.to_thread(st.archive_status)
    except crypto.StoreUnavailable:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available") from None
    return {"added": added, "search": {"index": a["fts_rows"] is not None, "in_step": a["fts_missing"] == 0 if a["fts_missing"] is not None else None}}


@router.get("/mailboxes/{mailbox}/jobs")
async def latest_job(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    from . import jobs
    return {"job": await asyncio.to_thread(jobs.latest, st) if st is not None else None}


@router.get("/mailboxes/{mailbox}/jobs/{jid}")
async def get_job(mailbox: str, jid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _run(manage.job_view(await _box(uid, mailbox), jid))


class JobPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limits: LimitsIn


@router.patch("/mailboxes/{mailbox}/jobs/{jid}")
async def patch_job(mailbox: str, jid: str, req: JobPatch, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "backfill", 20)
    return await _run(manage.job_action(await _box(uid, mailbox), jid, "patch", limits=req.limits.model_dump(exclude_none=True)))


@router.post("/mailboxes/{mailbox}/jobs/{jid}/{action}")
async def job_control(mailbox: str, jid: str, action: str, purge: bool = False, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "backfill", 20)
    if action not in ("start", "pause", "resume", "cancel", "retry"):
        raise ApiError(404, "mail.not_found", "not found")
    return await _run(manage.job_action(await _box(uid, mailbox), jid, action, purge=purge))


class ExportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str = Field("mbox", max_length=10)


@router.post("/mailboxes/{mailbox}/export")
async def start_export(mailbox: str, req: ExportIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "export", 3, )
    return await _run(manage.export(await _box(uid, mailbox), req.format))


@router.get("/mailboxes/{mailbox}/exports/{eid}")
async def get_export(mailbox: str, eid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    box = await _box(uid, mailbox)
    path = await _run(asyncio.to_thread(manage.export_path, box, eid))
    if not path:
        raise ApiError(404, "mail.not_found", "this export is gone (a file is kept for an hour and is deleted once downloaded)")
    return FileResponse(path, media_type="application/octet-stream", filename=os.path.basename(path),
                        background=BackgroundTask(manage.drop_export, path),         # a plaintext copy is downloaded once
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


class DeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: str = Field(..., max_length=320)


@router.delete("/mailboxes/{mailbox}/data")
async def delete_data(mailbox: str, req: DeleteIn, p: Principal = Depends(require_principal)):
    """Delete everything ERI stored for this mailbox (rows, index, blobs, the key). The provider's mail is not touched."""
    uid = _person(p)
    _rate(uid, "settings", 30)
    box = await _box(uid, mailbox)
    if box.is_file and filemail.busy_on(uid, box.id):
        raise ApiError(409, "import.busy", "an import is writing to this archive: stop it first")
    got = await _run(manage.delete_data(box, req.confirm))
    if box.is_file:                                  # the archive is gone: it leaves the list too
        await asyncio.to_thread(filemail.forget_box, uid, box.id)
    return got
