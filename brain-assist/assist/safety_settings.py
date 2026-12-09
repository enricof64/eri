# SPDX-License-Identifier: AGPL-3.0-only
"""The person's safety settings: what Classic does without asking, per person (SPEC §857).

The fields, bounds and shipped minimum are the ones of `code-runner/code_runner/classic_params.py` (SPEC §856); this module is
the brain-assist side (the image has no code-runner), and `code-runner/tests/test_safety_settings_parity.py` fails when the two
differ. Stored server side, one record per person (`SAFETY_SETTINGS_STORE`, a JSON file in /data); read by the web and the apps
(`GET /v1/app/settings/safety`), by QuERI at start, and passed to the runner with every new ERI Code session.

- `GET` → `{settings, stored, defaults, choices, limits, locked, audit}`; `settings` are the effective values.
- `PUT` accepts any subset, validated server side (unknown field, a non-public host, a command outside the shipped catalogue,
  too many hosts: 422 with the field as the code). It needs the person's OWN client (`strong_caller`): the browser signed in with
  the identity provider or the person's app, never a LAN identity, an agent or a machine token. Personal space only.
- Every change is audited content-free: the names of the fields that changed, when, and which kind of client; never the values.
- `locked` is read only and explained: what arms the exfiltration guard and the protections no setting can lower.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Mapping, Tuple

from fastapi import APIRouter, Body, Depends

from . import strong_caller
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.safety_settings")
audit_log = logging.getLogger("brain-assist.safety_settings.audit")

AUTONOMY = ("classic", "plan", "semi_auto", "full_auto")
MAX_HOSTS = 20
TOOLCHAIN = ("pytest", "python_tools", "linters", "js_tests", "js_scripts", "go", "cargo", "make", "git_read", "git_local")
GUARD_ARMED_BY = ("brain_memories", "agent_memory", "coding_sessions_journal", "tickets_and_work_context", "host_read", "host_exec",
                  "artifacts", "listing_of_a_denied_path")
GUARD_NOT_ARMED_BY = ("code_graph", "offline_docs", "listing_of_a_readable_folder")
HARD_DENIES = ("deny_list", "secret_scan", "protected_paths", "remote_machine_rules", "privacy_guard")
DEFAULTS: Dict[str, Any] = {"relaxed": True, "known_hosts_extra": [], "own_toolchain": list(TOOLCHAIN),
                            "default_autonomy": "classic", "human_gate_default": True}
FIELDS = tuple(DEFAULTS)
MAX_AUDIT = 50

_HOST = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_BAD_SUFFIX = (".local", ".internal", ".lan", ".home", ".localhost", ".corp", ".intranet", ".test", ".invalid", ".example")
_lock = asyncio.Lock()


def _path() -> str:
    return os.getenv("SAFETY_SETTINGS_STORE", "/data/safety_settings.json")


def clean_host(h: Any) -> str:
    s = str(h or "").strip().lower().rstrip(".")
    if not _HOST.match(s) or s.endswith(_BAD_SUFFIX) or re.fullmatch(r"[0-9.]+", s):
        raise ApiError(422, "safety.known_hosts_extra", f"not a public host name: {str(h)[:60]!r}")
    return s


def validate(raw: Mapping[str, Any], base: Mapping[str, Any] = DEFAULTS) -> Dict[str, Any]:
    """`base` with the fields of `raw` applied (None = unchanged); the same rules as `classic_params.validate`."""
    for k in raw:
        if k not in FIELDS:
            raise ApiError(422, "safety.unknown", f"unknown setting: {str(k)[:40]}")
    d = {**base, **{k: v for k, v in raw.items() if v is not None}}
    if not isinstance(d["relaxed"], bool):
        raise ApiError(422, "safety.relaxed", "relaxed is true or false")
    if not isinstance(d["human_gate_default"], bool):
        raise ApiError(422, "safety.human_gate_default", "human_gate_default is true or false")
    if d["default_autonomy"] not in AUTONOMY:
        raise ApiError(422, "safety.default_autonomy", "default_autonomy: one of " + ", ".join(AUTONOMY))
    hosts = d["known_hosts_extra"]
    if not isinstance(hosts, (list, tuple)) or len(hosts) > MAX_HOSTS:
        raise ApiError(422, "safety.known_hosts_extra", f"known_hosts_extra: a list of at most {MAX_HOSTS} host names")
    hosts = list(dict.fromkeys(clean_host(h) for h in hosts))
    tc = d["own_toolchain"]
    if not isinstance(tc, (list, tuple)) or any(t not in TOOLCHAIN for t in tc):
        raise ApiError(422, "safety.own_toolchain", "own_toolchain: entries of the shipped catalogue only")
    return {"relaxed": d["relaxed"], "known_hosts_extra": hosts, "own_toolchain": [t for t in TOOLCHAIN if t in tc],
            "default_autonomy": d["default_autonomy"], "human_gate_default": d["human_gate_default"]}


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def stored_of(user: str) -> Dict[str, Any]:
    rec = (_load().get(str(user)) or {}).get("values")
    return dict(rec) if isinstance(rec, dict) else {}


def effective(user: str) -> Dict[str, Any]:
    """The person's values: the defaults with what they stored on top; a stored value that is no longer valid is ignored whole."""
    try:
        return validate(stored_of(user))
    except ApiError:
        return dict(DEFAULTS)


def runner_params(user: str) -> Dict[str, Any]:
    """What a new ERI Code session carries (`meta.classic_params`): the effective values."""
    return effective(user)


def view(user: str) -> Dict[str, Any]:
    st = stored_of(user)
    rec = (_load().get(str(user)) or {})
    return {"settings": effective(user), "stored": sorted(k for k in st if k in FIELDS), "defaults": dict(DEFAULTS),
            "choices": {"default_autonomy": list(AUTONOMY), "own_toolchain": list(TOOLCHAIN)},
            "limits": {"max_hosts": MAX_HOSTS},
            "locked": {"guard_armed_by": list(GUARD_ARMED_BY), "guard_not_armed_by": list(GUARD_NOT_ARMED_BY), "hard_denies": list(HARD_DENIES)},
            "audit": list(rec.get("audit") or [])[-MAX_AUDIT:]}


def _kind(p: Principal) -> str:
    n = (p.token_name or "").lower()
    return "web" if n.startswith("web:") else "app"


async def put(user: str, changes: Dict[str, Any], by: str) -> Dict[str, Any]:
    async with _lock:
        data = _load()
        rec = data.setdefault(str(user), {})
        before = effective(user)
        new = validate(changes, before)
        changed = sorted(k for k in FIELDS if new[k] != before[k] and k in changes)
        vals = dict(rec.get("values") or {})
        for k in changes:
            if changes[k] is not None:
                vals[k] = new[k]
        rec["values"] = vals
        if changed:
            rec["audit"] = (list(rec.get("audit") or []) + [{"at": int(time.time()), "by": by, "fields": changed}])[-MAX_AUDIT:]
            audit_log.info("SAFETY changed user=%s by=%s fields=%s", user, by, ",".join(changed))      # names only, never the values
        _save(data)
    return view(user)


router = APIRouter(prefix="/v1/app/settings/safety")


def _personal(p: Principal) -> str:
    from . import spaces
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "safety.personal_only", "these settings are the person's own: change them from your own session")
    return str(spaces.person(p) or p.user_id)


@router.get("")
async def get_safety(p: Principal = Depends(require_principal)):
    return view(_personal(p))


@router.put("")
async def put_safety(body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    user = _personal(p)
    strong_caller.names_ok(p, "safety.not_allowed", "change the safety settings")
    return await put(user, body, _kind(p))
