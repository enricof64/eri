# SPDX-License-Identifier: MPL-2.0
"""`/v1/me/wake-word` and `/v1/me/voice-profile`: the person's custom wake word and the one profile document that
all of their devices fetch (contract: docs/dev/voice-profile.md).

The speaker half is `profile.py` (SPEC §850.6, `/v1/app/voice-profile`, unchanged). This module adds:

* the wake-word enrolment (name, a few short samples, tuning) stored like the speaker half: one row per `user_id`,
  encrypted at rest (AES-256-GCM, key ring of the vault secrets, bound to the user id), fail closed without a key,
  never logged, never indexed, never sent to a model, opt-in (`consentAt`), final on delete, swept by the erase flow
  (the table has a `user_id` column) and left out of the data export unless it asks for the voice data;
* one version counter per person (`voice_meta`), bumped by every change of either half: devices poll it with
  `ETag` / `If-None-Match` or `?since=N`;
* the generator endpoint that turns the person's assistant name into keyword lines (`wake_word.py`).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..auth import Principal, require_principal
from ..errors import ApiError, body as _err_body
from ..mcp_client import crypto
from . import profile as sp
from . import wake_word as ww

audit = logging.getLogger("brain-assist.voice_profile.audit")
router = APIRouter(prefix="/v1/me")

MAX_BODY = 2 * 1024 * 1024
MAX_SAMPLES = 8
MAX_SAMPLE_BYTES = 192 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
MIN_MS, MAX_MS = 200, 10_000
MAX_LINES = 16
CONTENT_TYPES = ("audio/wav", "audio/x-wav", "audio/flac", "audio/ogg", "audio/opus", "audio/webm", "audio/mp4",
                 "audio/aac")
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
PLATFORM_NAME = "ERI"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS wake_enrolment (
  user_id TEXT PRIMARY KEY, enc TEXT NOT NULL, samples INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""


# ── names ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _clean_name(raw: Any) -> Optional[str]:
    """The assistant-name rules (packages/brain_core/assistant_name.py): NFC, 1 to 24 characters, letters, marks, digits,
    space, hyphen and apostrophes only, at least one letter. The brain-assist image ships only a few brain_core
    files (tests/test_image_imports.py), so the rules are repeated here; reserved words are the name setting's to
    refuse and what the keyword model cannot spell is the generator's."""
    import unicodedata
    if not isinstance(raw, str):
        return None
    s = " ".join(unicodedata.normalize("NFC", raw).split(" "))
    s = " ".join(w for w in s.split(" ") if w)
    if not s or len(s) > 24 or not any(unicodedata.category(c)[0] == "L" for c in s):
        return None
    if any(not (c == " " or c in "-'’" or unicodedata.category(c)[0] in ("L", "M") or
                unicodedata.category(c) == "Nd") for c in s):
        return None
    return s


def assistant_name_of(user_id: str) -> str:
    """The person's assistant name: their own, else the instance's, else ERI (the contract of `config.assistant_name`)."""
    from .. import config
    try:
        raw = config.assistant_name(user_id)  # type: ignore[call-arg]
    except TypeError:
        raw = config.assistant_name()
    return _clean_name(raw) or PLATFORM_NAME


# ── storage ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _aad(user_id: str) -> str:
    return f"wake-enrolment:{user_id}"


def _db():
    c = sp._db()
    c.execute(_SCHEMA)
    return c


