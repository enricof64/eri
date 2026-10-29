"""Where a person's projects live: the default projects space (SPEC §126).

A project belongs to a space; the person does not «enter» one to create it.
«Nuovo progetto» without a `space_id` creates the project in the person's
projects space:

* the preference `projects_space` (chat prefs, set on the web): `personal`,
  or a work space id while the person is still a whole-space member of it;
* otherwise (`auto`) the active work space where most of the person's projects
  already are (ties: the first listed); with no project in any work space, the
  personal space.

mem0-api stays the authority on membership: the spaces and their projects are
read as the person (`brain.person_spaces`, `brain.space_projects`).
"""
from __future__ import annotations

from typing import Any, Dict, List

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
