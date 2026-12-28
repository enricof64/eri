# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/capabilities`: which optional modules this install has (SPEC «Modular core»).

One read-only document the dashboard, the apps and the health page ask instead of each guessing from a probe:

    {"version": 1,
     "modules": {"finance": true, "health": false, ...},      # every name in brain_core.modules.KNOWN (+ add-on ones)
     "sources": {"finance": "config", ...},                    # why: addon | env | config | default
     "addons": [{"id", "name", "version", "capabilities", "pages", "tools", "ok"}],
     "assist": {"reachable": true},
     "categories": ["personal", ...], "categories_configured": false}

The decision is `brain_core.modules.resolve`: an add-on that declares a capability, then `ERI_MODULES`, then the
signals computed here (a URL set, a user's saved service, brain-assist's own switches), else ON. Nothing is
inferred from a failed request, so a restarting brain-assist never makes a tab vanish: its switches are unknown
(not false) for the modules that only it can answer, and an unknown module stays on. The exceptions are the three
that used to be probed (ERI Mail, Crews, «Serve a te»): they were hidden when the probe failed and still are.

Additive and cheap: the answer is cached for 20 s, the brain-assist call has a 2.5 s timeout.
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Depends

from brain_core import addons as _addons
from brain_core import categories as _categories
from brain_core import modules as _modules
from brain_core.auth.deps import require_actor as any_actor

from .tasks import ASSIST_URL, _assist_internal_token

router = APIRouter()

VERSION = 1
_TTL = 20.0
_CACHE: Dict[str, Any] = {"exp": 0.0, "doc": None}


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _saved_service(name: str) -> bool:
    """Does any person (or the shared scope) have a saved connection for `name`?"""
    try:
        from .identity import registry
        return any(k[1] == name and bool(v) for k, v in (registry().get("services") or {}).items())
    except Exception:  # noqa: BLE001 - an unreadable registry says nothing
        return False


async def _assist_report() -> Optional[Dict[str, Any]]:
    tok = _assist_internal_token()
    if not tok:
        return None
    try:
        async with httpx.AsyncClient(timeout=2.5) as c:
            r = await c.get(f"{ASSIST_URL}/v1/internal/capabilities", headers={"Authorization": f"Bearer {tok}"})
        if r.status_code != 200:
            return None
        d = r.json()
        return d if isinstance(d, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def core_signals(assist: Optional[Dict[str, Any]]) -> Dict[str, Optional[bool]]:
    """True = configured, False = looked and it is not, None = no information (never hides anything)."""
    a_sig = (assist or {}).get("signals") or {}
    reachable = assist is not None

    def from_assist(name: str) -> Optional[bool]:
        v = a_sig.get(name)
        return v if isinstance(v, bool) else None

    sig: Dict[str, Optional[bool]] = {}
    wf = bool(_env("WEALTHFOLIO_URL")) or _saved_service("wealthfolio")
    sig["finance"] = True if (wf or from_assist("finance")) else (False if reachable else None)
    wear = bool(_env("WEARABLES_URL")) or _saved_service("wearables")
    sig["health"] = True if (wear or from_assist("health")) else (False if reachable else None)
    # Contacts is on with the external CRM configured (as ever) or when the native address book serves it: `CRM_BACKEND=pim`
    # with no external CRM is a complete install, and must not lose the tab and the app section.
    sig["crm"] = True if (_env("MONICA_URL") or _env("MONICA_TOKEN") or _saved_service("monica")
                          or _env("CRM_BACKEND").lower() == "pim") else False
    sig["map"] = True if (_env("DAWARICH_URL") or _saved_service("dawarich")) else None
    sig["wiki"] = True if (_modules.flag(_env("WIKI_ENABLED")) or _env("SIYUAN_URL") or _saved_service("siyuan")) else False
    # the three that were probed from the browser: hidden unless brain-assist says they are on
    for name in ("mail", "crews", "needs_you"):
        sig[name] = bool(from_assist(name))
    sig["assist"] = True if reachable else None
    return sig


#: modules whose real switch lives in brain-assist: it applies the saved toggle itself (its signal is authoritative),
#: so eri-brain-api never overrides it. finance is not switchable from the UI at all.
_ASSIST_OWNED = ("mail", "crews", "needs_you", "finance")


def _saved_toggles() -> tuple:
    """(saved module toggles, modules a saved toggle must not change here). A module is pinned when its own switch
    variable is set in eri-brain-api's environment (wiki) or a service reported one (`modules.<name>` pin)."""
    try:
        import instance_settings
        values, pins = instance_settings.stored_and_pins()
    except Exception:  # noqa: BLE001 - never block the page on the settings store
        return {}, ()
    stored = values.get("modules") if isinstance(values.get("modules"), dict) else {}
    pinned = set(_ASSIST_OWNED)
    if _env("WIKI_ENABLED"):
        pinned.add("wiki")
    for rep in pins.values():
        pinned.update(k.split(".", 1)[1] for k in (rep or {}) if k.startswith("modules."))
    return stored, tuple(sorted(pinned))


async def build() -> Dict[str, Any]:
    assist = await _assist_report()
    results = await asyncio.to_thread(_addons.fetch_all)
    caps = _addons.capabilities_of(results)
    for c in ((assist or {}).get("addon_capabilities") or []):
        if isinstance(c, str) and c not in caps:
            caps.append(c)
    stored, pinned = _saved_toggles()
    res = _modules.resolve(core_signals(assist), addon_capabilities=caps, stored=stored, pinned=pinned)
    cats = _categories.categories()
    # Video-call links: only brain-assist knows. Absent or unreachable = off (the apps hide the feature), never a guess.
    video = (assist or {}).get("video") if isinstance((assist or {}).get("video"), dict) else {}
    vc_on, vc_e2ee_off = bool(video.get("video_calls")), bool(video.get("video_calls_e2ee_off"))
    return {
        "version": VERSION,
        "video_calls": vc_on, "video_calls_e2ee_off": vc_e2ee_off,
        "modules": {**{k: v["on"] for k, v in res.items()}, "video_calls": vc_on},
        "sources": {**{k: v["source"] for k, v in res.items()}, "video_calls": "assist"},
        "addons": [dict(r["manifest"].public(), ok=True) if r["ok"] else {"id": r["id"], "ok": False, "error": r["error"]}
                   for r in results],
        "assist": {"reachable": assist is not None},
        "categories": cats,
        "categories_configured": _categories.is_configured(),
    }


@router.get("/v1/capabilities")
async def capabilities(act=Depends(any_actor)) -> Dict[str, Any]:
    now = time.monotonic()
    if _CACHE["doc"] is not None and _CACHE["exp"] > now:
        return _CACHE["doc"]
    doc = await build()
    _CACHE.update(exp=now + _TTL, doc=doc)
    return doc
