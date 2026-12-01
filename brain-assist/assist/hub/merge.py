# SPDX-License-Identifier: AGPL-3.0-only
"""Three-way update of an agent installed from a hub (SPEC §186.4).

Pure functions, no I/O. Three snapshots in the portable preset format
(`studio.to_preset`): `base` — what was installed (the `agent_versions` row
`hub_base`), `new` — the hub's current version, normalised the same way for
the same caller and language, and `local` — the agent as it is now.

Per field: unchanged locally → the hub's; unchanged in the hub → mine;
both changed the same way → that; both changed differently → a conflict,
resolved as MINE and reported. The instructions get a line-level merge first
(edits in different places of the text both apply). Lists merge as sets
(what the hub added is added, what it removed is removed, my additions stay);
a tool the hub ADDS is enabled only when the person consented to it.
`visibility` is never touched by an update.
"""
from __future__ import annotations

import difflib
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCALARS = ("name", "emoji", "color", "description", "model", "summary")
TEXTS = ("instructions",)
LISTS = ("starters", "keywords", "knowledge")
FIELDS = SCALARS + TEXTS + LISTS + ("tools",)


def norm(d: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The compared fields of a snapshot, with empty values made equal."""
    d = d or {}
    out: Dict[str, Any] = {}
    for k in SCALARS + TEXTS:
        v = d.get(k)
        out[k] = v if v not in ("", None) else None
    for k in LISTS:
        out[k] = list(d.get(k) or [])
    out["tools"] = None if d.get("tools") is None else list(d.get("tools") or [])
    return out


def _key(x: Any) -> str:
    return repr(sorted(x.items())) if isinstance(x, dict) else repr(x)


def merge_list(base: Sequence[Any], new: Sequence[Any], local: Sequence[Any]) -> List[Any]:
    """Mine minus what the hub removed, plus what the hub added (in order)."""
    bk, nk = {_key(x) for x in base}, {_key(x) for x in new}
    removed = bk - nk
    out = [x for x in local if _key(x) not in removed]
    have = {_key(x) for x in out}
    for x in new:
        k = _key(x)
        if k not in bk and k not in have:
            out.append(x)
            have.add(k)
    return out


def merge_text(base: str, new: str, local: str) -> Optional[str]:
    """Line-level three-way merge; None when the two sides changed the same
    lines (or touching ones) differently."""
    b, n, m = (base or "").splitlines(True), (new or "").splitlines(True), (local or "").splitlines(True)

    def hunks(other: List[str]) -> List[Tuple[int, int, List[str]]]:
        sm = difflib.SequenceMatcher(None, b, other, autojunk=False)
        return [(i1, i2, other[j1:j2]) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal"]

    hn, hm = hunks(n), hunks(m)
    def clash(a1: int, a2: int, c1: int, c2: int) -> bool:
        if a1 == a2 and c1 == c2:            # two insertions at the same point
            return a1 == c1
        if a1 == a2:                         # an insertion inside the other side's change
            return c1 < a1 < c2
        if c1 == c2:
            return a1 < c1 < a2
        return a1 < c2 and c1 < a2           # overlapping changes of the same lines

    for a1, a2, ta in hn:
        for c1, c2, tc in hm:
            if clash(a1, a2, c1, c2) and not (ta == tc and (a1, a2) == (c1, c2)):
                return None
    edits = sorted({(i1, i2, tuple(t)) for i1, i2, t in hn + hm}, key=lambda h: (h[0], h[1]))
    out: List[str] = []
    pos = 0
    for i1, i2, t in edits:
        out += b[pos:i1]
        out += list(t)
        pos = max(pos, i2)
    out += b[pos:]
    return "".join(out)


def merge(base: Dict[str, Any], new: Dict[str, Any], local: Dict[str, Any],
          declined: Sequence[str] = (), accepted: Sequence[str] = ()) -> Dict[str, Any]:
    """`{fields, conflicts, changes, new_tools, removed_tools}`.

    `fields` — the merged values of FIELDS; `conflicts` — fields where both
    sides changed and mine was kept; `changes` — per field
    `{field, hub, mine, conflict}`; `new_tools` — tools the hub adds (shown
    for consent; only those in `accepted` are enabled); `removed_tools` —
    tools the hub dropped (removed from mine)."""
    b, n, m = norm(base), norm(new), norm(local)
    fields: Dict[str, Any] = {}
    conflicts: List[str] = []
    changes: List[Dict[str, Any]] = []
    for k in SCALARS + TEXTS + LISTS:
        hub_c, mine_c = n[k] != b[k], m[k] != b[k]
        conflict = False
        if not hub_c:
            v = m[k]
        elif not mine_c or n[k] == m[k]:
            v = n[k]
        elif k in LISTS:
            v = merge_list(b[k], n[k], m[k])
        elif k in TEXTS:
            t = merge_text(b[k] or "", n[k] or "", m[k] or "")
            conflict = t is None
            v = m[k] if conflict else t
        else:
            conflict, v = True, m[k]
        fields[k] = v
        if conflict:
            conflicts.append(k)
        if hub_c or mine_c:
            changes.append({"field": k, "hub": hub_c, "mine": mine_c, "conflict": conflict})
    tools, new_tools, removed = _merge_tools(b["tools"], n["tools"], m["tools"], declined, accepted)
    fields["tools"] = tools
    th, tm = n["tools"] != b["tools"], m["tools"] != b["tools"]
    if th or tm:
        changes.append({"field": "tools", "hub": th, "mine": tm, "conflict": False})
    return {"fields": fields, "conflicts": conflicts, "changes": changes, "new_tools": new_tools,
            "removed_tools": removed}


def _merge_tools(b: Optional[List[str]], n: Optional[List[str]], m: Optional[List[str]],
                 declined: Sequence[str], accepted: Sequence[str]
                 ) -> Tuple[Optional[List[str]], List[str], List[str]]:
    """(merged tools, tools the hub adds, tools the hub removed)."""
    if n is None:
        # the hub asks for «every tool»: never widened without asking, mine stays
        return m, ([] if b is None else ["*"]), []
    if b is None:
        b = []
    known = set(b) | set(declined)
    added = [t for t in n if t not in known]
    removed = [t for t in b if t not in n]
    if m is None:            # I chose «every tool»: nothing to add or remove
        return None, added, removed
    out = [t for t in m if t not in removed]
    out += [t for t in added if t in set(accepted) and t not in out]
    return out, added, removed


def replace(base: Dict[str, Any], new: Dict[str, Any], local: Dict[str, Any],
            declined: Sequence[str] = (), accepted: Sequence[str] = ()) -> Dict[str, Any]:
    """«Sostituisci»: the hub's version, tools as consented (what was consented
    before and the hub still has, plus the newly accepted ones)."""
    b, n, m = norm(base), norm(new), norm(local)
    fields = {k: n[k] for k in SCALARS + TEXTS + LISTS}
    if n["tools"] is None:
        fields["tools"] = m["tools"]
        added: List[str] = [] if b["tools"] is None else ["*"]
    else:
        known = set(b["tools"] or []) | set(declined)
        added = [t for t in n["tools"] if t not in known]
        fields["tools"] = [t for t in n["tools"] if (t in known and t not in declined) or t in set(accepted)]
    return {"fields": fields, "conflicts": [], "changes": [], "new_tools": added,
            "removed_tools": [t for t in (b["tools"] or []) if n["tools"] is not None and t not in n["tools"]]}
