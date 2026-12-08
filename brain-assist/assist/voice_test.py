# SPDX-License-Identifier: AGPL-3.0-only
"""Voice test sessions (SPEC §850.7): the phone's «Registra sessione di test» files, sent on purpose.

The phone records a test session as a WAV (16 kHz mono, microphone audio) plus a text log, in
Download/ERI-voce-test/. Nothing leaves the phone unless the person taps «Invia al server» (or turned
on the opt-in «invia da solo»). This router is where those files land, so `scripts/voice-eval` can be
run on them on the server (Whisper, the replay script).

Rules, all enforced here and not on the phone:

* the person's own token: files go under `<VOICE_TEST_DIR>/<user_id>/` and a person lists and deletes
  only their own; there is no admin read path;
* only `voce-YYYYMMDD-HHMMSS.wav` and `voce-YYYYMMDD-HHMMSS.log.txt` names, nothing else, never a path;
  the body is checked for what it claims to be (RIFF/WAVE header, UTF-8 text);
* a hard size cap per file (`VOICE_TEST_MAX_MB`, default 200) enforced while streaming;
* a retention (`VOICE_TEST_RETENTION_DAYS`, default 30): older files are deleted when anyone touches
  the endpoint and at startup;
* never indexed: nothing here calls the Brain, the RAG, the memory or the ingest; the audio holds other
  people's voices. Logs record counts and names, never content.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import time
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Request

from . import datadir
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.voice-test")
router = APIRouter(prefix="/v1/app/voice-test")

NAME_RE = re.compile(r"^voce-\d{8}-\d{6}\.(wav|log\.txt)$")
_UID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
CHUNK = 1 << 20


def base_dir() -> str:
    return (os.getenv("VOICE_TEST_DIR", "").strip() or os.path.join(datadir.data_dir(), "voice-test"))


def max_bytes() -> int:
    try:
        return max(1, int(float(os.getenv("VOICE_TEST_MAX_MB", "200")) * 1024 * 1024))
    except ValueError:
        return 200 * 1024 * 1024


def retention_days() -> float:
    try:
        return max(0.0, float(os.getenv("VOICE_TEST_RETENTION_DAYS", "30")))
    except ValueError:
        return 30.0


def _user_dir(user_id: str, create: bool = False) -> str:
    uid = (user_id or "").strip().lower()
    if not _UID_RE.match(uid):
        raise ApiError(403, "voice_test.user", "this profile cannot store voice test files")
    d = os.path.join(base_dir(), uid)
    if create:
        os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def purge(now: float | None = None) -> int:
    """Deletes every file older than the retention, for every user. Returns how many."""
    days = retention_days()
    root = base_dir()
    if days <= 0 or not os.path.isdir(root):
        return 0
    cutoff = (now if now is not None else time.time()) - days * 86400
    n = 0
    for uid in os.listdir(root):
        d = os.path.join(root, uid)
        if not os.path.isdir(d) or os.path.islink(d):
            continue
        for name in os.listdir(d):
            f = os.path.join(d, name)
            try:
                if (NAME_RE.match(name) or name.endswith(".part")) and os.path.isfile(f) and not os.path.islink(f) \
                        and os.path.getmtime(f) < cutoff:
                    os.remove(f)
                    n += 1
            except OSError:
                continue
    if n:
        log.info("voice-test: %d expired file(s) deleted", n)
    return n


def erase_user_files(scopes: List[str], dry_run: bool) -> int:
    """Hook of the erasure (GDPR art. 17): the person's voice test folder goes with the rest."""
    n = 0
    for s in scopes:
        try:
            d = _user_dir(s)
        except ApiError:
            continue
        if os.path.isdir(d) and not os.path.islink(d):
            n += sum(1 for _ in os.listdir(d))
            if not dry_run:
                shutil.rmtree(d, ignore_errors=True)
    return n


def _check_name(name: str) -> str:
    if not NAME_RE.match(name or ""):
        raise ApiError(422, "voice_test.name", "name must look like voce-YYYYMMDD-HHMMSS.wav or .log.txt")
    return name


def _looks_right(name: str, head: bytes) -> bool:
    if name.endswith(".wav"):
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        # the head may cut a multi-byte character in two: only a complete bad sequence is wrong
        return e.start >= len(head) - 3
    return b"\x00" not in head


@router.post("/files")
async def upload(request: Request, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    """Raw bytes in the body, the name in `X-File-Name`. The same name replaces the earlier upload."""
    name = _check_name(request.headers.get("x-file-name", ""))
    cap = max_bytes()
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > cap:
        raise ApiError(413, "voice_test.too_large", f"max {cap // (1024 * 1024)} MB per file")
    purge()
    d = _user_dir(p.user_id, create=True)
    final = os.path.join(d, name)
    tmp = final + ".part"
    size = 0
    head = b""
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                if not chunk:
                    continue
                if len(head) < 4096:
                    head += chunk[: 4096 - len(head)]
                size += len(chunk)
                if size > cap:
                    raise ApiError(413, "voice_test.too_large", f"max {cap // (1024 * 1024)} MB per file")
                out.write(chunk)
        if size == 0 or not _looks_right(name, head):
            raise ApiError(422, "voice_test.content", "the file is empty or is not what its name says")
        os.replace(tmp, final)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    log.info("voice-test: stored %s (%d bytes) for a user", name, size)   # no user id, no content
    return {"name": name, "bytes": size, "retention_days": retention_days()}


@router.get("/files")
async def list_files(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    purge()
    d = _user_dir(p.user_id)
    items: List[Dict[str, Any]] = []
    if os.path.isdir(d):
        for name in sorted(os.listdir(d)):
            f = os.path.join(d, name)
            if NAME_RE.match(name) and os.path.isfile(f) and not os.path.islink(f):
                st = os.stat(f)
                items.append({"name": name, "bytes": st.st_size, "modified": int(st.st_mtime)})
    return {"files": items, "retention_days": retention_days()}


@router.delete("/files/{name}")
async def delete_file(name: str, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _check_name(name)
    f = os.path.join(_user_dir(p.user_id), name)
    if not os.path.isfile(f) or os.path.islink(f):
        raise ApiError(404, "voice_test.not_found", "no such file")
    os.remove(f)
    return {"deleted": name}


@router.delete("/files")
async def delete_all(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    d = _user_dir(p.user_id)
    n = 0
    if os.path.isdir(d):
        for name in os.listdir(d):
            f = os.path.join(d, name)
            if (NAME_RE.match(name) or name.endswith(".part")) and os.path.isfile(f) and not os.path.islink(f):
                os.remove(f)
                n += 1
    return {"deleted": n}
