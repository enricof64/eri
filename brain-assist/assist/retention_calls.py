# SPDX-License-Identifier: MPL-2.0
"""Tiered retention (SPEC §822), the `calls` class and the nightly job.

Raw: the call's audio file and its transcript (`/data/raw`), and the verbatim text of an after-call note. Kept forever: the summary, the Monica activity,
the diary entry and the facts made from the call. A call is DISTILLED when its summary exists (or when there
was nothing to distil: the contact is excluded, or the recording was empty). An old call that is not distilled
is reported and, if it failed, put back in the queue; its audio and transcript are never touched.

The job reads everybody's days from eri-brain-api (one place for the settings), runs this class here and asks
eri-brain-api to run the classes it owns. `live` needs RETENTION_MODE=live on BOTH containers.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List

from brain_core import retention as R

from . import brain, calls

log = logging.getLogger("brain-assist.retention")


class Calls(R.ClassAdapter):
    cls = "calls"

    def users(self) -> List[str]:
        return [r["user_id"] for r in calls._exec("SELECT DISTINCT user_id FROM calls")]

    def candidates(self, user: str, before: float, limit: int) -> List[R.Candidate]:
        rows = calls._exec(
            "SELECT id, created, status, summary, COALESCE(keep,0) AS keep FROM calls WHERE user_id=? AND created < ? "
            "AND (audio_path IS NOT NULL OR (COALESCE(transcript_chars,0) > 0 AND transcript_purged_at IS NULL) "
            "OR COALESCE(note_text,'') <> '') "
            "ORDER BY created LIMIT ?", (user, before, limit))
        out = []
        for r in rows:
            done = (bool(r["summary"]) and r["status"] in ("done", "undone")) or r["status"] in ("empty", "excluded")
            out.append(R.Candidate(r["id"], float(r["created"]), done, bool(r["keep"])))
        return out

    def layers(self, user: str) -> List[tuple]:
        def audio(cid: str) -> int:
            r = calls.get(cid) or {}
            had = bool(r.get("audio_path"))
            if had:
                calls._delete_audio(r)
                if (calls.get(cid) or {}).get("audio_path"):
                    raise RuntimeError("audio not removed")        # keep the transcript until the file is really gone
            return 1 if had else 0

        def transcript(cid: str) -> int:
            n = calls.drop_transcript(cid)
            calls._exec("UPDATE calls SET transcript_chars=0, transcript_purged_at=? WHERE id=?", (_now(), cid))
            return n
        def note_text(cid: str) -> int:
            # the owner's typed or dictated after-call note: verbatim text, same window as the transcript, and only
            # once the summary exists (the candidate gate); the summary and the facts stay
            had = bool(calls._exec("SELECT 1 FROM calls WHERE id=? AND COALESCE(note_text,'') <> ''", (cid,)))
            if had:
                calls._exec("UPDATE calls SET note_text=NULL WHERE id=?", (cid,))
            return 1 if had else 0
        return [("audio_file", audio), ("transcript", transcript), ("note_text", note_text)]

    def retry_distill(self, user: str, cand: R.Candidate) -> bool:
        # a failed call goes back in the queue; the worker produces the summary, the next night purges
        calls._exec("UPDATE calls SET status='queued', attempts=0, not_before=0, error=NULL "
                    "WHERE id=? AND status='failed' AND audio_path IS NOT NULL", (cand.ref,))
        return False


class Feedback(R.ClassAdapter):
    """The words of a «Non va» report: the question and answer copied into `trace`, and the note. Distilled once
    the diagnosis exists (a verdict) or it ended for good (`failed`); then only the verdict and the ticket stay."""
    cls = "feedback"

    def users(self) -> List[str]:
        from .feedback import store
        return store.people()

    def candidates(self, user: str, before: float, limit: int) -> List[R.Candidate]:
        from .feedback import store
        return [R.Candidate(r["id"], float(r["created"]), bool(r.get("verdict")) or r["status"] in ("done", "failed"))
                for r in store.old_with_text(user, before, limit)]

    def layers(self, user: str) -> List[tuple]:
        from .feedback import store
        return [("trace", store.purge_text)]


def _now() -> float:
    import time
    return time.time()


ADAPTER = Calls()
ADAPTERS = (ADAPTER, Feedback())


async def _prefs() -> Dict[str, Any]:
    return await brain._req("GET", brain._m("/v1/internal/retention/prefs"), timeout=20)


def _legacy() -> Dict[str, Any]:
    return {}


async def preview_for(user_id: str) -> Dict[str, Any]:
    d = await _prefs()
    prefs = d.get("prefs") or {}
    return {"days": R.days_for(prefs.get(user_id), "calls"),
            "preview": R.preview_class(ADAPTER, prefs, only_user=user_id)}


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """`run-job.sh retention` from the host cron (nightly). Content-free outcome."""
    mine = "dry_run" if params.get("dry_run") else R.mode()
    try:
        d = await _prefs()
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "delivered": 0, "detail": f"prefs unavailable ({type(e).__name__})"}
    mode_ = R.effective_mode(mine, d.get("mode") or "dry_run")
    limit = int(params.get("limit") or 200)
    orphans = 0
    if mode_ == "live":
        try:
            orphans = calls.sweep_orphan_transcripts()     # a transcript whose call is gone has no owner to expire it
        except Exception as e:  # noqa: BLE001
            log.warning("retention: orphan transcript sweep failed (%s)", type(e).__name__)
    reports: List[Dict[str, Any]] = []
    for ad in ADAPTERS:
        try:
            reports.append(R.run_class(ad, d.get("prefs") or {}, mode_, limit=limit).as_dict())
        except Exception as e:  # noqa: BLE001
            log.warning("retention: %s class failed (%s)", ad.cls, type(e).__name__)
            reports.append({"class": ad.cls, "mode": mode_, "error": type(e).__name__})
    try:
        remote = await brain._req("POST", brain._m("/v1/internal/retention/run"), json={"mode": mode_, "limit": limit},
                                  timeout=600)
        reports += remote.get("classes") or []
    except Exception as e:  # noqa: BLE001
        reports.append({"class": "eri-brain-api", "mode": mode_, "error": type(e).__name__})
    undist = sum(int(r.get("undistilled") or 0) for r in reports)
    errs = [r["class"] for r in reports if r.get("error") or r.get("failed")]
    detail = (f"mode={mode_} " + " ".join(f"{r['class']}:{r.get('purged', 0)}/{r.get('eligible', 0)}" for r in reports)
              + (f" ORPHAN_TRANSCRIPTS={orphans}" if orphans else "") + (f" UNDISTILLED={undist}" if undist else "") + (f" FAILED={','.join(errs)}" if errs else ""))
    log.info("retention-report %s", detail)
    return {"status": "error" if errs else "ok", "delivered": 0, "detail": detail, "classes": reports}
