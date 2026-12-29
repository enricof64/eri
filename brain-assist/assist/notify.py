# SPDX-License-Identifier: MPL-2.0
"""Notifications to a person: UnifiedPush and/or WhatsApp (P9, §4.4).

A single exit point for everything the server sends on its own initiative
(jobs, script pushes, background work, alarms):

    res = await notify("alice", {"title": "...", "body": "...", "category": "job"})
    res.delivered  # True only if AT LEAST one channel delivered

Rules (from the house's lessons, P9 §3):
- **every delivery has an explicit outcome** (`DeliveryResult`), with the detail
  per channel; no successful channel = error logged and COUNTED
  (`STATS["failed"]`), never a silent 200;
- the channel is chosen by **category** (`briefing`, `reminder`, `alert`,
  `message`, `job`) according to the user's preferences, stored on the server and
  editable from the app (`GET/PUT /v1/app/notify/prefs`);
- if the chosen channel does not deliver (e.g. WhatsApp down: it already happened for
  weeks without anyone noticing) it **falls back** to the other, and the
  fallback is written in the outcome (`fallback_used`);
- **every notification is archived** (`inbox.py`, «Notifiche» section of the app)
  with the full text and the outcome, EVEN if no channel delivered it:
  nothing is lost. `source` says who sent it (job, route, work...).

**Which app** (2026-10-08, table since SPEC §769): Second Brain, ERI Chat, ERI Note and
ERI Task each have their own UnifiedPush endpoint. `notify(..., app=)` chooses the app;
without it the owner comes from the table in `notify_owner.py` (approvals always ERI
Chat, the briefing and the newsletter where their chat is, a documented fallback from
the deep link for a source with no row). If the chosen app has no registrations it falls
back to Second Brain (`push.send_push`), and the outcome says so (`app_fallback`).

**One exit** (§769): every push to a person leaves from here. `notify()` for what a person
reads (archived, all channels); `send_data()` for the silent data pushes (widget/note
refresh: not archived, no banner, UnifiedPush only). A test forbids `push.send_push`
anywhere else.

WhatsApp goes through an interface (`WhatsAppSender`): the real implementation is
the client of the `wa-bridge` sidecar (channels branch), which registers it with
`set_whatsapp_sender()`. Until it exists, `_NullWhatsApp` answers «non
disponibile» and falls back to UnifiedPush.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import apns, inbox, notify_owner, notify_policy, push, webpush
from .auth import Principal, require_principal
from .errors import ApiError
from .server_texts import t
from .speaker import speaker_name

log = logging.getLogger("brain-assist.notify")

# `approval` (2026-10-07): approval requests for server actions
# (approvals.py) and their outcome. Always push: the Approve/Deny buttons exist
# only in the app, and the request data must not go on WhatsApp.
CATEGORIES = ("briefing", "reminder", "alert", "message", "job", "approval")
CHANNELS = ("push", "whatsapp", "both")
PRIORITY_HINTS = ("info", "warning", "critical")
_NTFY_PRIORITY = {"1": "info", "2": "info", "3": "info", "4": "warning", "5": "critical",
                  "min": "info", "low": "info", "default": "info", "high": "warning",
                  "urgent": "critical", "max": "critical"}
# Default per category. Push everywhere: WhatsApp is down today, and for an alarm
# what matters is that it arrives (P9 §4.4: «ntfy/UnifiedPush prima»). Alarms go on
# both channels when WhatsApp comes back, for redundancy.
DEFAULTS: Dict[str, str] = {"briefing": "push", "reminder": "push", "alert": "both",
                            "message": "push", "job": "push", "approval": "push"}
# Category -> `type` of the UnifiedPush payload (SPEC 4.A.1: it decides the Android
# channel and therefore sound/importance on the phone).
PUSH_TYPE: Dict[str, str] = {"briefing": "briefing", "reminder": "reminder", "alert": "system",
                             "message": "assist", "job": "system", "approval": "approval"}


def target_app(payload: Dict[str, Any], source: Optional[str] = None,
               category: Optional[str] = None) -> str:
    """The app that owns a notification: the table of `notify_owner` (SPEC §769)."""
    return notify_owner.resolve(payload, source, category)[0]


# ── WhatsApp (interfaccia) ──────────────────────────────────────────────────

@runtime_checkable
class WhatsAppSender(Protocol):
    """Contract for the WhatsApp sidecar client (branch `feat/p9-canali`).

    `send_text` does NOT raise: it returns `{"ok": bool, "error"?: str, ...}`.
    `available` says whether the bridge is connected and whether the user has an
    associated number (channel identity map)."""

    async def available(self, user_id: str) -> bool: ...

    async def send_text(self, user_id: str, text: str) -> Dict[str, Any]: ...


class _NullWhatsApp:
    async def available(self, user_id: str) -> bool:
        return False

    async def send_text(self, user_id: str, text: str) -> Dict[str, Any]:
        return {"ok": False, "error": "whatsapp not available"}


_WA: WhatsAppSender = _NullWhatsApp()


def set_whatsapp_sender(sender: Optional[WhatsAppSender]) -> None:
    """The sidecar registers its own client here (None = back to the no-op)."""
    global _WA
    _WA = sender or _NullWhatsApp()


def whatsapp_sender() -> WhatsAppSender:
    return _WA


# ── preferenze (file JSON in /data) ─────────────────────────────────────────

def _prefs_path() -> str:
    return os.getenv("NOTIFY_PREFS_STORE", "/data/notify_prefs.json")


def default_briefing_time() -> str:
    t = os.getenv("BRIEFING_TIME", "08:30").strip()
    return t if _valid_hhmm(t) else "08:30"


def _valid_hhmm(t: str) -> bool:
    try:
        h, m = t.split(":")
        return len(h) == 2 and len(m) == 2 and 0 <= int(h) < 24 and 0 <= int(m) < 60
    except (ValueError, AttributeError):
        return False


_PREFS_LOCK = asyncio.Lock()


def _load_all() -> Dict[str, Any]:
    try:
        with open(_prefs_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("preferenze notifiche illeggibili: %s", _prefs_path())
        return {}


def _save_all(data: Dict[str, Any]) -> None:
    path = _prefs_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def user_prefs(user_id: str) -> Dict[str, Any]:
    """Preferenze EFFETTIVE (default + scelte dell'utente)."""
    raw = ((_load_all().get("users") or {}).get(user_id) or {})
    cats = dict(DEFAULTS)
    for k, v in (raw.get("categories") or {}).items():
        if k in CATEGORIES and v in CHANNELS:
            cats[k] = v
    bt = raw.get("briefing_time")
    return {"categories": cats,
            "briefing_time": bt if isinstance(bt, str) and _valid_hhmm(bt) else default_briefing_time(),
            "briefing_enabled": raw.get("briefing_enabled"),   # None = server default
            "explicit": sorted((raw.get("categories") or {}).keys())}


def users_with_prefs() -> List[str]:
    return sorted((_load_all().get("users") or {}).keys())


async def set_user_prefs(user_id: str, categories: Optional[Dict[str, str]] = None,
                         briefing_time: Optional[str] = None,
                         briefing_enabled: Optional[bool] = None) -> Dict[str, Any]:
    for k, v in (categories or {}).items():
        if k not in CATEGORIES:
            raise ApiError(422, "notify.category", f"unknown category '{k}' (use {', '.join(CATEGORIES)})")
        if v not in CHANNELS:
            raise ApiError(422, "notify.channel", f"unknown channel '{v}' (use {', '.join(CHANNELS)})")
    if briefing_time is not None and not _valid_hhmm(briefing_time):
        raise ApiError(422, "notify.briefing_time", "briefing_time must be HH:MM")
    async with _PREFS_LOCK:
        data = _load_all()
        users = data.setdefault("users", {})
        cur = users.setdefault(user_id, {})
        if categories:
            cur.setdefault("categories", {}).update(categories)
        if briefing_time is not None:
            cur["briefing_time"] = briefing_time
        if briefing_enabled is not None:
            cur["briefing_enabled"] = bool(briefing_enabled)
        cur["updated"] = time.time()
        data["version"] = 1
        _save_all(data)
    return user_prefs(user_id)


def user_section(user_id: str, name: str) -> Dict[str, Any]:
    """A named block of a user's preferences kept in the same file (e.g. the
    morning brief's sections, `agenda/prefs.py`). {} when absent."""
    raw = ((_load_all().get("users") or {}).get(user_id) or {})
    v = raw.get(name)
    return dict(v) if isinstance(v, dict) else {}


async def set_user_section(user_id: str, name: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    """Merge `fields` into the named block (same lock and atomic write as the
    channel preferences)."""
    async with _PREFS_LOCK:
        data = _load_all()
        cur = data.setdefault("users", {}).setdefault(user_id, {})
        sec = cur.get(name) if isinstance(cur.get(name), dict) else {}
        sec.update(fields)
        cur[name] = sec
        cur["updated"] = time.time()
        data["version"] = 1
        _save_all(data)
    return user_section(user_id, name)


# ── esito e contatori ───────────────────────────────────────────────────────

@dataclass
class DeliveryResult:
    user_id: str
    category: str
    requested: str                       # channel requested (or from preference)
    delivered: bool = False
    channels: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    fallback_used: bool = False
    error: Optional[str] = None
    notification_id: Optional[str] = None   # id in the archive (None = not archived)
    app: str = "brain"                      # app the push was meant for
    deduped: bool = False                   # the same event was already delivered: nothing sent (§775)
    queued: bool = False                    # held for the digest: nothing sent now (§775)

    @property
    def delivered_count(self) -> int:
        return sum(1 for c in self.channels.values() if c.get("ok"))

    def as_dict(self) -> Dict[str, Any]:
        return {"user_id": self.user_id, "category": self.category,
                "requested": self.requested, "delivered": self.delivered,
                "delivered_count": self.delivered_count, "fallback_used": self.fallback_used,
                "channels": self.channels, "error": self.error,
                "notification_id": self.notification_id, "app": self.app,
                "deduped": self.deduped, "queued": self.queued}


STATS: Dict[str, Any] = {"ok": 0, "failed": 0, "last_ok": None, "last_failed": None,
                         "last_error": None, "per_channel": {}, "owner": {}}


def _count(res: DeliveryResult) -> None:
    now = time.time()
    if res.delivered:
        STATS["ok"] += 1
        STATS["last_ok"] = now
    else:
        STATS["failed"] += 1
        STATS["last_failed"] = now
        STATS["last_error"] = res.error
    for ch, r in res.channels.items():
        pc = STATS["per_channel"].setdefault(ch, {"ok": 0, "failed": 0, "last_ok": None,
                                                  "last_error": None})
        if r.get("ok"):
            pc["ok"] += 1
            pc["last_ok"] = now
        else:
            pc["failed"] += 1
            pc["last_error"] = r.get("error")


def reset_stats() -> None:
    STATS.update({"ok": 0, "failed": 0, "last_ok": None, "last_failed": None,
                  "last_error": None, "per_channel": {}, "owner": {}})
    STATS.pop("deduped", None)
    STATS.pop("queued", None)


# ── invio ───────────────────────────────────────────────────────────────────

def _skip_of(already: set, platform: str) -> set:
    """The device keys of `platform` that already got this notification (SPEC §792)."""
    pre = platform + ":"
    return {k[len(pre):] for k in already if k.startswith(pre)}


async def _send_push(user_id: str, payload: Dict[str, Any], app: str = "brain",
                     skip: Optional[set] = None, app_fallback: bool = True) -> Dict[str, Any]:
    try:
        r = await push.send_push(user_id, payload, app=app, fallback=app_fallback, **({"skip_devices": skip} if skip else {}))
    except Exception as e:  # noqa: BLE001 — one channel must not bring down the other
        log.exception("push verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__}
    if not r.get("results"):
        if r.get("skipped"):                   # a retry: every device of the app already has it
            return {"ok": True, "sent": 0, "already": True, "skipped": r["skipped"], "app": r.get("app", app)}
        return {"ok": False, "error": "no push registration for this user", "sent": 0}
    out = {"ok": r.get("sent", 0) > 0, "sent": r.get("sent", 0), "failed": r.get("failed", 0),
           "app": r.get("app", app), "app_fallback": bool(r.get("app_fallback")),
           "devices": [f"android:{x['key']}" for x in r.get("results") or [] if x.get("ok") and x.get("key")]}
    if not out["ok"]:
        errs = [x.get("error") or f"HTTP {x.get('status')}" for x in r.get("results") or []]
        out["error"] = "; ".join(sorted({str(e) for e in errs}))[:200] or "push failed"
    return out


async def _send_webpush(user_id: str, clean: Dict[str, Any], category: str, source: str) -> Optional[Dict[str, Any]]:
    """Web Push (SPEC §434) next to UnifiedPush: None when it is off or the person
    has no browser subscribed. Generic payload only (webpush.py)."""
    try:
        return await webpush.send_to_user(
            user_id, category=category, source=source, deep_link=clean.get("deep_link"),
            notification_id=clean.get("notification_id"))
    except Exception as e:  # noqa: BLE001 — a channel must not take the other down
        log.exception("webpush verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__, "sent": 0}


async def _badges(user_id: str, app: str) -> Dict[str, int]:
    """The icon badge of each iOS app of the person: its unread rows, +1 for the notification being sent
    (its row does not carry the app yet). The app it falls back to when `app` has no iPhone gets the +1."""
    try:
        apps = {d["app"] for d in apns.devices_of(user_id)}
        if not apps:
            return {}
        target = app if app in apps else push.DEFAULT_APP
        return {a: inbox.unread_count_app(user_id, a, 1 if a == target else 0) for a in apps}
    except Exception:  # noqa: BLE001 — a badge is never worth a failure
        log.exception("badge iOS non calcolato per %s", user_id)
        return {}


async def _send_apns(user_id: str, clean: Dict[str, Any], app: str, category: str, source: str,
                     skip: Optional[set] = None) -> Optional[Dict[str, Any]]:
    """APNs for the iOS apps (SPEC §460) next to the other push channels: None when it
    is off or the person has no iPhone registered. Generic payload unless the person
    opted in to previews (apns.py)."""
    try:
        if not apns.enabled():
            return None
        extra: Dict[str, Any] = {"badges": await _badges(user_id, app)}
        if skip:
            extra["skip_devices"] = skip
        return await apns.send_to_user(user_id, clean, category=category, source=source, app=app, **extra)
    except Exception as e:  # noqa: BLE001 — a channel must not take the others down
        log.exception("apns verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__, "sent": 0}


async def _push_channel(user_id: str, clean: Dict[str, Any], app: str, category: str, source: str,
                        already: Optional[set] = None, app_fallback: bool = True) -> Dict[str, Any]:
    """The `push` channel: UnifiedPush (Android), Web Push (browsers) and APNs (iOS apps), whichever
    the person has. One of them delivering is enough; the detail of each extra channel is in
    `out["webpush"]` / `out["apns"]`."""
    already = already or set()
    sk_up, sk_ios = _skip_of(already, "android"), _skip_of(already, "ios")
    out, wp, ap = await asyncio.gather(_send_push(user_id, clean, app, sk_up or None, app_fallback),
                                       _send_webpush(user_id, clean, category, source),
                                       _send_apns(user_id, clean, app, category, source, *([sk_ios] if sk_ios else [])))
    # What each leg took it to, BEFORE the override below rewrites ok/sent: the per-platform measure (SPEC §792)
    devices = list(out.get("devices") or [])
    if ap and ap.get("ok"):
        devices += [f"ios:{x['key']}" for x in ap.get("results") or [] if x.get("ok") and x.get("key")]
    if wp and wp.get("ok") and wp.get("sent"):
        devices.append("web:all")
    out["devices"] = devices
    for name, extra in (("webpush", wp), ("apns", ap)):
        if extra is None:
            continue
        out[name] = extra
        if extra.get("ok") and not out.get("ok"):
            out["unifiedpush_error"] = out.pop("error", None)
            out["ok"] = True
            out["sent"] = extra.get("sent", 0)
    return out


async def _send_whatsapp(user_id: str, text: str) -> Dict[str, Any]:
    wa = _WA
    try:
        if not await wa.available(user_id):
            return {"ok": False, "error": "whatsapp not available"}
        r = await wa.send_text(user_id, text)
    except Exception as e:  # noqa: BLE001
        log.exception("whatsapp verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__}
    r = dict(r or {})
    r["ok"] = bool(r.get("ok"))
    if not r["ok"] and not r.get("error"):
        r["error"] = "whatsapp send failed"
    return r


def _wa_text(payload: Dict[str, Any], who: str = "ERI") -> str:
    title = (payload.get("title") or "").strip()
    body = (payload.get("body") or "").strip()
    if title and body and title not in ("ERI", who):
        return f"*{title}*\n{body}"
    return body or title


def _clean_payload(payload: Dict[str, Any], category: str, who: str = "ERI") -> Dict[str, Any]:
    # the default title is the assistant speaking: the name of the person's assistant (`who`)
    title = str(payload.get("title") or who).strip()[:120] or who
    body = str(payload.get("body") or "").strip()
    if len(body) > 1000:
        body = body[:999] + "…"
    out = {"type": payload.get("type") or PUSH_TYPE.get(category, "system"),
           "title": title, "body": body, "deep_link": payload.get("deep_link")}
    if payload.get("turn_id"):
        out["turn_id"] = str(payload["turn_id"])[:64]
    # Urgency for the phone: `warning`/`critical` go to the Android alarm
    # channel (heads-up). An alarm with no indication is `warning`.
    hint = str(payload.get("priority_hint") or payload.get("priority") or "").strip().lower()
    hint = _NTFY_PRIORITY.get(hint, hint)      # mittenti in stile ntfy (4/5, high/urgent)
    if hint not in PRIORITY_HINTS:
        hint = "warning" if category == "alert" else ""
    if hint:
        out["priority_hint"] = hint
    # Structured data of an approval request (notification
    # buttons). They go ONLY in the push: `_wa_text` uses title and body, and
    # the archive records title, body and link.
    if isinstance(payload.get("approval"), dict):
        out["approval"] = payload["approval"]
    # Check-in (checkins.py): id and quick replies; the app answers with POST /v1/checkins/{id}/answer.
    if isinstance(payload.get("checkin"), dict):
        out["checkin"] = payload["checkin"]
    return out


# Sources whose text is shown in full on the lock screen whatever the default: a timer is a bell, not a secret.
OPEN_LOCK_SOURCES = ("timer",)


_CHAT_LINK = re.compile(r"^brain://chat/([A-Za-z0-9_-]{1,64})(?:[?#].*)?$")


def archived_chat(uid: str, deep_link: Optional[str]) -> bool:
    """True when `deep_link` opens a conversation the person has archived (their own archive, or the
    conversation's when it is not shared). An archived chat stays in the notification archive (the
    person sees it there) but never rings the phone. Any doubt -> False: a missed silence is better than
    a lost notification."""
    m = _CHAT_LINK.match(str(deep_link or ""))
    if not m:
        return False
    try:
        from .history import service as history
        st = history.store()
        cid = m.group(1)
        conv = st.get_conversation(cid)
        if not conv:
            return False
        return bool(st.get_user_state(cid, uid).get("archived") or conv.get("archived"))
    except Exception:  # noqa: BLE001 — the check must never block a delivery
        log.exception("archived-chat check failed")
        return False


def lockscreen_mode() -> str:
    """`generic` (default, SPEC §769): the Android apps show a generic text on the lock
    screen and the full one once unlocked. `full`: the full text on the lock screen too
    (what the apps did before §769). Env `NOTIFY_LOCKSCREEN`; a per-person preference can
    replace the default later without touching the clients."""
    return "full" if os.getenv("NOTIFY_LOCKSCREEN", "generic").strip().lower() == "full" else "generic"


def _full_body(payload: Dict[str, Any]) -> str:
    """The FULL body for the archive (the push truncates it to 1000 characters)."""
    return str(payload.get("body") or "").strip()


def with_space(link: Optional[str], space: Optional[Dict[str, Any]]) -> Optional[str]:
    """`brain://chat/<id>` -> `brain://chat/<id>?space=ws_…` (SPEC §54.6): the
    app switches to the space (after checking the membership) before opening."""
    sid = str((space or {}).get("id") or "")
    if not link or not sid or not link.startswith("brain://") or "space=" in link:
        return link
    return f"{link}{'&' if '?' in link else '?'}space={sid}"


async def notify(user_id: str, payload: Dict[str, Any], channel: Optional[str] = None,
                 *, category: Optional[str] = None, source: Optional[str] = None,
                 app: Optional[str] = None,
                 space: Optional[Dict[str, Any]] = None,
                 notification_id: Optional[str] = None,
                 fallback: bool = True, dedupe_key: Optional[str] = None,
                 immediate: bool = False, app_fallback: Optional[bool] = None) -> DeliveryResult:
    """Deliver `payload` (`{title, body, deep_link?, turn_id?, type?, category?}`)
    to `user_id`.

    `channel`: `push` | `whatsapp` | `both`; None = the user's preference for
    the category. With a single channel, if it fails the other is tried (fallback).
    `source`: who sends it (`job:briefing`, `push:<rotta>`, `delegate_task`...),
    written in the notification archive.
    `app`: `brain` | `chat` | `notes` | `tasks` | `mail`; None = inferred from the origin (`target_app`).
    `space` (SPEC §54.6): `{id, name}` of the WORK space the notification
    belongs to — archived with it, carried by the push and its deep link,
    and never sent on WhatsApp (work stays off the personal channels).
    `notification_id`: retry of an already archived notification (the
    retried briefing): that one is updated, no copy in the archive.
    `fallback=False`: do not try the other channel when the chosen one fails (a shared-list
    event or a check-in is for the person's own device, never worth a WhatsApp).
    `dedupe_key` (SPEC §775): a stable string for the event; the same key within 6 h is delivered once.
    Automatic notifications (job/alert) are also deduplicated by content for 2 minutes.
    `immediate=True`: never held for the digest.
    `app_fallback=False`: when the chosen app has no usable registration, send nothing to Second Brain instead (each app owns its
    notifications: ERI Mail's new-mail alert must never show up as an ERI Brain notification). `None` (default) = the app's policy
    (`notify_owner.no_fallback`: the apps that own their notifications never fall back; env `NOTIFY_NO_FALLBACK_APPS`).
    Does not raise: the outcome is always in the `DeliveryResult`."""
    cat = category or payload.get("category") or "job"
    if cat not in CATEGORIES:
        cat = "job"
    uid = (user_id or "").strip().lower()
    want = channel if channel in CHANNELS else user_prefs(uid)["categories"][cat]
    if space and space.get("id"):
        want = "push"                    # never WhatsApp for a work space
    owner, how = notify_owner.resolve(payload, source or payload.get("source"), cat, app)
    STATS["owner"][how] = STATS["owner"].get(how, 0) + 1
    res = DeliveryResult(user_id=uid, category=cat, requested=want, app=push.norm_app(owner))
    if not uid:
        res.error = "missing user_id"
        _count(res)
        log.error("notify senza user_id (categoria %s)", cat)
        return res
    who = speaker_name(uid)
    clean = _clean_payload(payload, cat, who)
    sp = {"id": str(space["id"]), "name": str(space.get("name") or space["id"])[:80]} \
        if space and space.get("id") else None
    if sp is not None:
        clean["deep_link"] = with_space(clean.get("deep_link"), sp)
        clean["space"] = sp
    # What the lock screen may show (clients read `lock`; an old client ignores it and
    # keeps its own default). A work space is never shown in full there.
    # A timer that went off is not private and is time-sensitive: always readable on the lock screen.
    if sp is None and (lockscreen_mode() == "full" or str(source or payload.get("source") or "") in OPEN_LOCK_SOURCES):
        clean["lock"] = "public"
    if not clean["body"] and clean["title"] in ("ERI", who):
        res.error = "empty message"
        _count(res)
        log.error("notify a %s con messaggio vuoto (categoria %s)", uid, cat)
        return res
    text = _wa_text(clean, who)
    # Archive BEFORE the channels: if everything fails (or the process dies halfway)
    # the notification stays in the app anyway. The id travels in the push, so the app
    # marks it as read when it is tapped.
    src = source or payload.get("source") or "server"
    reopened = inbox.reopen(notification_id, uid)
    if not reopened:
        dkey, window = notify_policy.dedupe(uid, cat, str(src), clean["title"], _full_body(payload) or clean["body"],
                                            str(clean.get("deep_link") or ""), dedupe_key)
        dup = inbox.find_dup(uid, dkey, notify_policy.window_start(window)) if dkey else None
        if dup:
            res.deduped, res.delivered, res.notification_id = True, True, dup
            res.channels = {"dedupe": {"ok": True, "of": dup}}
            STATS["deduped"] = STATS.get("deduped", 0) + 1
            log.info("notifica a %s già consegnata (%s): non rinviata", uid, src)
            return res
    res.notification_id = reopened or inbox.record(
        uid, cat, clean["title"], _full_body(payload) or clean["body"],
        clean.get("deep_link"), str(src), space_id=sp["id"] if sp else None,
        dedupe_key=None if reopened else dkey)
    if (not reopened and not immediate and sp is None and res.notification_id
            and notify_policy.is_digestable(cat, str(src), str(clean.get("priority_hint") or ""))
            and notify_policy.settings(user_section(uid, "digest"))["enabled"]):
        inbox.set_queued(res.notification_id)
        res.queued, res.delivered = True, True
        res.channels = {"digest": {"ok": True, "queued": True}}
        STATS["queued"] = STATS.get("queued", 0) + 1
        return res
    if res.notification_id:
        clean["notification_id"] = res.notification_id
    # An archived chat is silent: the row stays in the notification archive, nothing is pushed.
    # An approval or a timer is never held back (it needs the person now).
    if (not reopened and str(clean.get("type") or "") not in ("approval", "approval_result")
            and str(src) not in OPEN_LOCK_SOURCES and archived_chat(uid, clean.get("deep_link"))):
        res.channels = {"archived": {"ok": True, "silent": True}}
        res.delivered = True
        inbox.set_delivery(res.notification_id, True, res.channels, None, app=res.app)
        STATS["archived_silent"] = STATS.get("archived_silent", 0) + 1
        log.info("notifica a %s su chat archiviata: solo nell'archivio (%s)", uid, src)
        _count(res)
        return res

    # A retry of the SAME notification (the briefing every 15 minutes) goes only to the devices that did not get it (§792)
    already = inbox.sent_devices_of(res.notification_id) if reopened else set()

    async def run(ch: str) -> Dict[str, Any]:
        return await (_push_channel(uid, clean, res.app, cat, str(src), already,
                                                 (not notify_owner.no_fallback(res.app)) if app_fallback is None else app_fallback) if ch == "push"
                      else _send_whatsapp(uid, text))

    if want == "both":
        outs = await asyncio.gather(run("push"), run("whatsapp"))
        res.channels = {"push": outs[0], "whatsapp": outs[1]}
    else:
        first = want
        other = "whatsapp" if first == "push" else "push"
        res.channels[first] = await run(first)
        if not res.channels[first].get("ok") and sp is None and fallback:
            res.channels[other] = await run(other)
            res.fallback_used = True
    res.delivered = any(c.get("ok") for c in res.channels.values())
    if not res.delivered:
        res.error = "; ".join(f"{k}: {v.get('error')}" for k, v in res.channels.items())[:300]
        log.error("NOTIFICA NON CONSEGNATA a %s (categoria %s): %s", uid, cat, res.error)
    elif res.fallback_used:
        log.warning("notifica a %s consegnata col ripiego (%s fallito: %s)", uid, want,
                    res.channels.get(want, {}).get("error"))
    if res.notification_id:
        inbox.add_sent_devices(res.notification_id, list((res.channels.get("push") or {}).get("devices") or []))
    (res.channels.get("push") or {}).pop("devices", None)
    inbox.set_delivery(res.notification_id, res.delivered, res.channels, res.error, app=res.app)
    _count(res)
    return res


async def send_data(user_id: str, payload: Dict[str, Any], *, app: str, device_id: Optional[str] = None,
                    fallback: bool = False) -> Dict[str, Any]:
    """A silent data push (`type: refresh`: widget, note list): no archive row, no banner, no
    WhatsApp, no APNs alert. UnifiedPush only, to `app` (and one `device_id`). The only
    way to push data without telling the person anything, so that `notify()` and this are
    the only exits (SPEC §769). Does not raise: `{"sent": 0, "error": ...}`."""
    try:
        return await push.send_push(user_id, payload, device_id=device_id, app=app, fallback=fallback)
    except Exception as e:  # noqa: BLE001 — a refresh is best effort
        log.exception("push dati verso %s fallito", user_id)
        return {"sent": 0, "failed": 0, "results": [], "error": type(e).__name__}


async def dismiss(user_id: str, ids: List[str]) -> int:
    """Read on one device = gone from the others (SPEC §775): a silent `dismiss` data push to every app the
    person has a phone registered for. The ids travel in `body` (comma separated, up to ~50 of 16 characters);
    an app that does not know the type ignores it. Returns the pushes that went out."""
    sent = 0
    ids = [i for i in ids if i]
    st = push.store()
    async with st.lock:
        apps = sorted({push.app_of(r) for r in st.load() if r.get("user_id") == user_id and not r.get("stale")})
    for chunk in (ids[i:i + 50] for i in range(0, len(ids), 50)):
        for a in apps:
            r = await send_data(user_id, {"type": "dismiss", "title": speaker_name(user_id), "body": ",".join(chunk)}, app=a)
            sent += int(r.get("sent") or 0)
    # The iPhones (SPEC §792): every iOS device of the person, a silent push + a badge, never the Android payload above
    if apns.enabled():
        badges = {a: inbox.unread_count_app(user_id, a) for a in {d["app"] for d in apns.devices_of(user_id)}}
        for chunk in (ids[i:i + 50] for i in range(0, len(ids), 50)):
            sent += await apns.send_dismiss(user_id, chunk, badges)
    return sent


# Channel errors -> what to do, in one line for the ntfy notice (the technical
# detail stays in the log and in the archive).
_WHY = (("revoked token", "why_revoked"),
        ("no push registration", "why_no_push"),
        ("endpoint gone", "why_gone"),
        ("ntfy rejected", "why_ntfy"),
        ("whatsapp not available", "why_wa_off"),
        ("no whatsapp identity", "why_no_number"))


def explain(res: DeliveryResult) -> str:
    """Why a notification did not arrive, in short: «push: token ...; whatsapp: ...»."""
    out = []
    for ch, r in res.channels.items():
        err = str(r.get("error") or "")
        why = next((t(w) for k, w in _WHY if k in err), err[:80] or t("why_undelivered"))
        out.append(f"{ch}: {why}")
    return "; ".join(out) or (res.error or t("why_no_channel"))


# ── API dell'app ────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/notify")


class PrefsIn(BaseModel):
    categories: Optional[Dict[str, str]] = None
    briefing_time: Optional[str] = Field(None, max_length=5)
    briefing_enabled: Optional[bool] = None


async def _prefs_view(uid: str) -> Dict[str, Any]:
    p = user_prefs(uid)
    try:
        wa = await _WA.available(uid)
    except Exception:  # noqa: BLE001
        wa = False
    st = push.store()
    async with st.lock:
        mine = [r for r in st.load() if r.get("user_id") == uid]
    stale = sum(1 for r in mine if r.get("stale"))
    devices = len(mine) - stale
    web_devices = webpush.device_count(uid)
    ios_devices = apns.device_count(uid)
    per_app: Dict[str, int] = {}
    for r in mine:
        if not r.get("stale"):
            per_app[push.app_of(r)] = per_app.get(push.app_of(r), 0) + 1
    return {"user_id": uid, "categories": p["categories"], "defaults": DEFAULTS,
            "briefing_time": p["briefing_time"], "briefing_enabled": p["briefing_enabled"],
            "available": {"push": devices > 0 or web_devices > 0 or ios_devices > 0, "whatsapp": bool(wa)},
            "push_devices": devices, "webpush_devices": web_devices, "apns_devices": ios_devices, "push_stale_devices": stale, "push_apps": per_app,
            "channels": list(CHANNELS),
            "category_names": list(CATEGORIES)}


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return await _prefs_view(p.user_id)


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    await set_user_prefs(p.user_id, req.categories, req.briefing_time, req.briefing_enabled)
    return await _prefs_view(p.user_id)


async def send_urgent_call(user_id: str, payload: Dict[str, Any], *, ttl_s: int) -> Dict[str, Any]:
    """The ring of an assistant-initiated call (`urgent_call.py`): a high-priority data push to the person's ERI Chat
    registrations that hold encryption keys, living `ttl_s` seconds. The third exit besides `notify()` and `send_data()`:
    no archive row, no digest, no dedupe, no WhatsApp and no Second Brain fallback (a call that arrives late or on the
    wrong app is worse than none). Does not raise: `{"sent": 0, "error": ...}`."""
    try:
        return await push.send_push(user_id, payload, app="chat", fallback=False, urgent_ttl=ttl_s)
    except Exception as e:  # noqa: BLE001 — a failed ring is "not delivered"
        log.exception("urgent call push to %s failed", user_id)
        return {"sent": 0, "failed": 0, "results": [], "error": type(e).__name__}


async def send_assistant_call(user_id: str, payload: Dict[str, Any], *, ttl_s: int, apps: Optional[list] = None) -> Dict[str, Any]:
    """The ring of an outbound assistant call (`assistant_call.py`): the same exit as `send_urgent_call` (high-priority
    data push, encrypted registrations only, living `ttl_s` seconds, no archive row, no digest, no WhatsApp or
    Second Brain fallback), to the person's registrations of each app in `apps` (default: the phone app). Never raises:
    `{"sent": n, ...}`; `sent` is the total over the apps."""
    sent = failed = 0
    last: Dict[str, Any] = {}
    for app in (apps or ["phone"]):
        try:
            last = await push.send_push(user_id, payload, app=app, fallback=False, urgent_ttl=ttl_s)
        except Exception as e:  # noqa: BLE001 — a failed ring is "not delivered"
            log.exception("assistant call push to %s failed", user_id)
            last = {"sent": 0, "failed": 0, "error": type(e).__name__}
        sent += int(last.get("sent") or 0)
        failed += int(last.get("failed") or 0)
    return {"sent": sent, "failed": failed, **({"error": last["error"]} if not sent and last.get("error") else {})}
