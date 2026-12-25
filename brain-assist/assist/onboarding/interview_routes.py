# SPDX-License-Identifier: MPL-2.0
"""The interview, the routes an app or the dashboard calls (SPEC §233).

  GET  /v1/onboarding/interview           where it stands (no side effect)
  POST /v1/onboarding/interview/start     {lang, mode, restart} start or RESUME; opening + the question to ask
  POST /v1/onboarding/interview/answer    {answer | choices | skip} one turn; the next question or a read-back
  POST /v1/onboarding/interview/confirm   {decisions, edits} the read-back: only what the person marks is written
  POST /v1/onboarding/interview/pause     stop and come back later (nothing pending is lost)
  POST /v1/onboarding/interview/finish    stop now: the pending block is read back, then done
  POST /v1/onboarding/interview/reset     throw the working state away (memories already written stay)

Voice: the client sends the transcribed text and `mode: voice`; the reply carries `spoken` text (read-back
sentence by sentence, names spelled). No new transport.

Same door as the import: the model's output is validated by `importer`, dedup and key collisions by
`routes.annotate`, the write is eri-brain-api's `infer=false` path. Provenance is `stated` (what the person
said) or `derived` (an inference, which waits in «Da rivedere»); a `fact_key` never supersedes by itself.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import brain, llm, memory_end
from ..auth import Principal, require_principal
from ..config import settings
from ..errors import ApiError
from . import importer as imp
from . import interview as iv
from . import interview_bank as bank
from . import store
from .routes import _person, annotate, memory_payload

log = logging.getLogger("brain-assist.onboarding.interview")
router = APIRouter(prefix="/v1/onboarding/interview")
KIND = "interview"
_locks: Dict[str, asyncio.Lock] = {}
_tasks: set = set()


def model_name() -> str:
    return os.getenv("ONBOARDING_MODEL", "").strip() or settings().batch_model


def _lock(uid: str) -> asyncio.Lock:
    return _locks.setdefault(uid, asyncio.Lock())


class StartIn(BaseModel):
    lang: str = Field(default="en", pattern=r"^(en|it)$")
    mode: str = Field(default="text", pattern=r"^(text|voice)$")
    restart: bool = False


class AnswerIn(BaseModel):
    answer: str = Field(default="", max_length=6000)
    skip: bool = False
    choices: Dict[str, str] = Field(default_factory=dict, max_length=6)
    seq: Optional[int] = Field(default=None, ge=0, le=10_000)


class ConfirmIn(BaseModel):
    decisions: Dict[str, str] = Field(default_factory=dict, max_length=60)
    edits: Dict[str, str] = Field(default_factory=dict, max_length=60)
    seq: Optional[int] = Field(default=None, ge=0, le=10_000)


# ── helpers ─────────────────────────────────────────────────────────────────

async def _state(uid: str) -> Optional[Dict[str, Any]]:
    s = await store.get(uid, KIND)
    return s if s and s.get("version") == bank.VERSION else None


async def _save(uid: str, state: Dict[str, Any]) -> None:
    """One write: the working state AND the summary every client reads (`brain_settings`)."""
    state["last"] = time.time()
    state["seq"] += 1
    if state["status"] == "done":                      # nothing left to hold but the outcome
        state["pending"], state["history"], state["current"] = [], [], None
    await store.put(uid, KIND, state, state["status"], iv.summary(state))


async def _need(uid: str, phase: str, seq: Optional[int]) -> Dict[str, Any]:
    st = await _state(uid)
    if not st or st["status"] == "done":
        raise ApiError(404, "onboarding.no_interview", "no interview in progress")
    if st["status"] == "paused":
        raise ApiError(409, "onboarding.paused", "the interview is paused: start it again to resume")
    if st["phase"] != phase:
        raise ApiError(409, "onboarding.wrong_phase", f"the interview is in phase {st['phase']}")
    if seq is not None and seq != st["seq"]:
        raise ApiError(409, "onboarding.stale", "the interview moved on: reload it")
    return st


def _view(state: Optional[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    if not state:
        return {"status": "none", "phase": "none", "sync": None, **extra}
    st = state["status"]
    out: Dict[str, Any] = {"status": st, "phase": state["phase"], "seq": state["seq"], "lang": state["lang"],
                           "mode": state["mode"], "asked": len(state["asked"]), "core_total": len(bank.CORE),
                           "followups": state["followups"], "turns": state["turns"],
                           "block": state["block"], "blocks": len(bank.BLOCKS), "saved": state["saved"],
                           "ending": state["ending"], "question": None, "readback": None}
    out["sync"] = {"status": {"running": "running", "paused": "paused", "done": "done"}[st],
                   "interview": iv.summary(state)}
    if st == "running" and state["phase"] == "asking" and state["current"]:
        out["question"] = iv.question_view(state, state["current"])
    if st == "running" and state["phase"] == "reading_back":
        out["readback"] = iv.readback(state)
    out.update(extra)
    return out


def _go(state: Dict[str, Any]) -> None:
    """Move to what comes next: a question, the read-back of the block, or the end."""
    step, qid = iv.next_step(state)
    if step == "question":
        state["phase"], state["current"] = "asking", qid
        state["retried"] = False
    elif step == "readback":
        state["phase"], state["current"] = "reading_back", None
    else:
        state["phase"], state["status"], state["current"] = "done", "done", None


def _check_model() -> str:
    m = model_name()
    if llm._is_cloud(m):
        # the doc (§4.1): the answers are read by the model, so a paid API model is not «local»
        raise ApiError(409, "onboarding.model_not_local",
                       "the interview needs a local model: a paid API model would receive the person's answers")
    return m


async def _extract(state: Dict[str, Any], qid: str, answer: str) -> Dict[str, Any]:
    if state["llm_calls"] >= iv.LLM_CALLS_MAX:
        raise ApiError(429, "onboarding.llm_budget", "the interview used its model budget")
    state["llm_calls"] += 1
    out = await llm.chat(iv.build_messages(qid, answer, state), None, _check_model(),
                         max_tokens=iv.EXTRACT_MAX_TOKENS, temperature=0.1)
    return iv.parse_model_json(memory_end._pick_content(out.get("message") or {})) or {}


async def _rebuild_graph(uid: str) -> None:
    """The graph is derived (doc §3.3): rebuild it for this person only, best effort, in the background."""
    try:
        await brain._req("POST", brain._m("/v1/graph/rebuild"), timeout=600, params={"user_id": uid})
    except ApiError as e:
        log.info("graph rebuild after the interview skipped: %s", e.code)


def _assistant_name(uid: str) -> str:
    """The person's own name for the assistant (user > instance > ERI). Until brain-assist resolves it
    per person, `config.assistant_name()` takes no argument: the instance value is the safe fallback."""
    from .. import config
    try:
        return config.assistant_name(uid)
    except TypeError:
        return config.assistant_name()
    except Exception:
        return "ERI"


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("")
async def get_interview(p: Principal = Depends(require_principal)):
    uid = _person(p)
    return _view(await _state(uid))


@router.post("/start")
async def start(req: StartIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    async with _lock(uid):
        _check_model()
        st = await _state(uid)
        if st and st["status"] == "done" and not req.restart:
            return _view(st)
        if st and st["status"] in ("running", "paused") and not req.restart:
            st["status"] = "running"          # resume exactly where it stopped
            st["lang"], st["mode"] = req.lang, req.mode
            if st["phase"] == "asking" and not st["current"]:
                _go(st)
            await _save(uid, st)
            return _view(st, resumed=True)
        reg = await brain.registry()
        shown = str(((reg.get("users") or {}).get(uid) or {}).get("display_name") or "").strip()
        st = iv.new_state(req.lang, req.mode, bool(shown), time.time())
        _go(st)
        await _save(uid, st)
        return _view(st, opening=bank.opening(st["lang"], _assistant_name(uid)), resumed=False)


@router.post("/pause")
async def pause(p: Principal = Depends(require_principal)):
    uid = _person(p)
    async with _lock(uid):
        st = await _state(uid)
        if not st or st["status"] != "running":
            raise ApiError(404, "onboarding.no_interview", "no interview running")
        st["status"] = "paused"
        await _save(uid, st)
        return _view(st)


@router.post("/reset")
async def reset(p: Principal = Depends(require_principal)):
    uid = _person(p)
    async with _lock(uid):
        await store.delete(uid, KIND)
    return _view(None, reset=True)


@router.post("/finish")
async def finish(p: Principal = Depends(require_principal)):
    """«That's enough»: whatever waits is read back, then the interview ends."""
    uid = _person(p)
    async with _lock(uid):
        st = await _state(uid)
        if not st or st["status"] != "running":
            raise ApiError(404, "onboarding.no_interview", "no interview running")
        st["ending"] = st["ending"] or "user"
        st["current"] = None
        _go(st)
        await _save(uid, st)
        return _view(st)


