# SPDX-License-Identifier: MPL-2.0
"""What the person does to the COPY of a mailbox (SPEC §941.3.5, §941.4): estimate, switch the mode (plan, then commit),
run the backfill, export, delete everything. Nothing here touches the provider mailbox except to READ it.

A mode switch is a plan then a commit: `plan()` says what would be deleted and whether a job would be created, and signs it
(5 minutes, bound to the person, the mailbox and the target mode); `commit()` applies exactly that plan or refuses.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import mailbox as _mailbox
import os
import re
import secrets
import contextlib
import shutil
import time
from email.utils import format_datetime
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import himalaya  # noqa: F401 - Box lives in service; kept for type parity
from . import backend as B
from . import backfill, crypto, jobs, settings as cfg, store as S
from . import service as V

log = logging.getLogger("brain-assist.mailclient.manage")
PLAN_TTL_S = 300
def _ttl() -> int:
    try:
        return max(60, min(24 * 3600, int(os.getenv("MAIL_EXPORT_TTL_S") or 3600)))
    except ValueError:
        return 3600


EXPORT_TTL_S = _ttl()          # a plaintext copy lives an hour at most, and is removed when it has been downloaded
_TMP_TTL_S = 600
_RUNS: Dict[tuple, "asyncio.Task[Any]"] = {}


class ManageError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.code, self.extra = status, code, extra


def inline_worker() -> bool:
    """The chat process runs jobs itself unless the operator runs a separate worker (`MAIL_WORKER=external`)."""
    return (os.getenv("MAIL_WORKER") or "inline").strip().lower() != "external"


def _store(box: V.Box) -> S.MailStore:
    if V.store_ready() is not None:
        raise ManageError(503, "mail.store_unavailable", "the mail store is not available")
    if not (box.supported or box.is_file) or box.kind != "personal":
        raise ManageError(409, "mail.unsupported", "a copy is kept only for your personal mailboxes connected in Settings")
    return V.store_for(box)


async def _quiesce(box: V.Box, st: S.MailStore) -> None:
    """Before the store is deleted or its mode dropped to live: stop the job (it ends at its next checkpoint), wait for the run
    that was serving it, and let a sync in flight finish. SQLite must never be closed under a thread that is using it."""
    jid = await asyncio.to_thread(jobs.live_job, st)
    if jid:
        try:
            await asyncio.to_thread(jobs.cancel, st, jid)
        except jobs.JobError:
            pass
    t = _RUNS.get((box.user, box.id))
    if t is not None and not t.done():
        try:
            await asyncio.wait_for(asyncio.shield(t), 30)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            pass
    sync_task = V._TASKS.get((box.user, box.id))
    if sync_task is not None and not sync_task.done():
        try:
            await asyncio.wait_for(asyncio.shield(sync_task), 30)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            pass


# ── estimate ────────────────────────────────────────────────────────────────

async def estimate(box: V.Box) -> Dict[str, Any]:
    st = await asyncio.to_thread(_store, box)
    est = await V.backend_for(box).estimate()
    folders = await V.backend_for(box).folders()
    rate = float(cfg.get(box.user, box.id)["limits"]["rate_per_s"])
    free = await asyncio.to_thread(lambda: shutil.disk_usage(st.dir).free)
    return {"messages": est.messages, "threads": est.threads, "bytes_est": est.bytes,
            "bytes_ci": [int(est.bytes * 0.7), int(est.bytes * 1.3)],       # an assumption until measured (SPEC §941.10)
            "per_container": [{"id": f.id, "name": f.name, "total": f.total} for f in folders if f.total],
            "free_bytes": free, "eta_s_at_default_rate": int(est.messages / rate) if rate > 0 else None, "rate_per_s": rate}


# ── mode switch ─────────────────────────────────────────────────────────────

def _sign(st: S.MailStore, doc: Dict[str, Any]) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
    return raw + "." + hmac.new(st.key, raw.encode(), hashlib.sha256).hexdigest()[:32]


def _open_token(st: S.MailStore, token: str) -> Optional[Dict[str, Any]]:
    try:
        raw, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(str(sig).encode(), hmac.new(st.key, raw.encode(), hashlib.sha256).hexdigest()[:32].encode()):
            return None
        d = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return d if isinstance(d, dict) and float(d.get("exp", 0)) > time.time() else None
    except (ValueError, TypeError):
        return None


async def plan(box: V.Box, target: str) -> Dict[str, Any]:
    if target not in cfg.MODES:
        raise ManageError(422, "mail.bad_mode", "unknown mode")
    cur = V.mode_of(box)[0]
    if target == cur:
        return {"changes": False, "mode": cur}
    st = await asyncio.to_thread(_store, box)
    n_msg = await asyncio.to_thread(lambda: st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0])
    totals = await asyncio.to_thread(st.blob_totals)
    usage = await asyncio.to_thread(st.usage)
    plan_doc: Dict[str, Any] = {"from": cur, "to": target, "delete_messages": 0, "delete_bytes": 0, "start_job": False, "estimate": None}
    if target == "live":
        plan_doc.update(delete_messages=n_msg, delete_bytes=sum(v for v in usage["bytes"].values()))
    elif cur == "full" and target == "index":
        plan_doc.update(delete_messages=0, delete_bytes=totals["bytes"], delete_blobs=totals["blobs"])
    elif target == "full":
        plan_doc["start_job"] = True
        try:
            plan_doc["estimate"] = await estimate(box)
        except B.MailError as e:
            raise ManageError(502, e.code, "the provider could not be asked for an estimate") from None
    token = _sign(st, {"u": box.user, "m": box.id, "t": target, "f": cur, "exp": time.time() + PLAN_TTL_S, "n": secrets.token_hex(4)})
    return {"changes": True, "plan": plan_doc, "confirm_token": token, "expires_in": PLAN_TTL_S}


async def commit(box: V.Box, target: str, token: str) -> Dict[str, Any]:
    st = await asyncio.to_thread(_store, box)
    d = _open_token(st, token or "")
    cur = V.mode_of(box)[0]
    if not d or d.get("u") != box.user or d.get("m") != box.id or d.get("t") != target or d.get("f") != cur:
        raise ManageError(409, "mail.confirm_invalid", "the confirmation does not match: ask for the plan again")
    out: Dict[str, Any] = {"mode": target, "job_id": None}
    if target == "live":
        log.info("AUDIT mailclient mode->live")
        await _quiesce(box, st)
        async with V.lock_for(box):
            await asyncio.to_thread(cfg.put, box.user, box.id, mode="live")       # first: a sync that starts now sees «live»
            await asyncio.to_thread(st.delete_all)                   # rows, index, blobs and the key (crypto-shredding)
            V._STORES.pop((box.user, box.id), None)
        return out
    if cur == "full" and target == "index":
        n, size = await asyncio.to_thread(st.drop_all_blobs)
        await asyncio.to_thread(st.audit, "mode.index", n)
        out["deleted_blobs"], out["freed_bytes"] = n, size
    await asyncio.to_thread(cfg.put, box.user, box.id, mode=target)
    if target == "full":
        est = None
        try:
            est = await estimate(box)
        except B.MailError:
            pass
        try:
            out["job_id"] = await asyncio.to_thread(jobs.create, st, mode="full", limits=cfg.get(box.user, box.id)["limits"], estimate=est)
        except jobs.JobError as e:
            if e.code != "mail.job_exists":
                raise
            out["job_id"] = e.extra.get("job_id")                    # a mode change NEVER starts the download: it waits for Start
    return out


# ── jobs ────────────────────────────────────────────────────────────────────

async def create_job(box: V.Box, *, since: Optional[str], rate_per_s: Optional[int], max_bytes: Optional[int], start: bool) -> Dict[str, Any]:
    st = await asyncio.to_thread(_store, box)
    mode = V.mode_of(box)[0]
    if mode not in ("index", "full"):
        raise ManageError(409, "mail.job_mode", "switch this mailbox to index or full first")
    limits = dict(cfg.get(box.user, box.id)["limits"], **cfg.clean_limits({"since": since, "rate_per_s": rate_per_s, "max_bytes": max_bytes}))
    est = None
    try:
        est = await estimate(box)
    except B.MailError:
        pass
    try:
        jid = await asyncio.to_thread(jobs.create, st, mode=mode, limits=limits, estimate=est, start=start)
    except jobs.JobError as e:
        raise ManageError(409, e.code, str(e), **e.extra) from None
    await asyncio.to_thread(lambda: jobs.progress(st, jid, window=box.window_days))
    if start:
        launch(box, jid)
    return {"job_id": jid, "estimate": est}


def launch(box: V.Box, jid: str) -> None:
    """Run the job in this process (`MAIL_WORKER` unset). With an external worker the table is the only hand-off."""
    if not inline_worker():
        return
    key = (box.user, box.id)
    t = _RUNS.get(key)
    if t is not None and not t.done():
        return
    _RUNS[key] = asyncio.get_running_loop().create_task(run_job(box, jid))


async def run_job(box: V.Box, jid: str, **kw: Any) -> str:
    st = await asyncio.to_thread(V.store_for, box)
    runner = backfill.Runner(st, V.backend_for(box), jid, verdict=lambda e: V.verdict_of(e, box), **kw)
    return await runner.run()


async def job_action(box: V.Box, jid: str, action: str, *, purge: bool = False, limits: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = await asyncio.to_thread(_store, box)
    try:
        if action == "start":
            await asyncio.to_thread(jobs.start, st, jid)
            launch(box, jid)
        elif action == "pause":
            await asyncio.to_thread(jobs.pause, st, jid)
        elif action == "resume":
            await asyncio.to_thread(jobs.resume, st, jid)
            launch(box, jid)
        elif action == "cancel":
            await asyncio.to_thread(jobs.cancel, st, jid, purge=purge)
        elif action == "retry":
            await asyncio.to_thread(jobs.retry_failed, st, jid)
            launch(box, jid)
        elif action == "patch":
            await asyncio.to_thread(jobs.patch, st, jid, cfg.clean_limits(limits or {}))
        return await asyncio.to_thread(jobs.view, st, jid)
    except jobs.JobError as e:
        raise ManageError(404 if e.code == "mail.job_not_found" else 409, e.code, str(e)) from None


# Gmail API quota units per call (Google's quota page of 2026-12-22: messages.list 5, messages.get 20 as the roadmap read it,
# messages.get with full/raw 60). Kept as constants here, in ONE place, so the estimate follows the page when it changes.
UNITS_LIST_PAGE, UNITS_GET_METADATA, UNITS_GET_RAW, UNITS_PER_MIN_PER_USER = 5, 20, 60, 6000


def units_spent(done: int, skipped: int, full: bool, page: int = backfill.PAGE) -> int:
    """Estimated Gmail API units a backfill has used: one listing per page plus one read per message listed; a full copy
    also reads the raw message of each stored one. An ESTIMATE from counters, not a measurement of Google's meter."""
    listed = done + skipped
    return (listed + page - 1) // page * UNITS_LIST_PAGE + listed * UNITS_GET_METADATA + (done * UNITS_GET_RAW if full else 0)


