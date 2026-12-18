# SPDX-License-Identifier: MPL-2.0
"""Instance settings as brain-assist sees them (SPEC: Sistema → Istanza).

The values saved from the dashboard live in eri-brain-api
(`GET /v1/internal/instance`); the rules — environment > saved value >
neutral default — are packages/brain_core/instance.py, copied into the image
as `brain_core/instance.py` (stdlib only).

config.settings() is synchronous and cached, so this module keeps the last
answer of eri-brain-api in memory and refreshes it in the background: a change made
in the dashboard reaches the assistant within REFRESH_S seconds, and a
eri-brain-api that is down never blocks a turn (the last good copy — or env and
defaults — keeps answering).

At start brain-assist also SEEDS eri-brain-api with the values its own environment
pins (fill-if-absent, `POST /v1/internal/instance/seed`): that is the migration
for an existing install. Nothing changes in behaviour — the environment still
wins — but the dashboard shows the values in use, and the owner can later drop
the variables from compose.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

from brain_core import instance as spec

log = logging.getLogger("brain-assist.instance")

REFRESH_S = 120.0

_STATE: Dict[str, Any] = {"stored": {}, "household": [], "loaded": False}
_TASK: Dict[str, Optional[asyncio.Task]] = {"t": None}


def stored() -> Dict[str, Any]:
    return dict(_STATE["stored"])


def household() -> List[str]:
    return list(_STATE["household"])


def resolved(env=None) -> Dict[str, Any]:
    """Effective values for this process (env > saved > default)."""
    return spec.values(_STATE["stored"], os.environ if env is None else env)


def resolved_full(env=None) -> Dict[str, Any]:
    """Like `resolved`, with the source of each value (the model roles need to tell a default from a choice)."""
    return spec.resolve(_STATE["stored"], os.environ if env is None else env)


def getenv(name: str, default: Optional[str] = None, env=None) -> Optional[str]:
    """`os.environ.get(name, default)`, except that a SAVED value stands in for a variable nobody set (SPEC 0841).

    The drop-in for the readers of the switches and windows the admin page edits. The environment always wins and
    a reader keeps its own parsing, so with nothing saved the answer is byte for byte the one `os.getenv` gave.
    `env` is a mapping a test passes: it is read as it is, nothing saved applies."""
    e = os.environ if env is None else env
    if e is os.environ:
        raw = spec.stored_raw(name, _STATE["stored"], e)
        if raw is not None:
            return raw
    return e.get(name, default)


def flag_on(name: str, env=None) -> bool:
    """The truthiness of a module switch (`1|true|yes|on`), through `getenv`."""
    return (getenv(name, "", env) or "").strip().lower() in ("1", "true", "yes", "on")


def pins() -> Dict[str, Dict[str, Any]]:
    """What this service's environment sets, for the pin report."""
    return spec.pin_values(os.environ)


def stt_prompt(vals: Dict[str, Any]) -> str:
    return spec.stt_prompt(vals, household=_STATE["household"])


def _apply(doc: Dict[str, Any]) -> bool:
    new_stored = dict(doc.get("stored") or {})
    new_house = [str(x) for x in (doc.get("household") or []) if str(x).strip()]
    changed = (new_stored != _STATE["stored"]) or (new_house != _STATE["household"])
    _STATE.update(stored=new_stored, household=new_house, loaded=True)
    if changed:
        from . import config
        config.reset()
    return changed


def reset() -> None:
    """Tests: forget what eri-brain-api said."""
    _STATE.update(stored={}, household=[], loaded=False)


async def refresh() -> bool:
    """Ask eri-brain-api once. False when it could not answer (state unchanged)."""
    from . import brain
    from .errors import ApiError
    try:
        doc = await brain._req("GET", brain._m("/v1/internal/instance"), timeout=5)
    except ApiError as e:
        log.info("instance settings: eri-brain-api did not answer (%s), keeping env/defaults", e.code)
        return False
    if isinstance(doc, dict):
        _apply(doc)
        return True
    return False


async def seed() -> List[str]:
    """Copy the values this service's environment pins (fill-if-absent)."""
    from . import brain
    from .errors import ApiError
    vals = spec.seed_values(os.environ)
    if not vals:
        return []
    try:
        d = await brain._req("POST", brain._m("/v1/internal/instance/seed"), timeout=5,
                             json={"service": "brain-assist", "values": vals})
    except ApiError as e:
        log.info("instance settings: seed skipped (%s)", e.code)
        return []
    out = list((d or {}).get("seeded") or [])
    if out:
        log.info("instance settings seeded from env: %s", out)
    return out


async def report_pins() -> int:
    """Tell eri-brain-api which fields this service's environment pins (guarded ones included). A report, not a seed: it
    replaces this service's previous one, so removing a variable and restarting unlocks the field on the admin page."""
    from . import brain
    from .errors import ApiError
    p = pins()
    try:
        await brain._req("PUT", brain._m("/v1/internal/instance/pins"), timeout=5,
                         json={"service": "brain-assist", "pins": p})
    except ApiError as e:
        log.info("instance settings: pin report skipped (%s)", e.code)
        return 0
    return len(p)


async def _loop() -> None:
    seeded = reported = False
    while True:
        try:
            ok = await refresh()
            # eri-brain-api may start after us: seed and report on the first answer, not only at boot
            if ok and not seeded:
                seeded = True
                await seed()
            if ok and not reported:
                reported = bool(await report_pins()) or not pins()
        except Exception:  # noqa: BLE001 — never fatal
            log.exception("instance settings: refresh")
        await asyncio.sleep(REFRESH_S)


def start() -> None:
    if os.getenv("INSTANCE_SETTINGS_SYNC", "1").strip().lower() in ("0", "false", "no"):
        return
    if _TASK["t"] is None or _TASK["t"].done():
        _TASK["t"] = asyncio.get_running_loop().create_task(_loop())


async def stop() -> None:
    t = _TASK["t"]
    _TASK["t"] = None
    if t is not None:
        t.cancel()
        try:
            await t
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
