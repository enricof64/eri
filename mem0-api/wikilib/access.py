# SPDX-License-Identifier: AGPL-3.0-only
"""Who may read or write a wiki (SPEC §806.4, §806.4c): the existing rules, no new permission system.

A wiki's home is a **space**; permissions are inherited down (space → wiki → page) and
never sideways. Three kinds of home:

| space id            | read                      | write                   |
|---------------------|---------------------------|-------------------------|
| `personal:<user>`   | that person only          | that person             |
| `shared:<scope>`    | members of the shared scope (the actor's scopes, kind `shared` in the registry) | the same, minus a `reader` grant |
| `ws_<ULID>`         | the Work role (`projects.read`) | the Work role (`projects.write`) |

For a work space a **project-scoped member** (selected projects, guests) reaches a wiki
only when the wiki carries a `project_id` they belong to, exactly like `PROJECT_LEVEL`
capabilities elsewhere: a work wiki with no project is invisible to them.

Every refusal is a plain "no": the service answers 404 for it (a non-member never learns
that a wiki exists), 403 only when the person can read but not write.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from brain_core.scopes import spaces as sp

import re

from .vault import SPACE_RE

PROJECT_RE = re.compile(r"^pr_[0-9A-HJKMNP-TV-Z]{26}$")


class WikiAccess:
    """Adapter over the existing space machinery. Every dependency is a callable so tests inject fakes.

    * `memberships(user_id)` → [(space row, membership dict)] for work spaces (`SpaceStore.memberships_of`);
    * `member_of(space_id, act)` → `sp.Membership` or None, honouring bound tokens and the §50 rules
      (production: a closure over `spaces_router.load_space`);
    * `shared_scopes(act)` → the shared-kind scopes the actor can read (registry kind `shared`);
    * `project_exists(space_id, project_id)` → bool;
    * `project_ids(space_id)` → [project ids of that work space].
    """

    def __init__(self, *, memberships: Callable[[str], Sequence[Any]],
                 member_of: Callable[[str, Any], Optional[sp.Membership]],
                 shared_scopes: Callable[[Any], Sequence[str]],
                 project_exists: Callable[[str, str], bool],
                 project_ids: Callable[[str], Sequence[str]],
                 enabled: Callable[[], bool] = lambda: True):
        self.memberships, self.member_of = memberships, member_of
        self.shared_scopes, self.project_exists, self.project_ids = shared_scopes, project_exists, project_ids
        self.enabled = enabled

    # -- the spaces a person may look into at all ------------------------------
    def spaces_of(self, act) -> List[str]:
        uid = getattr(act, "user_id", "") or ""
        out = [sp.personal_space_id(uid)]
        out += [f"shared:{s}" for s in self.shared_scopes(act) if s and s != uid]
        if self.enabled():
            try:
                for space, _m in self.memberships(uid):
                    if space.get("kind") == sp.SPACE_WORK:
                        out.append(space["id"])
            except Exception:                                   # noqa: BLE001 — a broken lookup hides, never leaks
                pass
        return out

    # -- one decision ------------------------------------------------------------
    def can(self, act, space: str, project_id: Optional[str] = None, *, write: bool = False) -> bool:
        if not SPACE_RE.match(space or ""):
            return False
        uid = getattr(act, "user_id", "") or ""
        if not uid:
            return False
        if sp.is_personal_space_id(space):
            return sp.owner_of_personal_space(space) == uid
        if space.startswith("shared:"):
            scope = space.split(":", 1)[1]
            if scope not in set(self.shared_scopes(act)):
                return False
            if write:
                ws = getattr(act, "write_scopes", None)
                return ws is None or scope in ws or "all" in ws
            return True
        if not self.enabled():
            return False
        try:
            ms = self.member_of(space, act)
        except Exception:                                       # noqa: BLE001
            return False
        if ms is None:
            return False
        cap = sp.C_PROJECTS_WRITE if write else sp.C_PROJECTS_READ
        return sp.can(ms, cap, project_id)

    def project_readable(self, act, project_id: str) -> bool:
        """May this person read the project `pr_…`? Used for «Wiki · N»: a count never covers a
        project the caller cannot see (SPEC §806.4b, §809.4)."""
        if not PROJECT_RE.match(project_id or ""):
            return False
        uid = getattr(act, "user_id", "") or ""
        if self.project_exists(sp.personal_space_id(uid), project_id):
            return True
        if not self.enabled():
            return False
        try:
            for space, _m in self.memberships(uid):
                if space.get("kind") != sp.SPACE_WORK or project_id not in set(self.project_ids(space["id"])):
                    continue
                ms = self.member_of(space["id"], act)
                if ms is not None and sp.can(ms, sp.C_PROJECTS_READ, project_id):
                    return True
        except Exception:                                       # noqa: BLE001
            return False
        return False


class AllowAll:
    """Test double: every space is readable and writable by everyone named in `people`."""

    def __init__(self, people: Optional[Mapping[str, Sequence[str]]] = None):
        self.people = dict(people or {})

    def spaces_of(self, act) -> List[str]:
        return list(self.people.get(act.user_id, []))

    def can(self, act, space, project_id=None, *, write=False) -> bool:
        return space in self.people.get(act.user_id, [])

    def project_readable(self, act, project_id) -> bool:
        return True
