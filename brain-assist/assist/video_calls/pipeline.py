# SPDX-License-Identifier: MPL-2.0
"""After the host stops recording: per-track transcription -> merge by time -> summary -> CRM entry + "Calls" note -> audio purge.

    stopped --(tracks on disk)--> processing --> done | back to stopped (retry, 5 min x 2^n) | failed (error code only)

* One file belongs to one participant (LiveKit identity -> the name the guest typed), so there is NO speaker recognition: the speaker of a
  line is the owner of the track it came from. Files are short (cut at pauses by the capture), each with its start offset; `merge` orders
  all lines by time and joins neighbouring lines of the same speaker.
* It reuses `assist.calls` (speech-to-text through the gateway, the summary prompt and schema, the contact's timeline entry); it does not
  go through that module's phone queue, because that queue is one audio file per row and keeps its own audio.
* The raw audio is purged `audio_purge_at` after the start (`VIDEO_CALL_RECORDING_KEEP_DAYS`), whatever the outcome; the text lives on
  in the note (the person's own Notes space) and, when enabled, the contact's timeline. Names are emptied with the audio.
* Every external step is a module-level hook (`TRANSCRIBE`, `SUMMARIZE`, `NOTES`, `CRM`) so tests run on fakes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import recorder, settings, store

log = logging.getLogger("brain-assist.video_calls")
JOIN_GAP_S = 8.0           # two lines of one speaker closer than this become one
_RUNNING: set = set()


@dataclass
class Line:
    start: float
    speaker: str
    text: str
    end: float = 0.0


# ── pure helpers ─────────────────────────────────────────────────────────────

def merge(lines: List[Line]) -> List[Line]:
    """Order by time (then by speaker, so equal times are stable) and join neighbouring lines of the same speaker."""
    out: List[Line] = []
    for ln in sorted((x for x in lines if x.text.strip()), key=lambda x: (x.start, x.speaker)):
        end = max(ln.end, ln.start)
        if out and out[-1].speaker == ln.speaker and ln.start - out[-1].end <= JOIN_GAP_S:
            out[-1] = Line(out[-1].start, ln.speaker, out[-1].text.rstrip() + " " + ln.text.strip(), max(out[-1].end, end))
        else:
            out.append(Line(ln.start, ln.speaker, ln.text.strip(), end))
    return out


def clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def transcript_text(lines: List[Line]) -> str:
    return "\n".join(f"[{clock(x.start)}] {x.speaker}: {x.text}" for x in lines)


def contact_id(ref: str) -> Optional[int]:
    """The numeric id at the end of the call's `contact_ref` (`c-7`, `7`), or None: the CRM entry is then skipped, not guessed."""
    m = re.search(r"(\d+)$", ref or "")
    return int(m.group(1)) if m else None


def safe_path(rid: str, path: str) -> bool:
    """Only a file inside this recording's own folder is ever read or deleted."""
    root = os.path.realpath(f"{settings.recording_dir()}/{rid}")
    p = os.path.realpath(path)
    return p.startswith(root + os.sep)


# ── step hooks (defaults use the real services; tests replace them) ──────────

async def _transcribe(path: str, filename: str) -> str:
    from .. import calls
    text, _dur = await calls.transcribe_file(path, filename)
    return text


async def _summarize(transcript: str, owner: str, who: str, started_at: str) -> Tuple[Dict[str, Any], bool]:
    from .. import calls
    from ..lang import person_language
    system = (calls.CALL_SYSTEM.replace("phone call", "video call")
              .replace("(mixed voices, no speaker names, possible recognition errors)",
                       "(every line starts with the speaker's name; possible recognition errors)"))
    return await calls.summarize(transcript, owner.capitalize(), "out", who, started_at, template=system, lang=person_language(owner))


async def _crm(rid: str, owner: str, ref: str, day: str, summary: Dict[str, Any]) -> str:
    from .. import calls
    cid = contact_id(ref)
    if cid is None:
        return "skipped"
    return await calls._timeline_entry("video-" + rid, owner, {"contact_id": cid}, day, summary)