@router.post("/answer")
async def answer(req: AnswerIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    async with _lock(uid):
        st = await _need(uid, "asking", req.seq)
        qid = st["current"]
        q = bank.QUESTIONS[qid]
        today = datetime.now(timezone.utc).date()
        text = " ".join((req.answer or "").split())[:iv.ANSWER_MAX_CHARS]
        notes = {"dropped": 0, "off_schema": 0, "sensitive": 0}
        cands: List[Dict[str, Any]] = []
        claimed: List[str] = []
        skipped = bool(req.skip)
        if not skipped and q["kind"] == "choice":
            obj = iv.choice_candidates(req.choices)
            if obj is None or not obj["facts"]:
                raise ApiError(422, "onboarding.bad_choice", "pick one option of each pair, or skip")
            parsed, _ = iv.candidates_from(obj, qid, today)
            cands, claimed = parsed.candidates, list(q["slots"])
        elif not skipped:
            if not text:
                raise ApiError(422, "onboarding.empty_answer", "answer, or skip the question")
            raw = await _extract(st, qid, text)
            if not raw and not st["retried"]:
                # the model said nothing usable (not even `{"slots": []}`): ask once more before moving on
                st["retried"] = True
                await _save(uid, st)
                return _view(st, retry=True)
            obj, dropped, claimed = iv.close_schema(raw, qid)
            notes["off_schema"] = dropped
            parsed, rejected = iv.candidates_from(obj, qid, today)
            cands = parsed.candidates
            notes["dropped"] = rejected
            notes["reasons"] = sorted({r["reason"] for r in parsed.rejected})[:8]      # codes, never text
        # the same text twice in a block is one fact
        have = [c["text"] for c in st["pending"]]
        fresh = []
        for c in cands:
            if have and imp.similar_to(c["text"], have):
                notes["dropped"] += 1
                continue
            have.append(c["text"])
            st["id_seq"] += 1
            c["id"] = f"b{st['block']}{c['kind'][0]}{st['id_seq']}"
            c["collides_with"] = None
            c["weak"] = c["basis"] == "inferred" or c["confidence"] == "low"
            fresh.append(c)
        notes["sensitive"] = sum(1 for c in fresh if any(f.startswith("sensitive:") for f in c["flags"]))
        st["pending"].extend(fresh)
        for k in ("dropped", "sensitive", "off_schema"):
            st["pending_notes"][k] = st["pending_notes"].get(k, 0) + notes[k]
        iv.settle_slots(st, qid, fresh, claimed, skipped)
        st["asked"].append(qid)
        st["turns"] += 1
        st["history"].append({"qid": qid, "skipped": skipped, "words": bank.words(text) if not fresh else 99})   # a short answer that gave a fact is no fatigue
        st["history"] = st["history"][-6:]
        if q.get("followup"):
            st["followups"] += 1
            st["fu_in_block"] += 1
        iv.note_stop_signals(st)
        st["current"] = None
        _go(st)
        if st["phase"] == "reading_back":
            await _annotate_pending(uid, st)
            if not st["pending"]:                 # everything was a duplicate of what the brain already holds
                _go(st)
        await _save(uid, st)
        return _view(st, notes=notes)


async def _annotate_pending(uid: str, st: Dict[str, Any]) -> None:
    """Dedup against the brain and drop a colliding `fact_key` (never an automatic supersession)."""
    parsed = imp.Parsed(keys=bank.INTERVIEW_KEYS, allow_sensitive=True)
    parsed.candidates = st["pending"]
    await annotate(parsed, uid)
    st["pending"] = parsed.candidates
    st["pending_notes"]["duplicate"] = st["pending_notes"].get("duplicate", 0) + sum(
        1 for r in parsed.rejected if r["reason"] == "duplicate_in_brain")
    if any(w["code"] == "dedup_unchecked" for w in parsed.warnings):
        st["pending_notes"]["dedup_unchecked"] = 1


def _apply_edit(c: Dict[str, Any], text: Any) -> None:
    """The person rewrote an item: their own words. Injection and links are still refused; a sensitive
    topic is flagged (and then needs the explicit «right»)."""
    clean = imp.clean_text(text, imp.TEXT_MAX)
    if not clean:
        raise ApiError(422, "onboarding.edit_empty", "an edit cannot be empty")
    flags = [f for f in c["flags"] if not f.startswith("sensitive:")]
    why = imp.check_text(clean, allow_sensitive=True, found=flags)
    if why:
        raise ApiError(422, "onboarding.edit_rejected", f"that text cannot be saved ({why})")
    c["text"], c["flags"], c["basis"], c["confidence"] = clean, flags + (["edited"] if "edited" not in flags else []), \
        "stated_by_user", "high"
    c["evidence"] = None


@router.post("/confirm")
async def confirm(req: ConfirmIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    async with _lock(uid):
        st = await _need(uid, "reading_back", req.seq)
        by_id = {c["id"]: c for c in st["pending"]}
        unknown = [k for k in list(req.decisions) + list(req.edits) if k not in by_id]
        if unknown:
            raise ApiError(422, "onboarding.unknown_item", "that item is not in this read-back")
        for cid, text in req.edits.items():
            _apply_edit(by_id[cid], text)
        await _annotate_pending(uid, st)             # the brain may have changed since the read-back
        by_id = {c["id"]: c for c in st["pending"]}
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out = {"saved": 0, "confirmed": 0, "for_review": 0, "discarded": 0, "undecided": 0,
               "duplicate": 0, "failed": 0}
        writes = []
        for cid in [c["id"] for c in st["pending"]]:
            c = by_id.get(cid)
            choice = req.decisions.get(cid)
            if choice in ("wrong", "old"):
                out["discarded"] += 1
            elif (d := iv.decide(c, choice)) is None:
                out["undecided"] += 1                # unconfirmed answers are dropped, not parked
            else:
                writes.append((c, d))
        failed_ids, consecutive = set(), 0
        for c, d in writes:
            try:
                await brain._req("POST", brain._m("/v1/memories/"), timeout=60,
                                 json=memory_payload(c, uid, d, "interview", now, origin="onboarding-interview"))
            except ApiError:
                out["failed"] += 1
                failed_ids.add(c["id"])
                consecutive += 1
                if consecutive >= 5:
                    break
                continue
            consecutive = 0
            out["saved"] += 1
            out["confirmed" if d == "right" else "for_review"] += 1
        st["saved"] += out["saved"]
        if failed_ids:
            # nothing is lost: the items that did not write stay in the read-back, the rest is done
            st["pending"] = [c for c in st["pending"] if c["id"] in failed_ids]
            await _save(uid, st)
            log.info("interview confirm: %s", out)
            return _view(st, report=out)
        st["pending"], st["pending_notes"] = [], {"dropped": 0, "sensitive": 0, "off_schema": 0}
        _go(st)                                       # next_step moves to the next block by itself
        if st["status"] == "done" and st["saved"]:
            t = asyncio.create_task(_rebuild_graph(uid))
            _tasks.add(t)
            t.add_done_callback(_tasks.discard)
        await _save(uid, st)
        log.info("interview confirm: %s", out)                    # counts only, never the text
        return _view(st, report=out)
