# SPDX-License-Identifier: MPL-2.0
"""Import from another assistant (SPEC §220), the routes the dashboard calls.

  GET  /v1/onboarding/status          memory-at-the-end-of-chat mode (a `dry_run` warning)
  GET  /v1/onboarding/export-prompt   ?lang=en|it — the prompt to paste in the other assistant
  POST /v1/onboarding/import/preview  {paste} — parse, validate, check against the brain; WRITES NOTHING
  POST /v1/onboarding/import/commit   {paste, decisions} — write what the person marked

No model is called anywhere in this module: parsing is code, the checks are
text comparison, the write is eri-brain-api's `infer=false` path (verbatim). Only
the person's own archive is written (never `family`, never a shared account,
never a work space), and the commit REBUILDS its candidates from the paste: it
trusts the person's choices (`decisions`), not any item the client sends back.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .. import brain, memory_end
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import importer as imp

log = logging.getLogger("brain-assist.onboarding")

router = APIRouter(prefix="/v1/onboarding")

ASSETS = os.path.join(os.path.dirname(__file__), "assets")
LANGS = ("en", "it")
EXISTING_LIMIT = 1000
MAX_WRITES = 300


def _asset(name: str) -> str:
    with open(os.path.join(ASSETS, name), encoding="utf-8") as f:
        return f.read()


def export_prompt(lang: str) -> Dict[str, Any]:
    """The prompt with the schema in it, and the second-pass message."""
    lang = lang if lang in LANGS else "en"
    schema = json.dumps(json.loads(_asset("schema_v1.json")), ensure_ascii=False, indent=2)
    return {"lang": lang, "version": imp.VERSION,
            "prompt": _asset(f"export_prompt_{lang}.txt").replace("{{SCHEMA}}", schema).strip() + "\n",
            "pass2": _asset(f"pass2_{lang}.txt").strip()}


def _person(p: Principal) -> str:
    """The person whose archive is written: the profile's own user, never a work
    space, never a shared account (nothing of a shared conversation feeds one person)."""
    if getattr(p, "space", None) is not None or getattr(p, "speaker", ""):
        raise ApiError(403, "onboarding.personal_only", "the import is for a person's own archive")
    uid = p.ensure_write(None)
    if memory_end._shared_owner(uid, p):
        raise ApiError(403, "onboarding.shared_account", "a shared account has no personal import")
    return uid


@router.get("/status")
async def status(p: Principal = Depends(require_principal)):
    """Does the end-of-conversation memory save anything? On a fresh install it
    runs in `dry_run`: normal chats then leave NO memory, and the person must know."""
    cfg = memory_end._cfg()
    saves = bool(cfg["enabled"]) and cfg["mode"] == "live"
    return {"memory_end": {"enabled": bool(cfg["enabled"]), "mode": cfg["mode"], "saves": saves},
            "warning": None if saves else ("memory_end_off" if not cfg["enabled"] else "memory_end_dry_run"),
            "limits": {"paste_chars": imp.MAX_PASTE_CHARS, "parts": imp.MAX_PARTS}}


@router.get("/export-prompt")
async def get_export_prompt(lang: str = Query("en", pattern=r"^(en|it)$"),
                            p: Principal = Depends(require_principal)):
    return export_prompt(lang)


class PasteIn(BaseModel):
    paste: str = Field(max_length=imp.MAX_PASTE_CHARS * 2)


class CommitIn(PasteIn):
    decisions: Dict[str, str] = Field(default_factory=dict, max_length=400)


# ── checks against the brain ────────────────────────────────────────────────

async def _live_memories(uid: str) -> Optional[List[Dict[str, Any]]]:
    """The person's live memories, or None when the listing failed (the caller says so)."""
    try:
        rows = await brain.list_memories(uid, limit=EXISTING_LIMIT)
    except ApiError:
        return None
    return [m for m in rows if "superseded" not in ((m.get("metadata") or {}).get("tags") or [])]


async def _keys_in_use(uid: str) -> Optional[set]:
    """The fact_keys of live memories, or None when they cannot be read."""
    try:
        d = await brain._req("GET", brain._m("/v1/memories/fact-keys"), timeout=8,
                             params={"user_id": uid, "limit": 1000})
    except ApiError:
        return None
    return {k["key"] for k in (d.get("fact_keys") or []) if isinstance(k, dict) and k.get("key")}


async def annotate(parsed: imp.Parsed, uid: str) -> None:
    """Drop what the brain already holds; never let a key supersede.

    A candidate whose `fact_key` is in use LOSES the key (so eri-brain-api cannot
    supersede the live value) and records what it collides with. If the keys
    cannot be read, no candidate keeps its key: fail closed."""
    if not parsed.candidates:
        return
    listed = await _live_memories(uid)
    if listed is None:
        # no dedup and no collision text: say so instead of failing open quietly
        parsed.warnings.append(imp.problem("dedup_unchecked"))
    mems = listed or []
    texts = [str(m.get("memory") or m.get("text") or "") for m in mems]
    keys = await _keys_in_use(uid)
    by_key = {}
    for m in mems:
        k = (m.get("metadata") or {}).get("fact_key")
        if k:
            by_key.setdefault(k, str(m.get("memory") or "")[:200])

    def work() -> None:
        kept = []
        for c in parsed.candidates:
            if texts and imp.similar_to(c["text"], texts):
                parsed.rejected.append({"kind": c["kind"], "text": c["text"][:120],
                                        "reason": "duplicate_in_brain", "id": c["id"]})
                continue
            if c["key"]:
                if keys is None:
                    c["key"] = None
                    c["flags"].append("key_unchecked")
                elif c["key"] in keys:
                    c["collides_with"] = {"key": c["key"], "text": by_key.get(c["key"], "")}
                    c["key"] = None
                    c["flags"].append("key_collision")
            kept.append(c)
        parsed.candidates[:] = kept
    await asyncio.to_thread(work)


