# SPDX-License-Identifier: MPL-2.0
"""Push notifications to the app via UnifiedPush (SPEC 4.A).

The phone has a UnifiedPush *distributor* (the ntfy app, connected to the
installation's ntfy server, `NTFY_PUBLIC_BASE`, e.g. `https://ntfy.example.com`). On
registration the distributor creates a topic `up<random>` and hands the app an
endpoint `https://ntfy.example.com/upXXXX?up=1`;
the app sends it here (`POST /v1/app/push/register`) and from then on a
POST to that URL is enough for the phone to receive the message.

Three choices to know before touching this file:

1. **SSRF.** An endpoint is a URL chosen by the client, and the server POSTs to
   it with a token: without checks, anyone holding an `sbmcp_*` token
   could make the server call any internal address. Only endpoints under the
   prefixes of `PUSH_ALLOWED_PREFIXES` are accepted (default: just
   `NTFY_PUBLIC_BASE` + `/`), with a single path segment and no query
   except `up=1`. With neither of the two (fresh install, ntfy not yet
   configured) NO endpoint is accepted: registration answers 422
   `push.endpoint_not_allowed` and push stays off (fail-closed) until the
   administrator sets `NTFY_PUBLIC_BASE`.
2. **Authentication towards ntfy.** Here ntfy is `deny-all`: an anonymous POST on
   `up*` gets 403. The server uses the dedicated user `brain-push`
   (write-only on `up*`, created 2026-10-06) with the token `NTFY_PUSH_TOKEN`.
   The token is attached ONLY to requests towards the ntfy host.
3. **Encryption.** If the app sends the Web Push keys (`p256dh`, `auth`,
   UnifiedPush 3.x connector), the body is encrypted with RFC 8291 (aes128gcm):
   ntfy sees only opaque bytes. A registration without keys gets the JSON in clear
   (`decrypted=false`). A registration WITH keys is never sent in clear: if
   encryption is unavailable (library missing, disabled, unusable keys) the send
   fails with an error in its result, because the apps drop unencrypted messages
   for an instance that registered keys. The choice is recorded in every send result.

4. **Stale registrations.** Each registration remembers the token of the app
   that made it (name and SHA-256, never the text). If that token is
   revoked or expires, the registration is *stale*: the phone has almost
   certainly regenerated keys/instance on reconnecting, so a send
   "accepted" by ntfy would not arrive. Nothing is sent and nothing is declared
   delivered; the app sees `healthy: false` in `GET /status` and
   re-registers. A new registration of the same `device_id` replaces
   the old ones.

5. **Per app** (2026-10-08). Second Brain, ERI Chat and ERI Note are
   distinct apps on the same phone, each with its own UnifiedPush endpoint: the
   registration carries `app` (`brain` | `chat` | `notes` | `tasks`, default
   `brain`; earlier registrations are `brain`). `tasks` = ERI Task
   (2026-10-13: shared lists, SPEC §36.9). `send_push(..., app=)` writes only to
   the registrations of that app and, if the app has none (or all are
   stale), falls back to Second Brain: a notification is never lost because
   the "right" app is not installed.

Persistence: a JSON file (`PUSH_STORE`, default `/data/push.json`), written
atomically. Enough for a few dozen devices; the `/data` volume must be
mounted in the container (see docs/brain-assist/SPEC.md 4.A).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import brain, http
from .auth import Principal, _bearer, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.push")

router = APIRouter(prefix="/v1/app/push")

PUSH_TYPES = ("assist", "reminder", "system", "briefing", "confirm", "test",
              "approval", "approval_result", "refresh", "dismiss", "urgent_call", "incoming_assistant_call")
# `refresh` (SPEC §177) is data-only: the phone redraws its widgets and shows
# nothing. Sent only to devices whose app asked for it (agenda/widget.py).
# Apps that receive pushes. `brain` = Second Brain (the default and the
# fallback), `chat` = ERI Chat, `notes` = ERI Note, `tasks` = ERI Task, `mail` = ERI Mail,
# `phone` = ERI Phone, `finance` = ERI Finance (its own alerts, count/id only; nothing is sent to it yet).
APPS = ("brain", "chat", "notes", "tasks", "mail", "phone", "finance")
DEFAULT_APP = "brain"
_APP_ALIASES = {"second_brain": "brain", "secondbrain": "brain", "second-brain": "brain",
                "eri_chat": "chat", "eri-chat": "chat", "eri_note": "notes", "eri-note": "notes",
                "note": "notes", "eri_task": "tasks", "eri-task": "tasks", "eri_tasks": "tasks",
                "eri-tasks": "tasks", "task": "tasks", "eri_mail": "mail", "eri-mail": "mail",
                "eri_finance": "finance", "eri-finance": "finance"}
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_TOPIC_RE = re.compile(r"^/[A-Za-z0-9_-]{1,64}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


def norm_app(value: Optional[str], *, strict: bool = False) -> str:
    """`brain` | `chat` | `notes` | `tasks` | `mail` | `phone` | `finance`. Empty = `brain`; unknown = 422 when
    `strict` (registration), else `brain`."""
    v = (value or "").strip().lower()
    v = _APP_ALIASES.get(v, v)
    if not v:
        return DEFAULT_APP
    if v in APPS:
        return v
    if strict:
        raise ApiError(422, "push.app", f"unknown app (use {', '.join(APPS)})")
    return DEFAULT_APP


def app_of(reg: Dict[str, Any]) -> str:
    """The app of a stored registration (older ones have none: Second Brain)."""
    return norm_app(reg.get("app"))


# ── configurazione ──────────────────────────────────────────────────────────

def _cfg() -> Dict[str, Any]:
    e = os.environ
    # No ntfy server hard-wired in the code: the installation declares it. Without
    # NTFY_PUBLIC_BASE or PUSH_ALLOWED_PREFIXES no endpoint is allowed.
    public = e.get("NTFY_PUBLIC_BASE", "").strip().rstrip("/")
    raw = e.get("PUSH_ALLOWED_PREFIXES", "").strip() or (public + "/" if public else "")
    prefixes = [p.strip() for p in raw.split(",") if p.strip()]
    return {
        "store": e.get("PUSH_STORE", "/data/push.json"),
        "prefixes": [p if p.endswith("/") else p + "/" for p in prefixes],
        "ntfy_public": public,
        # Empty = the POST goes to the public URL. Set (e.g.
        # http://ntfy:2586 or the server's LAN IP) = same request, but without going through
        # DNS/Caddy: the server talks to ntfy over the LAN.
        "ntfy_internal": e.get("NTFY_INTERNAL_BASE", "").rstrip("/"),
        "token": e.get("NTFY_PUSH_TOKEN", "").strip(),
        "ttl": int(float(e.get("PUSH_TTL_S", "86400"))),
        "encrypt": e.get("PUSH_ENCRYPT", "1") not in ("0", "false", "no"),
    }


# ── archivio ────────────────────────────────────────────────────────────────

class PushStore:
    """Registrations in a JSON file. One entry per (user_id, device_id, instance)."""

    def __init__(self, path: str):
        self.path = path
        self.lock = asyncio.Lock()

    def load(self) -> List[Dict[str, Any]]:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return list(data.get("registrations") or [])
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            log.exception("archivio push illeggibile: %s", self.path)
            return []

    def save(self, regs: List[Dict[str, Any]]) -> None:
        d = os.path.dirname(self.path) or "."
        os.makedirs(d, exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "registrations": regs}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


_store: Optional[PushStore] = None


def store() -> PushStore:
    global _store
    path = _cfg()["store"]
    if _store is None or _store.path != path:
        _store = PushStore(path)
    return _store


def reset() -> None:
    global _store
    _store = None


# ── validazione ─────────────────────────────────────────────────────────────

def validate_endpoint(url: str) -> str:
    url = (url or "").strip()
    cfg = _cfg()
    if not any(url.startswith(p) for p in cfg["prefixes"]):
        raise ApiError(422, "push.endpoint_not_allowed",
                       "endpoint must be a UnifiedPush URL on an allowed ntfy server")
    parts = urlsplit(url)
    if parts.username or parts.password or parts.fragment:
        raise ApiError(422, "push.endpoint_not_allowed", "endpoint must not carry credentials")
    if not _TOPIC_RE.match(parts.path or ""):
        raise ApiError(422, "push.endpoint_not_allowed", "endpoint must be a single ntfy topic")
    if parts.query not in ("", "up=1"):
        raise ApiError(422, "push.endpoint_not_allowed", "unexpected query string in endpoint")
    return url


def _b64url_decode(s: str) -> bytes:
    s = s.strip().replace("=", "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _valid_keys(p256dh: Optional[str], auth: Optional[str]) -> bool:
    if not p256dh or not auth:
        return False
    if not (_B64URL_RE.match(p256dh) and _B64URL_RE.match(auth)):
        return False
    try:
        return len(_b64url_decode(p256dh)) == 65 and len(_b64url_decode(auth)) == 16
    except (ValueError, TypeError):
        return False


# ── cifratura Web Push (RFC 8291 + RFC 8188, aes128gcm) ─────────────────────

def _crypto_available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def encrypt_webpush(plaintext: bytes, p256dh: str, auth: str,
                    *, salt: Optional[bytes] = None, private_key=None) -> bytes:
    """Encrypts `plaintext` for the recipient (RFC 8291). A single record.

    `salt` and `private_key` are passed only in tests (deterministic vectors).
    """
    import hmac
    from hashlib import sha256

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    ua_public = _b64url_decode(p256dh)
    auth_secret = _b64url_decode(auth)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    as_key = private_key or ec.generate_private_key(ec.SECP256R1())
    as_public = as_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    ecdh = as_key.exchange(ec.ECDH(), ua_key)

    def hkdf(salt_: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
        prk = hmac.new(salt_, ikm, sha256).digest()
        return hmac.new(prk, info + b"\x01", sha256).digest()[:length]

    ikm = hkdf(auth_secret, ecdh, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    record = plaintext + b"\x02"              # delimitatore dell'ultimo record
    rs = 4096
    if len(record) + 16 > rs:
        raise ValueError("payload too large for a single record")
    ct = AESGCM(cek).encrypt(nonce, record, None)
    header = salt + rs.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + ct


# ── payload ─────────────────────────────────────────────────────────────────

class PushPayload(BaseModel):
    type: str = "system"
    title: str = Field(min_length=1, max_length=120)
    body: str = Field("", max_length=1000)
    deep_link: Optional[str] = Field(None, max_length=512)
    turn_id: Optional[str] = Field(None, max_length=64)
    # id in the notification archive: the app marks it as read on tap
    notification_id: Optional[str] = Field(None, max_length=64)
    # urgency: info | warning | critical (the phone picks the channel)
    priority_hint: Optional[str] = Field(None, max_length=16)
    # Approval request (approvals.py): id, nonce, verb, argument,
    # expiry. Only in the encrypted push, never in the archive.
    approval: Optional[Dict[str, Any]] = None
    # target app (informational: the receiving app may check it)
    app: Optional[str] = Field(None, max_length=16)
    # Check-in (checkins.py): id and quick replies («Sì», «Rimanda»); the app
    # answers with POST /v1/checkins/{id}/answer.
    checkin: Optional[Dict[str, Any]] = None
    # `public`: the lock screen may show the full text (NOTIFY_LOCKSCREEN=full, SPEC §769).
    # Absent = the apps keep the text private until the phone is unlocked.
    lock: Optional[str] = Field(None, max_length=8)
    # The assistant calls the person (`urgent_call.py`): `{call_id, expires_at, reason, attempt?}` or
    # `{call_id, cancel: true}`. Only in the encrypted push, never in the archive.
    urgent_call: Optional[Dict[str, Any]] = None
    # The assistant phones the person's ERI Telefono (`assistant_call.py`): `{call_id, expires_s, reason?}` or
    # `{call_id, cancel: true}`. Only in the encrypted push, never in the archive.
    incoming_assistant_call: Optional[Dict[str, Any]] = None

    def clean(self) -> Dict[str, Any]:
        t = self.type if self.type in PUSH_TYPES else "system"
        link = self.deep_link if (self.deep_link or "").startswith("brain://") else None
        d: Dict[str, Any] = {"type": t, "title": self.title, "body": self.body, "deep_link": link}
        if self.turn_id:
            d["turn_id"] = self.turn_id
        if self.notification_id:
            d["notification_id"] = self.notification_id
        if self.priority_hint in ("info", "warning", "critical"):
            d["priority_hint"] = self.priority_hint
        if self.app:
            d["app"] = norm_app(self.app)
        if self.approval:
            d["approval"] = {k: v for k, v in self.approval.items()
                             if isinstance(v, (str, int, float, bool)) and len(str(v)) <= 200}
        if self.lock == "public":
            d["lock"] = "public"
        if t == "urgent_call" and self.urgent_call:
            uc = self.urgent_call
            d["urgent_call"] = {k: (v if isinstance(v, bool) else str(v)[:120] if isinstance(v, str) else int(v))
                                for k, v in uc.items()
                                if k in ("call_id", "expires_at", "reason", "attempt", "cancel")
                                and isinstance(v, (str, int, bool))}
        if t == "incoming_assistant_call" and self.incoming_assistant_call:
            ac = self.incoming_assistant_call
            d["incoming_assistant_call"] = {k: (v if isinstance(v, bool) else str(v)[:120] if isinstance(v, str) else int(v))
                                            for k, v in ac.items()
                                            if k in ("call_id", "expires_s", "reason", "cancel")
                                            and isinstance(v, (str, int, bool))}
        if self.checkin and isinstance(self.checkin.get("id"), str):
            d["checkin"] = {"id": self.checkin["id"][:32],
                            "actions": [{"id": str(a.get("id"))[:16], "label": str(a.get("label"))[:40]}
                                        for a in (self.checkin.get("actions") or [])[:3] if isinstance(a, dict)]}
        return d


# ── validity of the registration token ─────────────────────────────────────

TOKEN_CHECK_TTL = 120.0
_token_cache: Dict[str, Any] = {}


def reset_token_cache() -> None:
    _token_cache.clear()


async def _token_valid(reg: Dict[str, Any]) -> Optional[bool]:
    """Is the token `reg` was registered with still valid?

    True/False, or None if unknown (eri-brain-api unreachable, registration
    made without a token, e.g. from the browser). None does not make a
    registration stale: a eri-brain-api outage must not turn notifications off.
    """
    th, name, uid = reg.get("token_hash"), reg.get("token_name"), reg.get("user_id")
    if th:
        key = "h:" + th
    elif name and uid:
        key = f"n:{uid}:{name}"     # earlier registrations: name only
    else:
        return None
    now = time.time()
    hit = _token_cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    try:
        if th:
            r = await http.client().post(brain._m("/v1/mcp-tokens/verify"),
                                         json={"token_hash": th}, timeout=5)
            r.raise_for_status()
            valid = bool(r.json().get("valid"))
        else:
            d = await brain._req("GET", brain._m(f"/v1/mcp-tokens/owned/{uid}"), timeout=5)
            valid = any(t.get("name") == name for t in (d.get("tokens") or []))
    except (httpx.HTTPError, ValueError, ApiError):
        return None
    if len(_token_cache) > 500:
        _token_cache.clear()
    _token_cache[key] = (now + TOKEN_CHECK_TTL, valid)
    return valid


async def _refresh_stale(regs: List[Dict[str, Any]]) -> bool:
    """Updates `stale` on the given registrations. True if anything changed.

    Does not clear `stale` if a registration is superseded (2026-10-25): once
    marked as superseded it must not become healthy again for a valid token.
    """
    changed = False
    for r in regs:
        if r.get("superseded"):
            # Registrazione superseded: rimane stale a prescindere dal token
            if not r.get("stale"):
                r["stale"] = True
                changed = True
            continue
        valid = await _token_valid(r)
        if valid is None:
            continue
        stale = not valid
        if bool(r.get("stale")) != stale:
            r["stale"] = stale
            changed = True
            if stale:
                log.warning("push: registrazione %s/%s stantia (token '%s' revocato o scaduto)",
                            r.get("user_id"), r.get("device_id"), r.get("token_name") or "?")
    return changed


# ── invio ───────────────────────────────────────────────────────────────────

def _target_url(endpoint: str, cfg: Dict[str, Any]) -> str:
    pub, internal = cfg["ntfy_public"], cfg["ntfy_internal"]
    if internal and pub and endpoint.startswith(pub + "/"):
        return internal + endpoint[len(pub):]
    return endpoint


def _is_ntfy(endpoint: str, cfg: Dict[str, Any]) -> bool:
    pub = cfg["ntfy_public"]
    return bool(pub) and endpoint.startswith(pub + "/")


async def _deliver(reg: Dict[str, Any], data: bytes, cfg: Dict[str, Any]) -> Dict[str, Any]:
    endpoint = reg["endpoint"]
    headers = {"TTL": str(cfg["ttl"])}
    if cfg.get("urgent"):
        # a ring that arrives late is worthless: the push service drops it after `ttl`; the headers ask for immediate delivery
        headers["Urgency"] = "high"
        headers["Priority"] = "5"
    body, encrypted = data, False
    keyed = _valid_keys(reg.get("p256dh"), reg.get("auth"))
    if keyed:
        # The app registered keys, so it drops anything that arrives in the clear: never downgrade, fail loudly.
        why = None
        if not cfg["encrypt"]:
            why = "encryption is disabled (PUSH_ENCRYPT)"
        elif not _crypto_available():
            why = "the cryptography library is not installed"
        else:
            try:
                body = encrypt_webpush(data, reg["p256dh"], reg["auth"])
                encrypted = True
                headers["Content-Encoding"] = "aes128gcm"
                headers["Content-Type"] = "application/octet-stream"
            except Exception:  # noqa: BLE001 — malformed client key
                why = "the registered keys could not be used"
        if why:
            log.error("push NOT sent to %s/%s: keys are registered but %s", reg.get("user_id"), reg.get("device_id"), why)
            return {"device_id": reg.get("device_id"), "instance": reg.get("instance"),
                    "profile_label": reg.get("profile_label"), "encrypted": False, "key": device_key(reg),
                    "ok": False, "status": 0, "error": f"encryption unavailable: {why}"}
    if not encrypted:
        headers["Content-Type"] = "application/json"
    if cfg["token"] and _is_ntfy(endpoint, cfg):
        headers["Authorization"] = f"Bearer {cfg['token']}"
    out = {"device_id": reg.get("device_id"), "instance": reg.get("instance"),
           "profile_label": reg.get("profile_label"), "encrypted": encrypted, "key": device_key(reg)}
    try:
        r = await http.client().post(_target_url(endpoint, cfg), content=body,
                                     headers=headers, timeout=8)
        out["status"] = r.status_code
        out["ok"] = 200 <= r.status_code < 300
        if r.status_code in (401, 403):
            out["error"] = "ntfy rejected the push credentials (NTFY_PUSH_TOKEN / up* ACL)"
            log.error("ntfy ha rifiutato il push (%s): controllare NTFY_PUSH_TOKEN e l'ACL up*",
                      r.status_code)
        elif r.status_code in (404, 410):
            out["error"] = "endpoint gone"
            out["gone"] = True
    except httpx.HTTPError as e:
        out.update(ok=False, status=0, error=type(e).__name__)
    return out


def device_key(reg: Dict[str, Any]) -> str:
    """A stable key for a registration's device (SPEC §792): its `device_id`, else a short hash of the endpoint."""
    did = str(reg.get("device_id") or "").strip()
    return did[:40] if did else "ep" + hashlib.sha256(str(reg.get("endpoint") or "").encode()).hexdigest()[:10]


