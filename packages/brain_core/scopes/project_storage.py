# SPDX-License-Identifier: MPL-2.0
"""Project membership -> ERI Files grants (SPEC 1001.4, option a): the pure planner.

Project membership is the authority. The grants on the project's linked folder are a derived, rebuildable
projection, marked `granted_by = 'project:<project id>'`. `plan` compares what the project wants with what the
folder has and says what to add, change and remove. It does no I/O and never touches a grant it did not write:
`folder_member` has ONE row per (space, item, member), so a member who already has a manual grant is left alone and
reported as a `conflict` when the manual role is weaker than the project's.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Tuple

#: project role -> Files role. `admin` on a folder (re-share) is withheld on purpose: who is in a project is decided
#: in the project. An unknown role gets NO grant (fail closed).
ROLE_MAP: Dict[str, str] = {"admin": "write", "member": "write", "guest": "write", "guest_readonly": "read"}
_RANK = {"read": 1, "write": 2, "admin": 3}


def granted_by(project_id: str) -> str:
    return f"project:{project_id}"


def files_role(project_role: str) -> str:
    return ROLE_MAP.get(str(project_role or "").strip().lower(), "")


@dataclass
class Plan:
    add: List[Tuple[str, str]] = field(default_factory=list)       # (scope, role)
    change: List[Tuple[str, str]] = field(default_factory=list)    # (scope, new role)
    remove: List[str] = field(default_factory=list)                # scopes
    conflicts: List[Tuple[str, str, str]] = field(default_factory=list)  # (scope, manual role, wanted role)

    @property
    def empty(self) -> bool:
        return not (self.add or self.change or self.remove)


def plan(project_id: str, members: Mapping[str, str], existing: Iterable[Mapping[str, Any]],
         owner_scopes: Iterable[str] = ()) -> Plan:
    """`members`: scope -> project role. `existing`: the folder's direct grants `{member, role, granted_by}`.
    `owner_scopes` (the space owner) never get a row. Deterministic: lists are sorted."""
    mine, theirs = granted_by(project_id), {}
    cur: Dict[str, str] = {}
    for g in existing:
        m = str(g.get("member") or "")
        if g.get("granted_by") == mine:
            cur[m] = str(g.get("role") or "")
        else:
            theirs[m] = str(g.get("role") or "")
    skip = set(owner_scopes)
    want = {s: r for s, r in ((str(k), files_role(v)) for k, v in members.items()) if r and s not in skip}
    out = Plan()
    for scope in sorted(want):
        role = want[scope]
        if scope in theirs:
            if _RANK.get(theirs[scope], 0) < _RANK[role]:
                out.conflicts.append((scope, theirs[scope], role))
            continue
        if scope not in cur:
            out.add.append((scope, role))
        elif cur[scope] != role:
            out.change.append((scope, role))
    out.remove = sorted(s for s in cur if s not in want)
    return out
