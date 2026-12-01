# SPDX-License-Identifier: AGPL-3.0-only
"""Any other CLI: `eri-capture ingest --client X [--transcript FILE | -]` (SPEC §810.3).

Understands JSON-lines transcripts (Claude Code, Pi, most agent CLIs: `role`/`type` plus
`content` as text or as a list of `{type: text, text}` blocks) and falls back to plain
text (one note event per ~3000 characters). Event ids are content hashes: ingesting the
same file twice is a no-op on the server.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from typing import List

from . import core
from .redact import redact

CHUNK = 3000
MAX_BYTES = 16 * 1024 * 1024


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") in (None, "text", "output_text", "input_text"))
    return ""


def events_from_text(data: str) -> List[dict]:
    events = []
    plain = []
    for i, line in enumerate(data.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            plain.append(line)
            continue
        if not isinstance(d, dict):
            continue
        m = d.get("message") if isinstance(d.get("message"), dict) else d
        role = str(m.get("role") or d.get("type") or "").lower()
        text = _text_of(m.get("content", m.get("text", ""))).strip()
        if not text:
            continue
        if role in ("user", "human"):
            events.append(core.make_event("prompt", text, ts=_ts(d, i)))
        elif role in ("assistant", "ai", "model"):
            events.append(core.make_event("assistant", text[:1500], ts=_ts(d, i)))
    buf = redact(core.normalize_text("\n".join(plain)))          # redact BEFORE cutting into blocks: a secret is never split in two
    for i in range(0, len(buf), CHUNK):
        events.append(core.make_event("note", buf[i:i + CHUNK], ts="1970-01-01T00:00:00Z"))
    return events


def _ts(d: dict, i: int) -> str:
    t = d.get("timestamp") or d.get("ts") or ""
    return t if isinstance(t, str) and t else f"1970-01-01T00:00:{i % 60:02d}Z"


def events_from_transcript(path: str, client: str = "", cwd: str = "") -> List[dict]:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > MAX_BYTES:
                f.seek(size - MAX_BYTES)
                f.readline()            # drop a partial first line
            return events_from_text(f.read().decode("utf-8", "replace"))
    except Exception as e:
        core.log(f"transcript unreadable: {type(e).__name__}")
        return []


def ingest(client: str, transcript: str, cwd: str, session_id: str = "") -> dict:
    cwd = cwd or os.getcwd()
    if core.opted_out(cwd):
        return {"skipped": "opt-out"}
    data = sys.stdin.read() if transcript in ("-", "") else None
    events = events_from_text(data) if data is not None else events_from_transcript(transcript, client, cwd)
    sid = session_id or (os.path.splitext(os.path.basename(transcript))[0] if transcript not in ("-", "") else uuid.uuid4().hex)
    project = core.project_slug(cwd)
    turns = sum(1 for e in events if e["kind"] in ("prompt", "assistant", "note"))
    core.spool_append(client, sid, project, events,
                      {"reason": "ingest", "cwd": cwd, "turns": turns} if events else None, root=core.project_root(cwd))
    core.spawn_flush()
    return {"events": len(events), "session_id": core.safe_session(sid), "project": project}
