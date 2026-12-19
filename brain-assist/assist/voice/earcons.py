# SPDX-License-Identifier: MPL-2.0
"""Earcons: short voice cues the assistant pill plays (SPEC §41).

An *earcon pack* is a directory chosen by the operator (`EARCONS_DIR`; unset =
the feature is off and every route answers "not available") holding audio
files and a manifest, `earcons.json`:

    {"name": "My cues", "events": {"greet": ["hello.mp3", "hi.mp3"],
                                   "ack": ["ok.mp3"], "done": [...], "error": [...]}}

An entry can also be an object with an optional time-of-day tag, for cues that
only make sense at some hours (a «good morning»):

    {"file": "morning.mp3", "when": ["morning"]}      # or "when": "morning"

`when` takes `morning`, `afternoon`, `evening`, `night` (the phone maps its
local hour onto them); unknown values are dropped, and no valid value means
"any time". Plain names keep working, and older phones ignore the tag.

An entry can also say what the cue says, `{"file": "ok.mp3", "text": "Subito."}`
(SPEC §41.3). The text never goes to the phone: the server uses it to remove
the cue from a voice turn's transcript when the phone's echo canceller let the
cue reach the microphone and Whisper heard it as the user («Bentornato,
signore. Lumus.»).

The phone picks one file at random per event, for variety. Packs can be
personal (a cloned voice, say), so:

- only the people in `EARCONS_USERS` (CSV; empty = the installation's owner,
  see `authz.owners`) can see or download the pack;
- each of them turns it on for themselves (`enabled`, default OFF), so a
  configured pack changes nothing until its owner opts in;
- files are served only when listed in the manifest, by plain basename, from
  inside the pack directory (no paths from the client ever reach the disk).

The per-person flag lives in a JSON file in /data (`EARCONS_PREFS_STORE`), like
the chat preferences.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from .. import authz
from . import stt_filter
from ..auth import Principal, require_principal
from ..errors import ApiError

log = logging.getLogger("brain-assist.earcons")

EVENTS: Tuple[str, ...] = ("greet", "ack", "done", "error")
MANIFEST = "earcons.json"
_MISSING_WARNED: set = set()
OWNERS_VAR = "EARCONS_USERS"
MIME = {
    ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".opus": "audio/ogg",
    ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac",
}
# A cue is a second or two: anything bigger is a mistake in the pack.
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES_PER_EVENT = 16
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
DAY_PARTS: Tuple[str, ...] = ("morning", "afternoon", "evening", "night")

_LOCK = asyncio.Lock()


# ── the pack ────────────────────────────────────────────────────────────────

def pack_dir() -> str:
    return (os.getenv("EARCONS_DIR") or "").strip()


def _safe_name(name: Any) -> Optional[str]:
    if not isinstance(name, str) or not _NAME.match(name) or ".." in name:
        return None
    return name if os.path.splitext(name)[1].lower() in MIME else None


# (path, mtime_ns, size) -> sha256: the pack rarely changes, hashing it on
# every manifest request would be wasted work.
_HASHES: Dict[Tuple[str, int, int], str] = {}


def _file_info(base: str, name: str) -> Optional[Dict[str, Any]]:
    path = os.path.join(base, name)
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not os.path.isfile(path) or st.st_size <= 0 or st.st_size > MAX_FILE_BYTES:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    digest = _HASHES.get(key)
    if digest is None:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            h.update(f.read())
        digest = h.hexdigest()
        _HASHES[key] = digest
    return {"file": name, "size": st.st_size, "sha256": digest}


def load_pack() -> Optional[Dict[str, Any]]:
    """The validated pack, or None (no `EARCONS_DIR`, no manifest, nothing playable).

    Unknown events, unsafe names and missing or oversized files are dropped
    (logged), so a typo in the manifest never breaks the endpoint."""
    return _read_pack()[0]


def cue_texts() -> List[str]:
    """What the cues of the pack say (the optional `text` of its entries)."""
    return _read_pack()[1]


def _read_pack() -> Tuple[Optional[Dict[str, Any]], List[str]]:
    base = pack_dir()
    if not base:
        return None, []
    try:
        with open(os.path.join(base, MANIFEST), encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        # once per directory: this runs at every voice transcript (SPEC §174)
        if base not in _MISSING_WARNED:
            _MISSING_WARNED.add(base)
            log.warning("earcons: %s has no %s (EARCONS_DIR points to a missing pack: cues off)",
                        base, MANIFEST)
        return None, []
    except (OSError, ValueError):
        log.exception("earcons: manifest unreadable in %s", base)
        return None, []
    if not isinstance(raw, dict) or not isinstance(raw.get("events"), dict):
        log.warning("earcons: manifest without an 'events' object")
        return None, []
    events: Dict[str, List[Dict[str, Any]]] = {}
    texts: List[str] = []
    for ev, names in raw["events"].items():
        if ev not in EVENTS:
            log.warning("earcons: unknown event %r ignored", ev)
            continue
        if isinstance(names, str):
            names = [names]
        files: List[Dict[str, Any]] = []
        for entry in names if isinstance(names, list) else []:
            n, when = _entry(entry, ev)
            safe = _safe_name(n)
            info = _file_info(base, safe) if safe else None
            if info is None:
                log.warning("earcons: %r (event %s) skipped: bad name, missing or too big", n, ev)
                continue
            if when:
                info = {**info, "when": when}
            text = entry.get("text") if isinstance(entry, dict) else None
            if isinstance(text, str) and text.strip() and text.strip()[:200] not in texts:
                texts.append(text.strip()[:200])
            if all(x["file"] != safe for x in files):
                files.append(info)
            if len(files) >= MAX_FILES_PER_EVENT:
                break
        if files:
            events[ev] = files
    if not events:
        return None, []
    name = raw.get("name") if isinstance(raw.get("name"), str) else ""
    body = json.dumps(events, sort_keys=True)
    version = hashlib.sha256(f"{name}\n{body}".encode()).hexdigest()[:16]
    return {"name": name[:80], "version": version, "events": events}, texts


def _entry(entry: Any, event: str) -> Tuple[Any, List[str]]:
    """A manifest entry: a plain name, or `{"file": name, "when": parts}`."""
    if not isinstance(entry, dict):
        return entry, []
    raw = entry.get("when")
    if isinstance(raw, str):
        raw = [raw]
    when: List[str] = []
    for w in raw if isinstance(raw, list) else []:
        part = w.strip().lower() if isinstance(w, str) else None
        if part in DAY_PARTS:
            if part not in when:
                when.append(part)
        else:
            log.warning("earcons: unknown 'when' %r (event %s) ignored", w, event)
    return entry.get("file"), when


def _files(pack: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {f["file"]: f for files in pack["events"].values() for f in files}


# ── who may use it ──────────────────────────────────────────────────────────

def allowed(p: Principal) -> bool:
    """A person in `EARCONS_USERS` (empty = the installation's owner)."""
    return authz.is_owner(p, OWNERS_VAR)


# ── per-person flag ─────────────────────────────────────────────────────────

def _store() -> str:
    return os.getenv("EARCONS_PREFS_STORE", "/data/earcons_prefs.json")


def _load() -> Dict[str, Any]:
    try:
        with open(_store(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("earcons preferences unreadable: %s", _store())
        return {}


def _save(data: Dict[str, Any]) -> None:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def enabled(user_id: str) -> bool:
    mine = (_load().get("users") or {}).get(user_id) or {}
    return mine.get("enabled") is True


async def set_enabled(user_id: str, value: bool) -> None:
    async with _LOCK:
        data = _load()
        data.setdefault("users", {}).setdefault(user_id, {})["enabled"] = bool(value)
        _save(data)


# ── the cue heard as the user ───────────────────────────────────────────────

def strip_cue_echo(p: Principal, text: str) -> str:
    """A voice turn's transcript without a cue heard at its start or end
    (SPEC §41.3), for a person whose pack is on (the only ones whose phone
    plays cues). The phone already keeps the cue's audio out of the turn:
    this catches what gets through anyway. Logged when it removes something."""
    if not text or not allowed(p) or not enabled(p.user_id):
        return text
    cues = cue_texts()
    if not cues:
        return text
    out, cue = stt_filter.strip_cue_echo(text, cues)
    if cue is not None:
        log.info("earcons: removed the cue %r from a voice transcript (%d -> %d chars)",
                 cue[:40], len(text), len(out))
    return out


# ── routes ──────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/earcons")


def _view(p: Principal) -> Dict[str, Any]:
    pack = load_pack() if allowed(p) else None
    if pack is None:
        return {"available": False, "enabled": False, "pack": None}
    return {"available": True, "enabled": enabled(p.user_id), "pack": pack}


def _etag(payload: Dict[str, Any]) -> str:
    return '"' + hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32] + '"'


def _matches(request: Request, etag: str) -> bool:
    got = request.headers.get("if-none-match") or ""
    return any(t.strip() in (etag, "*") for t in got.split(",")) if got else False


@router.get("")
async def get_earcons(request: Request, p: Principal = Depends(require_principal)):
    """The caller's view: `available` (a pack exists and they may use it),
    `enabled` (their own choice, default false) and the pack's manifest."""
    view = _view(p)
    etag = _etag(view)
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if _matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=json.dumps(view), media_type="application/json", headers=headers)


class PrefsIn(BaseModel):
    enabled: bool


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    if req.enabled and _view(p)["available"] is False:
        raise ApiError(404, "earcons.unavailable", "no earcon pack is available for this profile")
    await set_enabled(p.user_id, req.enabled)
    return _view(p)


@router.get("/files/{name}")
async def get_file(name: str, request: Request, p: Principal = Depends(require_principal)):
    """One file of the pack, only if the manifest lists it (by basename)."""
    pack = load_pack() if allowed(p) else None
    info = _files(pack).get(name) if pack else None
    if info is None:
        raise ApiError(404, "earcons.not_found", "no such earcon")
    etag = f'"{info["sha256"]}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=86400"}
    if _matches(request, etag):
        return Response(status_code=304, headers=headers)
    with open(os.path.join(pack_dir(), info["file"]), "rb") as f:
        data = f.read()
    media = MIME[os.path.splitext(info["file"])[1].lower()]
    return Response(content=data, media_type=media, headers=headers)
