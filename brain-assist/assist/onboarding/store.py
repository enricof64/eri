# SPDX-License-Identifier: MPL-2.0
"""Working state of the interview (SPEC §233): eri-brain-api's `brain_settings`.

The interview's position, its slots and the facts waiting for the person's «right» are one small
document (64 KB at most), `onboarding-interview:<user_id>`, kept by eri-brain-api through a SERVICE-ONLY
route. Every write also updates the content-free summary row `onboarding:<user_id>` (`status` +
`interview {phase, asked, total, block}`), so every client (the dashboard's Oggi card, a phone app)
sees the same truth without mirroring anything itself. The raw answers are never part of it.

An interview untouched for `TTL_DAYS` is dropped here and its summary reset (eri-brain-api also stops
reporting it after the same age).
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

from .. import brain
from ..errors import ApiError

TTL_DAYS = 14


def _url(kind: str) -> str:
    return brain._m(f"/v1/internal/onboarding/{kind}")


async def get(user_id: str, kind: str) -> Optional[Dict[str, Any]]:
    d = await brain._req("GET", _url(kind), timeout=8, params={"user_id": user_id})
    st = d.get("state") if isinstance(d, dict) else None
    if not isinstance(st, dict):
        return None
    if time.time() - float(st.get("last") or 0) > TTL_DAYS * 86400:
        await delete(user_id, kind)
        return None
    return st


async def put(user_id: str, kind: str, state: Dict[str, Any], status: str, summary: Dict[str, Any]) -> None:
    try:
        await brain._req("PUT", _url(kind), timeout=10, params={"user_id": user_id},
                         json={"state": state, "status": status, "interview": summary})
    except ApiError as e:
        if e.status_code == 422:
            raise ApiError(413, "onboarding.state_too_large", "the interview state is too large") from e
        raise


async def delete(user_id: str, kind: str) -> None:
    await brain._req("DELETE", _url(kind), timeout=8, params={"user_id": user_id})