async def archive_view(box: V.Box) -> Dict[str, Any]:
    """Where the stored copy of a mailbox stands: counts and dates only (never a subject or an address), search coverage,
    the last backfill's progress, the pace in Gmail quota units, and whether the search index is in step with the rows."""
    st = await asyncio.to_thread(_store, box)
    a = await asyncio.to_thread(st.archive_status)
    cov = await asyncio.to_thread(V.coverage_of, st)
    job = await asyncio.to_thread(jobs.latest, st)
    out: Dict[str, Any] = {"mode": V.mode_of(box)[0], "archive": a, "coverage": cov, "job": None, "search": {"index": a["fts_rows"] is not None,
                           "in_step": a["fts_missing"] == 0 if a["fts_missing"] is not None else None}}
    if job:
        full = job["mode"] == "full"
        pct = int(100 * (job["done"] + job["skipped"]) / job["total_est"]) if job["total_est"] else None
        u = units_spent(job["done"], job["skipped"], full) if box.provider == "gmail_api" else None
        out["job"] = {"id": job["id"], "state": job["state"], "reason": job["reason"], "phase": job["phase"], "mode": job["mode"],
                      "done": job["done"], "skipped": job["skipped"], "failed": job["failed"], "total_est": job["total_est"], "percent": pct,
                      "rate_per_s": job["rate_per_s"], "eta_s": job["eta_s"], "throttle": job["throttle"], "updated_at": job["updated_at"],
                      "units_spent_est": u, "units_per_min_at_rate": int(job["rate_per_s"] * 60 * (UNITS_GET_RAW if full else UNITS_GET_METADATA))
                      if box.provider == "gmail_api" and job["rate_per_s"] else None,
                      "units_per_min_limit": UNITS_PER_MIN_PER_USER if box.provider == "gmail_api" else None}
    return out