async def _notes(owner: str, title: str, content: str, category: str) -> Optional[str]:
    """Write the note in the person's own Notes space. Their notes live in ERI's store (or Files); a person whose notes are in an external
    account is skipped, not written to the wrong place."""
    from .. import notes_backend, notes_files, notes_internal
    from ..auth import Principal
    p = Principal(user_id=owner, scopes=(owner,), token_name="video-recorder", declared_scope=owner)
    b = await notes_backend.resolve(p)
    if b.kind == "files":
        notes_files.bind(p)
    elif b.kind != "internal":
        return None
    res = await notes_internal.create_note(owner, {"title": title, "content": content, "category": category})
    if res.status_code != 201:
        raise RuntimeError("notes.write_failed")
    import json
    return str(json.loads(res.body).get("id") or "")


TRANSCRIBE: Callable[[str, str], Awaitable[str]] = _transcribe
SUMMARIZE: Callable[[str, str, str, str], Awaitable[Tuple[Dict[str, Any], bool]]] = _summarize
CRM: Callable[[str, str, str, str, Dict[str, Any]], Awaitable[str]] = _crm
NOTES: Callable[[str, str, str, str], Awaitable[Optional[str]]] = _notes


# ── registering the files a recorder returned ────────────────────────────────

def register_tracks(rid: str, files: List[recorder.TrackFile]) -> int:
    """Store the audio files of a stopped recording. A path outside the recording's folder is dropped, never kept."""
    n = 0
    for f in files or []:
        if not safe_path(rid, f.path) or not os.path.isfile(f.path):
            log.warning("video recording %s: a track file was refused (outside its folder or missing)", rid)
            continue
        store.x("INSERT INTO video_tracks (recording_id, identity, name, path, offset_s, duration_s) VALUES (?,?,?,?,?,?)",
                (rid, str(f.identity)[:80], str(f.name or "")[:40], f.path, float(f.offset_s), float(f.duration_s)))
        n += 1
    store.x("UPDATE video_recordings SET tracks=? WHERE id=?", (n, rid))
    return n


# ── processing ───────────────────────────────────────────────────────────────

async def process(rid: str, now: Optional[float] = None) -> str:
    """Run one recording to the end. Returns the final state. Never raises: a failure is a state and an error code."""
    now = now or time.time()
    rows = store.q("SELECT * FROM video_recordings WHERE id=?", (rid,))
    if not rows:
        return "gone"
    rec = rows[0]
    call = store.get(rec["call_id"])
    if call is None:
        return "gone"
    store.x("UPDATE video_recordings SET state='processing', attempts=attempts+1 WHERE id=?", (rid,))
    try:
        tracks = store.q("SELECT * FROM video_tracks WHERE recording_id=? AND purged=0 ORDER BY offset_s", (rid,))
        lines: List[Line] = []
        for t in tracks:
            if not safe_path(rid, t["path"]) or not os.path.isfile(t["path"]):
                raise RuntimeError("audio_missing")
            text = (await TRANSCRIBE(t["path"], os.path.basename(t["path"]))).strip()
            if text:
                lines.append(Line(float(t["offset_s"]), t["name"] or "Guest", text, float(t["offset_s"]) + float(t["duration_s"])))
        merged = merge(lines)
        owner = call["owner"]
        if not merged:
            store.x("UPDATE video_recordings SET state='done', stopped=COALESCE(stopped, ?), error='empty' WHERE id=?", (now, rid))
            return "done"
        transcript = transcript_text(merged)
        started = datetime.fromtimestamp(rec["started"], timezone.utc)
        names = sorted({x.speaker for x in merged})
        summary, ok = await SUMMARIZE(transcript, owner, ", ".join(names), started.strftime("%Y-%m-%d %H:%M"))
        day = started.strftime("%Y-%m-%d")
        crm = await CRM(rid, owner, call["contact_ref"], day, summary) if ok else "skipped"
        note_id = await NOTES(owner, _note_title(call, day), _note_body(call, day, summary, transcript, names, rec),
                              settings.recording_note_category())
        store.x("UPDATE video_recordings SET state='done', note_id=?, crm=?, error=? WHERE id=?",
                (note_id, crm, None if ok else "summary_fallback", rid))
        return "done"
    except Exception as e:  # noqa: BLE001 - a recording is retried, then reported; never lost silently, never raised to the sweeper
        code = (str(e) if isinstance(e, RuntimeError) and re.fullmatch(r"[a-z_.]{3,40}", str(e)) else type(e).__name__)[:60]
        attempts = store.q("SELECT attempts FROM video_recordings WHERE id=?", (rid,))[0]["attempts"]
        log.warning("video recording %s: processing failed (%s), attempt %s", rid, code, attempts)
        if attempts >= settings.recording_attempts():
            store.x("UPDATE video_recordings SET state='failed', error=? WHERE id=?", (code, rid))
            return "failed"
        store.x("UPDATE video_recordings SET state='stopped', error=?, not_before=? WHERE id=?",
                (code, now + 300 * (2 ** (attempts - 1)), rid))
        return "stopped"


