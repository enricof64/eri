# SPDX-License-Identifier: MPL-2.0
"""Tiered retention, eri-brain-api side (SPEC §822): per-person settings + the classes whose data lives in Postgres.

Routes
  GET  /v1/retention?preview=1     the caller's days per class (+ counts of what a purge would delete)
  PUT  /v1/retention               {"class": "...", "days": N}   0 = keep forever
  PUT  /v1/retention/keep          {"id": "<diary entry id>", "keep": bool}   pin one entry against expiry
  GET  /v1/internal/retention/prefs      service only: everyone's days (brain-assist reads them for its own class)
  POST /v1/internal/retention/run        service only: the nightly purge of the classes stored here

Settings live in `brain_settings` row `retention:<user_id>` = {"days": {class: n}}. The engine, the policy and
the safety rules are `brain_core.retention`; this file holds only the SQL of each class.
Classes here: journal_audio (verbatim voice-diary transcript), capture (raw coding-session events), sms.
The `calls` class is brain-assist's; its settings are stored here too so a person has ONE place.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from brain_core import retention as R
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .identity import any_actor, norm_user, require_service, require_writable_user
from .store import get_pg_conn, memory

router = APIRouter()
log = logging.getLogger("brain.retention")

KEY = "retention:"


# ── settings ─────────────────────────────────────────────────────────────────

def _doc(v: Any) -> Dict[str, Any]:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}


def load_prefs(user: Optional[str] = None) -> Dict[str, Dict[str, int]]:
    """{user: {class: days}} for one person or for everyone who ever chose. Unknown classes are dropped."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if user:
                cur.execute("SELECT key, value FROM brain_settings WHERE key=%s", (KEY + user,))
            else:
                cur.execute("SELECT key, value FROM brain_settings WHERE key LIKE %s", (KEY + "%",))
            rows = cur.fetchall()
    finally:
        conn.close()
    out: Dict[str, Dict[str, int]] = {}
    for key, value in rows:
        days = _doc(value).get("days")
        days = days if isinstance(days, dict) else {}
        out[str(key)[len(KEY):]] = {c: R.clamp_days(v, R.CLASSES[c].default_days) for c, v in days.items() if c in R.CLASSES}
    return out


def save_pref(user: str, cls: str, days: int) -> None:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO brain_settings(key,value) VALUES(%s, jsonb_build_object('days', jsonb_build_object(%s, %s::int))) "
                "ON CONFLICT(key) DO UPDATE SET value = jsonb_set(COALESCE(brain_settings.value,'{}'::jsonb), '{days}', "
                "COALESCE(brain_settings.value->'days','{}'::jsonb) || jsonb_build_object(%s, %s::int)), updated_at=now()",
                (KEY + user, cls, days, cls, days))
        conn.commit()
    finally:
        conn.close()


def _legacy_sms_days() -> Optional[int]:
    try:
        return int(os.getenv("PHONE_SMS_RETENTION_DAYS", "0") or 0)
    except ValueError:
        return None


# ── adapters ─────────────────────────────────────────────────────────────────

def _q(sql: str, args: tuple = ()) -> List[tuple]:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall() if sql.lstrip()[:6].upper() == "SELECT" else []
    finally:
        conn.close()


def _x(sql: str, args: tuple = ()) -> int:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.rowcount or 0
    finally:
        conn.close()


_DIARY = ("payload->>'type' = 'journal' AND payload->'tags' @> '[\"audio-diary\"]'::jsonb "
          "AND payload->>'transcript_purged_at' IS NULL")