def _pick_per_device(regs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A phone with two profiles of the same user has two endpoints: a
    notification must arrive only once. The most recent is kept (per app:
    apps are distinct, but here a single app has already been chosen)."""
    best: Dict[Any, Dict[str, Any]] = {}
    for r in regs:
        k = (r.get("device_id") or r["endpoint"], app_of(r))
        if k not in best or (r.get("updated", 0) > best[k].get("updated", 0)):
            best[k] = r
    return list(best.values())


async def send_push(user_id: str, payload: Dict[str, Any],
                    device_id: Optional[str] = None, app: Optional[str] = None,
                    fallback: bool = True, skip_devices: Optional[set] = None,
                    urgent_ttl: Optional[int] = None) -> Dict[str, Any]:
    """Sends `payload` ({type,title,body,deep_link,turn_id?}) to the devices
    of `user_id` registered for `app` (default Second Brain). Internal use.

    If the app has no usable registrations (none, or all stale) and
    `fallback`, falls back to Second Brain (`app_fallback: true`).
    `skip_devices` (SPEC §792): device keys already served (a retry of the same notification): not sent again.
    `urgent_ttl` (urgent call, `urgent_call.py`): the push lives that many seconds, is sent with the high-priority
    headers, and goes ONLY to registrations that hold encryption keys (the encryption is the call's signature:
    a registration without keys gets nothing and `error: no_encrypted_device`).
    Returns `{sent, failed, results[], app, app_fallback}`; endpoints
    that ntfy declares gone (404/410) are removed from the archive.
    """
    cfg = _cfg()
    want = norm_app(app)
    st = store()
    async with st.lock:
        mine = [r for r in st.load() if r.get("user_id") == user_id
                and (device_id is None or r.get("device_id") == device_id)]
    used, app_fallback = want, False
    targets = _pick_per_device([r for r in mine if app_of(r) == want])
    await _refresh_stale(targets)
    if want != DEFAULT_APP and fallback and not any(not t.get("stale") for t in targets):
        alt = _pick_per_device([r for r in mine if app_of(r) == DEFAULT_APP])
        await _refresh_stale(alt)
        if alt:
            used, app_fallback, targets = DEFAULT_APP, True, alt
            log.info("push: %s has no usable registration for app %s, falling back to %s",
                     user_id, want, DEFAULT_APP)
    if urgent_ttl:
        cfg = dict(cfg, ttl=int(urgent_ttl), urgent=True)
        targets = [t for t in targets if _valid_keys(t.get("p256dh"), t.get("auth"))]
        if not targets:
            return {"sent": 0, "failed": 0, "results": [], "app": used, "app_fallback": app_fallback,
                    "error": "no_encrypted_device"}
    skipped = 0
    if skip_devices:
        kept = [t for t in targets if device_key(t) not in skip_devices]
        skipped, targets = len(targets) - len(kept), kept
    clean = PushPayload(**{**payload, "app": used}).clean()
    data = json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode()

    async def one(r: Dict[str, Any]) -> Dict[str, Any]:
        if r.get("stale"):
            # The token was revoked: ntfy would accept (200), but the
            # phone no longer knows how to decrypt/recognize this instance.
            return {"device_id": r.get("device_id"), "instance": r.get("instance"),
                    "profile_label": r.get("profile_label"), "ok": False, "status": 0,
                    "stale": True,
                    "error": "registration made with a revoked token: the app must re-register"}
        return await _deliver(r, data, cfg)

    results = await asyncio.gather(*[one(r) for r in targets]) if targets else []
    gone = {(t["endpoint"]) for t, res in zip(targets, results) if res.get("gone")}
    now = time.time()
    async with st.lock:
        all_regs = st.load()
        changed = False
        for r in all_regs:
            for t, res in zip(targets, results):
                if r.get("endpoint") == t["endpoint"] and r.get("user_id") == user_id:
                    if bool(r.get("stale")) != bool(t.get("stale")):
                        r["stale"] = bool(t.get("stale"))
                        changed = True
                    if res.get("stale"):
                        continue
                    if res.get("ok"):
                        r["last_ok"], r["failures"] = now, 0
                    else:
                        r["failures"] = int(r.get("failures", 0)) + 1
                    changed = True
        if gone:
            all_regs = [r for r in all_regs if r.get("endpoint") not in gone]
            changed = True
        if changed:
            st.save(all_regs)
    sent = sum(1 for r in results if r.get("ok"))
    out = {"sent": sent, "failed": len(results) - sent, "results": list(results),
           "app": used, "app_fallback": app_fallback}
    if skipped:
        out["skipped"] = skipped
    return out


# ── API ─────────────────────────────────────────────────────────────────────

class RegisterIn(BaseModel):
    endpoint: str = Field(min_length=8, max_length=512)
    device_id: str = Field(min_length=1, max_length=64)
    profile_label: Optional[str] = Field(None, max_length=80)
    profile: Optional[str] = Field(None, max_length=80)      # name from SPEC v1.1
    instance: Optional[str] = Field(None, max_length=64)     # profile id in the app
    p256dh: Optional[str] = Field(None, max_length=128)
    auth: Optional[str] = Field(None, max_length=64)
    # Which app registers (`brain` | `chat` | `notes` | `tasks`); `client` is accepted
    # as a synonym. Missing = Second Brain (older app versions).
    app: Optional[str] = Field(None, max_length=32)
    client: Optional[str] = Field(None, max_length=32)


class UnregisterIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    instance: Optional[str] = Field(None, max_length=64)
    endpoint: Optional[str] = Field(None, max_length=512)
    app: Optional[str] = Field(None, max_length=32)
    client: Optional[str] = Field(None, max_length=32)


class TestIn(BaseModel):
    device_id: Optional[str] = Field(None, max_length=64)
    app: Optional[str] = Field(None, max_length=32)
    title: Optional[str] = Field(None, max_length=120)
    body: Optional[str] = Field(None, max_length=1000)


MAX_FAILURES_HEALTHY = 3


def _health(r: Dict[str, Any], caller_hash: Optional[str] = None,
            own_device: bool = False) -> Dict[str, Any]:
    """Health status of a registration, for the app. `own_device`: it is the
    phone asking, so a token different from its own means it has not
    re-registered after reconnecting."""
    reason = None
    if r.get("stale"):
        reason = "token_revoked"
    elif int(r.get("failures", 0)) >= MAX_FAILURES_HEALTHY:
        reason = "delivery_failing"
    elif own_device and caller_hash and r.get("token_hash") != caller_hash:
        reason = "different_token"
    out = {"healthy": reason is None, "reason": reason}
    if caller_hash is not None:
        out["current_token"] = bool(r.get("token_hash")) and r.get("token_hash") == caller_hash
    return out


def _token_hash(request: Request) -> Optional[str]:
    tok = _bearer(request.headers)
    return hashlib.sha256(tok.encode()).hexdigest() if tok else None


def _public(r: Dict[str, Any], caller_hash: Optional[str] = None,
            own_device: bool = False) -> Dict[str, Any]:
    ep = r.get("endpoint", "")
    out = {**_health(r, caller_hash, own_device), "app": app_of(r),
            "device_id": r.get("device_id"), "instance": r.get("instance"),
            "profile_label": r.get("profile_label"),
            # the endpoint is a capability: only its beginning is shown
            "endpoint": ep[:32] + "…" if len(ep) > 32 else ep,
            "encrypted": _valid_keys(r.get("p256dh"), r.get("auth")),
            "created": r.get("created"), "updated": r.get("updated"),
            "last_ok": r.get("last_ok"), "failures": r.get("failures", 0),
            "stale": bool(r.get("stale"))}
    if r.get("superseded"):
        out["superseded"] = True
    return out


@router.post("/register")
async def register(req: RegisterIn, request: Request,
                   p: Principal = Depends(require_principal)):
    if not _DEVICE_RE.match(req.device_id):
        raise ApiError(422, "push.device_id", "device_id: letters, digits and _.:- only")
    endpoint = validate_endpoint(req.endpoint)
    app = norm_app(req.app or req.client, strict=True)
    keys_ok = _valid_keys(req.p256dh, req.auth)
    instance = req.instance or ""
    th = _token_hash(request)
    now = time.time()
    st = store()
    async with st.lock:
        regs = st.load()
        # The same endpoint cannot belong to two users. Before, the last one
        # won: anyone who knew another person's endpoint could hijack
        # their notifications (approvals included). Now 409, unless
        # the other's registration is already dead (token revoked): that one
        # is replaced (audit 2026-10-11, finding 24).
        taken = [r for r in regs if r.get("endpoint") == endpoint and r.get("user_id") != p.user_id]
        if any(not r.get("stale") for r in taken):
            log.warning("push: endpoint gia' registrato da un altro utente, rifiutato per %s/%s",
                        p.user_id, req.device_id)
            raise ApiError(409, "push.endpoint_taken",
                           "this push endpoint is registered to another user")
        regs = [r for r in regs if not any(r is x for x in taken)]
        cur = next((r for r in regs if r.get("user_id") == p.user_id
                    and r.get("device_id") == req.device_id and app_of(r) == app
                    and (r.get("instance") or "") == instance), None)
        # A reconnected phone (new token, often new instance/keys)
        # replaces its previous registrations for the same user:
        # otherwise we would keep writing to an instance that no longer exists.
        # Only within the same app: ERI Chat registering must not drop Second Brain.
        replaced = [r for r in regs if r is not cur and r.get("user_id") == p.user_id
                    and r.get("device_id") == req.device_id and app_of(r) == app]
        if replaced:
            regs = [r for r in regs if not any(r is x for x in replaced)]
        # 2026-10-25: a reinstalled app registers as a new device with the SAME
        # token; the old install stayed a valid target and got the approvals.
        # Same person, app and token name elsewhere = superseded (always stale).
        # Not by profile label: two phones of one person may share a label.
        token_name = p.token_name or ""
        superseded = []
        if token_name:
            for r in regs:
                if (r is cur or r.get("user_id") != p.user_id or app_of(r) != app or
                    r.get("device_id") == req.device_id):
                    continue
                r_token = r.get("token_name") or ""
                if r_token == token_name:
                    r["superseded"] = True
                    r["stale"] = True
                    r["superseded_at"] = now
                    superseded.append((r.get("device_id"), r_token))
        if superseded:
            for device, token in superseded:
                log.info("push: registrazione %s app %s superseded (stesso token '%s')",
                         device, app, token)
        # Never downgrade an encrypted registration to plaintext in silence: a
        # re-registration without keys keeps the previous keys of this device
        # only if the endpoint is the same (the keys belong to that endpoint);
        # a NEW endpoint without keys is refused when the device had them.
        p256dh, auth_secret = (req.p256dh, req.auth) if keys_ok else (None, None)
        if not keys_ok:
            prev = [r for r in ([cur] if cur else []) + replaced
                    if _valid_keys(r.get("p256dh"), r.get("auth"))]
            prev.sort(key=lambda r: r.get("updated", 0), reverse=True)
            same = next((r for r in prev if r.get("endpoint") == endpoint), None)
            if same is not None:
                p256dh, auth_secret = same["p256dh"], same["auth"]
            elif prev:
                raise ApiError(409, "push.keys_required",
                               "this device had an encrypted registration: send p256dh/auth "
                               "with the new endpoint")
        if cur is None:
            cur = {"user_id": p.user_id, "device_id": req.device_id, "instance": instance,
                   "app": app, "created": now, "failures": 0}
            regs.append(cur)
        log.info("push: registrazione %s/%s app %s (token '%s', sostituite %d, supersede %d)",
                 p.user_id, req.device_id, app, p.token_name or "-", len(replaced), len(superseded))
        cur.update({"app": app, "endpoint": endpoint, "updated": now, "token_name": p.token_name,
                    "token_hash": th, "stale": False, "superseded": False, "failures": 0,
                    "profile_label": (req.profile_label or req.profile or "")[:80],
                    "p256dh": p256dh, "auth": auth_secret})
        st.save(regs)
    return {"ok": True, "user_id": p.user_id, "replaced": len(replaced),
            "superseded": len(superseded),
            "registration": _public(cur, th, own_device=True)}


@router.delete("/register")
async def unregister(req: UnregisterIn, p: Principal = Depends(require_principal)):
    app = norm_app(req.app or req.client, strict=True)
    st = store()
    async with st.lock:
        regs = st.load()

        def match(r: Dict[str, Any]) -> bool:
            if r.get("user_id") != p.user_id or r.get("device_id") != req.device_id:
                return False
            if app_of(r) != app:
                return False
            if req.instance is not None and (r.get("instance") or "") != req.instance:
                return False
            if req.endpoint and r.get("endpoint") != req.endpoint:
                return False
            return True

        keep = [r for r in regs if not match(r)]
        removed = len(regs) - len(keep)
        if removed:
            st.save(keep)
    return {"ok": True, "removed": removed}


async def _user_regs_checked(user_id: str) -> List[Dict[str, Any]]:
    """Registrazioni dell'utente con `stale` aggiornato (e salvato)."""
    st = store()
    async with st.lock:
        regs = [r for r in st.load() if r.get("user_id") == user_id]
    if await _refresh_stale(regs):
        flags = {(r.get("device_id"), r.get("instance") or "", r.get("endpoint")): r.get("stale")
                 for r in regs}
        async with st.lock:
            all_regs = st.load()
            for r in all_regs:
                k = (r.get("device_id"), r.get("instance") or "", r.get("endpoint"))
                if r.get("user_id") == user_id and k in flags:
                    r["stale"] = flags[k]
            st.save(all_regs)
    return regs


@router.get("/register")
async def list_registrations(request: Request, p: Principal = Depends(require_principal)):
    th = _token_hash(request)
    regs = await _user_regs_checked(p.user_id)
    return {"user_id": p.user_id, "configured": bool(_cfg()["token"]),
            "registrations": [_public(r, th) for r in regs]}


@router.get("/status")
async def registration_status(request: Request, device_id: str, app: Optional[str] = None,
                              p: Principal = Depends(require_principal)):
    """Is THIS phone's registration healthy? The app asks
    at startup and re-registers if `healthy` is false."""
    if not _DEVICE_RE.match(device_id or ""):
        raise ApiError(422, "push.device_id", "device_id: letters, digits and _.:- only")
    th = _token_hash(request)
    want = norm_app(app, strict=True)
    regs = [r for r in await _user_regs_checked(p.user_id)
            if r.get("device_id") == device_id and app_of(r) == want]
    if not regs:
        return {"registered": False, "healthy": False, "reason": "not_registered",
                "configured": bool(_cfg()["token"])}
    best = _pick_per_device(regs)[0]
    return {"registered": True, "configured": bool(_cfg()["token"]), **_public(best, th, own_device=True)}


@router.post("/test")
async def test_push(req: Optional[TestIn] = None, p: Principal = Depends(require_principal)):
    req = req or TestIn()
    res = await send_push(p.user_id, {
        "type": "test",
        "title": req.title or "ERI Brain",
        "body": req.body or f"Notifica di prova per {p.display_name or p.user_id}.",
        "deep_link": "brain://eri",
    }, device_id=req.device_id, app=norm_app(req.app, strict=True), fallback=False)
    if not res["results"]:
        raise ApiError(404, "push.no_devices", "no push registration for this user")
    return res
