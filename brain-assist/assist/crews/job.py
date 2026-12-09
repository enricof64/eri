# SPDX-License-Identifier: AGPL-3.0-only
"""The bgtasks body of origin `crew` (SPEC §854.3)."""
from __future__ import annotations

import json
from typing import Any, Dict, Tuple

from .. import bgtasks, spaces
from ..errors import ApiError
from . import runner, store


async def run_job(tid: str, row: Dict[str, Any], p: Any) -> Tuple[str, int]:
    meta = row.get("meta")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    meta = meta or {}
    crew = store.get(str(spaces.person(p) or p.user_id), spaces.space_id(p), str(meta.get("crew_id") or ""))
    if crew is None:
        raise ApiError(404, "crews.not_found", "crew not found")
    base = {"crew_id": crew["id"], "goal": meta.get("goal")}

    def save(progress: Dict[str, Any], steps: int) -> None:
        # merge over what the job holds NOW: the person's direct messages to members are written there meanwhile (SPEC §854.13)
        try:
            cur = json.loads((bgtasks.get(tid) or {}).get("meta") or "{}")
        except ValueError:
            cur = {}
        bgtasks.save_meta(tid, {**meta, **cur, **base, **progress}, steps)

    return await runner.run(p, crew, str(meta.get("goal") or ""), tid, save=save,
                            conversation_id=row.get("conversation_id"), client=str(meta.get("client") or ""))
