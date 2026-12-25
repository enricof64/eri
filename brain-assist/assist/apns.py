# SPDX-License-Identifier: MPL-2.0
"""Apple Push Notification service (APNs) for the iOS apps (SPEC §460).

UnifiedPush (`push.py`) reaches the Android apps and Web Push (`webpush.py`) the
browsers. The four iOS apps (ERI Chat, Note, Task, Brain) get their pushes from
here: each app registers its APNs device token (`POST /v1/app/push/apns/register`)
and `notify()` posts to it through `send_to_user()` whenever the person's `push`
channel is used.

Rules that matter:

1. **Off unless configured.** Needs `APNS_KEY_FILE` (the `.p8` key), `APNS_KEY_ID`
   and `APNS_TEAM_ID`. Without them `GET /config` says `enabled: false`, the
   register route answers 501, nothing is stored or sent and `notify()` behaves
   exactly as before: no error in the logs, only a debug line.
2. **The key only from a file**, never from an environment variable, never in a
   log, an error or an API answer. Device tokens are logged by their last six
   characters only.
3. **Provider token** (JWT ES256, `kid` = key id, `iss` = team id) is reused for
   45 minutes: Apple rejects tokens older than 60 minutes and throttles a
   provider that renews more often than every 20.
4. **Per person and per device.** A registration belongs to the authenticated
   person; every read, delete and send filters by `user_id`. The same device
   token cannot be held by two people: the one signed in now takes it over
   (a shared iPad), so the first person never gets the second's alerts.
5. **Short payload.** The notification's title (60 characters) and body (140),
   control characters stripped, as on Android; iOS's own «Show Previews» setting
   hides them on the lock screen. A device registered without `preview: true` (the default),
   and every work-space notification, gets a generic localised text instead (`en`,
   `it`, `fr`). Approvals add only the request id and nonce, so the lock-screen
   buttons work, never the request's verb, argument or text.
6. **Cleanup.** APNs 410 `Unregistered` (unless the token re-registered after
   Apple's timestamp), 400 `BadDeviceToken` and `DeviceTokenNotForTopic` delete
   the token at once; one not refreshed by its app nor delivered to for
   `APNS_MAX_AGE_DAYS` (180) is dropped; at most `APNS_MAX_PER_USER` (10) per person.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import push
from .speaker import speaker_name
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.apns")

router = APIRouter(prefix="/v1/app/push/apns")

ENVIRONMENTS = ("sandbox", "production")
DEFAULT_TOPIC_PREFIX = "io.github.enricof64.eri."
LOCALES = ("en", "it", "fr")
# Apple: a provider token must be at most 60 minutes old and must not be renewed
# more often than every 20 (`TooManyProviderTokenUpdates`).
JWT_TTL_S = 45 * 60

_TOKEN_RE = re.compile(r"^[0-9a-f]{32,200}$")
_BUNDLE_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,150}[A-Za-z0-9])?$")
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

# What a push can be about and the generic title of each kind, per language.
KINDS = ("task", "approval", "approval_result", "needs_you", "proposal", "reminder", "briefing",
         "alert", "message", "list", "checkin", "test", "generic")
TITLES: Dict[str, Dict[str, str]] = {
    "en": {"task": "{name} finished a task", "approval": "{name} needs your approval",
           "approval_result": "Approval handled", "needs_you": "Something needs you",
           "proposal": "An agent has a proposal", "reminder": "Reminder",
           "briefing": "Your briefing is ready", "alert": "{name} alert",
           "message": "New message from {name}", "list": "A shared list changed",
           "checkin": "A check-in for you",
           "test": "Notifications are working", "generic": "{name}",
           "body": "Open ERI to see the details."},  # speaker-name:allow (the app)
    "it": {"task": "{name} ha finito un lavoro", "approval": "{name} chiede la tua approvazione",
           "approval_result": "Approvazione gestita", "needs_you": "Qualcosa ha bisogno di te",
           "proposal": "Un agente ha una proposta", "reminder": "Promemoria",
           "briefing": "Il tuo briefing è pronto", "alert": "Allarme di {name}",
           "message": "Nuovo messaggio da {name}", "list": "Una lista condivisa è cambiata",
           "checkin": "Un check-in per te",
           "test": "Le notifiche funzionano", "generic": "{name}",
           "body": "Apri ERI per vedere i dettagli."},  # speaker-name:allow (the app)
    "fr": {"task": "{name} a terminé une tâche", "approval": "{name} demande votre approbation",
           "approval_result": "Approbation traitée", "needs_you": "Quelque chose a besoin de vous",
           "proposal": "Un agent a une proposition", "reminder": "Rappel",
           "briefing": "Votre briefing est prêt", "alert": "Alerte de {name}",
           "message": "Nouveau message de {name}", "list": "Une liste partagée a changé",
           "checkin": "Un check-in pour vous",
           "test": "Les notifications fonctionnent", "generic": "{name}",
           "body": "Ouvrez ERI pour voir les détails."},  # speaker-name:allow (the app)
}
# Immediate, user-visible kinds get priority 10; digests and suggestions 5.
_LOW_PRIORITY = ("briefing", "proposal")
APPROVAL_CATEGORY = "ERI_APPROVAL"
CHECKIN_CATEGORY = "ERI_CHECKIN"            # the app registers Yes / Snooze for it (SPEC §792)

# Reasons APNs gives for a token that will never work again.
_DEAD_REASONS = ("BadDeviceToken", "DeviceTokenNotForTopic", "Unregistered")


# ── configuration ───────────────────────────────────────────────────────────

def _cfg() -> Dict[str, Any]:
    e = os.environ
    return {
        "key_file": e.get("APNS_KEY_FILE", "").strip(),
        "key_id": e.get("APNS_KEY_ID", "").strip(),
        "team_id": e.get("APNS_TEAM_ID", "").strip(),
        "prefix": e.get("APNS_TOPIC_PREFIX", DEFAULT_TOPIC_PREFIX).strip() or DEFAULT_TOPIC_PREFIX,
        "store": e.get("APNS_STORE", "/data/apns.db"),
        "host_production": e.get("APNS_HOST_PRODUCTION", "api.push.apple.com").strip(),
        "host_sandbox": e.get("APNS_HOST_SANDBOX", "api.sandbox.push.apple.com").strip(),
        "ttl": int(float(e.get("APNS_TTL_S", "86400"))),
        "max_per_user": max(1, int(e.get("APNS_MAX_PER_USER", "10"))),
        "max_age_s": float(e.get("APNS_MAX_AGE_DAYS", "180")) * 86400,
        # `content-available` on alerts, so the app wakes to ack them (APNS_WAKE=0 turns it off)
        # `mutable-content` for the Notification Service Extension (APNS_NSE=0 turns it off; an app without the extension ignores it)
        "nse": e.get("APNS_NSE", "1").strip().lower() not in ("0", "false", "no", "off"),
        "wake": e.get("APNS_WAKE", "1").strip().lower() not in ("0", "false", "no", "off"),
    }


def _now() -> float:
    return time.time()


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


_key_cache: Dict[Tuple[str, float], Tuple[Any, str]] = {}


def _load_key(path: str) -> Tuple[Any, str]:
    """(private key, problem). The problem is a short code, never key material."""
    try:
        st = os.stat(path)
    except OSError:
        return None, "key_file_missing"
    ck = (path, st.st_mtime)
    if ck in _key_cache:
        return _key_cache[ck]
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        with open(path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
            raise ValueError("not P-256")
        out: Tuple[Any, str] = (key, "")
    except OSError:
        out = (None, "key_file_unreadable")
    except Exception:  # noqa: BLE001 — never echo key material
        out = (None, "key_invalid")
    _key_cache.clear()
    _key_cache[ck] = out
    if out[0] is not None and st.st_mode & 0o077:
        log.warning("apns: the key file is readable by group/others (chmod 600 it)")
    return out


TRANSPORT: Optional[httpx.AsyncBaseTransport] = None     # tests: a MockTransport standing for Apple
_client: Optional[httpx.AsyncClient] = None


def _h2_available() -> bool:
    try:
        import h2  # noqa: F401
        return True
    except ImportError:
        return False


def status() -> Dict[str, Any]:
    """`{enabled: True}` or `{enabled: False, reason}`. `not_configured` is the normal
    state of a server without an Apple account."""
    cfg = _cfg()
    if not (cfg["key_file"] or cfg["key_id"] or cfg["team_id"]):
        return {"enabled": False, "reason": "not_configured"}
    if not cfg["key_file"]:
        return {"enabled": False, "reason": "key_file_missing"}
    if not cfg["key_id"]:
        return {"enabled": False, "reason": "key_id_missing"}
    if not cfg["team_id"]:
        return {"enabled": False, "reason": "team_id_missing"}
    if not push._crypto_available():
        return {"enabled": False, "reason": "cryptography_missing"}
    _k, problem = _load_key(cfg["key_file"])
    if problem:
        return {"enabled": False, "reason": problem}
    if TRANSPORT is None and not _h2_available():
        return {"enabled": False, "reason": "http2_missing"}
    return {"enabled": True}


def enabled() -> bool:
    return bool(status()["enabled"])


def reset() -> None:
    """Tests: forget the cached key, provider token, HTTP client and store."""
    global _client, _jwt
    _key_cache.clear()
    _client = None
    _jwt = None


# ── provider token ──────────────────────────────────────────────────────────

_jwt: Optional[Tuple[str, float, Tuple[str, str]]] = None      # (token, issued_at, (key_id, team_id))


def provider_token(*, force: bool = False) -> str:
    """The ES256 JWT APNs wants (`kid` = key id, `iss` = team id, `iat`), reused for
    `JWT_TTL_S`. Raises RuntimeError with a short code if the key is not usable."""
    global _jwt
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    cfg = _cfg()
    ident = (cfg["key_id"], cfg["team_id"])
    now = _now()
    if not force and _jwt and _jwt[2] == ident and now - _jwt[1] < JWT_TTL_S:
        return _jwt[0]
    key, problem = _load_key(cfg["key_file"]) if cfg["key_file"] else (None, "key_file_missing")
    if key is None:
        raise RuntimeError(problem)
    head = b64u(json.dumps({"alg": "ES256", "kid": cfg["key_id"]}, separators=(",", ":")).encode())
    claims = b64u(json.dumps({"iss": cfg["team_id"], "iat": int(now)}, separators=(",", ":")).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    tok = f"{head}.{claims}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    _jwt = (tok, now, ident)
    return tok


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(http2=TRANSPORT is None, transport=TRANSPORT,
                                    timeout=httpx.Timeout(10.0, connect=5.0), follow_redirects=False)
    return _client


# ── store (sqlite) ──────────────────────────────────────────────────────────

_db_lock = threading.Lock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS apns_devices (
  token TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  app TEXT NOT NULL,
  bundle_id TEXT NOT NULL,
  environment TEXT NOT NULL,
  device_id TEXT NOT NULL DEFAULT '',
  locale TEXT NOT NULL DEFAULT 'en',
  preview INTEGER NOT NULL DEFAULT 0,
  label TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL,
  updated REAL NOT NULL,
  last_ok REAL NOT NULL DEFAULT 0,
  failures INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS apns_devices_user ON apns_devices(user_id);
"""


