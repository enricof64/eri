# SPDX-License-Identifier: MPL-2.0
"""The rules of the video calls, in one place (routes and the public page only call these).

    flag -> kill switch -> configured -> per-person rate -> active cap -> create
    join: host -> ip rate -> link token -> call state -> password (lockout) -> lobby -> guest cap -> room -> LiveKit token

Nothing here stores or logs an E2EE key; audit rows carry event codes and ids, never names.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import OrderedDict, deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from ..errors import ApiError
from . import livekit, pipeline, recorder, settings, store, tokens

log = logging.getLogger("brain-assist.video_calls")
NAME_MAX = 40
TITLE_MAX = 120
EVENTS_KEEP_S = 90 * 86400


class Limiter:
    """Sliding windows keyed by (name, key); bounded, oldest key evicted first. A refused hit is not counted."""

    def __init__(self, max_keys: int = 4096):
        self.max_keys = max_keys
        self._d: "OrderedDict[Tuple[str, str], Deque[float]]" = OrderedDict()

    def hit(self, name: str, key: str, limit: int, window_s: float, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        k = (name, key)
        q = self._d.get(k)
        if q is None:
            q = self._d[k] = deque()
        while q and q[0] <= now - window_s:
            q.popleft()
        self._d.move_to_end(k)
        while len(self._d) > self.max_keys:
            self._d.popitem(last=False)
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def full(self, name: str, key: str, limit: int, window_s: float, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        q = self._d.get((name, key))
        return bool(q) and len([t for t in q if t > now - window_s]) >= limit

    def note(self, name: str, key: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        self._d.setdefault((name, key), deque()).append(now)

    def reset(self) -> None:
        self._d.clear()


LIMITS = Limiter()


def guard() -> None:
    if not settings.enabled():
        raise ApiError(404, "video.off", "video calls are not enabled on this server")


def capability() -> Dict[str, bool]:
    """What the apps read (`video_calls`, `video_calls_e2ee_off`): on only when the feature is switched on AND usable."""
    on = settings.enabled() and settings.configured() and not store.killed()
    return {"video_calls": bool(on), "video_calls_e2ee_off": bool(on and settings.e2ee_off_allowed())}


def ready() -> None:
    guard()
    if not settings.configured():
        raise ApiError(503, "video.not_configured", "video calls are enabled but not configured (see docs/operate/video-calls.md)")
    if store.killed():
        raise ApiError(403, "video.killed", "video calls are switched off by an administrator")


# ── host side ────────────────────────────────────────────────────────────────

def _features(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"e2ee": bool(row["e2ee"]), "password": bool(row["pw_hash"]), "lobby": bool(row["lobby"]),
            "recording": row["recording"], "recording_indicator": bool(row["rec_indicator"]),
            "max_participants": int(row["max_participants"])}


def _links(row: Dict[str, Any], key: Optional[str], *, host: bool, guest: bool) -> Dict[str, str]:
    base = settings.base_url()
    frag = f"#{key}" if key else ""
    out: Dict[str, str] = {}
    exp = int(row["expires"])
    if host:
        out["host_url"] = f"{base}/c/{row['id']}?t={tokens.sign_link(row['id'], 'h', 0, exp)}{frag}"
    if guest:
        out["guest_url"] = f"{base}/c/{row['id']}?t={tokens.sign_link(row['id'], 'g', row['guest_gen'], exp)}{frag}"
    return out


def create(owner: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """The key lives only in the returned links: it is generated here and dropped when this function returns."""
    ready()
    now = time.time()
    if not LIMITS.hit("create", owner, settings.create_per_hour(), 3600, now):
        store.audit(owner, "blocked:rate")
        raise ApiError(429, "video.rate_limited", "too many calls created; try again later")
    active = store.q("SELECT COUNT(*) AS n FROM video_calls WHERE owner=? AND state='active' AND expires>?", (owner, now))[0]["n"]
    if active >= settings.max_active():
        store.audit(owner, "blocked:active_cap")
        raise ApiError(429, "video.too_many_active", "too many active calls: end one first")
    ttl = min(int(body.get("ttl_s") or settings.default_ttl_s()), settings.max_ttl_s())
    e2ee = body.get("e2ee") is not False
    if not e2ee and not settings.e2ee_off_allowed():
        raise ApiError(422, "video.e2ee_required", "calls on this server are always end-to-end encrypted")
    pw = (body.get("password") or "").strip()
    recording = body.get("recording") or "off"
    row = {"id": tokens.new_call_id(), "owner": owner, "title": (body.get("title") or "").strip()[:TITLE_MAX], "created": now,
           "expires": float(int(now) + ttl), "e2ee": 1 if e2ee else 0, "pw_hash": tokens.hash_password(pw) if pw else None,
           "lobby": 1 if body.get("lobby") else 0, "recording": recording,
           "rec_indicator": 0 if body.get("recording_indicator") is False else 1,
           "contact_ref": (body.get("contact_ref") or "")[:200], "guest_gen": 0,
           "max_participants": settings.max_participants()}
    cols = ",".join(row)
    store.x(f"INSERT INTO video_calls ({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
    store.audit(owner, "created", row["id"], now)
    key = tokens.new_e2ee_key() if e2ee else None
    out = {"call_id": row["id"], **_links(row, key, host=True, guest=True), "expires_at": int(row["expires"]),
           "features": _features(row)}
    return out


def owned(owner: str, call_id: str) -> Dict[str, Any]:
    """The call, if it is this person's. Unknown and somebody else's are the same 404."""
    row = store.get(call_id) if tokens.CALL_ID.match(call_id or "") else None
    if not row or row["owner"] != owner:
        raise ApiError(404, "video.not_found", "no such call")
    return row


def _public_row(row: Dict[str, Any], now: float) -> Dict[str, Any]:
    state = row["state"] if row["state"] != "active" or row["expires"] > now else "expired"
    rec = store.q("SELECT state FROM video_recordings WHERE call_id=? ORDER BY started DESC LIMIT 1", (row["id"],))
    lobby = store.q("SELECT COUNT(*) AS n FROM video_lobby WHERE call_id=? AND status='pending'", (row["id"],))[0]["n"]
    return {"call_id": row["id"], "title": row["title"], "state": state, "created_at": int(row["created"]),
            "expires_at": int(row["expires"]), "contact_ref": row["contact_ref"], "features": _features(row),
            "guests_joined": row["joins"], "lobby_pending": lobby,
            "recording_state": rec[0]["state"] if rec else "idle"}


async def status(owner: str, call_id: str) -> Dict[str, Any]:
    guard()
    row = owned(owner, call_id)
    out = _public_row(row, time.time())
    out["participants"] = await livekit.participant_count(call_id) if store.alive(row) and settings.configured() else None
    return out


def list_active(owner: str) -> List[Dict[str, Any]]:
    guard()
    now = time.time()
    rows = store.q("SELECT * FROM video_calls WHERE owner=? AND state='active' AND expires>? ORDER BY created DESC", (owner, now))
    return [_public_row(r, now) for r in rows]


async def end(owner: str, call_id: str, event: str = "ended") -> Dict[str, Any]:
    guard()
    row = owned(owner, call_id)
    if row["state"] == "active":
        store.x("UPDATE video_calls SET state='ended', ended=? WHERE id=?", (time.time(), call_id))
        store.x("UPDATE video_lobby SET status='denied', name='' WHERE call_id=? AND status='pending'", (call_id,))
        await _stop_recording_rows(call_id)
        store.audit(owner, event, call_id)
        if settings.configured():
            await livekit.delete_room(call_id)
    return {"call_id": call_id, "state": "ended"}


def rotate(owner: str, call_id: str, key: Optional[str]) -> Dict[str, Any]:
    """A new guest link; every older guest link stops working. The server does not have the E2EE key: the host's client sends
    the one from its own link (`e2ee_key`) so the new link can carry it; without it the link comes back without a fragment."""
    ready()
    row = owned(owner, call_id)
    if not store.alive(row):
        raise ApiError(410, "video.ended", "this call has ended")
    if key is not None and not tokens.E2EE_KEY.match(key):
        raise ApiError(422, "video.bad_key", "the encryption key is not valid")
    store.x("UPDATE video_calls SET guest_gen=guest_gen+1 WHERE id=?", (call_id,))
    row = store.get(call_id)
    store.audit(owner, "rotated", call_id)
    out = {"call_id": call_id, **_links(row, key if row["e2ee"] else None, host=False, guest=True),
           "expires_at": int(row["expires"])}
    out["e2ee_key_required"] = bool(row["e2ee"] and not key)
    return out


def lobby(owner: str, call_id: str) -> List[Dict[str, Any]]:
    guard()
    owned(owner, call_id)
    rows = store.q("SELECT wait_id, name, created FROM video_lobby WHERE call_id=? AND status='pending' ORDER BY created", (call_id,))
    return [{"wait_id": r["wait_id"], "name": r["name"], "waiting_s": int(time.time() - r["created"])} for r in rows]


def decide(owner: str, call_id: str, wait_id: str, admit: bool) -> Dict[str, Any]:
    guard()
    owned(owner, call_id)
    n = store.x("UPDATE video_lobby SET status=?, name='' WHERE wait_id=? AND call_id=? AND status='pending'",
                ("admitted" if admit else "denied", wait_id, call_id))
    if not n:
        raise ApiError(404, "video.not_found", "nobody is waiting with that id")
    store.audit(owner, "lobby_admit" if admit else "lobby_deny", call_id)
    return {"wait_id": wait_id, "status": "admitted" if admit else "denied"}


def set_killed(admin: str, value: bool) -> Dict[str, Any]:
    guard()
    store.set_killed(value)
    store.audit(admin, "kill_on" if value else "kill_off")
    return {"killed": store.killed()}


async def kill_all_rooms() -> int:
    n = 0
    for r in store.q("SELECT id FROM video_calls WHERE state='active'"):
        if await livekit.delete_room(r["id"]):
            n += 1
    return n


# ── recording (the host's button; the recorder backend is slice 2) ───────────

async def _stop_recording_rows(call_id: str) -> None:
    for r in store.q("SELECT id FROM video_recordings WHERE call_id=? AND state='recording'", (call_id,)):
        files = None
        if recorder.BACKEND is not None:
            try:
                files = await recorder.BACKEND.stop(r["id"])
            except Exception:  # noqa: BLE001
                log.warning("video recording %s: the recorder did not stop cleanly", r["id"])
        # `stopped` is what the processing step picks up once there are audio files; none (or a failed stop) leaves it as it is
        store.x("UPDATE video_recordings SET state='stopped', stopped=? WHERE id=?", (time.time(), r["id"]))
        if files:
            pipeline.register_tracks(r["id"], files)


async def fail_recording(rid: str, code: str) -> None:
    """A recorder that died: the row is `failed` with a code, the indicator goes off (nothing is recording any more)."""
    rows = store.q("SELECT call_id FROM video_recordings WHERE id=? AND state='recording'", (rid,))
    if not rows:
        return
    store.x("UPDATE video_recordings SET state='failed', stopped=?, error=? WHERE id=?", (time.time(), code, rid))
    call = store.get(rows[0]["call_id"])
    if call:
        store.audit(call["owner"], "recording_failed", call["id"])
        if store.alive(call):
            await livekit.set_metadata(call["id"], _room_metadata(False, True))


def _room_metadata(recording: bool, indicator: bool) -> str:
    return json.dumps({"rec": bool(recording and indicator)}, separators=(",", ":"))


async def recording(owner: str, call_id: str, action: str, *, key: Optional[str] = None, indicator: Optional[bool] = None,
                    row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Only the HOST presses it. Off unless `VIDEO_CALLS_RECORDING_ENABLED`; allowed only on a call created with `recording: host`;
    never "recording" without a recorder backend (503). The key, when the call is E2EE, comes from the host's client in this
    request and goes straight to the recorder: it is not stored."""
    ready()
    if not settings.recording_enabled():
        raise ApiError(404, "video.recording_off", "recording is not enabled on this server")
    row = row or owned(owner, call_id)
    if not store.alive(row):
        raise ApiError(410, "video.ended", "this call has ended")
    if row["recording"] != "host":
        raise ApiError(409, "video.recording_not_allowed", "this call was created without recording")
    if action not in ("start", "stop"):
        raise ApiError(422, "video.bad_action", "action must be start or stop")
    if indicator is not None:
        store.x("UPDATE video_calls SET rec_indicator=? WHERE id=?", (1 if indicator else 0, call_id))
        row = store.get(call_id)
    current = store.q("SELECT id FROM video_recordings WHERE call_id=? AND state='recording'", (call_id,))
    if action == "start":
        if current:
            return {"call_id": call_id, "recording_state": "recording", "recording_id": current[0]["id"]}
        if recorder.BACKEND is None:
            store.audit(owner, "blocked:recorder_unavailable", call_id)
            raise ApiError(503, "video.recorder_unavailable", "no recorder is installed on this server yet")
        if row["e2ee"]:
            if not key or not tokens.E2EE_KEY.match(key):
                raise ApiError(422, "video.key_required", "an end-to-end encrypted call needs the key from the host's link to be recorded")
        rid = "vr_" + uuid.uuid4().hex[:20]
        store.x("INSERT INTO video_recordings (id, call_id, state, started, audio_purge_at) VALUES (?,?,?,?,?)",
                (rid, call_id, "recording", time.time(), time.time() + settings.recording_keep_days() * 86400))
        try:
            await recorder.BACKEND.start(row, rid, key if row["e2ee"] else None)
        except Exception:  # noqa: BLE001
            store.x("UPDATE video_recordings SET state='failed', stopped=? WHERE id=?", (time.time(), rid))
            store.audit(owner, "recording_failed", call_id)
            raise ApiError(503, "video.recorder_unavailable", "the recorder could not start")
        store.audit(owner, "recording_start", call_id)
        await livekit.set_metadata(call_id, _room_metadata(True, bool(row["rec_indicator"])))
        return {"call_id": call_id, "recording_state": "recording", "recording_id": rid}
    if current:
        await _stop_recording_rows(call_id)
        store.audit(owner, "recording_stop", call_id)
    await livekit.set_metadata(call_id, _room_metadata(False, True))
    return {"call_id": call_id, "recording_state": "stopped" if current else "idle"}


