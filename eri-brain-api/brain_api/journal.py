# SPDX-License-Identifier: MPL-2.0
"""Journal entries and the voice diary (/v1/journal)."""

import asyncio
import os
import httpx
import instance_settings
import traceback
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from .safelog import safe_trace
from .store import get_pg_conn, memory
from .identity import _project_visible, norm_user, require_writable_user
from .llm import _extract_json, job_choice, llm_conf
from .models import JournalRequest
from brain_core import llm_guard
from brain_core.llm_text import completion_text

router = APIRouter()

# ── Journal: episodic/time layer — "what happened on day X" ────────────────

@router.post("/v1/journal/")
def add_journal(req: JournalRequest):
    try:
        from datetime import date as _date
        day = (req.date or _date.today().isoformat())[:10]
        meta = {"type": "journal", "date": day,
                "source_ui": req.source_ui,
                "tags": [t.strip().lower() for t in (req.tags or []) if t.strip()]}
        # verbatim: journal entries are records of events, not facts to distill
        return memory.add([{"role":"user","content":f"[{day}] {req.text}"}],
                          user_id=require_writable_user(req.user_id), metadata=meta, infer=False)
    except HTTPException: raise
    except Exception: print(safe_trace()); raise HTTPException(500, "internal server error")

@router.get("/v1/journal/")
def list_journal(user_id: str = "", date_from: Optional[str] = None,
                       date_to: Optional[str] = None, limit: int = 30):
    user_id = norm_user(user_id, project_filtered=True)
    try:
        conn = get_pg_conn(); cur = conn.cursor()
        where = "payload->>'type' = 'journal' AND payload->>'user_id' = %s"
        params: list = [norm_user(user_id, project_filtered=True)]
        if date_from:
            where += " AND payload->>'date' >= %s"; params.append(date_from[:10])
        if date_to:
            where += " AND payload->>'date' <= %s"; params.append(date_to[:10])
        cur.execute(f"""SELECT id, payload->>'data', payload->>'date', payload->'tags', payload->>'source_ui', payload->'analysis'
            FROM mem0_memories WHERE {where}
            ORDER BY payload->>'date' DESC, payload->>'created_at' DESC LIMIT %s""", params + [limit])
        rows = cur.fetchall(); cur.close(); conn.close()
        # The diary has no project: for a member with selected projects
        # it stays empty (_project_visible).
        return {"results": _project_visible([
            {"id": str(r[0]), "memory": r[1],
             "metadata": {"date": r[2], "tags": r[3], "source_ui": r[4],
                          "analysis": r[5], "type": "journal"}}
            for r in rows])}
    except Exception: raise HTTPException(500, "internal server error")

# ── Voice daily diary: audio → transcript → journal + LLM analysis ──────────

# Largest diary audio accepted (decoded bytes): ~25 min of AAC. The same cap as brain-assist's upload route, here too
# because the MCP tool and any other caller reach this endpoint without passing through it.
AUDIO_MAX_BYTES = int(os.getenv("JOURNAL_AUDIO_MAX_BYTES") or 25 * 1024 * 1024)


class JournalAudioRequest(BaseModel):
    audio_b64: str                      # base64-encoded audio (m4a/mp3/wav/ogg…)
    filename: str = "diary.m4a"
    date: Optional[str] = None          # YYYY-MM-DD, defaults today
    user_id: str = ""
    analyze: bool = True                # run LLM analysis + fact distillation

_DIARY_SYS = (
    "You analyse a transcribed spoken diary entry. "
    "Return ONLY minified JSON, no prose, no markdown fences. Schema: "
    '{"summary":"1-2 sentence recap","mood":"one word","themes":["str"],'
    '"people":["str"],"facts":["durable personal fact worth remembering"]}. '
    "facts: only concrete, lasting facts (plans, preferences, commitments, events); "
    "empty list if none. Reply in the language of the transcript. Max 5 facts."
)

def _stt_transcribe(audio: bytes, filename: str) -> str:
    """Speech-to-text via LiteLLM OpenAI-compatible /audio/transcriptions."""
    from .mounts import _instance_router  # lazy: mounts is loaded after this module
    model = instance_settings.effective(_instance_router.load_settings, "stt_model")
    LLM_BASE, LLM_KEY, _ = llm_conf()
    r = httpx.post(f"{LLM_BASE}/audio/transcriptions",
        headers={"Authorization": f"Bearer {LLM_KEY}"},
        files={"file": (filename, audio, "application/octet-stream")},
        data={"model": model}, timeout=180)
    r.raise_for_status()
    j = r.json()
    return (j.get("text") or "").strip()

