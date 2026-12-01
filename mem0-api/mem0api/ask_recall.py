# SPDX-License-Identifier: AGPL-3.0-only
"""Temporal and entity-aware recall for /v1/ask, and the derived `network` label (SPEC 807, H1).

Everything here is pure. Nothing is stored: `network` is computed on read, and `as_of` / `between` / `entity`
only reshape the candidate lists of the layers that carry a date (memory, journal, coding_session). The new
candidate lists are fused with the existing reciprocal rank fusion (`brain_core.retrieval.rrf_score`) instead of a
new ranker, and with none of the three parameters the request behaves exactly as before.
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from brain_core.retrieval import rrf_score

# The layers whose items have a date that means something (a fact's `valid_from`, a journal day, a session day).
DATED_LAYERS = ("memory", "journal", "coding_session")

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}")
ABSENT_RANK = 1000     # rank of an item that a candidate list does not contain: its vote is ~0, not zero


def parse_day(value: Optional[str]) -> Optional[str]:
    """`YYYY-MM-DD` of an ISO date or datetime, else None. String comparison is then date order."""
    m = _DAY.match((value or "").strip())
    return m.group(0) if m else None


def window(as_of: Optional[str], between: Optional[Sequence[str]]) -> Optional[Tuple[str, str]]:
    """(lo, hi) inclusive, as ISO days. `as_of` is «everything known up to that day»; `between` an explicit range.
    Both given: their intersection (the range, closed at `as_of`). None when neither is given."""
    lo, hi = "0000-01-01", "9999-12-31"
    if between:
        a, b = parse_day(between[0]), parse_day(between[1])
        if a:
            lo = a
        if b:
            hi = b
    if as_of and parse_day(as_of):
        hi = min(hi, parse_day(as_of))
    if lo == "0000-01-01" and hi == "9999-12-31":
        return None
    return lo, hi


def item_day(item: Dict[str, Any]) -> str:
    """The day a memory, journal entry or session is ABOUT: `valid_from` when the item carries one, else its date."""
    meta = item.get("meta") or {}
    return parse_day(meta.get("valid_from")) or parse_day(item.get("date")) or ""


def filter_window(layers: Dict[str, List[Dict]], win: Tuple[str, str]) -> int:
    """Drops, in place, the dated-layer items outside `win`. An item with no day cannot be placed in time, so it
    does not answer a question about a time. Other layers (documents, wiki, tasks, calendar) are untouched.
    Returns how many were dropped."""
    lo, hi = win
    dropped = 0
    for name in DATED_LAYERS:
        keep = []
        for it in layers.get(name, []):
            d = item_day(it)
            if d and lo <= d <= hi:
                keep.append(it)
            else:
                dropped += 1
        layers[name] = keep
    return dropped


def entity_terms(entity: str, aliases: Dict[str, str], neighbours: Iterable[str] = ()) -> Tuple[List[str], List[str]]:
    """(direct, neighbour) lowercase search terms: the entity, its canonical name and aliases, then the names of
    its graph neighbours (a weaker signal). `aliases` is {alias: canonical}."""
    e = (entity or "").strip().lower()
    if not e:
        return [], []
    canon = {c.lower() for a, c in aliases.items() if a.lower() == e} | {e}
    direct = set(canon) | {a.lower() for a, c in aliases.items() if c.lower() in canon}
    near = {n.lower() for n in neighbours if n} - direct
    return sorted(t for t in direct if t), sorted(t for t in near if len(t) > 2)


def _hits(text: str, terms: Sequence[str]) -> bool:
    low = (text or "").lower()
    return any(t in low for t in terms)


def fuse(layers: Dict[str, List[Dict]], direct: Sequence[str] = (), near: Sequence[str] = (),
         as_of: Optional[str] = None) -> bool:
    """Reorders each dated layer by RRF of its existing order with the new candidate lists, and rewrites `_norm`
    (top of the layer = 1.0) so `_fuse_layers` keeps its own deterministic sort and tie-breaks.

    - entity list: items naming the entity (or an alias) first, then items naming a graph neighbour; the others are
      absent from the list. This BOOSTS, it never hides: the entity may be named in other words.
    - temporal list (only with `as_of`): newest day first, so for a fact that changed over time the version in force
      at that day outranks an older one. Returns True when the order was changed by either list."""
    if not (direct or near or as_of):
        return False
    changed = False
    for name in DATED_LAYERS:
        items = layers.get(name) or []
        if len(items) < 2:
            continue
        sem = {id(it): r for r, it in enumerate(items, 1)}
        ent: Dict[int, int] = {}
        if direct or near:
            strong = [it for it in items if _hits(it.get("text", ""), direct)]
            weak = [it for it in items if it not in strong and near and _hits(it.get("text", ""), near)]
            for r, it in enumerate(strong + weak, 1):
                ent[id(it)] = r
        tmp: Dict[int, int] = {}
        if as_of:
            dated = sorted(items, key=lambda x: (item_day(x) == "", _neg(item_day(x))))
            for r, it in enumerate(dated, 1):
                tmp[id(it)] = r
        scores = {}
        for it in items:
            k = id(it)
            s = rrf_score(sem[k], ent.get(k, ABSENT_RANK) if (direct or near) else ABSENT_RANK)
            if as_of:
                s += 1.0 / (60.0 + tmp[k])
            scores[k] = s
        # on a tie the newer fact wins when a day was asked for (a changed fact: the one in force), else the semantic order
        ordered = sorted(items, key=lambda x: (-round(scores[id(x)], 12), tmp.get(id(x), 0), sem[id(x)]))
        top = scores[id(ordered[0])] or 1.0
        for it in ordered:
            it["_norm"] = round(scores[id(it)] / top, 6)
        changed = changed or [id(x) for x in ordered] != [id(x) for x in items]
        layers[name] = ordered
    return changed


def _neg(day: str) -> Tuple[int, ...]:
    """Sort key that puts the newest day first without a reverse sort (the undated flag sorts last)."""
    return tuple(-ord(c) for c in day)


def network_of(item: Dict[str, Any]) -> Optional[str]:
    """Derived label (SPEC 807 M1), never stored. world | experience | entity | belief, None when the layer is not
    one of those four (a task, a calendar event, a CRM card are not memory networks)."""
    layer = item.get("layer")
    meta = item.get("meta") or {}
    kind = (meta.get("kind") or "").lower()
    if kind == "belief":
        return "belief"
    if kind == "entity":
        return "entity"
    if layer in ("journal", "coding_session"):
        return "experience"
    if layer == "memory":
        return "world"
    if layer == "graph":
        return "entity"
    return None
