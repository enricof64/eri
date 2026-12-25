# SPDX-License-Identifier: MPL-2.0
"""The executor of the filing assistant (SPEC §999.6): puts an item where a `Decision` says, logs every act BEFORE it runs, and undoes it.

Never overwrites: a taken name becomes `name (2).ext`, an identical file already in the folder is not moved ("it is already there").
Never deletes as a decision: `_trash_own` is the ONLY place the verb exists, it is called from exactly two places (the source of a
verified cross-space copy; undoing something the filer itself created), and the Files server enforces the same on the delegated session
(`trash_own`: only what the session created, or the source of a copy it made). `tests/test_filing_executor.py` pins both facts.

Inside a space an act is a `move` addressed by item uid (`expected_item`) with an `op_id` that is a pure function of (person, item,
content, destination): a retry is the same operation and a lost answer is settled by asking the Files server («was it applied?») before
anything else. Across spaces (the server has no cross-space move) it is copy → verify → trash, ALWAYS with the person's tap.

`FILING_MODE`: only `live` acts without a tap, and only for a decision of kind `file` (mode auto/silent, deterministic signal, no reason to
ask). `propose` and `off` execute nothing the person did not approve. Everything is rate limited per person and loop guarded.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from ..files_port import FilesError, FilesPort
from . import store as S
from .decide import Decision, Item
from .log import DAY, FilingLog

LOOP_GUARD_DAYS = 30
MAX_PER_HOUR = int(os.getenv("FILING_MAX_MOVES_PER_HOUR", "60") or 60)
MAX_PER_DAY = int(os.getenv("FILING_MAX_MOVES_PER_DAY", "300") or 300)


@dataclass
class Result:
    ok: bool
    code: str                      # done | duplicate | needs_tap | loop_guard | rate_limited | ... (stable)
    log_id: Optional[str] = None
    detail: Optional[str] = None


def op_id(person: str, item_uid: str, content_hash: str, dest_uid: str, kind: str = "move") -> str:
    """A pure function of what the act IS: the same act retried is the same operation."""
    return hashlib.sha256(f"filing\0{kind}\0{person}\0{item_uid}\0{content_hash}\0{dest_uid}".encode()).hexdigest()[:32]


def unique_name(name: str, taken: List[str]) -> str:
    """`name.ext` -> `name (2).ext`, `name (3).ext`… the first one that is free (case-insensitive, as Files compares)."""
    low = {t.lower() for t in taken}
    if name.lower() not in low:
        return name
    stem, dot, ext = name.rpartition(".") if "." in name.lstrip(".") else (name, "", "")
    m = re.match(r"^(.*) \((\d+)\)$", stem)
    base = m.group(1) if m else stem
    n = 2
    while True:
        cand = f"{base} ({n}){dot}{ext}"
        if cand.lower() not in low:
            return cand
        n += 1


def _reserved(name: str) -> bool:
    return name.startswith(".eri-")


class Executor:
    def __init__(self, port: FilesPort, log: FilingLog, person: str, *, now=time.time, inbox_of=None):
        self.port, self.log, self.person, self.now = port, log, person, now
        self.inbox_of = inbox_of or (lambda space: None)      # space -> uid of its `inbox` role folder (the undo fallback)

    # ── the gates ───────────────────────────────────────────────────────────
    def _may_act(self, d: Decision, approved: bool) -> Optional[Result]:
        if approved:
            return None
        if S.mode() != "live":
            return Result(False, "needs_tap", detail="FILING_MODE is not live: proposals only")
        if d.kind != "file" or d.mode not in ("auto", "silent") or d.must_ask:
            return Result(False, "needs_tap", detail="this one is for a card")
        return None

    def _limits(self) -> Optional[Result]:
        t = self.now()
        if self.log.count_since(self.person, t - 3600) >= MAX_PER_HOUR or self.log.count_since(self.person, t - DAY) >= MAX_PER_DAY:
            return Result(False, "rate_limited", detail="too many acts: the rest waits")
        return None

    async def _children(self, space: str, folder: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        after = None
        for _ in range(20):
            page = await self.port.children(space, folder, after)
            out += list(page.get("items") or [])
            after = page.get("next")
            if not after:
                break
        return out

    # ── filing an item that is already in Files ─────────────────────────────
    async def file_item(self, d: Decision, item: Item, *, approved: bool, source_ref: str = "") -> Result:
        """Move `item` (uid, in `item.space_from`) into `d.folder`. Cross-space needs `approved` (the person's tap), always."""
        if d.folder is None or not d.folder.uid or not item.uid or not item.space_from:
            return Result(False, "no_destination")
        if _reserved(item.name):
            return Result(False, "reserved_name")
        gate = self._may_act(d, approved)
        if gate:
            return gate
        cross = d.folder.space != item.space_from
        if cross and not approved:
            return Result(False, "needs_tap", detail="across spaces always asks")
        lim = self._limits()
        if lim:
            return lim
        if self.log.filer_moved_since(item.uid, self.now() - LOOP_GUARD_DAYS * DAY) and not approved:
            return Result(False, "loop_guard", detail="a filer placed this recently; only a person moves it again")
        try:
            src = await self.port.item(item.space_from, item.uid)
            dest = await self.port.item(d.folder.space, d.folder.uid)
        except FilesError as e:
            return Result(False, e.code)
        if src is None or dest is None or not dest.get("is_dir"):
            return Result(False, "gone")
        if src.get("is_dir") and cross:
            return Result(False, "folder_across_spaces", detail="a folder is moved inside its space only")
        try:
            kids = await self._children(d.folder.space, d.folder.uid)
        except FilesError as e:
            return Result(False, e.code)
        same = [k for k in kids if not k.get("is_dir") and src.get("hash") and k.get("hash") == src.get("hash") and k.get("size") == src.get("size")]
        if same and not src.get("is_dir"):
            return Result(False, "duplicate", detail=same[0].get("id"))         # «it is already there, identical»: duplicates are the audit's
        name = unique_name(str(src["name"]), [str(k.get("name")) for k in kids])
        if cross:
            return await self._cross_space(d, item, src, dest, name, source_ref)
        return await self._move(d, item, src, dest, name, source_ref, approved)

    async def _move(self, d: Decision, item: Item, src: Dict[str, Any], dest: Dict[str, Any], name: str, source_ref: str, approved: bool) -> Result:
        space = d.folder.space                                              # type: ignore[union-attr]
        oid = op_id(self.person, item.uid, str(src.get("hash") or ""), d.folder.uid)  # type: ignore[union-attr]
        try:
            rid = self.log.plan(self.person, kind="move", source=item.source, source_ref=source_ref, space_from=space, parent_from_uid=src.get("parent"),
                                name_from=str(src["name"]), space_to=space, parent_to_uid=d.folder.uid, name_to=name,  # type: ignore[union-attr]
                                item_uid=item.uid, content_hash=str(src.get("hash") or ""), op_ids=[oid], mode=d.mode if not approved else "ask",
                                decided_by=("person" if approved else _decided_by(d)), confidence=d.confidence, evidence=d.evidence, now=self.now())
        except Exception as e:                                              # StoreUnavailable: nothing that cannot be undone is done
            return Result(False, "store_unavailable", detail=getattr(e, "code", "store"))
        done = await self.port.ops_lookup(space, oid)                       # a retry after a lost answer: settle it first
        if done is None:
            res = await self._ops_move(space, src, dest, name, item.uid, oid)
            if res == "unknown":
                done = await self.port.ops_lookup(space, oid)
                res = "ok" if done is not None else "unknown"
        else:
            res = "ok"
        if res != "ok":
            self.log.settle(rid, "failed" if res == "failed" else "unknown", note=res)
            return Result(False, "failed" if res == "failed" else "unknown", rid)
        self.log.settle(rid, "done")
        if item.domain and item.doc_type:
            self.log.learn(self.person, item.domain, item.doc_type, d.folder.uid)  # type: ignore[union-attr]
        return Result(True, "done", rid)

    async def _ops_move(self, space: str, src: Dict[str, Any], dest: Dict[str, Any], name: str, uid: str, oid: str) -> str:
        frm = str(src.get("path") or src["name"])
        to = "/".join(p for p in (str(dest.get("path") or ""), name) if p)
        try:
            r = await self.port.ops(space, [{"op": "move", "from": frm, "to": to, "expected_item": uid, "op_id": oid}])
        except FilesError:
            return "unknown"                                                # the answer may have been lost: the caller asks «was it applied?»
        return "ok" if r and r[0].get("ok") else "failed"

    # ── a rename: only ever with the person's tap, only in the weekly session (SPEC §999.5) ──
    async def rename_item(self, space: str, uid: str, new_name: str, *, approved: bool, source: str = "audit", source_ref: str = "") -> Result:
        """A new name for a file where it is. Never forced (`approved` is the person's tap), never over another file (` (2)`), the original name is
        in the log so undo restores it."""
        if not approved:
            return Result(False, "needs_tap", detail="a rename is always a tap")
        if _reserved(new_name) or not new_name.strip() or "/" in new_name or new_name in (".", ".."):
            return Result(False, "bad_name")
        lim = self._limits()
        if lim:
            return lim
        try:
            src = await self.port.item(space, uid)
            if src is None or src.get("is_dir"):
                return Result(False, "gone")
            parent = str(src.get("parent") or "")
            kids = await self._children(space, parent)
        except FilesError as e:
            return Result(False, e.code)
        name = unique_name(new_name, [str(k.get("name")) for k in kids if str(k.get("id")) != uid])
        if name == str(src["name"]):
            return Result(False, "no_change")
        path = str(src.get("path") or src["name"])
        to = "/".join(p for p in (path.rsplit("/", 1)[0] if "/" in path else "", name) if p)
        oid = op_id(self.person, uid, str(src.get("hash") or ""), parent + "/" + name, "rename")
        try:
            rid = self.log.plan(self.person, kind="rename", source=source, source_ref=source_ref, space_from=space, parent_from_uid=parent, name_from=str(src["name"]),
                                space_to=space, parent_to_uid=parent, name_to=name, item_uid=uid, content_hash=str(src.get("hash") or ""), op_ids=[oid],
                                mode="ask", decided_by="person", confidence=1.0, evidence=["rename"], now=self.now())
        except Exception as e:
            return Result(False, "store_unavailable", detail=getattr(e, "code", "store"))
        done = await self.port.ops_lookup(space, oid)
        if done is None:
            try:
                r = await self.port.ops(space, [{"op": "move", "from": path, "to": to, "expected_item": uid, "op_id": oid}])
                res = "ok" if r and r[0].get("ok") else "failed"
            except FilesError:
                res = "ok" if await self.port.ops_lookup(space, oid) is not None else "unknown"
        else:
            res = "ok"
        if res != "ok":
            self.log.settle(rid, "failed" if res == "failed" else "unknown", note=res)
            return Result(False, "failed" if res == "failed" else "unknown", rid)
        self.log.settle(rid, "done")
        return Result(True, "done", rid)

    # ── across spaces: copy → verify → trash, always with a tap ────────────
    async def _cross_space(self, d: Decision, item: Item, src: Dict[str, Any], dest: Dict[str, Any], name: str, source_ref: str) -> Result:
        space_to, space_from = d.folder.space, item.space_from           # type: ignore[union-attr]
        oid = op_id(self.person, item.uid, str(src.get("hash") or ""), d.folder.uid, "copy")  # type: ignore[union-attr]
        try:
            rid = self.log.plan(self.person, kind="copy_delete", source=item.source, source_ref=source_ref, space_from=space_from, parent_from_uid=src.get("parent"),
                                name_from=str(src["name"]), space_to=space_to, parent_to_uid=d.folder.uid, name_to=name,  # type: ignore[union-attr]
                                item_uid=item.uid, content_hash=str(src.get("hash") or ""), op_ids=[oid], mode="ask", decided_by="person",
                                confidence=d.confidence, evidence=d.evidence, now=self.now())
        except Exception as e:
            return Result(False, "store_unavailable", detail=getattr(e, "code", "store"))
        try:
            data = await self.port.download(space_from, item.uid)                         # (1) read
            made = await self.port.put(space_to, d.folder.uid, name, data, oid)           # (2) create-only upload into the target  # type: ignore[union-attr]
            new_uid = str(made.get("id") or "")
            back = await self.port.item(space_to, new_uid) if new_uid else None           # (3) read back and compare
        except FilesError as e:
            self.log.settle(rid, "failed", note=e.code)                                    # before (4): the source is untouched, nothing was removed
            return Result(False, e.code, rid)
        if back is None or back.get("hash") != src.get("hash") or back.get("size") != src.get("size"):
            self.log.settle(rid, "failed", item_uid_new=new_uid or None, note="verify")
            return Result(False, "verify_failed", rid)
        self.log.settle(rid, "planned", item_uid_new=new_uid, note="copied")
        try:
            trash_id = await self._trash_own(space_from, src, item.uid, proof={"space": space_to, "item": new_uid})   # (4) the source to the Files trash
        except FilesError as e:
            self.log.settle(rid, "failed", item_uid_new=new_uid, note="copy_left:" + e.code)   # two copies: safe, repaired on the next run
            return Result(False, "two_copies", rid)
        self.log.settle(rid, "done", item_uid_new=new_uid, trash_id=trash_id)
        return Result(True, "done", rid)

    # ── the only delete in this module ──────────────────────────────────────
    async def _trash_own(self, space: str, entry: Dict[str, Any], uid: str, *, proof: Optional[Dict[str, str]] = None) -> Optional[int]:
        """Send an item to the Files trash (30 days, restorable) and return its trash id. Called for the source of a VERIFIED cross-space
        copy and for undoing what the filer created: nowhere else (the Files server refuses anything else to this session anyway)."""
        op: Dict[str, Any] = {"op": "delete", "path": str(entry.get("path") or entry["name"]), "expected_item": uid,
                              "op_id": op_id(self.person, uid, str(entry.get("hash") or ""), "", "trash")}
        if proof:
            op["copy_verified"] = proof
        r = await self.port.ops(space, [op])
        if not r or not r[0].get("ok"):
            raise FilesError("files_error")
        for t in await self.port.trash_list(space):
            if str(t.get("path")) == str(entry.get("path") or entry["name"]):
                return int(t["id"])
        return None

    async def _trash_created(self, space: str, uid: str) -> Optional[int]:
        """Undo support: send to the trash an item this filer created (a saved file, the copy of a cross-space move)."""
        cur = await self.port.item(space, uid)
        return None if cur is None else await self._trash_own(space, cur, uid)

    # ── save (a mail attachment, a chat export): create-only upload ─────────
    async def save_bytes(self, d: Decision, item: Item, data: bytes, name: str, *, approved: bool, source_ref: str = "") -> Result:
        if d.folder is None or not d.folder.uid or _reserved(name):
            return Result(False, "no_destination")
        gate = self._may_act(d, approved)
        if gate:
            return gate
        lim = self._limits()
        if lim:
            return lim
        try:
            kids = await self._children(d.folder.space, d.folder.uid)
            final = unique_name(name, [str(k.get("name")) for k in kids])
            oid = op_id(self.person, source_ref or item.name, hashlib.sha256(data).hexdigest(), d.folder.uid, "save")
            rid = self.log.plan(self.person, kind="save", source=item.source, source_ref=source_ref, space_from=None, parent_from_uid=None, name_from=None,
                                space_to=d.folder.space, parent_to_uid=d.folder.uid, name_to=final, item_uid=source_ref or oid, content_hash=hashlib.sha256(data).hexdigest(),
                                op_ids=[oid], mode="ask" if approved else d.mode, decided_by="person" if approved else _decided_by(d),
                                confidence=d.confidence, evidence=d.evidence, now=self.now())
        except FilesError as e:
            return Result(False, e.code)
        except Exception as e:
            return Result(False, "store_unavailable", detail=getattr(e, "code", "store"))
        try:
            made = await self.port.put(d.folder.space, d.folder.uid, final, data, oid)
        except FilesError as e:
            self.log.settle(rid, "failed", note=e.code)
            return Result(False, e.code, rid)
        self.log.settle(rid, "done", item_uid_new=str(made.get("id") or ""), content_hash=str(made.get("hash") or ""))
        return Result(True, "done", rid)

    # ── undo ────────────────────────────────────────────────────────────────
    async def undo(self, rid: str) -> Result:
        """One tap, no confirmation. Allowed only while the item is where the filer put it; undo is itself a row and a correction."""
        row = self.log.get(rid)
        if row is None or row["person"] != self.person:
            return Result(False, "no_such_row")
        if row["state"] != "done" or row["undo_of"]:
            return Result(False, "not_undoable", rid)
        try:
            if row["kind"] in ("move", "rename"):
                return await self._undo_move(row)
            if row["kind"] == "save":
                return await self._undo_created(row, row["space_to"], row["item_uid_new"])
            if row["kind"] == "copy_delete":
                return await self._undo_copy(row)
        except FilesError as e:
            return Result(False, e.code, rid)
        return Result(False, "not_undoable", rid)

    def _after_undo(self, row: Dict[str, Any], uid: str, note: str = "") -> str:
        new = self.log.plan(self.person, kind=row["kind"], source=row["source"], source_ref=row["source_ref"], space_from=row["space_to"], parent_from_uid=row["parent_to_uid"],
                            name_from=self.log.unseal(self.person, row["id"], row["name_to"]), space_to=row["space_from"] or row["space_to"], parent_to_uid=row["parent_from_uid"],
                            name_to=self.log.unseal(self.person, row["id"], row["name_from"]), item_uid=uid, content_hash=row["content_hash"], op_ids=[],
                            mode="ask", decided_by="person", confidence=0.0, evidence=["undo"], undo_of=row["id"], now=self.now())
        self.log.settle(row["id"], "undone", note=note)
        return new

    async def _undo_move(self, row: Dict[str, Any]) -> Result:
        space, uid = row["space_to"], row["item_uid"]
        cur = await self.port.item(space, uid)
        if cur is None or cur.get("parent") != row["parent_to_uid"] or (row["content_hash"] and cur.get("hash") != row["content_hash"]):
            return Result(False, "moved_by_person", row["id"], "you already moved it yourself")   # the person's own move wins: nothing is done
        if row["kind"] == "rename" and str(cur.get("name")) != (self.log.unseal(self.person, row["id"], row["name_to"]) or ""):
            return Result(False, "moved_by_person", row["id"], "you already renamed it yourself")
        target = row["parent_from_uid"]
        back = await self.port.item(space, target) if target else None
        if back is None or not back.get("is_dir"):
            target = self.inbox_of(space)                                    # the folder is gone: the space's inbox
            back = await self.port.item(space, target) if target else None
            if back is None:
                return Result(False, "no_place_to_return", row["id"])
        kids = await self._children(space, back["id"])
        name = unique_name(self.log.unseal(self.person, row["id"], row["name_from"]) or str(cur["name"]),
                           [str(k.get("name")) for k in kids if str(k.get("id")) != uid])        # the item itself is no obstacle to its own name (a rename that only changed case)
        oid = op_id(self.person, uid, row["content_hash"], str(back["id"]), "undo")
        r = await self.port.ops(space, [{"op": "move", "from": str(cur.get("path") or cur["name"]), "to": "/".join(p for p in (str(back.get("path") or ""), name) if p),
                                         "expected_item": uid, "op_id": oid}])
        if not (r and r[0].get("ok")):
            return Result(False, "failed", row["id"])
        new = self._after_undo(row, uid)
        self.log.settle(new, "done")
        return Result(True, "done", new)

    async def _undo_created(self, row: Dict[str, Any], space: str, uid: Optional[str]) -> Result:
        """Undo a save: the saved file to the trash, only if it is still the one that was saved."""
        cur = await self.port.item(space, uid) if uid else None
        if cur is None or (row["content_hash"] and cur.get("hash") != row["content_hash"]):
            return Result(False, "moved_by_person", row["id"], "it is not there any more, or it changed")
        trash_id = await self._trash_created(space, str(uid))
        new = self._after_undo(row, str(uid))
        self.log.settle(new, "done", trash_id=trash_id)
        return Result(True, "done", new)

    async def _undo_copy(self, row: Dict[str, Any]) -> Result:
        """Undo a cross-space copy: restore the source from the trash, then send the copy to the trash if it is still what was made."""
        copy = await self.port.item(row["space_to"], row["item_uid_new"]) if row["item_uid_new"] else None
        if copy is None or (row["content_hash"] and copy.get("hash") != row["content_hash"]):
            return Result(False, "moved_by_person", row["id"], "the copy changed or moved since")
        if row["trash_id"] is None:
            return Result(False, "not_undoable", row["id"])
        await self.port.trash_restore(row["space_from"], int(row["trash_id"]))
        await self._trash_created(row["space_to"], str(row["item_uid_new"]))
        new = self._after_undo(row, row["item_uid"])
        self.log.settle(new, "done")
        return Result(True, "done", new)


def _decided_by(d: Decision) -> str:
    rule = next((e for e in d.evidence if e.startswith("rule:")), None)
    if rule:
        return rule
    return "habit"                                                      # other deterministic signals are evidence, never a rule
