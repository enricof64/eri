# SPDX-License-Identifier: MPL-2.0
"""App settings of a person, edited on the web and in the apps through one API (SPEC §182).

Settings that used to live only in the phone's SharedPreferences although they are the
person's choice, not the phone's: the wake phrase, the earcon volume and «muted in Do Not
Disturb», «calls upload only on Wi-Fi», the apps whose screen the Assist never reads; and
(§182.5) the apps' theme, the offline voice's mode, language and «download on Wi-Fi only»,
ERI Chat's focus mode per orientation and «resume the last chat» of the agent gallery,
ERI Note's text size, «ERI reads the notes» and hidden list.

- `GET /v1/app/settings` → `{settings, stored, defaults, choices, limits, devices}`.
  `settings` are the effective values (defaults + the person's choices); `stored` names the
  fields the person has actually set — an app with a local value for a field that is not
  stored pushes it once (the migration of SPEC §182.3).
- `PUT /v1/app/settings` accepts any subset; omitted or null = unchanged. Unknown fields 422.
- `PUT /v1/app/settings/devices/{device_id}` — a phone reports its device-bound settings
  (permissions, folders, per-phone switches) so the web can list them read-only;
  `DELETE` forgets a device. At most `MAX_DEVICES` per person, the oldest report dropped.

A JSON file in /data (`APP_SETTINGS_STORE`), like the chat preferences.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.app_settings")

# The phone's wake phrases (apps/brain-android VoicePacks.WAKE_WORDS, same ids and order:
# the first one is the default).
WAKE_PHRASES = ("eri", "ehi-eri")
MAX_EXCLUDED_APPS = 100
MAX_DEVICES = 24          # 4 apps on a few phones (SPEC §188.4)
MAX_DEVICE_KEYS = 30
_PATTERN = re.compile(r"^[a-z0-9._*]{1,120}$")

# The person's choices of the other apps (SPEC §182.5): first value = default.
THEMES = ("system", "light", "dark")                     # every app (core:designsystem ThemeSettings)
VOICE_MODES = ("auto", "private")                        # ERI Brain offline voice (VoicePreference)
VOICE_LANGS = ("auto", "it", "fr", "en")                 # auto = the phone's language (VoiceLang)
NOTES_TEXT_SIZES = ("normal", "small", "large")          # ERI Note (TextSize)
# ERI Telefono (SPEC §189): how to call each contact. Key = the number's match key (its last
# 9 digits, PhoneNumbers.matchKey), value = the channel; a missing key = the cellular network.
PHONE_CHANNELS = ("cell", "whatsapp", "whatsapp_business", "whatsapp_ask", "whatsapp_clone")
MAX_PHONE_CHANNELS = 500
MAX_REPLY_TEMPLATES = 5
MAX_REPLY_LEN = 160
_MATCH_KEY = re.compile(r"^[0-9]{9}$")
CHOICES: Dict[str, tuple] = {
    "wake_phrase": WAKE_PHRASES,
    "theme": THEMES,
    "voice_offline_mode": VOICE_MODES,
    "voice_offline_lang": VOICE_LANGS,
    "notes_text_size": NOTES_TEXT_SIZES,
}
BOOLS = ("earcon_mute_in_dnd", "calls_wifi_only", "voice_offline_wifi_only", "chat_focus_portrait",
         "chat_focus_landscape", "chat_gallery_resume_last", "notes_eri_reads", "notes_list_hidden", "phone_spam_lookup",
         "urgent_call_enabled", "assistant_calls_enabled", "assistant_contact_enabled")

DEFAULTS: Dict[str, Any] = {
    "wake_phrase": WAKE_PHRASES[0],
    "earcon_volume": 0.35,
    "earcon_mute_in_dnd": True,
    "calls_wifi_only": True,
    "screen_excluded_apps": [],
    "theme": THEMES[0],
    "voice_offline_mode": VOICE_MODES[0],
    "voice_offline_lang": VOICE_LANGS[0],
    "voice_offline_wifi_only": True,
    "chat_focus_portrait": False,
    "chat_focus_landscape": False,
    "chat_gallery_resume_last": False,
    "notes_text_size": NOTES_TEXT_SIZES[0],
    "notes_eri_reads": True,
    "notes_list_hidden": False,
    "phone_contact_channels": {},
    # ERI Telefono: look unknown numbers up online (SPEC §189.12), opt-in
    "phone_spam_lookup": False,
    # ERI Chat: «Let {assistantName} call me for urgent things» (docs/operate/urgent-call.md), opt-in; the server
    # refuses every call while it is false, and the whole feature is off unless URGENT_CALL_ENABLED
    "urgent_call_enabled": False,
    # ERI Telefono: «Let {assistantName} call me» (docs/brain-assist/spec/1006), opt-in; the server refuses every outbound
    # call while it is false, and the whole feature is off unless ASSISTANT_OUTBOUND_CALLS
    "assistant_calls_enabled": False,
    # «Keep {assistantName} in my contacts» (spec 1005), opt-in: the assistant's own card in the person's address book
    "assistant_contact_enabled": False,
    # ERI Telefono: «Rifiuta con messaggio» texts (SPEC §189.20); empty = the app's own three
    "phone_reply_templates": [],
}

_LOCK = asyncio.Lock()


def _path() -> str:
    return os.getenv("APP_SETTINGS_STORE", "/data/app_settings.json")


def _heal_wake_phrase(data: Dict[str, Any]) -> bool:
    """One-shot migration of a stored wake phrase the catalogue no longer has (a retired
    word) to the default; it does not name the retired words, so nothing is left to clean
    up later. True when something changed. Called at startup (`heal_store`) and inside
    `put` under the lock; `view` never writes (it already serves the default for such a value)."""
    changed = False
    for mine in (data.get("users") or {}).values():
        settings = (mine or {}).get("settings") if isinstance(mine, dict) else None
        if isinstance(settings, dict) and "wake_phrase" in settings and settings["wake_phrase"] not in WAKE_PHRASES:
            settings["wake_phrase"] = WAKE_PHRASES[0]
            changed = True
    return changed


def heal_store() -> bool:
    """Run `_heal_wake_phrase` on the store once, at startup (no request is in flight)."""
    data = _load()
    if _heal_wake_phrase(data):
        _save(data)
        return True
    return False


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("app settings unreadable: %s", _path())
        return {}


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def normalize_patterns(raw: List[str]) -> List[str]:
    """Lowercase, no spaces, no duplicates, only package characters; `*` alone refused
    (it would exclude every app: the phone's ExcludedApps.normalizePattern does the same)."""
    out: List[str] = []
    for item in raw:
        p = str(item).strip().lower().replace(" ", "")
        if not p:
            continue
        if p == "*" or not _PATTERN.match(p):
            raise ValueError(f"not a package pattern: {item!r}")
        if p not in out:
            out.append(p)
    if len(out) > MAX_EXCLUDED_APPS:
        raise ValueError(f"at most {MAX_EXCLUDED_APPS} apps")
    return out


def _valid(name: str, value: Any) -> bool:
    if name in CHOICES:
        return value in CHOICES[name]
    if name == "earcon_volume":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1
    if name in BOOLS:
        return isinstance(value, bool)
    if name == "screen_excluded_apps":
        return isinstance(value, list) and all(isinstance(x, str) for x in value)
    if name == "phone_contact_channels":
        return _valid_channels(value)
    if name == "phone_reply_templates":
        return isinstance(value, list) and len(value) <= MAX_REPLY_TEMPLATES and \
            all(isinstance(x, str) and 0 < len(x) <= MAX_REPLY_LEN for x in value)
    return False


def _valid_channels(value: Any) -> bool:
    return (isinstance(value, dict) and len(value) <= MAX_PHONE_CHANNELS
            and all(isinstance(k, str) and _MATCH_KEY.match(k) and v in PHONE_CHANNELS for k, v in value.items()))


def _mine(data: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    return (data.get("users") or {}).get(user_id) or {}


def _devices(mine: Dict[str, Any]) -> List[Dict[str, Any]]:
    devs = mine.get("devices") or {}
    rows = [dict(v, id=k) for k, v in devs.items() if isinstance(v, dict)]
    return sorted(rows, key=lambda r: r.get("updated_at") or 0, reverse=True)


def view(user_id: str) -> Dict[str, Any]:
    mine = _mine(_load(), user_id)
    raw = mine.get("settings") or {}
    settings = dict(DEFAULTS)
    stored = []
    for name in DEFAULTS:
        if name in raw and _valid(name, raw[name]):
            settings[name] = raw[name]
            stored.append(name)
    return {
        "settings": settings,
        "stored": stored,
        "defaults": DEFAULTS,
        "choices": {k: list(v) for k, v in CHOICES.items()},
        "limits": {"screen_excluded_apps": MAX_EXCLUDED_APPS, "phone_contact_channels": MAX_PHONE_CHANNELS},
        "devices": _devices(mine),
    }


async def put(user_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
    async with _LOCK:
        data = _load()
        _heal_wake_phrase(data)           # under the lock: saved with this write
        mine = data.setdefault("users", {}).setdefault(user_id, {})
        settings = mine.setdefault("settings", {})
        for name, value in changes.items():
            if value is not None:
                settings[name] = value
        _save(data)
    return view(user_id)


async def put_device(user_id: str, device_id: str, report: Dict[str, Any]) -> Dict[str, Any]:
    async with _LOCK:
        data = _load()
        mine = data.setdefault("users", {}).setdefault(user_id, {})
        devs = mine.setdefault("devices", {})
        devs[device_id] = dict(report, updated_at=int(time.time()))
        while len(devs) > MAX_DEVICES:
            oldest = min(devs, key=lambda k: devs[k].get("updated_at") or 0)
            devs.pop(oldest)
        _save(data)
    return view(user_id)


async def delete_device(user_id: str, device_id: str) -> Dict[str, Any]:
    async with _LOCK:
        data = _load()
        devs = _mine(data, user_id).get("devices") or {}
        if device_id not in devs:
            raise ApiError(404, "app_settings.no_device", "no such device")
        devs.pop(device_id)
        _save(data)
    return view(user_id)


router = APIRouter(prefix="/v1/app/settings")


def _one_of(values: tuple) -> str:
    return "^(" + "|".join(re.escape(v) for v in values) + ")$"


class SettingsIn(BaseModel):
    # strict: «"yes"» is not a boolean (the web and the apps send real JSON types)
    model_config = ConfigDict(extra="forbid", strict=True)

    wake_phrase: Optional[str] = Field(None, pattern=_one_of(WAKE_PHRASES))
    earcon_volume: Optional[float] = Field(None, ge=0, le=1)
    earcon_mute_in_dnd: Optional[bool] = None
    calls_wifi_only: Optional[bool] = None
    screen_excluded_apps: Optional[List[str]] = Field(None, max_length=MAX_EXCLUDED_APPS * 2)
    theme: Optional[str] = Field(None, pattern=_one_of(THEMES))
    voice_offline_mode: Optional[str] = Field(None, pattern=_one_of(VOICE_MODES))
    voice_offline_lang: Optional[str] = Field(None, pattern=_one_of(VOICE_LANGS))
    voice_offline_wifi_only: Optional[bool] = None
    chat_focus_portrait: Optional[bool] = None
    chat_focus_landscape: Optional[bool] = None
    chat_gallery_resume_last: Optional[bool] = None
    notes_text_size: Optional[str] = Field(None, pattern=_one_of(NOTES_TEXT_SIZES))
    notes_eri_reads: Optional[bool] = None
    notes_list_hidden: Optional[bool] = None
    # the whole map: a PUT replaces it (the phone sends every contact it has a choice for)
    phone_contact_channels: Optional[Dict[str, str]] = None
    phone_spam_lookup: Optional[bool] = None
    assistant_calls_enabled: Optional[bool] = None
    assistant_contact_enabled: Optional[bool] = None
    phone_reply_templates: Optional[List[str]] = Field(None, max_length=MAX_REPLY_TEMPLATES)

    @field_validator("phone_reply_templates")
    @classmethod
    def _replies(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is None:
            return None
        out = []
        for x in v:
            t = x.strip()
            if not t or len(t) > MAX_REPLY_LEN:
                raise ValueError(f"each reply 1..{MAX_REPLY_LEN} characters")
            if t not in out:
                out.append(t)
        return out

    @field_validator("phone_contact_channels")
    @classmethod
    def _channels(cls, v: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
        if v is not None and not _valid_channels(v):
            raise ValueError(f"keys: 9 digits; values: {', '.join(PHONE_CHANNELS)}; at most {MAX_PHONE_CHANNELS}")
        return v

    @field_validator("screen_excluded_apps")
    @classmethod
    def _patterns(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        return None if v is None else normalize_patterns(v)


Scalar = Union[bool, int, float, str]


class DeviceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field("", max_length=60)
    app: str = Field("", max_length=32, pattern=r"^[a-z0-9_.-]*$")
    local: Dict[str, Optional[Scalar]] = Field(default_factory=dict)

    @field_validator("local")
    @classmethod
    def _local(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        if len(v) > MAX_DEVICE_KEYS:
            raise ValueError(f"at most {MAX_DEVICE_KEYS} keys")
        for k, x in v.items():
            if not re.match(r"^[a-z0-9_]{1,40}$", k):
                raise ValueError(f"bad key {k!r}")
            if isinstance(x, str) and len(x) > 80:
                raise ValueError(f"value of {k!r} too long")
        return v


_DEVICE_ID = r"^[A-Za-z0-9_-]{8,64}$"


def _check_device(device_id: str) -> None:
    if not re.match(_DEVICE_ID, device_id):
        raise ApiError(422, "app_settings.bad_device", "bad device id")


@router.get("")
async def get_settings(p: Principal = Depends(require_principal)):
    return view(p.user_id)


@router.put("")
async def put_settings(req: SettingsIn, p: Principal = Depends(require_principal)):
    changes = req.model_dump(exclude_none=True)
    out = await put(p.user_id, changes)
    if "assistant_contact_enabled" in changes:
        from . import assistant_contact           # function-local: the import-cycle ratchet
        assistant_contact.sync_soon(p.user_id, on=bool(changes["assistant_contact_enabled"]))
    return out


@router.put("/devices/{device_id}")
async def put_device_route(device_id: str, req: DeviceIn, p: Principal = Depends(require_principal)):
    _check_device(device_id)
    return await put_device(p.user_id, device_id, req.model_dump())


@router.delete("/devices/{device_id}")
async def delete_device_route(device_id: str, p: Principal = Depends(require_principal)):
    _check_device(device_id)
    return await delete_device(p.user_id, device_id)