class Sample(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(max_length=40)
    contentType: str = Field(max_length=64)
    durationMs: int
    createdAt: int = Field(ge=0)
    data: str = Field(max_length=2 * MAX_SAMPLE_BYTES)  # base64 text: 4/3 of the bytes, checked decoded below


class Tuning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    boost: float
    threshold: float


class WakeWord(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(max_length=80)
    consentAt: int
    samples: List[Sample] = Field(default_factory=list, max_length=MAX_SAMPLES)
    tuning: Optional[Tuning] = None
    extraLines: List[str] = Field(default_factory=list, max_length=MAX_LINES)


class PutBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speaker: Optional[sp.Profile] = None
    replaceSpeaker: bool = False
    wakeWord: Optional[WakeWord] = None


def _check_wake(w: WakeWord) -> WakeWord:
    if w.consentAt <= 0:
        raise ApiError(422, "voice_profile.consent", "a wake-word enrolment needs the person's consent (consentAt)")
    name = _clean_name(w.name)
    if not name:
        raise ApiError(422, "voice_profile.name", "not an acceptable assistant name")
    if w.tuning is not None and not (0.5 <= w.tuning.boost <= 6.0 and 0.01 <= w.tuning.threshold <= 0.5):
        raise ApiError(422, "voice_profile.tuning", "boost 0.5 to 6.0, threshold 0.01 to 0.5")
    for ln in w.extraLines:
        if not ww._TOKEN_LINE.match(ln or "") or len(ln) > 120:
            raise ApiError(422, "voice_profile.lines", "keyword lines are BPE pieces separated by spaces")
    total, seen = 0, set()
    for s in w.samples:
        if not _ID.match(s.id) or s.id in seen:
            raise ApiError(422, "voice_profile.samples", "sample ids are short, unique and lower case")
        seen.add(s.id)
        if s.contentType.split(";")[0].strip().lower() not in CONTENT_TYPES:
            raise ApiError(422, "voice_profile.content_type", "unsupported audio content type")
        if not MIN_MS <= s.durationMs <= MAX_MS:
            raise ApiError(422, "voice_profile.samples", "a sample lasts 200 ms to 10 s")
        try:
            n = len(base64.b64decode(s.data, validate=True))
        except (binascii.Error, ValueError):
            raise ApiError(422, "voice_profile.samples", "sample data is not base64")
        if n == 0 or n > MAX_SAMPLE_BYTES:
            raise ApiError(422, "voice_profile.samples", "a sample is 1 byte to 192 KiB")
        total += n
    if total > MAX_TOTAL_BYTES:
        raise ApiError(422, "voice_profile.samples", "the samples together are at most 1 MiB")
    return w.model_copy(update={"name": name,
                                "samples": [s.model_copy(update={"contentType": s.contentType.split(";")[0].strip().lower()})
                                            for s in w.samples]})


def load_wake(user_id: str) -> Optional[WakeWord]:
    c = _db()
    try:
        r = c.execute("SELECT enc FROM wake_enrolment WHERE user_id=?", (user_id,)).fetchone()
    finally:
        c.close()
    if not r:
        return None
    try:
        text = crypto.decrypt_bound(r["enc"], _aad(user_id))
    except crypto.SecretError:
        text = None
    if not text:
        raise ApiError(500, "voice_profile.unreadable", "the stored enrolment cannot be opened (key changed?)")
    return WakeWord.model_validate_json(text)


def _save_wake(user_id: str, w: WakeWord) -> None:
    try:
        enc = crypto.encrypt_bound(w.model_dump_json(), _aad(user_id))
    except crypto.SecretError as e:
        raise ApiError(503, "voice_profile.no_key", str(e))
    c = _db()
    try:
        with c:
            c.execute("INSERT INTO wake_enrolment (user_id, enc, samples, updated_at) VALUES (?,?,?,?) "
                      "ON CONFLICT(user_id) DO UPDATE SET enc=excluded.enc, samples=excluded.samples, "
                      "updated_at=excluded.updated_at",
                      (user_id, enc, len(w.samples), int(time.time() * 1000)))
    finally:
        c.close()
    audit.info("WAKE_ENROLMENT put user=%s samples=%d", user_id, len(w.samples))


def _remove_wake(user_id: str) -> bool:
    c = _db()
    try:
        with c:
            n = c.execute("DELETE FROM wake_enrolment WHERE user_id=?", (user_id,)).rowcount
        c.execute("VACUUM")
    finally:
        c.close()
    audit.info("WAKE_ENROLMENT delete user=%s existed=%s", user_id, bool(n))
    return bool(n)


# ── documents ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _etag(version: int) -> str:
    return f'"v{version}"'


def _wake_name_marker(uid: str, wake: Optional[WakeWord]) -> Dict[str, Any]:
    """`wakeName`: the name the assistant has NOW, the one the stored enrolment was recorded for, and whether they
    differ (a rename leaves the enrolment behind: the person must record the new name again). Computed per response,
    not stored, so it is right after a rename made anywhere; the version/ETag does not move with it."""
    current = assistant_name_of(uid)
    enrolled = wake.name if wake else None
    return {"current": current, "enrolled": enrolled,
            "stale": bool(enrolled) and enrolled.casefold() != current.casefold()}


def _document(uid: str, speaker: Optional[sp.Profile], wake: Optional[WakeWord]) -> Dict[str, Any]:
    return {"version": sp.version(uid), "updatedAt": max(sp._updated(uid), _wake_updated(uid)),
            "speaker": json.loads(speaker.model_dump_json()) if speaker else None,
            "wakeWord": json.loads(wake.model_dump_json()) if wake else None,
            "wakeName": _wake_name_marker(uid, wake)}


def _wake_updated(uid: str) -> int:
    c = _db()
    try:
        r = c.execute("SELECT updated_at FROM wake_enrolment WHERE user_id=?", (uid,)).fetchone()
        return int(r["updated_at"]) if r else 0
    finally:
        c.close()


def _owner(p: Principal) -> str:
    return sp._owner(p)


def _not_modified(request: Request, tag: str) -> bool:
    inm = request.headers.get("if-none-match", "")
    return bool(inm) and any(t.strip().removeprefix("W/") == tag.removeprefix("W/") or t.strip() == "*"
                             for t in inm.split(","))


@router.get("/voice-profile")
def get_voice_profile(request: Request, since: Optional[int] = Query(None, ge=0),
                      p: Principal = Depends(require_principal)):
    uid = sp.device_owner(p)          # the document carries the voiceprint and the raw wake-word recordings
    ver = sp.version(uid)
    tag = _etag(ver)
    speaker, wake = sp.load(uid), load_wake(uid)
    if speaker is None and wake is None:
        return JSONResponse(_err_body("voice_profile.none", "no voice profile"), status_code=404,
                            headers={"X-Voice-Profile-Version": str(ver), "Cache-Control": "no-store"})
    if _not_modified(request, tag) or (since is not None and since >= ver):
        return Response(status_code=304, headers={"ETag": tag, "Cache-Control": "no-store"})
    return JSONResponse(_document(uid, speaker, wake), headers={"ETag": tag, "Cache-Control": "no-store"})


@router.put("/voice-profile")
async def put_voice_profile(request: Request, p: Principal = Depends(require_principal)):
    uid = sp.device_owner(p)
    # the size is judged BEFORE the body is read: by the declared length, then while streaming
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        raise ApiError(413, "voice_profile.too_large", "the profile is over 2 MiB")
    chunks: List[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise ApiError(413, "voice_profile.too_large", "the profile is over 2 MiB")
        chunks.append(chunk)
    raw = b"".join(chunks)
    try:
        body = PutBody.model_validate_json(raw or b"{}")
    except ValidationError as e:
        # field names only: never echo values (they are biometric)
        where = ",".join(sorted({".".join(str(x) for x in err["loc"][:2]) for err in e.errors()}))[:200]
        raise ApiError(422, "voice_profile.invalid", f"invalid body at {where}")
    fields = body.model_fields_set
    with sp.WRITE_LOCK:        # check the version, write both halves and bump: one step, no other writer in between
        ver = sp.version(uid)
        im = request.headers.get("if-match", "").strip()
        if not im and ver > 0:
            # a profile already exists: a write must say which version it was made from (428), or a device
            # that has not fetched yet would overwrite another's. `*` is an explicit «whatever is there».
            raise ApiError(428, "voice_profile.if_match_required", "send If-Match with the version you fetched")
        if im and im != "*" and im != _etag(ver):
            raise ApiError(412, "voice_profile.version", "the profile changed on another device: fetch it and retry")
        changed = False
        if "speaker" in fields:
            if body.speaker is None:
                changed |= sp.remove(uid, count=False)
            else:
                sp._check(body.speaker)
                merged = body.speaker if body.replaceSpeaker else sp.merge(sp.load(uid), body.speaker)
                sp.save(uid, merged, count=False)
                changed = True
        if "wakeWord" in fields:
            if body.wakeWord is None:
                changed |= _remove_wake(uid)
            else:
                _save_wake(uid, _check_wake(body.wakeWord))
                changed = True
        if changed:
            sp.bump(uid)
        speaker, wake = sp.load(uid), load_wake(uid)
        doc = _document(uid, speaker, wake)
    return JSONResponse(doc, headers={"ETag": _etag(doc["version"]), "Cache-Control": "no-store"})


@router.delete("/voice-profile")
def delete_voice_profile(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    uid = _owner(p)
    a = sp.remove(uid, count=False)
    b = _remove_wake(uid)
    if a or b:
        sp.bump(uid)
    return {"deleted": bool(a or b), "version": sp.version(uid)}


# ── wake word ────────────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/wake-word")
def get_wake_word(request: Request, name: Optional[str] = Query(None, max_length=200),
                  p: Principal = Depends(require_principal)):
    uid = _owner(p)
    if name is not None:
        shown = _clean_name(name)
        if not shown:
            raise ApiError(422, "wake_word.name", "not an acceptable assistant name")
        wake = None
    else:
        shown = assistant_name_of(uid)
        wake = load_wake(uid)
    mine = wake if (wake is not None and wake.name.casefold() == shown.casefold()) else None
    out: Dict[str, Any] = {
        "generator": ww.GENERATOR_VERSION, "name": shown, "enrolled": mine is not None,
        "profileVersion": sp.version(uid),
        "pack": {"id": ww.PACK_ID, "bpeSha256": ww.bpe_sha256()},
        "fallback": {"id": "eri", "label": f"Hey {PLATFORM_NAME}"},
    }
    if shown.casefold() == PLATFORM_NAME.casefold():
        out.update(source="default", label=f"Hey {PLATFORM_NAME}", keywords=None, lines=[], skipped=[])
    else:
        try:
            g = ww.generate(shown, mine.extraLines if mine else None,
                            mine.tuning.model_dump() if mine and mine.tuning else None)
        except ww.WakeWordError as e:
            raise ApiError(422, e.code, str(e))
        out.update(source="custom", label=g["label"], keywords=g["keywords"], lines=g["lines"], skipped=g["skipped"])
    tag = 'W/"w' + hashlib.sha1(json.dumps(out, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16] + '"'
    if _not_modified(request, tag):
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(out, headers={"ETag": tag, "Cache-Control": "no-store"})
