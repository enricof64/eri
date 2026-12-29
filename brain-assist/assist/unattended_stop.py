# SPDX-License-Identifier: MPL-2.0
"""Emergency stop of every unattended agent (one switch, owner only).

While it is ON nothing starts by itself: a scheduled run (schedules, routines, agent triggers, mail triggers) is skipped and a crew
run started by a schedule ends before its next member, with the stop cause `kill_switch`. Work a person starts and watches
(a chat turn, a crew run started by hand) is not touched. A call already sent to a tool is never cut halfway: the stop
acts between steps, so a stop in the middle of an effect leaves that effect to finish (and to be reported by its own record).

State: a small JSON file in /data (`UNATTENDED_STOP_STORE`), so it survives a restart. If the file exists and cannot be read the
switch counts as ON (fail closed: a damaged emergency stop must not silently let agents run). No file = OFF = nothing changes.
`GET/PUT /v1/app/settings/unattended-stop`: the owner turns it on from any signed-in client; turning it off needs the owner's own
client (browser with the identity provider, or the app), like the safety settings."""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends

from . import authz, strong_caller
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.unattended_stop")
router = APIRouter(prefix="/v1/app/settings/unattended-stop")


def _path() -> str:
    return os.getenv("UNATTENDED_STOP_STORE", "/data/unattended_stop.json")


def state() -> Dict[str, Any]:
    path = _path()
    if not os.path.exists(path):
        return {"active": False, "since": None, "by": None}
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("not an object")
        return {"active": d.get("active") is True, "since": d.get("since"), "by": d.get("by")}
    except (OSError, ValueError):
        log.error("unattended stop: the state file is unreadable, counting the stop as ON")
        return {"active": True, "since": None, "by": "unreadable-state"}


def active() -> bool:
    return bool(state()["active"])


def refusal() -> Optional[str]:
    """The sentence that explains a skipped or stopped unattended run, or None when nothing is stopped."""
    return "the emergency stop of unattended agents is on" if active() else None


def set_active(on: bool, by: str) -> Dict[str, Any]:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"active": bool(on), "since": int(time.time()), "by": by[:60]}, f)
    os.replace(tmp, path)
    log.warning("UNATTENDED STOP %s by %s", "ON" if on else "OFF", by)
    return state()


def _owner(p: Principal) -> None:
    if p.unrestricted or not authz.is_owner(p, "OPS_OWNERS"):
        raise ApiError(403, "unattended_stop.forbidden", "only the owner can see or change the emergency stop")


@router.get("")
async def get_stop(p: Principal = Depends(require_principal)):
    _owner(p)
    return state()


@router.put("")
async def put_stop(body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    _owner(p)
    if set(body) - {"active"} or not isinstance(body.get("active"), bool):
        raise ApiError(422, "unattended_stop.invalid", "send {\"active\": true|false}")
    if not body["active"]:
        strong_caller.names_ok(p, "unattended_stop.not_allowed", "turn the emergency stop off")
    return set_active(body["active"], p.token_name or "owner")
