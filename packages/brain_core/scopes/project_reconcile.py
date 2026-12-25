# SPDX-License-Identifier: MPL-2.0
"""Project membership -> ERI Files grants (SPEC 1001.4, option a): the executor of the pure planner in `project_storage`.

`reconcile` reads who is in the project and which Files folders it is linked to, asks the Files server (through a small port) what each
folder already grants, applies `project_storage.plan` and writes the difference with the tag `project:<id>`. It never touches a grant that
carries another tag (the Files server refuses it too: a service write cannot replace a row it does not own), and it reports instead of
failing: a person with no Files scope yet is `pending`, a manual grant weaker than the project's is a `conflict`, a folder that
vanished is `gone`, a Files error is recorded per folder and the other folders are still done. It is idempotent, so the same call is the
membership hook, the link/unlink hook and the nightly drift pass.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple

from .project_storage import files_role, granted_by, plan

#: Link kinds whose ref names Files storage (SPEC 1001.3); a grant is written for the first two folder kinds only when it is a folder.
STORAGE_KINDS: Tuple[str, ...] = ("files_ref", "notes_ref", "wiki_ref")
_UID = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")
_SPACE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class FilesGone(Exception):
    """The Files server could not be reached or refused the service credential. Carries a stable code, never a name or a path."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class GrantPort(Protocol):
    """What the executor needs from ERI Files. `item` is the folder's public id; every call may raise `FilesGone`."""

    def owner_of(self, space: str) -> Optional[str]: ...
    def grants_on(self, space: str, item: str) -> Optional[List[Dict[str, Any]]]: ...        # None: the folder is gone
    def put(self, space: str, item: str, scope: str, role: str, by: str) -> str: ...         # written | held | gone
    def remove(self, space: str, item: str, scope: str, by: str) -> str: ...                 # removed | held | absent | gone
    def tagged(self, space: str, by: str) -> List[Tuple[str, str]]: ...                      # [(item, scope)] carrying the tag


def parse_ref(ref: str) -> Optional[Tuple[str, Optional[str]]]:
    """`<space>` or `<space>:<item_uid>` -> (space, item or None). Anything else is None (ignored, never guessed)."""
    space, _, item = str(ref or "").strip().partition(":")
    if not _SPACE.match(space):
        return None
    if not item:
        return space, None
    return (space, item.lower()) if _UID.match(item) else None


def roster(space_members: Iterable[Mapping[str, Any]], project_id: str) -> Dict[str, str]:
    """user -> project role of everybody who reaches the project: a member with every project through the space role, a member with
    selected projects through the project row. A service account and an unknown role get nothing (fail closed)."""
    out: Dict[str, str] = {}
    for m in space_members:
        uid, role = str(m.get("user_id") or ""), str(m.get("role") or "")
        if (m.get("project_scope") or "all") == "selected":
            pr = (m.get("projects") or {}).get(project_id)
            if pr:
                out[uid] = str(pr)
        elif role in ("owner", "admin"):
            out[uid] = "admin"
        elif role == "member":
            out[uid] = "member"
        elif role == "guest":
            out[uid] = "guest_readonly"
    return out


@dataclass
class Report:
    project_id: str
    added: List[Tuple[str, str, str]] = field(default_factory=list)       # (folder, scope, role)
    changed: List[Tuple[str, str, str]] = field(default_factory=list)
    removed: List[Tuple[str, str]] = field(default_factory=list)          # (folder, scope)
    conflicts: List[Tuple[str, str, str, str]] = field(default_factory=list)  # (folder, scope, manual role, wanted role)
    pending: List[str] = field(default_factory=list)                      # people with no Files scope yet
    gone: List[str] = field(default_factory=list)                         # folders that no longer exist
    skipped: List[str] = field(default_factory=list)                      # refs that are a whole space or not a ref
    refused: List[str] = field(default_factory=list)                      # folders whose linker has no authority over their space
    errors: List[Tuple[str, str]] = field(default_factory=list)          # (folder, code)

    @property
    def clean(self) -> bool:
        return not (self.conflicts or self.errors)

    @property
    def changes(self) -> int:
        return len(self.added) + len(self.changed) + len(self.removed)