async def job_view(box: V.Box, jid: str) -> Dict[str, Any]:
    st = await asyncio.to_thread(_store, box)
    try:
        return await asyncio.to_thread(jobs.view, st, jid)
    except jobs.JobError as e:
        raise ManageError(404, e.code, str(e)) from None


# ── export ──────────────────────────────────────────────────────────────────

def _mbox_from(raw: bytes, when: str) -> bytes:
    """One message in mbox form: a `From ` line, and `>From ` quoting inside the body (mboxrd)."""
    body = re.sub(rb"(?m)^(>*From )", rb">\1", raw.replace(b"\r\n", b"\n"))
    if not body.endswith(b"\n"):
        body += b"\n"
    return b"From MAILER-DAEMON " + when.encode() + b"\n" + body + b"\n"


def _export_sync(st: S.MailStore, fmt: str) -> Dict[str, Any]:
    d = os.path.join(st.dir, "exports")
    os.makedirs(d, mode=0o700, exist_ok=True)
    sweep_exports(d)
    need = sum(os.path.getsize(os.path.join(b, f)) for b, _ds, fs in os.walk(st.dir) for f in fs if os.path.isfile(os.path.join(b, f)))
    if shutil.disk_usage(d).free - need < S._min_free_gb() * 1024 ** 3:
        raise ManageError(507, "mail.export_no_space", "there is not enough free space on the server for this export")
    eid = "x" + secrets.token_hex(8)
    ext = "mbox" if fmt == "mbox" else "ndjson"
    path = os.path.join(d, f"{eid}.{ext}")
    tmp = path + ".tmp"
    n = 0
    mids = [r["mid"] for r in st.meta.execute("SELECT mid FROM message ORDER BY date, row")]
    try:
        _write_export(st, fmt, mids, tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)                                          # a crash must not leave a readable half copy
        raise
    st.audit("export." + fmt, len(mids))
    return {"export_id": eid, "format": fmt, "messages": len(mids), "expires_in": EXPORT_TTL_S}