def _report(parsed: imp.Parsed) -> Dict[str, Any]:
    kinds: Dict[str, int] = {}
    for c in parsed.candidates:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    reasons: Dict[str, int] = {}
    for r in parsed.rejected:
        reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    return {"candidates": len(parsed.candidates), "by_kind": kinds, "rejected": len(parsed.rejected),
            "rejected_by_reason": reasons, "forget": len(parsed.forget),
            "empty_categories": len(parsed.gaps)}


@router.post("/import/preview")
async def preview(req: PasteIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    parsed = imp.parse_paste(req.paste)
    if parsed.problems and not parsed.candidates:
        return {"ok": False, "problems": parsed.problems, "warnings": parsed.warnings,
                "rejected": parsed.rejected[:50]}
    await annotate(parsed, uid)
    if not parsed.candidates:
        parsed.problems.append(imp.problem("nothing_new", rejected=len(parsed.rejected)))
    log.info("onboarding import preview: %s", _report(parsed))     # counts only, never the text
    return {"ok": bool(parsed.candidates), "problems": parsed.problems, "warnings": parsed.warnings,
            "source": parsed.source, "complete": parsed.complete, "parts": parsed.parts_seen,
            "candidates": [imp.public(c) for c in parsed.candidates],
            "rejected": parsed.rejected[:50], "forget": parsed.forget, "omitted": parsed.omitted,
            "gaps": parsed.gaps, "report": _report(parsed)}


# ── commit ──────────────────────────────────────────────────────────────────

def memory_payload(c: Dict[str, Any], uid: str, decision: str, assistant: str, now: str,
                   origin: str = "export-prompt") -> Dict[str, Any]:
    """The `infer=false` write: the text verbatim. Provenance `imported` for a pasted export or an importer
    (`export-prompt`, `chat-export`); `stated` / `derived` for the interview (SPEC §233): what the person
    said, or what the model concluded, written through the same door."""
    if origin == "onboarding-interview":
        kind, ui, extra = ("stated" if c["basis"] == "stated_by_user" else "derived"), "onboarding-interview", ["interview"]
    else:
        kind, ui, extra = "imported", "onboarding-import", ["imported"]
    prov: Dict[str, Any] = {"kind": kind, "channel": assistant if kind == "imported" else None, "via": origin,
                            "version": imp.VERSION, "basis": c["basis"], "confidence": c["confidence"],
                            "status": c["status"], "first_seen": c["first_seen"],
                            "last_seen": c["last_seen"], "evidence": c["evidence"],
                            "collides_with": c.get("collides_with")}
    prov = {k: v for k, v in prov.items() if v not in (None, "", "unknown")}
    meta: Dict[str, Any] = {"source_ui": ui, "provenance": prov}
    if c["key"]:
        meta["fact_key"] = c["key"]
    if decision == "right":
        meta["confirmed_at"] = now
        meta["confirmations"] = 1
    tags = ["onboarding"] + extra + list(c.get("tags") or []) + (["past"] if c["status"] == "past" else [])
    return {"messages": [{"role": "user", "content": c["text"]}], "user_id": uid, "infer": False,
            "metadata": meta, "category": c["category"], "tags": tags}


@router.post("/import/commit")
async def commit(req: CommitIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    parsed = imp.parse_paste(req.paste)
    if not parsed.candidates:
        raise ApiError(422, "import.invalid", "the paste has nothing usable: " + ", ".join(
            x["code"] for x in parsed.problems) )
    ids = {c["id"] for c in parsed.candidates}
    await annotate(parsed, uid)
    live = {c["id"]: c for c in parsed.candidates}
    out = {"saved": 0, "confirmed": 0, "for_review": 0, "discarded": 0, "undecided": 0,
           "duplicate": 0, "failed": 0, "unknown_ids": 0}
    out["unknown_ids"] = sum(1 for k in req.decisions if k not in ids)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    writes: List[tuple] = []
    for cid in sorted(ids, key=lambda i: (i[0], int(i[1:]))):
        choice = req.decisions.get(cid)
        c = live.get(cid)
        if choice in ("wrong", "old"):
            out["discarded"] += 1
            continue
        d = imp.effective_decision(c, choice) if c else (choice if choice in imp.DECISIONS else None)
        if d is None:
            out["undecided"] += 1
        elif c is None:
            out["duplicate"] += 1                # the brain already holds it
        else:
            writes.append((c, d))
    writes = writes[:MAX_WRITES]
    assistant = parsed.source.get("assistant") or "other"
    consecutive = 0
    for c, d in writes:
        try:
            await brain._req("POST", brain._m("/v1/memories/"), timeout=60,
                             json=memory_payload(c, uid, d, assistant, now))
        except ApiError:
            out["failed"] += 1
            consecutive += 1
            if consecutive >= 5:
                break                            # the brain is down: stop, report what is saved
            continue
        consecutive = 0
        out["saved"] += 1
        out["confirmed" if d == "right" else "for_review"] += 1
    log.info("onboarding import commit: %s", out)                   # counts only
    return {"ok": out["failed"] == 0, "report": out, "forget": parsed.forget}