class JournalAudio(R.ClassAdapter):
    """The verbatim text of a spoken diary entry (`data` + `raw_transcript`). Kept forever: the analysis
    (summary, mood, themes, people) and the facts distilled into memories. The entry itself stays, its text
    becomes the summary; its embedding is recomputed from that text; its graph-cache row is dropped so the
    entities that only the raw words produced disappear at the next graph refresh."""
    cls = "journal_audio"

    def users(self):
        return [r[0] for r in _q(f"SELECT DISTINCT payload->>'user_id' FROM mem0_memories WHERE {_DIARY}") if r[0]]

    def candidates(self, user, before, limit):
        rows = _q(f"""SELECT id::text, extract(epoch from (payload->>'created_at')::timestamptz),
                             COALESCE(payload->'analysis'->>'summary','') <> '', COALESCE(payload->>'keep','') = 'true'
                      FROM mem0_memories WHERE {_DIARY} AND payload->>'user_id' = %s
                        AND (payload->>'created_at')::timestamptz < to_timestamp(%s)
                      ORDER BY (payload->>'created_at')::timestamptz LIMIT %s""", (user, before, limit))
        return [R.Candidate(i, float(c), bool(d), bool(k)) for i, c, d, k in rows]

    def layers(self, user):
        def graph_cache(mid):
            return _x("DELETE FROM mem_graph_cache WHERE memory_id = %s", (mid,))

        def memory_text(mid):
            rows = _q("SELECT payload->>'date', payload->'analysis'->>'summary' FROM mem0_memories WHERE id = %s::uuid", (mid,))
            if not rows or not (rows[0][1] or "").strip():
                raise RuntimeError("no analysis")        # the gate was re-checked at the last moment: do not purge
            day, summary = rows[0]
            text = f"[{day}] {summary.strip()}"
            # NOT memory.update(): mem0 rebuilds the payload from `data` alone and would drop type/tags/analysis/date.
            # One statement replaces the vector, the text and its hash and removes the raw words, all or nothing.
            from . import memory_sql      # mem0's embedder call (model, dimensions), without loading mem0
            emb = memory_sql.embed(text) if memory_sql.enabled() else memory.embedding_model.embed(text)
            vec = "[" + ",".join(repr(float(x)) for x in emb) + "]"
            return _x("UPDATE mem0_memories SET vector = %s::vector, payload = (payload - 'raw_transcript') || "
                      "jsonb_build_object('data', %s::text, 'hash', %s::text, 'transcript_purged_at', %s::text) "
                      "WHERE id = %s::uuid",
                      (vec, text, hashlib.md5(text.encode("utf-8")).hexdigest(),
                       time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), mid))
        return [("graph_cache", graph_cache), ("memory_text", memory_text)]

    def retry_distill(self, user, cand):
        from . import journal
        rows = _q("SELECT payload->>'data', payload->>'date' FROM mem0_memories WHERE id = %s::uuid", (cand.ref,))
        if not rows or not rows[0][0]:
            return False
        analysis = journal._diary_analyze(rows[0][0])
        if not (analysis or {}).get("summary"):
            return False
        keep = {k: analysis.get(k) for k in ("summary", "mood", "themes", "people") if analysis.get(k)}
        _x("UPDATE mem0_memories SET payload = payload || jsonb_build_object('analysis', %s::jsonb) WHERE id = %s::uuid",
           (json.dumps(keep), cand.ref))
        journal.store_diary_facts(user, rows[0][1] or "", cand.ref, analysis.get("facts") or [])
        return True


class Capture(R.ClassAdapter):
    """Raw events of a coding session (`capture_events`). Kept forever: the session summary and the lessons."""
    cls = "capture"

    def users(self):
        return [r[0] for r in _q("SELECT DISTINCT user_id FROM capture_events")]

    def candidates(self, user, before, limit):
        rows = _q("""SELECT session_id, extract(epoch from last_event_at), summarized_at IS NOT NULL
                     FROM capture_sessions s WHERE user_id = %s AND last_event_at < to_timestamp(%s)
                       AND EXISTS (SELECT 1 FROM capture_events e WHERE e.user_id = s.user_id AND e.session_id = s.session_id)
                     ORDER BY last_event_at LIMIT %s""", (user, before, limit))
        return [R.Candidate(sid, float(c), bool(d)) for sid, c, d in rows]

    def layers(self, user):
        def events(sid):
            n = _x("DELETE FROM capture_events WHERE user_id = %s AND session_id = %s", (user, sid))
            _x("UPDATE capture_sessions SET byte_count = 0, event_count = 0 WHERE user_id = %s AND session_id = %s", (user, sid))
            return n
        return [("capture_events", events)]

    def retry_distill(self, user, cand):
        from . import capture
        rows = _q("SELECT project, client FROM capture_sessions WHERE user_id = %s AND session_id = %s", (user, cand.ref))
        if not rows:
            return False
        evs = capture._load_events(user, cand.ref)
        if not evs:
            return False
        capture.finish_session(user, cand.ref, rows[0][0], rows[0][1], capture.summarise(evs, rows[0][0]))
        return True


class Sms(R.ClassAdapter):
    """Server copy of the phone's SMS. Nothing to distil (the phone keeps the originals): only expires by choice."""
    cls = "sms"

    def users(self):
        return [r[0] for r in _q("SELECT DISTINCT user_id FROM brain_phone_sms")]

    def candidates(self, user, before, limit):
        rows = _q("SELECT msg_id, ts_ms FROM brain_phone_sms WHERE user_id = %s AND ts_ms < %s ORDER BY ts_ms LIMIT %s",
                  (user, int(before * 1000), limit))
        return [R.Candidate(m, ts / 1000.0, True) for m, ts in rows]

    def layers(self, user):
        return [("sms_rows", lambda mid: _x("DELETE FROM brain_phone_sms WHERE user_id = %s AND msg_id = %s", (user, mid)))]