def _db() -> sqlite3.Connection:
    path = _cfg()["store"]
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _query(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _db_lock:
        conn = _db()
        try:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()


def _write(sql: str, args: tuple = ()) -> int:
    with _db_lock:
        conn = _db()
        try:
            cur = conn.execute(sql, args)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()


def _purge_old() -> None:
    cutoff = _now() - _cfg()["max_age_s"]
    _write("DELETE FROM apns_devices WHERE MAX(updated, last_ok) < ?", (cutoff,))


def devices_of(user_id: str, app: Optional[str] = None) -> List[Dict[str, Any]]:
    uid = (user_id or "").strip().lower()
    if app is None:
        return _query("SELECT * FROM apns_devices WHERE user_id=? ORDER BY updated DESC", (uid,))
    return _query("SELECT * FROM apns_devices WHERE user_id=? AND app=? ORDER BY updated DESC", (uid, app))


def device_count(user_id: str) -> int:
    """Registered iOS devices of a person (0 when the feature is off)."""
    if not enabled():
        return 0
    _purge_old()
    return len(devices_of(user_id))


def _tail(token: str) -> str:
    return "…" + token[-6:]


# ── payload ─────────────────────────────────────────────────────────────────

def kind_of(category: str, source: str = "", ptype: str = "") -> str:
    src = (source or "").split(":")[0]
    if ptype == "test":
        return "test"
    if ptype == "approval_result":
        return "approval_result"
    if src == "needs_you":
        return "needs_you"
    if (source or "").startswith("agent:proposal"):
        return "proposal"
    if (source or "").startswith("tasks:shared"):
        return "list"
    if src == "checkin":
        return "checkin"
    if category == "job":
        return "task"
    return category if category in KINDS else "generic"


def device_key(reg: Dict[str, Any]) -> str:
    """The key of an iOS registration in the delivery ledger (SPEC §792): its `device_id`, else the token's head."""
    did = str(reg.get("device_id") or "").strip()
    return did[:40] if did else str(reg.get("token") or "")[:8]


def _link(deep_link: Optional[str]) -> str:
    link = str(deep_link or "")
    return link if link.startswith("brain://") and len(link) <= 200 and not _CTRL_RE.search(link) else ""


def _thread_id(kind: str, link: str) -> str:
    """Groups notifications on the lock screen: one stack per conversation, approvals together."""
    m = re.match(r"brain://(chat|code)/([A-Za-z0-9_-]{1,64})", link)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    if kind in ("approval", "approval_result"):
        return "approvals"
    return "checkins" if kind == "checkin" else kind


def _clip(s: Any, n: int) -> str:
    return _CTRL_RE.sub(" ", str(s or "")).strip()[:n]


def build_payload(reg: Dict[str, Any], clean: Dict[str, Any], kind: str) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """(JSON body, extra APNs headers) for one device. `clean` is notify's cleaned payload."""
    lang = reg.get("locale") if reg.get("locale") in LOCALES else "en"
    who = speaker_name(reg.get("user_id"))
    labels = {k: v.replace("{name}", who) for k, v in TITLES[lang].items()}   # speaker voice; «Open ERI» is the app
    link = _link(clean.get("deep_link"))
    preview = bool(reg.get("preview")) and not clean.get("space")
    if preview and clean.get("body"):
        title, body = _clip(clean.get("title"), 60) or labels.get(kind, labels["generic"]), _clip(clean.get("body"), 140)
    else:
        title, body = labels.get(kind, labels["generic"]), labels["body"]
    aps: Dict[str, Any] = {"alert": {"title": title, "body": body}, "sound": "default",
                           "thread-id": _thread_id(kind, link)}
    eri: Dict[str, Any] = {"v": 1, "kind": kind}
    if link:
        eri["link"] = link
    # The icon badge: the app's unread count, computed once per send (SPEC §792). Absent = the app keeps its own.
    if isinstance(clean.get("badge"), int) and 0 <= clean["badge"] <= 9999:
        aps["badge"] = clean["badge"]
    # Wake the app in the background so it can confirm the delivery (ack): best effort, Apple throttles it (SPEC §792)
    if _cfg()["wake"]:
        aps["content-available"] = 1
    # The Notification Service Extension of the iOS apps (SPEC §792) runs for a push marked mutable: it acks, reconciles, sets the badge
    if _cfg()["nse"]:
        aps["mutable-content"] = 1
    ci = clean.get("checkin") if isinstance(clean.get("checkin"), dict) else None
    if ci and kind == "checkin" and _ID_RE.match(str(ci.get("id") or "")) and not clean.get("space"):
        eri["checkin"] = {"id": str(ci["id"])}
        aps["category"] = CHECKIN_CATEGORY      # Yes / Snooze are fixed per category, registered by the app
    nid = clean.get("notification_id")
    if nid and _ID_RE.match(str(nid)):
        eri["nid"] = str(nid)
    ap = clean.get("approval") if isinstance(clean.get("approval"), dict) else None
    headers: Dict[str, str] = {}
    collapse = str(nid) if nid and _ID_RE.match(str(nid)) else ""
    if ap and _ID_RE.match(str(ap.get("id") or "")):
        aid = str(ap["id"])
        eri["approval"] = {"id": aid}
        # where a tap leads: the chat or Code session that asked (the card shows every parameter there)
        # rather than the bare approval link, which the iOS apps do not route
        if _link(ap.get("open_link")):
            eri["link"] = _link(ap["open_link"])
        collapse = f"ap-{aid}"[:64]              # the result replaces the question on the lock screen
        if kind == "approval":
            nonce = str(ap.get("nonce") or "")
            if _NONCE_RE.match(nonce):
                eri["approval"]["nonce"] = nonce
                aps["category"] = APPROVAL_CATEGORY      # the app registered Approve/Deny for this category
            # the one kind that must break through a focus mode
            aps["interruption-level"] = "time-sensitive"
        exp = ap.get("expires")
        if isinstance(exp, (int, float)) and exp > 0:
            headers["_approval_expires"] = str(int(exp))
            eri["approval"]["exp"] = int(exp)       # the app refuses Approve/Deny and removes the banner after it
    if collapse:
        headers["apns-collapse-id"] = collapse[:64]
    return {"aps": aps, "eri": eri}, headers


def _expiration(headers: Dict[str, str], ttl: int) -> Optional[int]:
    """`apns-expiration` (epoch seconds); None when the approval it is about already expired."""
    exp = _now() + ttl
    ae = headers.pop("_approval_expires", None)
    if ae:
        exp = min(exp, int(ae))
        if exp <= _now():
            return None
    return int(exp)


# ── sending ─────────────────────────────────────────────────────────────────

async def _post(reg: Dict[str, Any], body: bytes, headers: Dict[str, str], cfg: Dict[str, Any],
                token: str) -> httpx.Response:
    host = cfg["host_sandbox"] if reg["environment"] == "sandbox" else cfg["host_production"]
    h = {**headers, "authorization": f"bearer {token}", "apns-topic": reg["bundle_id"],
         "content-type": "application/json"}
    return await _http().post(f"https://{host}/3/device/{reg['token']}", content=body, headers=h)


async def _deliver(reg: Dict[str, Any], clean: Dict[str, Any], kind: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"id": reg["token"][:8], "device_id": reg.get("device_id"), "environment": reg["environment"],
                           "key": device_key(reg)}
    payload, extra = build_payload(reg, clean, kind)
    expiration = _expiration(extra, cfg["ttl"])
    if expiration is None:
        return {**out, "ok": False, "status": 0, "error": "approval expired"}
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    headers = {"apns-push-type": "alert", "apns-id": str(uuid.uuid4()), "apns-expiration": str(expiration),
               "apns-priority": "5" if kind in _LOW_PRIORITY else "10", **extra}
    try:
        r = await _post(reg, body, headers, cfg, provider_token())
        if r.status_code == 403 and _reason(r) == "ExpiredProviderToken":
            r = await _post(reg, body, headers, cfg, provider_token(force=True))
    except RuntimeError as e:                      # key not usable: short code, no material
        return {**out, "ok": False, "status": 0, "error": str(e)}
    except httpx.HTTPError as e:
        return {**out, "ok": False, "status": 0, "error": type(e).__name__}
    except Exception as e:  # noqa: BLE001 — one bad device must not stop the others
        return {**out, "ok": False, "status": 0, "error": type(e).__name__}
    out["status"] = r.status_code
    out["ok"] = r.status_code == 200
    if out["ok"]:
        return out
    reason = _reason(r)
    out["error"] = f"{reason or 'HTTP ' + str(r.status_code)}"
    if reason in _DEAD_REASONS or r.status_code == 410:
        stamp = _stamp(r)
        # 410 with a timestamp older than the registration: the app registered again since, keep it
        if not (r.status_code == 410 and stamp and reg.get("updated", 0) * 1000 > stamp):
            out["gone"] = True
            out["error"] = "token gone"
    elif r.status_code in (401, 403):
        out["error"] = "apns rejected the provider credentials"
        log.error("apns: Apple rejected the provider credentials (HTTP %s, %s): check APNS_KEY_ID, "
                  "APNS_TEAM_ID and that the key is enabled for APNs", r.status_code, reason)
    elif reason == "TopicDisallowed":
        log.error("apns: topic %s not allowed for this key", reg["bundle_id"])
    return out


def _reason(r: httpx.Response) -> str:
    try:
        return str(r.json().get("reason") or "")
    except Exception:  # noqa: BLE001
        return ""


def _stamp(r: httpx.Response) -> int:
    try:
        return int(r.json().get("timestamp") or 0)
    except Exception:  # noqa: BLE001
        return 0


async def send_to_user(user_id: str, clean: Dict[str, Any], *, category: str = "job", source: str = "",
                       app: Optional[str] = None, device_id: Optional[str] = None,
                       skip_devices: Optional[set] = None, badges: Optional[Dict[str, int]] = None) -> Optional[Dict[str, Any]]:
    """APNs to the iOS devices of `user_id` (only). None when the feature is off or the
    person has no device (nothing to report); else `{ok, sent, failed, results[]}`.
    `app`: the app the notification belongs to; none registered -> Second Brain's devices.
    `skip_devices`: device keys already served (a retry of the same notification, SPEC §792).
    `badges`: `{app: unread}`; the icon badge of the app each device belongs to (the fallback app's, if it fell back).
    Tokens APNs calls dead are deleted."""
    uid = (user_id or "").strip().lower()
    if not uid or not enabled():
        return None
    _purge_old()
    cfg = _cfg()
    every = app == "all"                       # the test push: every app of the person
    target = push.norm_app(app) if app and not every else push.DEFAULT_APP
    mine = devices_of(uid) if every else devices_of(uid, target)
    fallback = False
    if not mine and not every and target != push.DEFAULT_APP:
        mine, fallback = devices_of(uid, push.DEFAULT_APP), True
    if device_id is not None:
        mine = [d for d in mine if d.get("device_id") == device_id]
    if not mine:
        return None
    skipped = 0
    if skip_devices:
        kept = [d for d in mine if device_key(d) not in skip_devices]
        skipped, mine = len(mine) - len(kept), kept
        if not mine:
            return {"ok": True, "sent": 0, "failed": 0, "skipped": skipped, "app_fallback": fallback, "results": []}
    kind = kind_of(category, source, str(clean.get("type") or ""))
    sem = asyncio.Semaphore(10)

    async def one(reg: Dict[str, Any]) -> Dict[str, Any]:
        async with sem:
            c = clean
            if badges is not None and reg.get("app") in badges and "badge" not in clean:
                c = {**clean, "badge": badges[reg["app"]]}
            return await _deliver(reg, c, kind, cfg)

    results = await asyncio.gather(*[one(r) for r in mine])
    now = _now()
    for reg, res in zip(mine, results):
        if res.get("gone"):
            _write("DELETE FROM apns_devices WHERE token=? AND user_id=?", (reg["token"], uid))
            log.info("apns: removed a dead device token (%s)", _tail(reg["token"]))
        elif res.get("ok"):
            _write("UPDATE apns_devices SET last_ok=?, failures=0 WHERE token=?", (now, reg["token"]))
        else:
            _write("UPDATE apns_devices SET failures=failures+1 WHERE token=?", (reg["token"],))
    sent = sum(1 for r in results if r.get("ok"))
    out: Dict[str, Any] = {"ok": sent > 0, "sent": sent, "failed": len(results) - sent, "app_fallback": fallback,
                           "results": [{k: v for k, v in r.items() if k != "gone"} for r in results]}
    if skipped:
        out["skipped"] = skipped
    if not out["ok"]:
        out["error"] = "; ".join(sorted({str(r.get("error") or f"HTTP {r.get('status')}") for r in results}))[:200]
    return out


async def _deliver_raw(reg: Dict[str, Any], payload: Dict[str, Any], push_type: str, priority: str,
                       cfg: Dict[str, Any], ttl: int) -> Dict[str, Any]:
    """One push that is NOT an alert (SPEC §792): `background` (silent, `content-available`) or a badge-only `alert`.
    Same provider token, same host per environment and the same cleanup of dead tokens as `_deliver`."""
    out: Dict[str, Any] = {"id": reg["token"][:8], "device_id": reg.get("device_id"), "key": device_key(reg)}
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    headers = {"apns-push-type": push_type, "apns-id": str(uuid.uuid4()), "apns-priority": priority,
               "apns-expiration": str(int(_now() + ttl))}
    try:
        r = await _post(reg, body, headers, cfg, provider_token())
        if r.status_code == 403 and _reason(r) == "ExpiredProviderToken":
            r = await _post(reg, body, headers, cfg, provider_token(force=True))
    except RuntimeError as e:
        return {**out, "ok": False, "status": 0, "error": str(e)}
    except Exception as e:  # noqa: BLE001 — one bad device must not stop the others
        return {**out, "ok": False, "status": 0, "error": type(e).__name__}
    out["status"], out["ok"] = r.status_code, r.status_code == 200
    if not out["ok"]:
        reason = _reason(r)
        out["error"] = reason or f"HTTP {r.status_code}"
        if reason in _DEAD_REASONS or r.status_code == 410:
            out["gone"] = True
    return out


async def send_dismiss(user_id: str, ids: List[str], badges: Optional[Dict[str, int]] = None) -> int:
    """Read on one device = gone from the iPhones (SPEC §792). To EVERY iOS device of the person, whatever the app
    (the person may have only ERI Task on the iPhone): a silent `background` push with the notification ids, which the app
    uses to remove its delivered notifications, plus a separate badge-only push per device (Apple does not allow a badge in a
    background push, and iOS throttles background pushes or drops them after a force-quit: the badge must not depend on it).
    Returns the number of pushes Apple accepted. Best effort: never raises."""
    uid = (user_id or "").strip().lower()
    ids = [str(i) for i in ids if _ID_RE.match(str(i))][:50]
    if not uid or not ids or not enabled():
        return 0
    try:
        regs = devices_of(uid)
        if not regs:
            return 0
        cfg = _cfg()
        sem = asyncio.Semaphore(10)

        async def one(reg: Dict[str, Any], payload: Dict[str, Any], kind: str, prio: str) -> Dict[str, Any]:
            async with sem:
                return await _deliver_raw(reg, payload, kind, prio, cfg, 3600)

        jobs: List[Tuple[Dict[str, Any], Any]] = []
        for reg in regs:
            jobs.append((reg, one(reg, {"aps": {"content-available": 1}, "eri": {"v": 1, "type": "dismiss", "ids": ids}},
                                  "background", "5")))
            if badges is not None and reg.get("app") in badges:
                jobs.append((reg, one(reg, {"aps": {"badge": max(0, int(badges[reg["app"]]))}}, "alert", "5")))
        results = await asyncio.gather(*[j for _r, j in jobs])
        for (reg, _j), res in zip(jobs, results):
            if res.get("gone"):
                _write("DELETE FROM apns_devices WHERE token=? AND user_id=?", (reg["token"], uid))
        return sum(1 for r in results if r.get("ok"))
    except Exception:  # noqa: BLE001 — a dismiss is best effort
        log.exception("apns: dismiss non inviato a %s", uid)
        return 0


async def safe_send(user_id: str, payload: Dict[str, Any], *, category: str, source: str, app: Optional[str]) -> Optional[Dict[str, Any]]:
    """`send_to_user` for senders that talk to `push.send_push` directly (shared lists, check-ins) and
    must get APNs next to it: never raises; None when off or the person has no iPhone."""
    try:
        return await send_to_user(user_id, {"type": "system", **payload}, category=category, source=source, app=app)
    except Exception as e:  # noqa: BLE001 — a channel must not take the others down
        log.exception("apns verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__, "sent": 0}


# ── API ─────────────────────────────────────────────────────────────────────

class RegisterIn(BaseModel):
    device_token: str = Field(min_length=1, max_length=256)
    bundle_id: str = Field(min_length=1, max_length=160)
    environment: str = Field(min_length=1, max_length=16)
    app: Optional[str] = Field(None, max_length=32)
    device_id: Optional[str] = Field(None, max_length=64)
    locale: Optional[str] = Field(None, max_length=16)
    # Privacy by default (audit 2026-12-04 P-13): the text of a notification goes to Apple in the clear only when the
    # device ASKED for it. The apps do not send the field yet, so until they have a switch every device gets the
    # generic text; send `preview: true` to opt in.
    preview: bool = False
    label: Optional[str] = Field(None, max_length=120)


class UnregisterIn(BaseModel):
    device_token: Optional[str] = Field(None, max_length=256)
    device_id: Optional[str] = Field(None, max_length=64)
    app: Optional[str] = Field(None, max_length=32)


class TestIn(BaseModel):
    device_id: Optional[str] = Field(None, max_length=64)
    app: Optional[str] = Field(None, max_length=32)


def _public(r: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": r["token"][:8], "token_tail": r["token"][-6:], "app": r["app"], "bundle_id": r["bundle_id"],
            "environment": r["environment"], "device_id": r.get("device_id") or None, "locale": r["locale"],
            "preview": bool(r["preview"]), "label": r.get("label") or None, "created": r["created"],
            "updated": r["updated"], "last_ok": r["last_ok"] or None, "failures": r["failures"]}


def _require_enabled() -> None:
    s = status()
    if not s["enabled"]:
        raise ApiError(501, "apns.disabled",
                       f"iOS notifications are not enabled on this server (reason: {s['reason']}); "
                       "an administrator sets APNS_KEY_FILE, APNS_KEY_ID and APNS_TEAM_ID")


def _norm_locale(v: Optional[str]) -> str:
    lang = (v or "").strip().lower().replace("_", "-")[:2]
    return lang if lang in LOCALES else "en"


@router.get("/config")
async def get_config(_p: Principal = Depends(require_principal)):
    return status()


@router.post("/register")
async def register(req: RegisterIn, p: Principal = Depends(require_principal)):
    _require_enabled()
    token = req.device_token.strip().lower()
    if not _TOKEN_RE.match(token):
        raise ApiError(422, "apns.device_token", "device_token must be the hex string of the APNs token")
    cfg = _cfg()
    bundle = req.bundle_id.strip()
    if not _BUNDLE_RE.match(bundle) or not bundle.startswith(cfg["prefix"]):
        raise ApiError(422, "apns.bundle_id", "this bundle id is not one of this server's apps")
    env = req.environment.strip().lower()
    if env not in ENVIRONMENTS:
        raise ApiError(422, "apns.environment", "environment must be sandbox or production")
    app = push.norm_app(req.app, strict=True)
    device_id = (req.device_id or "").strip()
    if device_id and not _DEVICE_RE.match(device_id):
        raise ApiError(422, "apns.device_id", "device_id: letters, digits and _.:- only")
    uid = p.user_id.strip().lower()
    now = _now()
    _purge_old()
    with _db_lock:
        conn = _db()
        try:
            # A token has one owner (the person signed in now); a device that got a new token
            # (same person, app and device_id) replaces its old record.
            conn.execute("DELETE FROM apns_devices WHERE token=? AND user_id!=?", (token, uid))
            if device_id:
                conn.execute("DELETE FROM apns_devices WHERE user_id=? AND app=? AND device_id=? AND token!=?",
                             (uid, app, device_id, token))
            cur = conn.execute("SELECT created FROM apns_devices WHERE token=?", (token,)).fetchone()
            conn.execute(
                "INSERT OR REPLACE INTO apns_devices(token,user_id,app,bundle_id,environment,device_id,locale,preview,"
                "label,created,updated,last_ok,failures) VALUES(?,?,?,?,?,?,?,?,?,?,?,"
                "COALESCE((SELECT last_ok FROM apns_devices WHERE token=?),0),0)",
                (token, uid, app, bundle, env, device_id, _norm_locale(req.locale), 1 if req.preview else 0,
                 _clip(req.label, 80), cur["created"] if cur else now, now, token))
            rows = conn.execute("SELECT token FROM apns_devices WHERE user_id=? ORDER BY updated DESC", (uid,)).fetchall()
            for old in rows[cfg["max_per_user"]:]:
                conn.execute("DELETE FROM apns_devices WHERE token=?", (old["token"],))
            conn.commit()
        finally:
            conn.close()
    row = next(r for r in devices_of(uid) if r["token"] == token)
    log.info("apns: registered a %s device for %s (%s)", env, app, _tail(token))
    return {"ok": True, "device": _public(row)}


@router.delete("/register")
async def unregister(req: UnregisterIn, p: Principal = Depends(require_principal)):
    """Removes the caller's own registration (works even when the feature is off)."""
    if not req.device_token and not req.device_id:
        raise ApiError(422, "apns.target", "give the device_token or the device_id to remove")
    uid = p.user_id.strip().lower()
    if req.device_token:
        n = _write("DELETE FROM apns_devices WHERE user_id=? AND token=?", (uid, req.device_token.strip().lower()))
    elif req.app:
        n = _write("DELETE FROM apns_devices WHERE user_id=? AND device_id=? AND app=?",
                   (uid, req.device_id, push.norm_app(req.app)))
    else:
        n = _write("DELETE FROM apns_devices WHERE user_id=? AND device_id=?", (uid, req.device_id))
    return {"ok": True, "removed": n}


@router.get("/register")
async def list_devices(p: Principal = Depends(require_principal)):
    if not enabled():
        return {"user_id": p.user_id, "devices": []}
    _purge_old()
    return {"user_id": p.user_id, "devices": [_public(r) for r in devices_of(p.user_id)]}


@router.post("/test")
async def test_push(req: Optional[TestIn] = None, p: Principal = Depends(require_principal)):
    _require_enabled()
    req = req or TestIn()
    clean = {"type": "test", "title": speaker_name(p.user_id), "body": "", "deep_link": "brain://today"}
    res = await send_to_user(p.user_id, clean, category="message", source="apns:test", app=req.app or "all",
                             device_id=req.device_id)
    if res is None:
        raise ApiError(404, "apns.no_device", "no iOS device is registered for this account: open the app first")
    return res
