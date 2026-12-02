# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §745.8: themed sub-packs of a connector's tools (data, not code).

A big MCP/OpenAPI connector is one tool pack (`api-chef`, §180.13). With this data it is split into sub-packs
`api-chef.recipes`, `api-chef.shopping`… so a request for a recipe loads the recipe tools and not the shopping list's.

The grouping is DATA: `subpacks.json` next to this file (connector pack id -> ordered groups). A tool goes to the
FIRST group whose `tools` (short names: what follows `oapi__<slug>__` / `mcp__<slug>__`) names it or whose `match`
regexes find it in the short name; a tool no group takes falls in `<connector>.other`, so nothing becomes
unreachable. `words` are the router words that preload the sub-pack. A file named by `TOOL_SUBPACKS_FILE` (same
shape) replaces whole connectors of the built-in data. A connector with no entry is not split. Pure module: it
knows nothing about the turn or the registry.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Pattern, Tuple

log = logging.getLogger(__name__)

DATA = Path(__file__).with_name("subpacks.json")
OTHER = "other"
OTHER_INDEX = "the connector's other tools"


@dataclass(frozen=True)
class Group:
    id: str
    index: str
    tools: frozenset
    match: Tuple[Pattern, ...]
    words: Optional[Pattern]

    def takes(self, short: str) -> bool:
        return short in self.tools or any(m.search(short) for m in self.match)


_CACHE: Dict[Tuple[str, float], Dict[str, Tuple[Group, ...]]] = {}


def _words(ws: List[str]) -> Optional[Pattern]:
    return re.compile(r"(?<![a-zà-ù])(?:" + "|".join(ws) + r")", re.I) if ws else None  # i18n:allow letter range for the word-boundary lookbehind, not a user text


def _compile(raw: dict) -> Dict[str, Tuple[Group, ...]]:
    out: Dict[str, Tuple[Group, ...]] = {}
    for cid, conn in (raw.get("connectors") or {}).items():
        try:
            gs, seen = [], set()
            for g in conn.get("groups") or []:
                gid = str(g["id"]).strip().lower()
                if not re.fullmatch(r"[a-z0-9_-]+", gid) or gid == OTHER or gid in seen:
                    raise ValueError(f"bad or repeated group id {gid!r}")
                seen.add(gid)
                gs.append(Group(gid, str(g.get("index") or gid), frozenset(g.get("tools") or ()),
                                tuple(re.compile(m, re.I) for m in g.get("match") or ()),
                                _words(list(g.get("words") or ()))))
            if gs:
                out[str(cid)] = tuple(gs)
        except (KeyError, TypeError, ValueError, re.error):
            log.warning("tool sub-packs: connector %r skipped (invalid data)", cid)
    return out


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        log.warning("tool sub-packs: %s unreadable", path)
        return {}


def table() -> Dict[str, Tuple[Group, ...]]:
    """`{connector pack id: groups}`: the built-in data, whole connectors replaced by `TOOL_SUBPACKS_FILE`."""
    over = os.environ.get("TOOL_SUBPACKS_FILE", "").strip()
    try:
        key = (over, os.stat(over).st_mtime if over else 0.0)
    except OSError:
        key = (over, -1.0)
    hit = _CACHE.get(key)
    if hit is None:
        t = _compile(_read(DATA))
        if over and key[1] >= 0:
            t.update(_compile(_read(Path(over))))
        _CACHE.clear()
        hit = _CACHE[key] = t
    return hit


def on(agent: bool) -> bool:
    """`AGENT_TOOL_SUBPACKS` (the packs of a scoped agent's turn, §745) or `TOOL_SUBPACKS` (plain ERI): default off."""
    v = os.environ.get("AGENT_TOOL_SUBPACKS" if agent else "TOOL_SUBPACKS", "")
    return v.strip().lower() in ("1", "on", "true", "yes")


def groups(connector: str) -> Tuple[Group, ...]:
    return table().get(connector, ())


def short(name: str) -> str:
    """`oapi__chef__cerca_ricette` -> `cerca_ricette`."""
    parts = name.split("__", 2)
    return parts[2] if len(parts) == 3 else name


def classify(connector: str, name: str) -> str:
    """The group id of a tool (`OTHER` when no group takes it)."""
    s = short(name)
    for g in groups(connector):
        if g.takes(s):
            return g.id
    return OTHER