class Supersession(R.ClassAdapter):
    """The journal entries tagged `supersession` (old values of facts that were replaced). Whole rows go: they hold
    nothing else, and their graph-cache rows with them."""
    cls = "supersession"
    _WHERE = "payload->>'type' = 'journal' AND payload->'tags' @> '[\"supersession\"]'::jsonb"

    def users(self):
        return [r[0] for r in _q(f"SELECT DISTINCT payload->>'user_id' FROM mem0_memories WHERE {self._WHERE}") if r[0]]

    def candidates(self, user, before, limit):
        rows = _q(f"""SELECT id::text, extract(epoch from (payload->>'created_at')::timestamptz),
                             COALESCE(payload->>'keep','') = 'true'
                      FROM mem0_memories WHERE {self._WHERE} AND payload->>'user_id' = %s
                        AND (payload->>'created_at')::timestamptz < to_timestamp(%s)
                      ORDER BY (payload->>'created_at')::timestamptz LIMIT %s""", (user, before, limit))
        return [R.Candidate(i, float(c), True, bool(k)) for i, c, k in rows]

    def layers(self, user):
        return [("graph_cache", lambda mid: _x("DELETE FROM mem_graph_cache WHERE memory_id = %s", (mid,))),
                ("trail_row", lambda mid: _x("DELETE FROM mem0_memories WHERE id = %s::uuid", (mid,)))]


ADAPTERS: Dict[str, R.ClassAdapter] = {a.cls: a for a in (JournalAudio(), Capture(), Sms(), Supersession())}


def _legacy(cls: str) -> Optional[int]:
    return _legacy_sms_days() if cls == "sms" else None


def run_all(mode_: str, limit: int = 200, now: Optional[float] = None) -> List[Dict[str, Any]]:
    prefs = load_prefs()
    out = []
    for cls, ad in ADAPTERS.items():
        try:
            out.append(R.run_class(ad, prefs, mode_, now=now, limit=limit, legacy=_legacy(cls)).as_dict())
        except Exception as e:  # noqa: BLE001 — a missing table (capture not migrated) must not stop the other classes
            log.warning("retention: class %s skipped (%s)", cls, type(e).__name__)
            out.append({"class": cls, "mode": mode_, "error": type(e).__name__})
    try:                      # contacts moved to the trash more than N days ago (PIM_TRASH_PURGE, off by default)
        from . import person_forget
        out.append(person_forget.purge_deleted_contacts(mode_, limit))
    except Exception as e:  # noqa: BLE001 - never stops the nightly run
        log.warning("retention: deleted contacts skipped (%s)", type(e).__name__)
        out.append({"class": "deleted_contacts", "mode": mode_, "error": type(e).__name__})
    return out


# ── routes ───────────────────────────────────────────────────────────────────

class PrefIn(BaseModel):
    cls: str = Field(alias="class", min_length=1, max_length=40)
    days: int = Field(ge=0, le=R.MAX_DAYS)
    user_id: str = ""


class KeepIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    keep: bool = True


@router.get("/v1/retention")
def get_retention(user_id: str = "", preview: bool = False, act=Depends(any_actor)):
    user = norm_user(user_id)
    prefs = load_prefs(user).get(user, {})
    classes = []
    for spec in R.CLASSES.values():
        row = {"id": spec.id, "service": spec.service, "days": R.days_for(prefs, spec.id, _legacy(spec.id)),
               "default_days": spec.default_days, "custom": spec.id in prefs, "distillation": spec.distillation}
        ad = ADAPTERS.get(spec.id)
        if preview and ad:
            try:
                row["preview"] = R.preview_class(ad, {user: prefs}, only_user=user, legacy=_legacy(spec.id))
            except Exception as e:  # noqa: BLE001
                row["preview_error"] = type(e).__name__
        classes.append(row)
    return {"user_id": user, "mode": R.mode(), "default_days": R.DEFAULT_DAYS, "max_days": R.MAX_DAYS, "classes": classes}


@router.put("/v1/retention")
def put_retention(req: PrefIn, act=Depends(any_actor)):
    if req.cls not in R.CLASSES:
        raise HTTPException(422, "unknown class")
    user = require_writable_user(req.user_id)
    save_pref(user, req.cls, R.clamp_days(req.days))
    return {"user_id": user, "class": req.cls, "days": R.clamp_days(req.days)}


@router.put("/v1/retention/keep")
def put_keep(req: KeepIn, user_id: str = "", act=Depends(any_actor)):
    user = require_writable_user(user_id)
    try:
        n = _x("UPDATE mem0_memories SET payload = CASE WHEN %s THEN payload || '{\"keep\": \"true\"}'::jsonb "
               "ELSE payload - 'keep' END WHERE id = %s::uuid AND payload->>'user_id' = %s AND payload->>'type' = 'journal'",
               (req.keep, req.id, user))
    except Exception:  # noqa: BLE001 — a malformed id
        raise HTTPException(404, "not found")
    if not n:
        raise HTTPException(404, "not found")
    return {"id": req.id, "keep": req.keep}


class RunIn(BaseModel):
    mode: str = "dry_run"
    limit: int = Field(default=200, ge=1, le=2000)


@router.get("/v1/internal/retention/prefs")
def internal_prefs(act=Depends(require_service)):
    return {"mode": R.mode(), "prefs": load_prefs(), "legacy": {"sms": _legacy_sms_days()}}


@router.post("/v1/internal/retention/run")
def internal_run(req: RunIn, act=Depends(require_service)):
    """`live` needs BOTH sides to say live: the caller's request and this container's own RETENTION_MODE."""
    mode_ = R.effective_mode(req.mode, R.mode())
    return {"mode": mode_, "classes": run_all(mode_, req.limit)}
