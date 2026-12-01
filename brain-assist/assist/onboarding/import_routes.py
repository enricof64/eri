# SPDX-License-Identifier: AGPL-3.0-only
"""Import of another assistant's DATA EXPORT (SPEC §234): the routes.

  POST /v1/onboarding/import/export?source=chatgpt|claude|takeout|ics   raw body (zip or file), size-capped
  GET  /v1/onboarding/import/jobs                  the latest job (progress) or null
  GET  /v1/onboarding/import/jobs/{id}             progress
  POST /v1/onboarding/import/jobs/{id}/start       {max_calls, max_minutes}  background, local model only
  POST /v1/onboarding/import/jobs/{id}/pause       resumable: `start` again
  POST /v1/onboarding/import/jobs/{id}/abort       deletes the queue and the candidates
  GET  /v1/onboarding/import/jobs/{id}/candidates  what was found, checked against the brain
  POST /v1/onboarding/import/jobs/{id}/commit      {decisions}: only what the person marked is written

The upload is parsed LOCALLY into a temporary file that is deleted before the response, whatever happens;
nothing is sent to any service but the local model (see `importjob`). Writes: the import's door
(`routes.memory_payload`, `infer=false`, provenance `imported` / `chat-export`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, Field

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import archive, exportparse
from . import importer as imp
from . import importjob as jobs
from .interview_routes import _check_model, model_name
from .routes import _person, annotate, memory_payload

log = logging.getLogger("brain-assist.onboarding.import")
router = APIRouter(prefix="/v1/onboarding/import")
JID = Path(pattern=r"^[0-9a-f]{16}$")
ICS_LIMIT = 5 * 1024 * 1024
MAX_WRITES = 600


class StartIn(BaseModel):
    max_calls: int = Field(default=0, ge=0, le=jobs.HARD_BUDGET["max_calls"])
    max_minutes: int = Field(default=0, ge=0, le=jobs.HARD_BUDGET["max_minutes"])


class CommitIn(BaseModel):
    decisions: Dict[str, str] = Field(default_factory=dict, max_length=jobs.MAX_CANDIDATES + 10)


def parse_export(path: str, source: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """The uploaded file -> (units for the model, direct candidates, stats). Blocking: run in a thread."""
    units: List[Dict[str, Any]] = []
    objs: List[Dict[str, Any]] = []
    stats = {"members": 0, "conversations": 0, "units": 0, "events": 0}
    def convert(item: Any) -> List[Dict[str, Any]]:
        if source == "claude":
            u = exportparse.claude_unit(item)
            return [u] if u else []
        return exportparse.chatgpt_units(item)
    for label, chunks in archive.members(path, source):
        stats["members"] += 1
        if label == "conversations":
            for item in archive.iter_json_array(chunks):
                stats["conversations"] += 1
                units.extend(convert(item))
        elif label == "gemini":
            for u in exportparse.gemini_units(archive.iter_json_array(chunks)):
                stats["conversations"] += 1
                units.append(u)
        elif label == "calendar":
            o = exportparse.ics_candidates(archive.read_text(chunks, ICS_LIMIT))
            stats["events"] += len(o["facts"])
            objs.append(o)
    if not stats["members"]:
        raise archive.ArchiveError("nothing_found")
    units = exportparse.dedupe_profiles(units)
    units.sort(key=lambda u: (u["kind"] != "profile", _neg_day(u["day"])))
    stats["units"] = len(units)
    if len(units) > jobs.MAX_UNITS:
        stats["truncated"] = len(units) - jobs.MAX_UNITS
        units = units[:jobs.MAX_UNITS]
    direct: List[Dict[str, Any]] = []
    if objs:
        merged = {"eri_import_version": imp.VERSION, "source": {"assistant": "other"},
                  "facts": [f for o in objs for f in o["facts"]][:imp.MAX_ITEMS["facts"]]}
        parsed = imp.parse_objects([merged], keys=imp.KEYS, allow_sensitive=False)
        for c in parsed.candidates:
            c["collides_with"], c["weak"] = None, True
            direct.append(c)
    return units, direct, stats


def _neg_day(day: str) -> str:
    """Newest first: invert the digits of YYYY-MM-DD (unknown sorts last)."""
    return "".join(chr(ord("9") - int(ch)) if ch.isdigit() else ch for ch in day) if day != "unknown" else "~"


async def _save_upload(request: Request, dest: str) -> int:
    n = 0
    with open(dest, "wb") as f:
        async for chunk in request.stream():
            n += len(chunk)
            if n > archive.MAX_UPLOAD_BYTES:
                raise ApiError(413, "import.too_large", "the file is over the upload limit: send conversations.json alone")
            f.write(chunk)
    return n


def _tmpdir() -> str:
    d = os.getenv("ONBOARDING_TMP") or tempfile.gettempdir()
    os.makedirs(d, exist_ok=True)
    return d


@router.post("/export")
async def upload(request: Request, source: str = Query(pattern=r"^(chatgpt|claude|takeout|ics)$"),
                 p: Principal = Depends(require_principal)):
    uid = _person(p)
    prev = jobs.latest(uid)
    if prev and prev["status"] in ("running",):
        raise ApiError(409, "import.already_running", "another import is running: pause or abort it first")
    fd, path = tempfile.mkstemp(prefix="eri-export-", dir=_tmpdir())
    os.close(fd)
    try:
        os.chmod(path, 0o600)
        size = await _save_upload(request, path)
        try:
            units, direct, stats = await asyncio.to_thread(parse_export, path, source)
        except archive.ArchiveError as e:
            raise ApiError(422, f"import.{e.code}", f"the export cannot be read ({e.code})") from e
    finally:
        try:
            os.unlink(path)                           # the raw export never outlives this request
        except OSError:
            pass
    if prev and prev["status"] in jobs.ACTIVE:
        jobs.abort(prev["id"], uid)                   # a new upload replaces an unfinished job (and its data)
    stats["bytes"] = size
    jid = jobs.new_job(uid, source, units, stats, direct)
    log.info("onboarding export parsed: %s", stats)  # counts only
    return jobs.view(jobs.get(jid, uid))


@router.get("/jobs")
async def latest(p: Principal = Depends(require_principal)):
    uid = _person(p)
    j = jobs.latest(uid)
    return {"job": jobs.view(j) if j else None, "model": model_name(), "limits": {
        "upload_bytes": archive.MAX_UPLOAD_BYTES, "units": jobs.MAX_UNITS, "default_budget": jobs.DEFAULT_BUDGET,
        "hard_budget": jobs.HARD_BUDGET}}


def _job(jid: str, uid: str) -> Dict[str, Any]:
    j = jobs.get(jid, uid)
    if not j:
        raise ApiError(404, "import.no_job", "no such import job")
    return j


@router.get("/jobs/{jid}")
async def job(jid: str = JID, p: Principal = Depends(require_principal)):
    return jobs.view(_job(jid, _person(p)))


@router.post("/jobs/{jid}/start")
async def start(req: StartIn, jid: str = JID, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _job(jid, uid)
    model = _check_model()                            # a paid API model would receive the person's chats
    j = jobs.start(jid, uid, model, jobs.clamp_budget({"max_calls": req.max_calls or None,
                                                       "max_minutes": req.max_minutes or None}))
    return jobs.view(j)


@router.post("/jobs/{jid}/pause")
async def pause(jid: str = JID, p: Principal = Depends(require_principal)):
    return jobs.view(jobs.pause(jid, _person(p)))


@router.post("/jobs/{jid}/abort")
async def abort(jid: str = JID, p: Principal = Depends(require_principal)):
    return jobs.view(jobs.abort(jid, _person(p)))


async def _annotated(jid: str, uid: str) -> imp.Parsed:
    parsed = imp.Parsed()
    parsed.candidates = jobs.candidates(jid)
    await annotate(parsed, uid)
    return parsed


@router.get("/jobs/{jid}/candidates")
async def list_candidates(jid: str = JID, p: Principal = Depends(require_principal)):
    uid = _person(p)
    j = _job(jid, uid)
    parsed = await _annotated(jid, uid)
    cands = sorted(parsed.candidates, key=lambda c: (c["weak"], c["kind"], int(c["id"][1:])))
    return {"job": jobs.view(j), "candidates": [imp.public(c) for c in cands],
            "duplicates": sum(1 for r in parsed.rejected if r["reason"] == "duplicate_in_brain"),
            "warnings": parsed.warnings}


@router.post("/jobs/{jid}/commit")
async def commit(req: CommitIn, jid: str = JID, p: Principal = Depends(require_principal)):
    uid = _person(p)
    j = _job(jid, uid)
    stored = {c["id"]: c for c in jobs.candidates(jid)}
    parsed = await _annotated(jid, uid)
    live = {c["id"]: c for c in parsed.candidates}
    out = {"saved": 0, "confirmed": 0, "for_review": 0, "discarded": 0, "undecided": 0, "duplicate": 0,
           "failed": 0, "unknown_ids": sum(1 for k in req.decisions if k not in stored)}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    writes, done_ids = [], []
    for cid in sorted(stored, key=lambda i: int(i[1:])):
        choice = req.decisions.get(cid)
        if choice in ("wrong", "old"):
            out["discarded"] += 1
            done_ids.append(cid)
            continue
        c = live.get(cid)
        d = imp.effective_decision(c, choice) if c else (choice if choice in imp.DECISIONS else None)
        if d is None:
            out["undecided"] += 1                     # stays in the job for later
        elif c is None:
            out["duplicate"] += 1                     # the brain holds it already
            done_ids.append(cid)
        else:
            writes.append((c, d))
    consecutive = 0
    for c, d in writes[:MAX_WRITES]:
        try:
            await brain._req("POST", brain._m("/v1/memories/"), timeout=60,
                             json=memory_payload(c, uid, d, j["source"], now, origin="chat-export"))
        except ApiError:
            out["failed"] += 1
            consecutive += 1
            if consecutive >= 5:
                break
            continue
        consecutive = 0
        out["saved"] += 1
        out["confirmed" if d == "right" else "for_review"] += 1
        done_ids.append(c["id"])
    jobs.drop_candidates(jid, done_ids)
    jobs._x("UPDATE jobs SET committed=committed+? WHERE id=?", (out["saved"], jid))
    left = jobs.candidates(jid)
    if not left and jobs.get(jid, uid)["status"] in ("done", "paused", "ready") and jobs.get(jid, uid)["units_done"] >= j["units_total"]:
        jobs.wipe(jid, "done")
    log.info("onboarding export commit: %s", out)     # counts only
    return {"ok": out["failed"] == 0, "report": out, "left": len(left)}
