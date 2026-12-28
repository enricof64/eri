# SPDX-License-Identifier: MPL-2.0
"""The assistant as a REAL contact in each person's address book (docs/brain-assist/spec/1005).

A person who turns on «keep {assistant} in my contacts» (`assistant_contact_enabled`, off by default) gets one card in
the contacts ERI keeps for them (eri-pim, which syncs to their phones): the assistant's configured name, the ERI orb as
its picture, the assistant's own WhatsApp/mobile number and a call endpoint, marked as the assistant and as a favourite.
This module decides WHAT the card should say; eri-pim's `POST /v1/pim/people/assistant-card` finds, adopts or creates the
card and writes only what ERI owns (name, picture, markers: never a field the person edited).

* **The number is not in the repo.** `ASSISTANT_PHONE_E164` (E.164), else the linked device of wa-bridge (`/status`
  `self_jid`). It is never logged (`mask`) and never returned by a route of this module.
* **When it runs.** On the person's switch (`app_settings` PUT), after a rename (`PUT /v1/me/assistant-name`), and in a
  light reconcile loop (an instance-level rename or number change reaches everybody who opted in). Always idempotent:
  the service writes nothing when the card already says the same.
* **Off.** The switch back to off removes the markers only; the contact stays the person's.
"""
from __future__ import annotations

import asyncio
import base64
import functools
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import workers

log = logging.getLogger("brain-assist.assistant_contact")

E164 = re.compile(r"^\+[1-9]\d{6,14}$")
DEFAULT_VOIP = "sip:assistant@eri.invalid"
PHOTO = Path(__file__).parent / "assets" / "assistant-contact-photo.png"
ROUTE = "/v1/pim/people/assistant-card"


def enabled() -> bool:
    """`ASSISTANT_CONTACT_SYNC` (default on): the instance-wide switch; each person's own opt-in still decides."""
    return os.getenv("ASSISTANT_CONTACT_SYNC", "1").strip().lower() not in ("0", "false", "no", "off")


def mask(number: Optional[str]) -> str:
    """For logs: the country-less shape and the last two digits, never the number."""
    return "unset" if not number else "+" + "*" * max(0, len(number) - 3) + number[-2:]


def number_from_env() -> Optional[str]:
    raw = re.sub(r"[ \-().]", "", os.getenv("ASSISTANT_PHONE_E164", "").strip())
    return raw if E164.match(raw) else None


def number_from_jid(jid: Any) -> Optional[str]:
    """`<digits>[:device]@s.whatsapp.net` -> `+<digits>`. A LID (`@lid`) is not a number and is refused."""
    m = re.match(r"^(\d{7,15})(?::\d+)?@s\.whatsapp\.net$", str(jid or ""))
    return "+" + m.group(1) if m else None


async def number_from_bridge() -> Optional[str]:
    """The number wa-bridge is linked to (its own status), or None: no bridge, not linked, unreachable."""
    try:
        from .channels import whatsapp
        ch = whatsapp.CHANNEL
        bridge = getattr(ch, "bridge", None) if ch is not None else None
        if bridge is None:
            return None
        return number_from_jid((await bridge.status()).get("self_jid"))
    except Exception as e:  # noqa: BLE001 — a missing number only means «no number on the card yet»
        log.info("assistant contact: bridge status not available (%s)", type(e).__name__)
        return None


async def resolve_number() -> Optional[str]:
    return number_from_env() or await number_from_bridge()


@functools.lru_cache(maxsize=1)
def photo_b64() -> Optional[str]:
    """The ERI orb (derived from `design/icons/options/png/B-orb-brain-dark.png`, 256 px), base64."""
    try:
        return base64.b64encode(PHOTO.read_bytes()).decode()
    except OSError:
        log.warning("assistant contact: picture asset missing, the card goes without one")
        return None


def voip_uri() -> str:
    v = os.getenv("ASSISTANT_VOIP_URI", DEFAULT_VOIP).strip()
    return v if v.startswith("sip:") and not re.search(r"[\s\x00-\x1f]", v) and len(v) <= 128 else DEFAULT_VOIP


def person_enabled(uid: str) -> bool:
    from . import app_settings
    try:
        return bool(app_settings.view(uid)["settings"].get("assistant_contact_enabled"))
    except Exception:  # noqa: BLE001 — fail closed
        return False


async def body_for(uid: str, on: bool) -> Dict[str, Any]:
    """What eri-pim is asked: pure data, the number included (it goes to the contact service, never to a log)."""
    from .assistant_identity import name_for
    body: Dict[str, Any] = {"user_id": uid, "enabled": on, "name": name_for(uid)}
    if on:
        phone, photo = await resolve_number(), photo_b64()
        if phone:
            body["phone"] = phone
        if photo:
            body["photo_b64"] = photo
        body["voip"] = voip_uri()
    return body


async def sync(uid: str, *, on: Optional[bool] = None) -> Dict[str, Any]:
    """Bring the person's card in line (create / adopt / rename / unflag). `{ok, action?, status?}`; never raises: the
    caller is a settings write or a loop, and a contact service that is off or down only means «not now»."""
    if not enabled():
        return {"ok": False, "status": "off"}
    from . import brain
    want = person_enabled(uid) if on is None else on
    try:
        body = await body_for(uid, want)
        out = await brain._req("POST", brain._m(ROUTE), json=body, timeout=20)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None) or type(e).__name__
        log.info("assistant contact for %s: not synced (%s)", uid, code)
        return {"ok": False, "status": "unavailable"}
    log.info("assistant contact for %s: %s (number %s)", uid, (out or {}).get("action"), mask(body.get("phone")))
    return {"ok": True, "action": (out or {}).get("action"), "kept": (out or {}).get("kept") or []}


def sync_soon(uid: str, *, on: Optional[bool] = None) -> None:
    """Fire and forget from a request handler (the person's switch or a rename must not wait on the contact service)."""
    try:
        asyncio.get_running_loop().create_task(sync(uid, on=on))
    except RuntimeError:
        pass


def opted_in() -> List[str]:
    from . import app_settings
    users = (app_settings._load().get("users") or {})
    return sorted(u for u, mine in users.items()
                  if isinstance(mine, dict) and (mine.get("settings") or {}).get("assistant_contact_enabled") is True)


async def reconcile() -> Dict[str, int]:
    """One pass over everybody who opted in (idempotent: the service writes only what changed)."""
    res = {"synced": 0, "failed": 0}
    for uid in opted_in():
        out = await sync(uid, on=True)
        res["synced" if out.get("ok") else "failed"] += 1
    return res


_LOOP: Optional[asyncio.Task] = None


def _every() -> float:
    try:
        return max(300.0, float(os.getenv("ASSISTANT_CONTACT_RECONCILE_S", "21600")))
    except ValueError:
        return 21600.0


async def _loop() -> None:
    await asyncio.sleep(90)             # let the stack finish starting
    while True:
        workers.beat("assistant_contact")
        try:
            await reconcile()
        except Exception:  # noqa: BLE001
            log.exception("assistant contact: reconcile failed")
        await asyncio.sleep(_every())


def start_worker() -> None:
    global _LOOP
    if not enabled() or os.getenv("ASSISTANT_CONTACT_WORKER", "1") in ("0", "false", "no"):
        return
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("assistant_contact", _loop, stale_after=_every() + 600)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None