def _transcript_cleanup(transcript: str) -> str:
    """Fix STT misrecognitions (e.g. parakeet's "AGO deciso" for "Ho deciso")
    before analysis/storage. Orthography only — never rephrase, add or drop
    content. Falls back to the raw transcript on any failure."""
    LLM_BASE, LLM_KEY, LLM_MODEL_ = llm_conf()
    if not LLM_BASE or not transcript.strip():
        return transcript
    choice = job_choice("journal_analysis")          # the owner's model/thinking for this job, if any (SPEC 840)
    try:
        r = httpx.post(f"{LLM_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_KEY}"},
            json=choice.body({"model": LLM_MODEL_, "temperature": 0, "max_tokens": 2500,
                  "metadata": llm_guard.service_tag("journal"), "chat_template_kwargs": {"enable_thinking": False},
                  "messages": [
                      {"role": "system", "content":
                       "You correct speech-to-text output. Fix ONLY transcription "
                       "errors: misheard words, wrong casing, missing accents, "
                       "punctuation. Keep the language, wording, order and meaning "
                       "identical. Never summarize, rephrase, add or omit anything. "
                       "Reply with the corrected text only."},
                      {"role": "user", "content": transcript[:6000]}]}),
            timeout=300 if choice.max_tokens_floor else 90)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        fixed = (msg.get("content") or "").strip()
        # sanity: reject wildly different lengths (model went off-script)
        if fixed and 0.6 <= len(fixed) / max(len(transcript), 1) <= 1.5:
            return fixed
    except Exception as e:
        print(f"transcript cleanup failed: {type(e).__name__}: {e}")
    return transcript

def _diary_analyze(transcript: str) -> dict:
    LLM_BASE, LLM_KEY, LLM_MODEL_ = llm_conf()
    if not LLM_BASE or not transcript.strip():
        return {}
    choice = job_choice("journal_analysis")
    try:
        r = httpx.post(f"{LLM_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_KEY}"},
            json=choice.body({"model": LLM_MODEL_, "temperature": 0.1, "max_tokens": 700,
                  "metadata": llm_guard.service_tag("journal"), "chat_template_kwargs": {"enable_thinking": False},
                  "messages": [{"role": "system", "content": _DIARY_SYS},
                               {"role": "user", "content": transcript[:6000]}]}),
            timeout=300 if choice.max_tokens_floor else 90)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        return _extract_json(completion_text(msg))
    except Exception as e:
        print(f"diary analyze failed: {type(e).__name__}: {e}")
        return {}

def store_diary_facts(user: str, day: str, entry_id, facts) -> int:
    """Distil durable facts of a diary entry into memories (verbatim, tagged, linked back to the entry).
    Also used by the retention job when it retries an analysis that never happened (SPEC §822)."""
    # Spoken audio can hold other voices (a TV, a guest): the facts are not «said by the person» until the
    # person confirms them, so they wait in «Da rivedere» (`conversation` + `said_by` null, SPEC §166).
    fact_meta = {"source": "audio-diary", "distilled": True, "date": day,
                 "provenance": {"kind": "conversation", "channel": "voice", "via": "audio-diary", "said_by": None}}
    if entry_id:
        fact_meta["source_ref"] = {"type": "journal", "id": entry_id}
    stored = 0
    for fact in (facts or [])[:5]:
        fact = (fact or "").strip()
        if not fact:
            continue
        try:
            memory.add([{"role": "user", "content": fact}], user_id=user, metadata=dict(fact_meta), infer=False)
            stored += 1
        except Exception:
            pass
    return stored

@router.post("/v1/journal/audio")
async def add_journal_audio(req: JournalAudioRequest):
    """Log a spoken diary note: transcribe (STT via LiteLLM), store verbatim in
    the journal, then (optionally) LLM-analyse it (summary/mood/themes/people)
    and distil durable facts into searchable memories. One call, voice → brain."""
    import base64
    from datetime import date as _date
    if len(req.audio_b64) > AUDIO_MAX_BYTES // 3 * 4 + 8:        # judged on the text, before decoding anything
        raise HTTPException(413, "audio is too large")
    try:
        audio = base64.b64decode(req.audio_b64)
    except Exception:
        raise HTTPException(400, "audio_b64 is not valid base64")
    if not audio:
        raise HTTPException(400, "empty audio")
    if len(audio) > AUDIO_MAX_BYTES:
        raise HTTPException(413, "audio is too large")
    day = (req.date or _date.today().isoformat())[:10]
    user = require_writable_user(req.user_id)

    try:
        transcript = await asyncio.to_thread(_stt_transcribe, audio, req.filename)
    except Exception as e:
        print(safe_trace()); raise HTTPException(502, "transcription failed")
    if not transcript:
        raise HTTPException(422, "transcription empty")
    raw_transcript = transcript
    transcript = await asyncio.to_thread(_transcript_cleanup, transcript)

    analysis = await asyncio.to_thread(_diary_analyze, transcript) if req.analyze else {}

    meta = {"type": "journal", "date": day, "source_ui": "voice",
            "tags": ["audio-diary"]}
    if transcript != raw_transcript:
        meta["raw_transcript"] = raw_transcript
    if analysis:
        meta["analysis"] = {k: analysis.get(k) for k in ("summary", "mood", "themes", "people") if analysis.get(k)}
    try:
        entry = await asyncio.to_thread(
            lambda: memory.add([{"role": "user", "content": f"[{day}] {transcript}"}],
                               user_id=user, metadata=meta, infer=False))
    except Exception as e:
        print(safe_trace()); raise HTTPException(500, "internal server error")

    # distil durable facts → searchable memories (verbatim, tagged, linked back
    # to the journal entry they were distilled from)
    entry_id = None
    try:
        entry_id = ((entry or {}).get("results") or [{}])[0].get("id")
    except Exception:
        pass
    stored_facts = await asyncio.to_thread(store_diary_facts, user, day, entry_id, analysis.get("facts") or [])

    return {"date": day, "user_id": user, "transcript": transcript,
            "analysis": analysis, "facts_stored": stored_facts, "entry": entry}