def recording_live(row: Dict[str, Any]) -> bool:
    """What a guest is told: a recording is running AND the host left the indicator on."""
    if not row["rec_indicator"]:
        return False
    return bool(store.q("SELECT 1 FROM video_recordings WHERE call_id=? AND state='recording'", (row["id"],)))


# ── guest / join (called by public.py; all errors are ApiError) ──────────────

def check_link(token: str) -> Tuple[Dict[str, Any], str]:
    """`(call row, kind)` for a valid link of a live call. 404 for a link this server never minted; 410 for a real link whose
    call ended, expired or was rotated."""
    parsed = tokens.verify_link(token)
    if parsed is None:
        raise ApiError(404, "call.link_invalid", "this link is not valid")
    call_id, kind, gen, exp = parsed
    row = store.get(call_id)
    if row is None:
        raise ApiError(404, "call.link_invalid", "this link is not valid")
    if not store.alive(row) or exp <= time.time():
        raise ApiError(410, "call.ended", "this call has ended")
    if kind == "g" and gen != row["guest_gen"]:
        raise ApiError(410, "call.replaced", "this link was replaced")
    return row, kind


async def join(token: str, ip: str, *, name: str = "", password: str = "", wait_id: str = "") -> Dict[str, Any]:
    """Returns the LiveKit connection (200) or `{"status": "waiting", "wait_id": ...}` for the lobby (the route sends 202)."""
    guard()
    if store.killed():
        raise ApiError(403, "call.killed", "video calls are switched off")
    if not settings.configured():
        raise ApiError(503, "call.unavailable", "video calls are not available")
    # A lobby poll (every few seconds) is limited by its own wait id, not by the address: behind a proxy that is not
    # trusted every guest shares one address, and a waiting guest must not be locked out by the others' attempts.
    if wait_id and tokens.WAIT_ID.match(wait_id):
        ok = LIMITS.hit("poll", wait_id, 60, 60)
    else:
        ok = LIMITS.hit("join", ip, settings.join_per_min(), 60)
    if not ok:
        raise ApiError(429, "call.rate_limited", "too many attempts")
    row, kind = check_link(token)
    name = " ".join((name or "").split())[:NAME_MAX]
    cid = row["id"]
    if kind == "g":
        if row["pw_hash"]:
            if not password:
                raise ApiError(401, "call.password_required", "this call needs a password")
            fails = settings.password_fails()
            if LIMITS.full("pwfail", f"{cid}|{ip}", fails, 600) or LIMITS.full("pwfail", cid, fails * 6, 600):
                store.audit(row["owner"], "blocked:password_lockout", cid)
                raise ApiError(429, "call.rate_limited", "too many attempts")
            if not tokens.check_password(password, row["pw_hash"]):
                LIMITS.note("pwfail", f"{cid}|{ip}")
                LIMITS.note("pwfail", cid)
                store.audit(row["owner"], "password_wrong", cid)
                raise ApiError(401, "call.password_wrong", "wrong password")
        if row["lobby"]:
            if not wait_id:
                if store.q("SELECT COUNT(*) AS n FROM video_lobby WHERE call_id=? AND status='pending'", (cid,))[0]["n"] >= 20:
                    raise ApiError(429, "call.rate_limited", "too many people are waiting")
                wait_id = "w_" + uuid.uuid4().hex[:16]
                store.x("INSERT INTO video_lobby (wait_id, call_id, name, status, created) VALUES (?,?,?,?,?)",
                        (wait_id, cid, name, "pending", time.time()))
                store.audit(row["owner"], "lobby_wait", cid)
                return {"status": "waiting", "wait_id": wait_id}
            w = store.q("SELECT status FROM video_lobby WHERE wait_id=? AND call_id=?", (wait_id, cid))
            if not w:
                raise ApiError(404, "call.link_invalid", "this link is not valid")
            if w[0]["status"] == "pending":
                return {"status": "waiting", "wait_id": wait_id}
            if w[0]["status"] == "denied":
                raise ApiError(403, "call.denied", "the host did not let you in")
            store.x("DELETE FROM video_lobby WHERE wait_id=?", (wait_id,))        # an admission is used once
        if row["joins"] >= row["max_participants"] * 3:
            store.audit(row["owner"], "blocked:join_cap", cid)
            raise ApiError(429, "call.full", "this call is full")
        store.x("UPDATE video_calls SET joins=joins+1 WHERE id=?", (cid,))
    rec = recording_live(row)
    if not await livekit.ensure_room(row, _room_metadata(rec, True)):
        raise ApiError(503, "call.unavailable", "the media server is not reachable right now")
    identity = tokens.new_guest_id() if kind == "g" else "host_" + tokens.new_guest_id()[2:]
    left = int(row["expires"] - time.time())
    jwt = tokens.join_jwt(cid, identity, name or ("Host" if kind == "h" else "Guest"), min(settings.join_token_ttl_s(), max(60, left)))
    store.audit(row["owner"], "joined_host" if kind == "h" else "joined_guest", cid)
    return {"url": settings.livekit_url(), "token": jwt, "identity": identity, "role": "host" if kind == "h" else "guest",
            "e2ee": bool(row["e2ee"]), "recording": rec, "recording_allowed": row["recording"] == "host" and settings.recording_enabled(),
            "title": row["title"], "expires_at": int(row["expires"]), "max_participants": row["max_participants"]}


