"""ERI Chat preferences of a person, shared by the web chat and the app (SPEC §37.3).

Today two: `show_thinking` — show the model's «Ragionamento» block (default yes);
`ironic_tone` — let ERI use irony with you (default no). The server stores both;
the clients decide how to apply them. A JSON file in /data, like the notification
preferences.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .auth import Principal, require_principal

log = logging.getLogger("brain-assist.chat_prefs")

DEFAULTS: Dict[str, Any] = {"show_thinking": True, "ironic_tone": False}

_LOCK = asyncio.Lock()


def _path() -> str:
    return os.getenv("CHAT_PREFS_STORE", "/data/chat_prefs.json")


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("chat preferences unreadable: %s", _path())
        return {}


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def get(user_id: str) -> Dict[str, Any]:
    """The effective preferences (defaults + the person's choices)."""
    raw = (_load().get("users") or {}).get(user_id) or {}
    out = dict(DEFAULTS)
    if isinstance(raw.get("show_thinking"), bool):
        out["show_thinking"] = raw["show_thinking"]
    if isinstance(raw.get("ironic_tone"), bool):
        out["ironic_tone"] = raw["ironic_tone"]
    return out


async def put(user_id: str, show_thinking: Optional[bool] = None, ironic_tone: Optional[bool] = None) -> Dict[str, Any]:
    async with _LOCK:
        data = _load()
        users = data.setdefault("users", {})
        mine = users.setdefault(user_id, {})
        if show_thinking is not None:
            mine["show_thinking"] = bool(show_thinking)
        if ironic_tone is not None:
            mine["ironic_tone"] = bool(ironic_tone)
        _save(data)
    return get(user_id)


router = APIRouter(prefix="/v1/app/chat")


class PrefsIn(BaseModel):
    show_thinking: Optional[bool] = None
    ironic_tone: Optional[bool] = None


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return get(p.user_id)


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    return await put(p.user_id, req.show_thinking, req.ironic_tone)
