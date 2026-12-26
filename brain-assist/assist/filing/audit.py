# SPDX-License-Identifier: MPL-2.0
"""The weekly audit (SPEC §999.8): read-only, per allowed space, at most ONE batch a week for the next «sistemiamo» session.

It never moves, renames or deletes anything: it writes findings into the card store and the person decides in the session, one batch at a
time (maintenance must never become a backlog the person sees: what does not fit this week is found again next week).

| finding          | detected how                                                                                       | proposed                       |
| misplaced file   | layer 1 points elsewhere in the same space at >= 0.8 AND its folder scores <= 0.2 AND no person placed it in a year | a move (in the batch)    |
| naming violation | the policy's `naming.forbid`: a numeric code prefix, ALL CAPS, a ` (2)` / «copy» leftover          | a rename (in the batch)        |
| duplicate        | the same content hash in two places of the space                                                   | REPORT only                    |
| empty folder     | no children, quiet for 90 days, not a node of the policy                                           | REPORT only                    |
| too deep         | a folder deeper than the policy's `max_depth`                                                      | REPORT only                    |
| unknown folder   | a folder that is not in the policy's taxonomy                                                      | REPORT: «adopt it?»            |
| policy drift     | a node of the policy whose uid no longer exists                                                    | REPORT                         |
| stale inbox      | a file in `To sort` for more than 30 days                                                          | counted: first in the session  |
| archive rotation | ONLY when the space's policy has an `archive_rotation` rule (none by default: nobody asked)        | a move into an EXISTING `Archive/<a>/<b>` (never deeper than 3 levels, never across spaces) |

A bounded walk (`FILING_AUDIT_CALLS` folder listings, `FILING_AUDIT_FILES` files read) keeps one run cheap; the walk starts where the last one stopped.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..files_port import FilesError, FilesPort
from . import decide as D, policy as P, sources as SRC
from .cards import CardStore
from .log import DAY
from .proposer import Context

log = logging.getLogger("brain-assist.filing")
CALLS = int(os.getenv("FILING_AUDIT_CALLS", "120") or 120)
FILES = int(os.getenv("FILING_AUDIT_FILES", "40") or 40)
BATCH = {"move": 8, "rename": 8, "report": 6}
EMPTY_DAYS, STALE_DAYS, HUMAN_DAYS = 90, 30, 365
_CODE = re.compile(r"^(?!(?:19|20)\d{2}\b)(?!\d{8}\b)\d{3,}[ _.-]+")      # a year or a date is not a code
_COPY = re.compile(r"(?:\s\(\d+\)|[ _-]+copy(?: \d+)?)$", re.I)


@dataclass
class Entry:
    uid: str
    name: str
    parent: str
    is_dir: bool
    depth: int                      # 1 = directly under the space root
    path: Tuple[str, ...]
    hash: str = ""
    size: int = 0
    mtime: float = 0.0


@dataclass
class Findings:
    moves: List[Dict[str, Any]] = field(default_factory=list)
    renames: List[Dict[str, Any]] = field(default_factory=list)
    reports: List[Dict[str, Any]] = field(default_factory=list)
    stale_inbox: int = 0
    walked: int = 0
    complete: bool = True


def week_of(local) -> str:
    return local.strftime("%G-W%V")


def clean_name(name: str, forbid: List[str]) -> str:
    """The file name with what the policy forbids taken out; the extension and the words are kept. Returns `name` itself when nothing applies."""
    stem, dot, ext = name.rpartition(".") if "." in name.lstrip(".") else (name, "", "")
    new = stem
    if "trailing_copy_suffix" in forbid:
        new = _COPY.sub("", new)
    if "numeric_codes" in forbid:
        new = _CODE.sub("", new)
    if "all_caps" in forbid and len(re.sub(r"[^A-Za-z]", "", new)) >= 4 and new == new.upper():
        new = new.capitalize()
    new = new.strip(" _-.")
    return (new + dot + ext) if new else name


async def walk(port: FilesPort, space: str, root: str, skip: set) -> Tuple[List[Entry], bool]:
    """Breadth-first, bounded. `skip`: folder uids not to enter (the inbox and the archive). Returns (entries, complete)."""
    out: List[Entry] = []
    queue: List[Tuple[str, Tuple[str, ...]]] = [(root, ())]
    calls = 0
    while queue:
        if calls >= CALLS:
            return out, False
        cur, path = queue.pop(0)
        calls += 1
        after = None
        for _ in range(10):
            page = await port.children(space, cur, after)
            for it in page.get("items") or []:
                uid = str(it.get("id") or "")
                e = Entry(uid, str(it.get("name") or ""), cur, bool(it.get("is_dir")), len(path) + 1, path + (str(it.get("name") or ""),), str(it.get("hash") or ""),
                          int(it.get("size") or 0), float(it.get("mtime") or 0))
                out.append(e)
                if e.is_dir and uid not in skip and not SRC.skip_reason(e.name, is_dir=False):
                    queue.append((uid, e.path))
            after = page.get("next")
            if not after:
                break
    return out, True


def _score_of(scored: List[D.Scored], uid: str) -> float:
    return next((s.score for s in scored if s.folder.uid.lower() == uid.lower()), 0.0)


async def audit_space(port: FilesPort, ctx: Context, space: D.SpaceCtx, store: CardStore, now: float) -> Findings:
    f = Findings()
    root = ctx.roots.get(space.name)
    if not root:
        return f
    pol = space.policy
    inbox, archive = P.role_uid(pol, "inbox"), P.role_uid(pol, "archive")
    try:
        everything, f.complete = await walk(port, space.name, root, {inbox} if inbox else set())
        inbox_files = await _inbox(port, space.name, inbox, now) if inbox else 0
    except FilesError as e:
        log.warning("audit: files unreachable (%s)", e.code)
        f.complete = False
        return f
    parent_of = {e.uid.lower(): e.parent.lower() for e in everything}

    def under_archive(e: Entry) -> bool:
        cur, hops = e.parent.lower(), 0
        while cur and hops < 12:
            if archive and cur == archive.lower():
                return True
            cur, hops = parent_of.get(cur, ""), hops + 1
        return False
    entries = [e for e in everything if not under_archive(e)]                    # the archive is nobody's backlog: only the rotation looks in it
    archive_entries = [e for e in everything if under_archive(e)]
    f.walked = len(everything)
    f.stale_inbox = inbox_files
    folders = D.folders_of(space)
    policy_uids = {fo.uid.lower() for fo in folders if fo.uid} | {u.lower() for u in (inbox, archive) if u}
    max_depth = int(pol["naming"]["max_depth"])
    forbid = list(pol["naming"]["forbid"])
    has_kids = {e.parent for e in everything}                                       # an «empty» folder is one the walk ENTERED and found nothing in
    live_uids = {e.uid.lower() for e in everything if e.is_dir} | {u.lower() for u in (inbox, archive) if u}
    # policy drift: a node bound to a uid that is gone (only reported when the walk saw everything)
    if f.complete:
        for fo in folders:
            if fo.uid and fo.uid.lower() not in live_uids:
                f.reports.append({"kind": "drift", "space": space.name, "item_uid": fo.uid, "payload": {"path": list(fo.path)}})
    for e in entries:
        if e.is_dir:
            if e.depth > max_depth:
                f.reports.append({"kind": "too_deep", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path)}})
            elif e.uid.lower() not in policy_uids and e.depth <= max_depth:
                f.reports.append({"kind": "unknown_folder", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path)}})
            if f.complete and e.uid not in has_kids and e.mtime and now - e.mtime > EMPTY_DAYS * DAY and e.uid.lower() not in policy_uids:
                f.reports.append({"kind": "empty_folder", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path)}})
            continue
        new = clean_name(e.name, forbid)
        if new != e.name and not SRC.skip_reason(e.name, doc_known=False) and not SRC.is_image(e.name):      # pictures belong to the photo service
            f.renames.append({"kind": "rename", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path), "to": new}})
    seen: Dict[str, Entry] = {}
    for e in entries:                                                             # duplicates: report only, the person's own client removes one
        if e.is_dir or not e.hash or e.size == 0:
            continue
        if e.hash in seen and seen[e.hash].uid != e.uid:
            f.reports.append({"kind": "duplicate", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path), "other": list(seen[e.hash].path)}})
        else:
            seen[e.hash] = e
    await _misplaced(port, ctx, space, store, entries, folders, f, now)
    await _rotation(port, ctx, space, entries, archive_entries, folders, f, now)
    return f


async def _inbox(port: FilesPort, space: str, inbox: str, now: float) -> int:
    n, after = 0, None
    for _ in range(10):
        page = await port.children(space, inbox, after)
        n += sum(1 for it in page.get("items") or [] if not it.get("is_dir") and it.get("mtime") and now - float(it["mtime"]) > STALE_DAYS * DAY)
        after = page.get("next")
        if not after:
            break
    return n


async def _misplaced(port: FilesPort, ctx: Context, space: D.SpaceCtx, store: CardStore, entries: List[Entry], folders: List[D.Folder], f: Findings, now: float) -> None:
    by_uid = {fo.uid.lower(): fo for fo in folders if fo.uid}
    read = 0
    for e in entries:
        if e.is_dir or e.parent.lower() not in by_uid or read >= FILES:
            continue
        if store.log.placed_by_person_since(e.uid, now - HUMAN_DAYS * DAY):
            continue
        read += 1
        try:
            full = await port.item(space.name, e.uid) or {}
        except FilesError:
            continue
        item = SRC.item_from_files({**full, "id": e.uid, "name": e.name, "parent": e.parent}, space.name, full.get("doc") or {}, source="audit", nobrain=full.get("nobrain") is True)
        if SRC.skip_reason(item.name, mime=item.mime, doc_type=item.doc_type):       # a holiday photo is never «misplaced»: only documents, receipts, scans
            continue
        scored, conflict = D.score(item, space, folders, habits=ctx.habits, samples=ctx.samples)
        if conflict or not scored:
            continue
        top = scored[0]
        if top.score >= 0.8 and top.folder.uid and top.folder.uid.lower() != e.parent.lower() and _score_of(scored, e.parent) <= 0.2 and not D.shared_warn(space, D.sensitivity(item)):
            f.moves.append({"kind": "move", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path), "to": list(top.folder.path), "to_uid": top.folder.uid}})


async def _rotation(port: FilesPort, ctx: Context, space: D.SpaceCtx, entries: List[Entry], archive_entries: List[Entry], folders: List[D.Folder], f: Findings,
                    now: float) -> None:
    """Only with an approved `archive_rotation` rule in the policy: none exists unless the owner asked for it. Moves into an archive folder that
    ALREADY exists, within three levels, in the same space; a destination that does not exist is reported, never created."""
    rules = space.policy.get("archive_rotation") or []
    arch = P.role_uid(space.policy, "archive")
    if not rules or not arch:
        return
    arch_children = {(e.name.casefold()): e for e in archive_entries if e.is_dir and e.parent.lower() == arch.lower()}
    for r in rules:
        src = next((fo for fo in folders if fo.path[-1].casefold() == r["from"].casefold() and fo.uid), None)
        if src is None:
            continue
        files = sorted((e for e in entries if not e.is_dir and e.parent.lower() == src.uid.lower()), key=lambda e: e.mtime, reverse=True)
        old = [e for e in files[r["keep_last"]:] if e.mtime and now - e.mtime > r["older_than_months"] * 30.44 * DAY and not SRC.is_image(e.name)]
        dest = arch_children.get(src.path[0].casefold())
        if not old:
            continue
        if dest is None or len(dest.path) >= 3:
            f.reports.append({"kind": "rotation_target_missing", "space": space.name, "item_uid": src.uid, "payload": {"path": list(src.path)}})
            continue
        for e in old[:BATCH["move"]]:
            f.moves.append({"kind": "move", "space": space.name, "item_uid": e.uid, "payload": {"path": list(e.path), "to": list(dest.path), "to_uid": dest.uid, "rotation": True}})


def batch(f: Findings) -> List[Dict[str, Any]]:
    """The ONE batch of a week: moves first, then renames, then a few reports, each list capped."""
    out = f.moves[:BATCH["move"]] + f.renames[:BATCH["rename"]] + f.reports[:BATCH["report"]]
    for it in out:
        it["fp"] = hashlib.sha256(f"{it['kind']}\0{it['item_uid']}\0{it['payload'].get('to')}".encode()).hexdigest()[:16]
    return out


async def detect_human_moves(port: FilesPort, store: CardStore, person: str, now: float, days: int = 7, limit: int = 100) -> int:
    """The other half of the breaker's «undone or moved back»: a file the filer put away that a PERSON then moved elsewhere. Marks the log row; never
    touches the file. A file that is gone or unreachable says nothing."""
    n = 0
    for row in store.log.done_since(person, now - days * DAY, auto_only=True)[:limit]:
        full = store.log.get(row["id"])
        if not full or full["note"] or full["kind"] != "move":
            continue
        try:
            cur = await port.item(full["space_to"], full["item_uid"])
        except FilesError:
            continue
        if cur is not None and (cur.get("parent") != full["parent_to_uid"]):
            store.log.mark_human_moved(full["id"])
            n += 1
    return n


async def run(port: FilesPort, ctx: Context, store: CardStore, week: str, now: Optional[float] = None) -> Dict[str, Any]:
    """The audit of every allowed space, and ONE batch stored for `week` (none if the week already has one or nothing was found)."""
    t = float(now if now is not None else time.time())
    moved = await detect_human_moves(port, store, ctx.person, t)
    total = Findings()
    for sp in ctx.spaces:
        got = await audit_space(port, ctx, sp, store, t)
        total.moves += got.moves
        total.renames += got.renames
        total.reports += got.reports
        total.stale_inbox += got.stale_inbox
        total.walked += got.walked
        total.complete = total.complete and got.complete
    items = batch(total)
    stored = store.audit_add(ctx.person, week, items, t) if items else 0
    return {"stored": stored, "human_moves": moved, "found": {"moves": len(total.moves), "renames": len(total.renames), "reports": len(total.reports)}, "stale_inbox": total.stale_inbox,
            "walked": total.walked, "complete": total.complete}