def folders_of(links: Iterable[Mapping[str, Any]]) -> Tuple[List[Tuple[str, str]], List[str]]:
    """The (space, folder) pairs the project's storage links name, sorted and de-duplicated, and the refs that are not a folder."""
    out, skipped = set(), []
    for lk in links:
        if lk.get("kind") not in STORAGE_KINDS:
            continue
        p = parse_ref(str(lk.get("ref") or ""))
        if p is None or p[1] is None:
            skipped.append(str(lk.get("ref") or ""))
        else:
            out.add((p[0], p[1]))
    return sorted(out), sorted(skipped)


def linkers_of(links: Iterable[Mapping[str, Any]]) -> Dict[Tuple[str, str], set]:
    """(space, folder) -> the people who linked it (`meta.linked_by`, written by the route, never by the client). A link without one has
    no linker and therefore no authority."""
    out: Dict[Tuple[str, str], set] = {}
    for lk in links:
        if lk.get("kind") not in STORAGE_KINDS:
            continue
        p = parse_ref(str(lk.get("ref") or ""))
        if p is None or p[1] is None:
            continue
        by = str((lk.get("meta") or {}).get("linked_by") or "").strip().lower()
        out.setdefault((p[0], p[1]), set())
        if by:
            out[(p[0], p[1])].add(by)
    return out


def reconcile(project_id: str, members: Mapping[str, str], links: Iterable[Mapping[str, Any]], port: GrantPort,
              scope_of: Callable[[str], Optional[str]], *, authorize: Optional[Callable[[str, str], bool]] = None,
              sweep_spaces: Sequence[str] = (), dry_run: bool = False) -> Report:
    """`members`: user -> project role. `scope_of(user)`: the person's Files scope, or None while they have none (listed as `pending`).
    `sweep_spaces`: spaces to search for grants this project wrote on folders that are no longer linked (unlink, nightly pass); the
    spaces of the current links are always swept. `dry_run`: plan and report, write nothing.

    `authorize(user, files_space)`: may this person hand out that Files space's folders? The service credential can write anywhere, so a
    link is only a request: it is honoured when ONE of the people who linked it (`meta.linked_by`) holds that authority NOW. No
    `authorize`, no linker, or a linker who lost the authority: the folder is `refused`, gets no grant, and the rows this project
    already wrote on it are removed (confused-deputy guard, SPEC 1001 review H1)."""
    by = granted_by(project_id)
    rep = Report(project_id)
    wanted: Dict[str, str] = {}
    for user, role in sorted(members.items()):
        sc = scope_of(user)
        if not sc:
            if files_role(role):
                rep.pending.append(user)
            continue
        wanted[sc] = role
    links = list(links)
    folders, rep.skipped = folders_of(links)
    who = linkers_of(links)
    allowed = []
    for space, item in folders:
        ok = False
        for u in sorted(who.get((space, item), ())):
            try:
                ok = bool(authorize and authorize(u, space))
            except Exception:       # noqa: BLE001 - an authority that cannot be checked is no authority
                ok = False
            if ok:
                break
        if ok:
            allowed.append((space, item))
        else:
            rep.refused.append(f"{space}:{item}")
    sweep_spaces = tuple(sweep_spaces) + tuple(sorted({s for s, _ in folders}))
    folders = allowed
    for space, item in folders:
        key = f"{space}:{item}"
        try:
            owner = port.owner_of(space)
            existing = port.grants_on(space, item)
            if existing is None:
                rep.gone.append(key)
                continue
            p = plan(project_id, wanted, existing, owner_scopes=[owner] if owner else [])
            for sc, mine, want in p.conflicts:
                rep.conflicts.append((key, sc, mine, want))
            for sc, role in p.add:
                if dry_run or port.put(space, item, sc, role, by) == "written":
                    rep.added.append((key, sc, role))
            for sc, role in p.change:
                if dry_run or port.put(space, item, sc, role, by) == "written":
                    rep.changed.append((key, sc, role))
            for sc in p.remove:
                if dry_run or port.remove(space, item, sc, by) == "removed":
                    rep.removed.append((key, sc))
        except FilesGone as e:
            rep.errors.append((key, e.code))
    linked = set(folders)
    for space in sorted({s for s, _ in folders} | set(sweep_spaces)):
        try:
            for item, sc in port.tagged(space, by):
                if (space, item) in linked:
                    continue
                if dry_run or port.remove(space, item, sc, by) == "removed":
                    rep.removed.append((f"{space}:{item}", sc))
        except FilesGone as e:
            rep.errors.append((space, e.code))
    return rep
