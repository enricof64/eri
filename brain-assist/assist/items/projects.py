# SPDX-License-Identifier: MPL-2.0
"""The projects a person may see, across their spaces (`brain_projects.id`).

Read AS the person from eri-brain-api, so a project they left is gone at once. Used
to name the project of an item, to validate `project_id` on a task, and to say
whether a project has tickets (`capabilities`, the single definition of
`packages/brain_core/scopes/spaces.py:project_capabilities`, never re-derived)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from ..errors import ApiError
from ..tickets import client as tclient

log = logging.getLogger("brain-assist.items")


async def spaces_of(uid: str) -> Optional[List[Dict[str, Any]]]:
    """The person's spaces (personal + work), or None when eri-brain-api cannot say."""
    try:
        d = await tclient.call("GET", "/spaces", as_user=uid, via="eri", timeout=10.0)
    except ApiError as e:
        log.info("spaces of %s: %s", uid, e.code)
        return None
    return [s for s in (d or {}).get("spaces") or [] if isinstance(s, dict) and s.get("id")]


async def _space_projects(uid: str, sp: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    try:
        d = await tclient.call("GET", tclient.space_path(sp["id"], "projects"), as_user=uid, via="eri",
                               timeout=10.0)
    except ApiError as e:
        log.info("projects of %s in %s: %s", uid, sp["id"], e.code)
        return None
    out = []
    for p in (d or {}).get("projects") or []:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        caps = p.get("capabilities") if isinstance(p.get("capabilities"), dict) else {}
        out.append({"id": str(p["id"]), "key": p.get("key"), "name": p.get("name") or "",
                    "space_id": sp["id"], "space_name": sp.get("name") or "",
                    "space_kind": sp.get("kind"), "status": p.get("status") or "active",
                    # tasks everywhere; tickets only where the project has a code base or a tracker
                    "capabilities": {"tasks": True, "tickets": bool(caps.get("tickets"))}})
    return out


async def visible(uid: str, spaces: Optional[List[Dict[str, Any]]] = None
                  ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """`({project_id: project}, [space ids that did not answer])`; every space
    failing and none answering gives `({}, [all])`, so the caller can tell
    «no project» from «could not ask»."""
    spaces = spaces if spaces is not None else await spaces_of(uid)
    if spaces is None:
        return {}, ["*"]
    res = await asyncio.gather(*(_space_projects(uid, s) for s in spaces))
    out: Dict[str, Dict[str, Any]] = {}
    failed: List[str] = []
    for s, rows in zip(spaces, res):
        if rows is None:
            failed.append(s["id"])
            continue
        for p in rows:
            out[p["id"]] = p
    return out, failed


async def require_visible(uid: str, project_id: str) -> Dict[str, Any]:
    """The project when `uid` may see it, else 422 `tasks.project_not_found`
    (an unknown id and one the person may not see answer the same: no oracle).
    503 when eri-brain-api could not be asked at all."""
    found, failed = await visible(uid)
    p = found.get(project_id)
    if p is not None and p.get("status") != "archived":
        return p
    if p is None and failed:
        raise ApiError(503, "tasks.project_unavailable", "projects cannot be read right now, try again")
    raise ApiError(422, "tasks.project_not_found", "that project does not exist or you cannot see it")