# ── sweeper ──────────────────────────────────────────────────────────────────

async def sweep(now: Optional[float] = None) -> Dict[str, int]:
    """Close the rooms of calls whose time is up, mark them expired, and delete what outlived the retention."""
    now = now or time.time()
    n = 0
    for r in store.q("SELECT id, owner FROM video_calls WHERE state='active' AND expires<=?", (now,)):
        store.x("UPDATE video_calls SET state='ended', ended=? WHERE id=?", (now, r["id"]))
        store.x("UPDATE video_lobby SET status='denied', name='' WHERE call_id=? AND status='pending'", (r["id"],))
        await _stop_recording_rows(r["id"])
        store.audit(r["owner"], "expired", r["id"], now)
        if settings.configured():
            await livekit.delete_room(r["id"])
        n += 1
    await _sweep_recordings(now)
    cutoff = now - settings.retention_s()
    old = [r["id"] for r in store.q("SELECT id FROM video_calls WHERE state='ended' AND ended<?", (cutoff,))]
    for cid in old:
        pipeline.purge_audio(now, call_id=cid)
        store.x("DELETE FROM video_lobby WHERE call_id=?", (cid,))
        store.x("DELETE FROM video_recordings WHERE call_id=?", (cid,))
        store.x("DELETE FROM video_calls WHERE id=?", (cid,))
    store.x("DELETE FROM video_audit WHERE ts<?", (now - EVENTS_KEEP_S,))
    return {"expired": n, "purged": len(old)}