def _note_title(call: Dict[str, Any], day: str) -> str:
    return f"{call['title'] or 'Video call'} ({day})"[:200]


def _note_body(call: Dict[str, Any], day: str, s: Dict[str, Any], transcript: str, names: List[str], rec: Dict[str, Any]) -> str:
    out = [f"# {_note_title(call, day)}", "", ", ".join(names), "", "## Summary", "", str(s.get("summary") or "")]

    def section(head: str, items: List[str]) -> None:
        items = [i for i in items if i]
        if items:
            out.extend(["", f"## {head}", ""] + [f"- {i}" for i in items])
    section("Commitments", [f"{c.get('what', '')}" + (f" ({c['due']})" if c.get("due") else "") for c in s.get("commitments") or []])
    section("Dates", [f"{d.get('date', '')} {d.get('what', '')}".strip() for d in s.get("dates") or []])
    section("Follow-ups", list(s.get("follow_ups") or []))
    out.extend(["", "## Transcript", "", transcript])
    return "\n".join(out)


# ── the sweeper's side ───────────────────────────────────────────────────────

def due(now: float) -> List[str]:
    return [r["id"] for r in store.q(
        "SELECT r.id FROM video_recordings r WHERE r.state='stopped' AND r.not_before<=? "
        "AND EXISTS (SELECT 1 FROM video_tracks t WHERE t.recording_id=r.id AND t.purged=0) ORDER BY r.started", (now,))]


def kick(now: Optional[float] = None) -> int:
    """Start the processing of what is due, in the background (one task per recording, never two for the same). Returns how many."""
    now = now or time.time()
    # a recording left `processing` by a restart has no task: put it back
    for r in store.q("SELECT id FROM video_recordings WHERE state='processing'"):
        if r["id"] not in _RUNNING:
            store.x("UPDATE video_recordings SET state='stopped' WHERE id=?", (r["id"],))
    n = 0
    for rid in due(now):
        if rid in _RUNNING:
            continue
        try:
            task = asyncio.get_running_loop().create_task(_run(rid))
        except RuntimeError:
            break
        _RUNNING.add(rid)
        task.add_done_callback(lambda _t, _rid=rid: _RUNNING.discard(_rid))
        n += 1
    return n


async def _run(rid: str) -> None:
    await process(rid)


def purge_audio(now: float, *, call_id: Optional[str] = None) -> int:
    """Delete the audio (and the names that go with it) of every recording whose time is up, or of one call's recordings when
    `call_id` is given (the call's own row is about to be deleted). Returns how many recordings were purged."""
    if call_id is not None:
        recs = store.q("SELECT id FROM video_recordings WHERE call_id=?", (call_id,))
    else:
        recs = store.q("SELECT id FROM video_recordings WHERE audio_purge_at IS NOT NULL AND audio_purge_at<=? AND "
                       "(EXISTS (SELECT 1 FROM video_tracks t WHERE t.recording_id=video_recordings.id AND t.purged=0))", (now,))
    n = 0
    for r in recs:
        rid = r["id"]
        for t in store.q("SELECT id, path FROM video_tracks WHERE recording_id=? AND purged=0", (rid,)):
            if t["path"] and safe_path(rid, t["path"]):
                try:
                    os.remove(t["path"])
                except FileNotFoundError:
                    pass
                except OSError:
                    log.warning("video recording %s: an audio file could not be removed", rid)
                    continue
            store.x("UPDATE video_tracks SET purged=1, path='', name='' WHERE id=?", (t["id"],))
        shutil.rmtree(f"{settings.recording_dir()}/{rid}", ignore_errors=True)
        n += 1
    return n