def _write_export(st: S.MailStore, fmt: str, mids: List[str], tmp: str, path: str) -> int:
    n = 0
    with open(tmp, "wb") as fh:
        for mid in mids:
            if fmt == "mbox":
                raw = st.get_blob(mid)
                if raw is None:
                    continue
                it = st.get(mid) or {}
                when = format_datetime(datetime.fromisoformat(it["date"]) if it.get("date") else datetime.now(timezone.utc))
                fh.write(_mbox_from(raw, when))
            else:
                it = st.get(mid)
                if it:
                    fh.write((json.dumps(it, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
            n += 1
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return n


def sweep_exports(d: str) -> int:
    """Remove the expired exports and the left-over `.tmp` of a crash in one `exports` directory. Returns how many."""
    n, now = 0, time.time()
    try:
        names = os.listdir(d)
    except OSError:
        return 0
    for f in names:
        p = os.path.join(d, f)
        ttl = _TMP_TTL_S if f.endswith(".tmp") else EXPORT_TTL_S
        try:
            if now - os.path.getmtime(p) > ttl:
                os.remove(p)
                n += 1
        except OSError:
            continue
    return n


def sweep_all_exports() -> int:
    """Every mailbox's `exports` directory under the store root (run by the worker loop: an export nobody downloaded does not wait
    for the next export of that mailbox)."""
    root = S.store_dir()
    n = 0
    if not root or not os.path.isdir(root):
        return 0
    for base, dirs, _files in os.walk(root):
        if base[len(root):].count(os.sep) > 3:
            dirs[:] = []
            continue
        if "exports" in dirs:
            n += sweep_exports(os.path.join(base, "exports"))
            dirs.remove("exports")
    return n


def drop_export(path: str) -> None:
    """After the download has been sent the plaintext copy is deleted: another copy is another export."""
    with contextlib.suppress(OSError):
        os.remove(path)


async def export(box: V.Box, fmt: str) -> Dict[str, Any]:
    st = await asyncio.to_thread(_store, box)
    mode = V.mode_of(box)[0]
    if fmt not in ("mbox", "ndjson"):
        raise ManageError(422, "mail.bad_format", "format is mbox or ndjson")
    if fmt == "mbox" and mode != "full":
        raise ManageError(409, "mail.export_needs_full", "a full copy is needed for mbox: the index keeps no message text (use ndjson)")
    return await asyncio.to_thread(_export_sync, st, fmt)


def export_path(box: V.Box, eid: str) -> Optional[str]:
    if not re.fullmatch(r"x[0-9a-f]{16}", eid or ""):
        return None
    st = V.store_for(box)
    d = os.path.join(st.dir, "exports")
    for ext in ("mbox", "ndjson"):
        p = os.path.join(d, f"{eid}.{ext}")
        if os.path.isfile(p):
            if time.time() - os.path.getmtime(p) <= EXPORT_TTL_S:
                return p
            drop_export(p)
    return None


# ── delete everything of one mailbox ────────────────────────────────────────

async def delete_data(box: V.Box, confirm: str) -> Dict[str, Any]:
    if (confirm or "").strip() != box.label:
        raise ManageError(422, "mail.confirm_label", "type the mailbox's name to confirm")
    st = await asyncio.to_thread(_store, box)
    n = await asyncio.to_thread(lambda: st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0])
    log.info("AUDIT mailclient delete_all messages=%d", n)          # the store (and its audit table) goes with it: the log keeps the fact
    await _quiesce(box, st)
    async with V.lock_for(box):
        await asyncio.to_thread(cfg.put, box.user, box.id, mode="live")
        await asyncio.to_thread(st.delete_all)
        V._STORES.pop((box.user, box.id), None)
    return {"deleted_messages": n, "mode": "live"}