async def _sweep_recordings(now: float) -> None:
    """Dead recorders -> failed; the audio whose time is up goes; what is due is processed (in the background)."""
    be = recorder.BACKEND
    if be is not None and hasattr(be, "reap_dead"):
        for rid in await be.reap_dead():
            await fail_recording(rid, "recorder_died")
    if be is not None and hasattr(be, "alive"):
        for r in store.q("SELECT id FROM video_recordings WHERE state='recording'"):
            if not be.alive(r["id"]):                       # e.g. brain-assist restarted: nobody holds this recording any more
                await fail_recording(r["id"], "recorder_lost")
    pipeline.purge_audio(now)
    pipeline.kick(now)


# ── worker ───────────────────────────────────────────────────────────────────

_LOOP = None


async def _loop() -> None:
    import asyncio
    from .. import workers
    while True:
        try:
            if settings.enabled():
                await sweep()
        except Exception:  # noqa: BLE001
            log.exception("video calls: sweep failed")
        workers.beat("video_calls")
        await asyncio.sleep(settings.worker_tick_s())


def start_worker() -> None:
    global _LOOP
    from .. import workers
    if not settings.enabled() or not settings.worker_on():
        return
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("video_calls", _loop, stale_after=settings.worker_tick_s() * 3 + 300)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except BaseException:  # noqa: BLE001
            pass
        _LOOP = None
