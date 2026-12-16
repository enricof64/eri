# SPDX-License-Identifier: MPL-2.0
"""Where a person's projects live: the default projects space (SPEC §126).

A project belongs to a space; the person does not «enter» one to create it.
«Nuovo progetto» without a `space_id` creates the project in the person's
projects space:

* the preference `projects_space` (chat prefs, set on the web): `personal`,
  or a work space id while the person is still a whole-space member of it;
* otherwise (`auto`) the active work space where most of the person's projects
  already are (ties: the first listed); with no project in any work space, the
  personal space.

eri-brain-api stays the authority on membership: the spaces and their projects are
read as the person (`brain.person_spaces`, `brain.space_projects`).

`space_of(uid, project_id)` (SPEC §128) is the other direction: the space a
project lives in, so a request naming a project needs no `X-Brain-Space`.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from . import brain, chat_prefs
from .errors import ApiError


def _work_spaces(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Work spaces where the person may create a project for the whole space."""
    return [s for s in rows if (s or {}).get("kind") == "work"
            and (s.get("status") or "active") == "active"
            and (s.get("project_scope") or "all") == "all"]


def _view(s: Dict[str, Any], source: str) -> Dict[str, Any]:
    return {"id": s["id"], "kind": s.get("kind") or "work", "name": s.get("name") or "", "source": source}


async def default_space(uid: str) -> Dict[str, Any]:
    """`{id, kind, name, source}` of the person's projects space; `source` is
    `setting` (their choice) or `auto`."""
    personal = {"id": f"personal:{uid}", "kind": "personal", "name": ""}
    pref = str(chat_prefs.get(uid).get("projects_space") or "")
    if pref == "personal":
        return _view(personal, "setting")
    try:
        work = _work_spaces(await brain.person_spaces(uid))
    except ApiError:
        raise ApiError(502, "upstream.unreachable", "spaces unreachable")
    chosen = next((s for s in work if s["id"] == pref), None) if pref else None
    if chosen is not None:
        return _view(chosen, "setting")
    best, most = None, 0
    for s in work:
        n = len(await brain.space_projects(s["id"], uid))
        if n > most:
            best, most = s, n
    return _view(best, "auto") if best is not None else _view(personal, "auto")


# ── the space of a project (SPEC §128): the server derives it, the client does not «enter» it ──

_SPACE_OF_TTL_S = 60.0
_space_of: Dict[Tuple[str, str], Tuple[float, str]] = {}


def reset() -> None:
    _space_of.clear()


async def space_of(uid: str, project_id: str) -> Optional[str]:
    """The id of the space holding Brain project `project_id`, among the spaces
    `uid` can read it in (asked to eri-brain-api as the person); None when the person
    reaches no such project. Cached for a minute (a move drops the cache)."""
    pid = (project_id or "").strip()
    if not pid:
        return None
    key, now = (uid, pid), time.monotonic()
    hit = _space_of.get(key)
    if hit and hit[0] > now:
        return hit[1]
    try:
        rows = await brain.person_spaces(uid)
    except ApiError:
        raise ApiError(502, "upstream.unreachable", "spaces unreachable")
    ids = [s["id"] for s in rows if (s or {}).get("id") and (s.get("status") or "active") == "active"]
    if f"personal:{uid}" not in ids:
        ids.insert(0, f"personal:{uid}")
    for sid in ids:
        try:
            projects = await brain.space_projects(sid, uid)
        except ApiError:
            continue                    # a space we cannot read now cannot be the answer
        if any((x or {}).get("id") == pid for x in projects):
            if len(_space_of) > 5000:
                _space_of.clear()
            _space_of[key] = (now + _SPACE_OF_TTL_S, sid)
            return sid
    return None


async def narrow_for_project(p: Any, project_id: str, *, required: bool = False) -> Any:
    """`p` acting in the space of Brain project `project_id` (SPEC §128).

    Without a space on `p` (no `X-Brain-Space`): narrowed to the project's
    space (404 `code.project_not_found` when `required` and the person reaches
    no such project). Already in a space: unchanged when the project is there;
    `409 space.project_mismatch` when the person reaches it in ANOTHER space;
    otherwise unchanged (the route answers as it always did)."""
    from . import spaces
    pid = (project_id or "").strip()
    if not pid or not spaces.enabled():
        return p
    uid = spaces.person(p)
    cur = getattr(p, "space", None)
    if cur is not None:
        try:
            if any((x or {}).get("id") == pid for x in await brain.space_projects(cur.id, uid)):
                return p
            sid = await space_of(uid, pid)
        except ApiError:
            return p
        if sid and sid != cur.id:
            raise ApiError(409, "space.project_mismatch", "this project belongs to another space than the "
                                                         "one the request names")
        return p
    sid = await space_of(uid, pid)
    if sid is None:
        if required:
            raise ApiError(404, "code.project_not_found", "no such project")
        return p
    return await spaces.narrow_to(p, sid)
