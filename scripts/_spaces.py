# SPDX-License-Identifier: MPL-2.0
"""Work spaces for the nightly memory jobs (SPEC §60).

The jobs (``consolidate.py``, ``hierarchy.py``, ``full-consolidation.py``,
``memory-hygiene.py``, ``insights.py``) list the scopes to work on through
``/v1/users``, which hides the scopes of the work spaces on purpose (§49.3).
And eri-brain-api refuses a work scope to every caller — the service token included
— unless the request carries that space's ``X-Brain-Space`` (§50.3). So:

* :func:`load` asks ``GET /v1/internal/space-scopes`` (service credential
  only) for the active work spaces' scopes; with spaces off, an older
  eri-brain-api or any error it answers nothing and the jobs run exactly as before;
* :func:`acting_in` brackets the work on ONE scope: while it is open every
  eri-brain-api request of the job carries that scope's space header (the jobs'
  auth handler asks :func:`header`); outside it, none — a personal scope's
  requests are byte-identical to before;
* :func:`redact` keeps the content of a work space out of what the jobs print
  (their output goes to the operator's notifications, who may not be a
  member of the space).

What a job WRITES for a work scope stays in that scope (its journal), never
in the owner's personal journal or in the host's notifications.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

_SCOPE_RE = re.compile(r"w-[0-9a-hjkmnp-tv-z]{8}")
_SPACE_RE = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")

_STATE: Dict[str, Any] = {"map": {}, "current": None}


def load(mem0_api: str, timeout: float = 15) -> Dict[str, Dict[str, str]]:
    """{work scope: {space_id, name, agent_scope}} — empty when there are no
    work spaces, spaces are off, or eri-brain-api does not know the route."""
    try:
        with urllib.request.urlopen(f"{mem0_api}/v1/internal/space-scopes", timeout=timeout) as r:
            rows = json.load(r).get("scopes") or []
    except (urllib.error.URLError, OSError, ValueError, AttributeError):
        rows = []
    out: Dict[str, Dict[str, str]] = {}
    for s in rows if isinstance(rows, list) else []:
        scope, sid = str(s.get("scope_id") or ""), str(s.get("space_id") or "")
        if _SCOPE_RE.fullmatch(scope) and _SPACE_RE.fullmatch(sid):
            out[scope] = {"space_id": sid, "name": str(s.get("name") or "")[:80],
                          "agent_scope": str(s.get("agent_scope") or "")}
    _STATE["map"] = out
    _STATE["current"] = None
    return out


def work_users() -> List[Dict[str, Any]]:
    """The work scopes as registry-like rows (``kind: work``)."""
    return [{"user_id": scope, "kind": "work", "display_name": d["name"] or scope,
             "space_id": d["space_id"], "persona_prompt": None}
            for scope, d in sorted(_STATE["map"].items())]


def is_work(user: Any) -> bool:
    return str(user or "") in _STATE["map"]


def name_of(user: Any) -> str:
    return (_STATE["map"].get(str(user or "")) or {}).get("name") or str(user or "")


@contextmanager
def acting_in(user: Any) -> Iterator[Optional[str]]:
    """While open, eri-brain-api requests carry the space of `user` (None for a
    personal scope). Always closed again, even on errors."""
    prev = _STATE["current"]
    _STATE["current"] = (_STATE["map"].get(str(user or "")) or {}).get("space_id")
    try:
        yield _STATE["current"]
    finally:
        _STATE["current"] = prev


def header() -> Dict[str, str]:
    cur = _STATE["current"]
    return {"X-Brain-Space": cur} if cur else {}


def redact(user: Any, text: Any) -> str:
    """`text` for a personal scope; a placeholder for a work scope."""
    return "[contenuto dello spazio di lavoro]" if is_work(user) else str(text)
