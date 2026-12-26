# SPDX-License-Identifier: MPL-2.0
"""One voice profile per person, shared by all of their devices (SPEC §850.6).

The profile is what the speaker gate (§850) compares a voice against: a few embeddings (numbers, never audio), the
id of the model that made them, and the language / condition of each. It is biometric data, so:

* it belongs to ONE authenticated `user_id` and `GET`/`PUT`/`DELETE /v1/app/voice-profile` only ever touch the
  caller's own row: there is no id in the URL, no admin route and no listing; a work-space or shared-folder
  principal is refused (the profile is the person's, not the space's);
* it is encrypted at rest (AES-256-GCM, the same key ring as the MCP and vault secrets, `MCP_SECRET_KEY[_FILE]`),
  bound to the user id as AAD: a row copied under another user id fails to open. Without a key nothing is stored
  (fail closed, `503`);
* it is never logged (one audit line per write/delete with the user id and counts, never a number of the vector),
  never indexed in the Brain, never sent to a model;
* deleting it is final: `DELETE` removes the row and `secure_delete` overwrites the freed pages. The user erasure
  sweep (`erase.py`) removes it too (the table has a `user_id` column).

Merge rule (the same one the apps use, `SpeakerProfileMerge`): per language the side whose newest centroid is
newer wins that whole language, and the languages of both sides are kept (`replace: true` skips the merge: it is
how a device removes a language everywhere). A different `modelId` cannot be merged
(embeddings of different models are not comparable): the newer side replaces the other whole.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import datadir
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..mcp_client import crypto

audit = logging.getLogger("brain-assist.voice_profile.audit")
router = APIRouter(prefix="/v1/app")

MAX_CENTROIDS = 64
MAX_DIM = 1024
MAX_LANG = 16
CONDITIONS = ("normal", "quiet", "loud", "far", "noisy")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_profile (
  user_id TEXT PRIMARY KEY, enc TEXT NOT NULL, model_id TEXT NOT NULL,
  centroids INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""
# One counter per person for the whole voice profile (speaker half here, wake-word half in wake_profile.py): the
# devices poll it to know when to fetch again (docs/dev/voice-profile.md). Holds no biometric data.
_META = """
CREATE TABLE IF NOT EXISTS voice_meta (
  user_id TEXT PRIMARY KEY, version INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""


def path() -> str:
    return os.getenv("VOICE_PROFILE_STORE", "").strip() or os.path.join(datadir.data_dir(), "voice-profile.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA secure_delete=ON")
    c.execute(_SCHEMA)
    c.execute(_META)
    return c


def version(user_id: str) -> int:
    """The person's profile counter (0 = never written)."""
    c = _db()
    try:
        r = c.execute("SELECT version FROM voice_meta WHERE user_id=?", (user_id,)).fetchone()
        return int(r["version"]) if r else 0
    finally:
        c.close()


def bump(user_id: str) -> int:
    """Count one change of the person's voice profile; returns the new version."""
    c = _db()
    try:
        with c:
            c.execute("INSERT INTO voice_meta (user_id, version, updated_at) VALUES (?,1,?) "
                      "ON CONFLICT(user_id) DO UPDATE SET version=version+1, updated_at=excluded.updated_at",
                      (user_id, int(time.time() * 1000)))
        return int(c.execute("SELECT version FROM voice_meta WHERE user_id=?", (user_id,)).fetchone()["version"])
    finally:
        c.close()


def _aad(user_id: str) -> str:
    return f"voice-profile:{user_id}"


class Centroid(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lang: str = Field(min_length=1, max_length=MAX_LANG)
    condition: str = Field(min_length=1, max_length=16)
    vector: List[float] = Field(min_length=1, max_length=MAX_DIM)
    addedAt: int = Field(ge=0)


class Profile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    modelId: str = Field(min_length=1, max_length=96)
    consentAt: int = Field(ge=0)
    centroids: List[Centroid] = Field(default_factory=list, max_length=MAX_CENTROIDS)
    dim: int = Field(default=0, ge=0, le=MAX_DIM)


class PutBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: Profile
    #: true = this IS the whole profile (a language was deleted on a device): no merge with what is stored.
    replace: bool = False


def _check(p: Profile) -> None:
    # opt-in is recorded with every write (a stored row of an older version may still hold 0: reading never fails on it)
    if p.consentAt <= 0:
        raise ApiError(422, "voice_profile.consent", "a voice profile needs the person's consent (consentAt)")
    dims = {len(c.vector) for c in p.centroids}
    if len(dims) > 1:
        raise ApiError(422, "voice_profile.dim", "all vectors of a profile have the same length")
    for c in p.centroids:
        if c.condition not in CONDITIONS and c.condition != "free":
            raise ApiError(422, "voice_profile.condition", "unknown condition")
        if not all(math.isfinite(x) for x in c.vector):
            raise ApiError(422, "voice_profile.vector", "vectors are finite numbers")


def newest(p: Profile, lang: str) -> int:
    return max((c.addedAt for c in p.centroids if c.lang == lang), default=0)


def merge(old: Optional[Profile], new: Profile) -> Profile:
    """Per language the newer side wins; languages of both are kept. A different model: the newer side replaces."""
    if old is None or not old.centroids:
        return new
    if not new.centroids:
        return old
    if old.modelId != new.modelId:
        o = max(c.addedAt for c in old.centroids)
        n = max(c.addedAt for c in new.centroids)
        return new if n >= o else old
    langs = sorted({c.lang for c in old.centroids} | {c.lang for c in new.centroids})
    out: List[Centroid] = []
    for lang in langs:
        side = new if newest(new, lang) >= newest(old, lang) else old
        out += [c for c in side.centroids if c.lang == lang]
    return Profile(modelId=new.modelId, consentAt=max(old.consentAt, new.consentAt), centroids=out,
                   dim=new.dim or old.dim)


def load(user_id: str) -> Optional[Profile]:
    c = _db()
    try:
        r = c.execute("SELECT enc FROM voice_profile WHERE user_id=?", (user_id,)).fetchone()
    finally:
        c.close()
    if not r:
        return None
    try:
        text = crypto.decrypt_bound(r["enc"], _aad(user_id))
    except crypto.SecretError:
        text = None
    if not text:
        raise ApiError(500, "voice_profile.unreadable", "the stored profile cannot be opened (key changed?)")
    return Profile.model_validate_json(text)


def _updated(user_id: str) -> int:
    c = _db()
    try:
        r = c.execute("SELECT updated_at FROM voice_profile WHERE user_id=?", (user_id,)).fetchone()
        return int(r["updated_at"]) if r else 0
    finally:
        c.close()


def save(user_id: str, prof: Profile, count: bool = True) -> int:
    try:
        enc = crypto.encrypt_bound(prof.model_dump_json(), _aad(user_id))
    except crypto.SecretError as e:
        raise ApiError(503, "voice_profile.no_key", str(e))
    now = int(time.time() * 1000)
    c = _db()
    try:
        with c:
            c.execute("INSERT INTO voice_profile (user_id, enc, model_id, centroids, updated_at) VALUES (?,?,?,?,?) "
                      "ON CONFLICT(user_id) DO UPDATE SET enc=excluded.enc, model_id=excluded.model_id, "
                      "centroids=excluded.centroids, updated_at=excluded.updated_at",
                      (user_id, enc, prof.modelId, len(prof.centroids), now))
    finally:
        c.close()
    audit.info("VOICE_PROFILE put user=%s centroids=%d", user_id, len(prof.centroids))
    if count:
        bump(user_id)
    return now


def remove(user_id: str, count: bool = True) -> bool:
    c = _db()
    try:
        with c:
            n = c.execute("DELETE FROM voice_profile WHERE user_id=?", (user_id,)).rowcount
        c.execute("VACUUM")
    finally:
        c.close()
    audit.info("VOICE_PROFILE delete user=%s existed=%s", user_id, bool(n))
    if n and count:
        bump(user_id)
    return bool(n)


def _owner(p: Principal) -> str:
    """The caller's own account; a work space or a shared folder is not a person."""
    if p.space is not None or p.shared_folder:
        raise ApiError(403, "voice_profile.personal_only", "a voice profile belongs to a person, not to a space")
    return p.user_id


def device_owner(p: Principal) -> str:
    """Like `_owner`, and only for a DEVICE token: the person's app token (`app-...`) or a phone registered as an
    approver. The profile carries the voiceprint and the raw wake-word recordings, so a CLI, desktop-agent or
    automation token of the same person (or a web login, which has no device) does not get them."""
    uid = _owner(p)
    from .. import ops_devices
    name = (p.token_name or "").strip().lower()
    if p.unrestricted or not name or not (name.startswith("app-") or ops_devices.has(p, "approve")):
        raise ApiError(403, "voice_profile.device_only", "the voice profile is only available to the person's own app")
    return uid


#: One writer at a time per process for the check-version / merge / save / bump sequence of a profile write.
WRITE_LOCK = threading.RLock()


def _out(user_id: str, prof: Profile) -> Dict[str, Any]:
    return {"profile": json.loads(prof.model_dump_json()), "updatedAt": _updated(user_id)}


@router.get("/voice-profile")
def get_profile(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    uid = device_owner(p)
    prof = load(uid)
    if prof is None:
        raise ApiError(404, "voice_profile.none", "no voice profile")
    return _out(uid, prof)


@router.put("/voice-profile")
def put_profile(body: PutBody, request: Request, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    uid = device_owner(p)
    _check(body.profile)
    with WRITE_LOCK:
        # `If-Match` is honoured when sent (412 on a stale version); without it the per-language merge below is what
        # keeps two devices from overwriting each other, and the read-merge-write is one step under the lock
        im = request.headers.get("if-match", "").strip()
        if im and im != "*" and im != f'"v{version(uid)}"':
            raise ApiError(412, "voice_profile.version", "the profile changed on another device: fetch it and retry")
        merged = body.profile if body.replace else merge(load(uid), body.profile)
        save(uid, merged)
    return _out(uid, merged)


@router.delete("/voice-profile")
def delete_profile(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    return {"deleted": remove(_owner(p))}
