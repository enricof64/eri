# SPDX-License-Identifier: MPL-2.0
"""Web Push (W3C Push API + VAPID, RFC 8030/8291/8292) for the web chat (SPEC §434).

UnifiedPush (`push.py`) reaches the Android apps. The web chat — in Safari,
Chrome, Edge, an installed PWA on iOS 16.4+ or the Mac desktop app — has its own
channel: the browser hands the page a *push subscription* (an endpoint on the
browser vendor's push service plus two keys); the page sends it here
(`PUT /v1/app/webpush/subscriptions`), and `notify()` posts to it through
`send_to_user()` whenever the person's `push` channel is used.

Rules that matter:

1. **Off by default.** `WEBPUSH_ENABLED` must be true AND the VAPID keys must
   load; otherwise `/config` says `enabled: false`, nothing is stored or sent,
   and `notify()` behaves exactly as before.
2. **Keys never in the repository.** `WEBPUSH_VAPID_PRIVATE_KEY` (or
   `..._FILE`), `WEBPUSH_VAPID_PUBLIC_KEY` (optional, derived and checked
   against the private key), `WEBPUSH_SUBJECT` (`mailto:` or `https:`).
   `scripts/webpush_vapid.py` generates a pair.
3. **SSRF.** The endpoint is a URL chosen by the browser and we POST to it:
   only `https` on the known push services (FCM, Mozilla autopush, Apple,
   Windows) or the hosts of `WEBPUSH_ALLOWED_HOSTS`; no credentials, no port,
   no IP literal.
4. **Per person.** A subscription belongs to the authenticated user; every read,
   delete and send filters by `user_id`. The same endpoint cannot be held by two
   people: the browser that proves it holds the keys moves it to the person now
   signed in (a shared Mac), so the first person never gets the second's alerts.
5. **Minimal payload.** Only a generic title and body (localised by the page at
   subscription time), a kind, a same-origin link and the notification id. No
   message text, no task names, no names: the details load after opening.
6. **Cleanup.** 404/410 from the push service removes the subscription at once;
   a subscription the browser reports expired, or not refreshed by its page nor
   delivered to for `WEBPUSH_MAX_AGE_DAYS` (90), is dropped; at most
   `WEBPUSH_MAX_PER_USER` (10) per person, oldest first.

The encryption (aes128gcm) reuses `push.encrypt_webpush`.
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
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import http, push
from .auth import Principal, require_principal
from .errors import ApiError
from .speaker import speaker_name
from . import instance as _inst

log = logging.getLogger("brain-assist.webpush")

router = APIRouter(prefix="/v1/app/webpush")

# What a push can be about: the labels the page translates (`labels`), the
# generic title shown for each kind. Anything else falls back to `generic`.
KINDS = ("task", "approval", "needs_you", "proposal", "reminder", "briefing", "alert", "message", "test")
LABEL_KEYS = KINDS + ("generic", "body")
DEFAULT_LABELS = {
    "task": "{name} finished a task", "approval": "{name} needs your approval",
    "needs_you": "Something needs you", "proposal": "An agent has a proposal",
    "reminder": "Reminder", "briefing": "Your briefing is ready", "alert": "{name} alert",
    "message": "New message from {name}", "test": "Notifications are working",
    "generic": "{name}", "body": "Open ERI to see the details.",  # speaker-name:allow (the app)
}
# Push services we agree to call (exact host or `.suffix`).
DEFAULT_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "updates.push.services.mozilla.com",
                 ".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_HIGH = ("approval", "alert", "needs_you")


# ── configuration ───────────────────────────────────────────────────────────

def _truthy(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on")


def _env_or_file(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if v:
        return v
    path = os.environ.get(name + "_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            log.error("webpush: %s_FILE unreadable (%s)", name, path)
    return ""


def _cfg() -> Dict[str, Any]:
    e = os.environ
    extra = [h.strip().lower() for h in e.get("WEBPUSH_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return {
        "flag": _truthy(_inst.getenv("WEBPUSH_ENABLED", "0")),
        "store": e.get("WEBPUSH_STORE", "/data/webpush.json"),
        "subject": e.get("WEBPUSH_SUBJECT", "").strip(),
        "ttl": int(float(e.get("WEBPUSH_TTL_S", "86400"))),
        "hosts": list(DEFAULT_HOSTS) + extra,
        "max_per_user": max(1, int(e.get("WEBPUSH_MAX_PER_USER", "10"))),
        "max_age_s": float(e.get("WEBPUSH_MAX_AGE_DAYS", "90")) * 86400,
    }


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _load_private(raw: str):
    """PEM or base64url of the 32-byte scalar (the format `web-push` and our script print)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    raw = raw.strip().replace("\\n", "\n")
    if "BEGIN" in raw:
        key = serialization.load_pem_private_key(raw.encode(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
            raise ValueError("VAPID key must be an EC P-256 key")
        return key
    scalar = push._b64url_decode(raw)
    if len(scalar) != 32:
        raise ValueError("VAPID private key must be 32 bytes (base64url) or a PEM")
    return ec.derive_private_key(int.from_bytes(scalar, "big"), ec.SECP256R1())


def public_b64(key) -> str:
    from cryptography.hazmat.primitives import serialization
    return b64u(key.public_key().public_bytes(serialization.Encoding.X962,
                                              serialization.PublicFormat.UncompressedPoint))


_keys_cache: Dict[Tuple[str, str, str], Tuple[Any, str, str]] = {}


def keys() -> Tuple[Any, str, str]:
    """(private_key, public_b64, problem). `problem` is '' when usable."""
    priv, pub, subj = _env_or_file("WEBPUSH_VAPID_PRIVATE_KEY"), _env_or_file("WEBPUSH_VAPID_PUBLIC_KEY"), \
        os.environ.get("WEBPUSH_SUBJECT", "").strip()
    ck = (priv, pub, subj)
    if ck in _keys_cache:
        return _keys_cache[ck]
    key, public, problem = None, "", ""
    if not push._crypto_available():
        problem = "cryptography_missing"
    elif not priv:
        problem = "vapid_private_key_missing"
    elif not subj.startswith(("mailto:", "https://")):
        problem = "subject_missing"
    else:
        try:
            key = _load_private(priv)
            public = public_b64(key)
            if pub and pub != public:
                key, public, problem = None, "", "vapid_keys_mismatch"
        except Exception:  # noqa: BLE001 — never echo key material
            key, problem = None, "vapid_private_key_invalid"
    _keys_cache.clear()
    _keys_cache[ck] = (key, public, problem)
    return key, public, problem


def status() -> Dict[str, Any]:
    cfg = _cfg()
    if not cfg["flag"]:
        return {"enabled": False, "reason": "disabled"}
    _k, public, problem = keys()
    if problem:
        return {"enabled": False, "reason": problem}
    return {"enabled": True, "public_key": public}


def enabled() -> bool:
    return bool(status()["enabled"])


# ── store ───────────────────────────────────────────────────────────────────

_store: Optional[push.PushStore] = None


def store() -> push.PushStore:
    global _store
    path = _cfg()["store"]
    if _store is None or _store.path != path:
        _store = push.PushStore(path)
    return _store


def reset() -> None:
    global _store
    _store = None
    _keys_cache.clear()


def sub_id(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()[:16]


def _expired(r: Dict[str, Any], now: float, max_age: float) -> bool:
    exp = r.get("expires_at")
    if exp and now >= float(exp):
        return True
    return now - max(r.get("updated", 0), r.get("last_ok", 0)) > max_age


def _purge(regs: List[Dict[str, Any]], now: float, max_age: float) -> List[Dict[str, Any]]:
    return [r for r in regs if not _expired(r, now, max_age)]


# ── validation ──────────────────────────────────────────────────────────────

def validate_endpoint(url: str) -> str:
    url = (url or "").strip()
    parts = urlsplit(url)
    bad = ApiError(422, "webpush.endpoint_not_allowed",
                   "this push service is not allowed (https URLs of the browser vendors' push services only)")
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise bad
    try:
        port = parts.port
    except ValueError:
        raise bad
    host = parts.hostname.lower()
    if port not in (None, 443) or ":" in host or re.fullmatch(r"[\d.]+", host):     # no other port, no IP literal
        raise bad
    for allowed in _cfg()["hosts"]:
        if (allowed.startswith(".") and host.endswith(allowed)) or host == allowed:
            return url
    raise bad


def _clean_labels(labels: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in (labels or {}).items():
        if k in LABEL_KEYS and isinstance(v, str):
            v = _CTRL_RE.sub(" ", v).strip()[:90]
            if v:
                out[k] = v
    return out


def _ua_label(label: Optional[str]) -> str:
    return _CTRL_RE.sub(" ", label or "").strip()[:80]


# ── payload and link ────────────────────────────────────────────────────────

def kind_of(category: str, source: str = "", ptype: str = "") -> str:
    src = (source or "").split(":")[0]
    if ptype == "test":
        return "test"
    if src == "needs_you":
        return "needs_you"
    if (source or "").startswith("agent:proposal"):
        return "proposal"
    if category == "job":
        return "task"
    return category if category in KINDS else "generic"


def web_link(deep_link: Optional[str]) -> str:
    """`brain://chat/<id>` → `/chat.html?c=<id>`, `brain://code/<id>` → `?code=<id>`,
    anything else the chat page itself. Always a same-origin path, never the
    notification text."""
    raw = deep_link or ""
    link, _, query = raw.partition("?")
    # SPEC §832: the Projects page, on the invitations (`?projects=invites&folder=<id>`) or on a folder
    m = re.fullmatch(r"brain://projects(/invites)?", link)
    if m:
        f = re.fullmatch(r"folder=([A-Za-z0-9_-]{1,64})", next((q for q in query.split("&") if q.startswith("folder=")), ""))
        out = "?projects=invites" if m.group(1) else "?projects=1"
        return "/chat.html" + out + (f"&folder={f.group(1)}" if f else "")
    m = re.fullmatch(r"brain://chat/folder/([A-Za-z0-9_-]{1,64})", link)
    if m:
        return f"/chat.html?projects=1&folder={m.group(1)}"
    m = re.fullmatch(r"brain://(chat|code)/([A-Za-z0-9_-]{1,64})", link)
    if m:
        return f"/chat.html?{'c' if m.group(1) == 'chat' else 'code'}={m.group(2)}"
    return "/chat.html"


def build_payload(sub: Dict[str, Any], kind: str, link: str, notification_id: Optional[str]) -> bytes:
    labels = sub.get("labels") or {}
    title = labels.get(kind) or DEFAULT_LABELS.get(kind) or labels.get("generic") or DEFAULT_LABELS["generic"]
    title = title.replace("{name}", speaker_name(sub.get("user_id")))      # speaker voice; «Open ERI» is the app
    body = labels.get("body") or DEFAULT_LABELS["body"]
    d: Dict[str, Any] = {"v": 1, "k": kind, "t": title, "b": body, "u": link}
    if notification_id and _ID_RE.match(str(notification_id)):
        d["n"] = str(notification_id)
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()


# ── sending ─────────────────────────────────────────────────────────────────

def vapid_headers(endpoint: str, key, public: str, subject: str, *, now: Optional[float] = None) -> Dict[str, str]:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    u = urlsplit(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int((now or time.time()) + 12 * 3600),
                              "sub": subject}, separators=(",", ":")).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    sig = b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return {"Authorization": f"vapid t={head}.{claims}.{sig}, k={public}"}


async def _deliver(sub: Dict[str, Any], data: bytes, urgency: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    key, public, problem = keys()
    out: Dict[str, Any] = {"id": sub_id(sub["endpoint"]), "device_id": sub.get("device_id")}
    if problem:
        return {**out, "ok": False, "status": 0, "error": problem}
    try:
        body = push.encrypt_webpush(data, sub["p256dh"], sub["auth"])
        headers = {"TTL": str(cfg["ttl"]), "Urgency": urgency, "Content-Encoding": "aes128gcm",
                   "Content-Type": "application/octet-stream",
                   **vapid_headers(sub["endpoint"], key, public, cfg["subject"])}
        r = await http.client().post(sub["endpoint"], content=body, headers=headers, timeout=10)
    except httpx.HTTPError as e:
        return {**out, "ok": False, "status": 0, "error": type(e).__name__}
    except Exception as e:  # noqa: BLE001 — a malformed subscription must not stop the others
        return {**out, "ok": False, "status": 0, "error": type(e).__name__}
    out["status"] = r.status_code
    out["ok"] = 200 <= r.status_code < 300
    if r.status_code in (404, 410):
        out.update(gone=True, error="subscription gone")
    elif r.status_code in (401, 403):
        out["error"] = "push service rejected the VAPID credentials"
        log.error("webpush: %s rejected the VAPID credentials (HTTP %s)", urlsplit(sub["endpoint"]).hostname,
                  r.status_code)
    elif not out["ok"]:
        out["error"] = f"HTTP {r.status_code}"
    return out


async def send_to_user(user_id: str, *, category: str = "job", source: str = "", ptype: str = "",
                       deep_link: Optional[str] = None, notification_id: Optional[str] = None,
                       device_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Web Push to every subscription of `user_id` (only). None when the feature
    is off or the person has none (nothing to report); else
    `{ok, sent, failed, results[]}`. Subscriptions the push service calls gone
    (404/410) and expired ones are removed."""
    uid = (user_id or "").strip().lower()
    if not uid or not enabled():
        return None
    cfg = _cfg()
    st = store()
    now = time.time()
    async with st.lock:
        regs = st.load()
        live = _purge(regs, now, cfg["max_age_s"])
        if len(live) != len(regs):
            st.save(live)
        mine = [r for r in live if r.get("user_id") == uid and (device_id is None or r.get("device_id") == device_id)]
    if not mine:
        return None
    kind = kind_of(category, source, ptype)
    link = web_link(deep_link)
    urgency = "high" if kind in _HIGH else "normal"
    results = await asyncio.gather(*[
        _deliver(r, build_payload(r, kind, link, notification_id), urgency, cfg) for r in mine])
    gone = {r["endpoint"] for r, res in zip(mine, results) if res.get("gone")}
    async with st.lock:
        regs = st.load()
        for r in regs:
            for m, res in zip(mine, results):
                if r.get("endpoint") == m["endpoint"] and r.get("user_id") == uid:
                    if res.get("ok"):
                        r["last_ok"], r["failures"] = time.time(), 0
                    else:
                        r["failures"] = int(r.get("failures", 0)) + 1
        regs = [r for r in regs if not (r.get("user_id") == uid and r.get("endpoint") in gone)]
        st.save(regs)
    sent = sum(1 for r in results if r.get("ok"))
    out: Dict[str, Any] = {"ok": sent > 0, "sent": sent, "failed": len(results) - sent,
                           "results": [{k: v for k, v in r.items() if k != "gone"} for r in results]}
    if not out["ok"]:
        out["error"] = "; ".join(sorted({str(r.get("error") or f"HTTP {r.get('status')}") for r in results}))[:200]
    return out


def device_count(user_id: str) -> int:
    if not enabled():
        return 0
    now, max_age = time.time(), _cfg()["max_age_s"]
    uid = (user_id or "").strip().lower()
    return sum(1 for r in store().load() if r.get("user_id") == uid and not _expired(r, now, max_age))


# ── API ─────────────────────────────────────────────────────────────────────

class KeysIn(BaseModel):
    p256dh: str = Field(min_length=1, max_length=128)
    auth: str = Field(min_length=1, max_length=64)


class SubscribeIn(BaseModel):
    endpoint: str = Field(min_length=8, max_length=1024)
    keys: KeysIn
    expiration_time: Optional[float] = None          # ms since the epoch, as the browser reports it
    device_id: str = Field(min_length=1, max_length=64)
    label: Optional[str] = Field(None, max_length=120)
    previous_endpoint: Optional[str] = Field(None, max_length=1024)   # set by the service worker when the browser rotated it
    labels: Optional[Dict[str, Any]] = None


class UnsubscribeIn(BaseModel):
    endpoint: Optional[str] = Field(None, max_length=1024)
    device_id: Optional[str] = Field(None, max_length=64)


class TestIn(BaseModel):
    device_id: Optional[str] = Field(None, max_length=64)


def _public(r: Dict[str, Any]) -> Dict[str, Any]:
    host = urlsplit(r.get("endpoint", "")).hostname or ""
    return {"id": sub_id(r["endpoint"]), "device_id": r.get("device_id"), "label": r.get("label"),
            "service": host, "created": r.get("created"), "updated": r.get("updated"),
            "last_ok": r.get("last_ok"), "failures": r.get("failures", 0)}


def _require_enabled() -> None:
    s = status()
    if not s["enabled"]:
        raise ApiError(503, "webpush.disabled",
                       "web notifications are not enabled on this server "
                       f"(reason: {s['reason']}); an administrator sets WEBPUSH_ENABLED and the VAPID keys")


@router.get("/config")
async def get_config(_p: Principal = Depends(require_principal)):
    return status()


@router.get("/subscriptions")
async def list_subscriptions(p: Principal = Depends(require_principal)):
    cfg = _cfg()
    st = store()
    now = time.time()
    async with st.lock:
        regs = st.load()
        live = _purge(regs, now, cfg["max_age_s"])
        if len(live) != len(regs):
            st.save(live)
    return {"user_id": p.user_id, "subscriptions": [_public(r) for r in live if r.get("user_id") == p.user_id]}


@router.put("/subscriptions")
async def subscribe(req: SubscribeIn, p: Principal = Depends(require_principal)):
    _require_enabled()
    if not _DEVICE_RE.match(req.device_id):
        raise ApiError(422, "webpush.device_id", "device_id: letters, digits and _.:- only")
    endpoint = validate_endpoint(req.endpoint)
    if not push._valid_keys(req.keys.p256dh, req.keys.auth):
        raise ApiError(422, "webpush.keys", "the subscription keys are malformed (p256dh must be a 65-byte "
                                            "P-256 point and auth 16 bytes, base64url)")
    cfg = _cfg()
    uid = p.user_id.strip().lower()
    now = time.time()
    exp = req.expiration_time / 1000.0 if req.expiration_time else None
    if exp is not None and exp <= now:
        raise ApiError(422, "webpush.expired", "the browser reports this subscription as already expired: subscribe again")
    prev = req.previous_endpoint.strip() if req.previous_endpoint else None
    st = store()
    async with st.lock:
        regs = _purge(st.load(), now, cfg["max_age_s"])
        # The endpoint can have one owner: the browser proving it holds the keys
        # (a shared computer) moves it to whoever is signed in now.
        moved = [r for r in regs if r.get("endpoint") == endpoint and r.get("user_id") != uid]
        if moved:
            log.info("webpush: endpoint moved to another signed-in person on the same browser")
        # A browser that rotated its endpoint (same device, or the old one named
        # by the service worker) replaces the old record instead of adding one.
        replaced = [r for r in regs if r.get("user_id") == uid and r.get("endpoint") != endpoint
                    and (r.get("device_id") == req.device_id or (prev and r.get("endpoint") == prev))]
        drop = {id(r) for r in moved + replaced}
        regs = [r for r in regs if id(r) not in drop]
        cur = next((r for r in regs if r.get("user_id") == uid and r.get("endpoint") == endpoint), None)
        if cur is None:
            cur = {"user_id": uid, "endpoint": endpoint, "created": now, "failures": 0}
            regs.append(cur)
        cur.update({"device_id": req.device_id, "p256dh": req.keys.p256dh, "auth": req.keys.auth,
                    "label": _ua_label(req.label), "labels": _clean_labels(req.labels), "updated": now,
                    "expires_at": exp, "failures": 0})
        mine = sorted((r for r in regs if r.get("user_id") == uid), key=lambda r: r.get("updated", 0))
        for old in mine[:max(0, len(mine) - cfg["max_per_user"])]:
            regs.remove(old)
        st.save(regs)
    return {"ok": True, "subscription": _public(cur), "replaced": len(replaced)}


@router.delete("/subscriptions")
async def unsubscribe(req: UnsubscribeIn, p: Principal = Depends(require_principal)):
    if not req.endpoint and not req.device_id:
        raise ApiError(422, "webpush.target", "give the endpoint or the device_id to remove")
    uid = p.user_id.strip().lower()
    st = store()
    async with st.lock:
        regs = st.load()
        keep = [r for r in regs if not (r.get("user_id") == uid and (
            (req.endpoint and r.get("endpoint") == req.endpoint)
            or (req.device_id and not req.endpoint and r.get("device_id") == req.device_id)))]
        removed = len(regs) - len(keep)
        if removed:
            st.save(keep)
    return {"ok": True, "removed": removed}


@router.post("/test")
async def test_push(req: Optional[TestIn] = None, p: Principal = Depends(require_principal)):
    _require_enabled()
    req = req or TestIn()
    res = await send_to_user(p.user_id, category="message", ptype="test", device_id=req.device_id)
    if res is None:
        raise ApiError(404, "webpush.no_subscription", "this device has no web notification subscription: turn them on first")
    return res
