# SPDX-License-Identifier: MPL-2.0
"""Flags, move, archive, trash, labels on a selection of messages, with an undo record (SPEC §941.7, §941.2.4).

The three conditions, ALL of them, before a provider is asked anything:
  1. the operator released writes (`MAIL_CLIENT_WRITES=1`);
  2. the person turned them on for THIS mailbox (`write_enabled`, their own settings, never a tool or an agent);
  3. the provider granted the scope (Gmail `gmail.modify` through a separate consent; IMAP: the login already allows it). A
     provider that refuses answers `mail.scope_needed` and nothing is changed.
Order of effects: the PROVIDER first, then the store, in the same step. A message the provider did not accept is reported in
`failed` and its store row is untouched, so the list never shows a state the mailbox does not have. Every applied operation
writes an undo record; undoing is the same path in the opposite direction. There is no permanent delete and no send here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional

from .. import backend as B
from .. import settings as cfg
from ... import instance as _inst

log = logging.getLogger("brain-assist.mailclient.write")
MAX_IDS = 200
UNDO_TTL_S = 24 * 3600
_ID = re.compile(r"^[A-Za-z0-9_.:~=-]{1,300}$")


class WriteError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.code, self.extra = status, code, extra


def operator_released() -> bool:
    return (_inst.getenv("MAIL_CLIENT_WRITES") or "").strip().lower() in ("1", "true", "yes", "on")


def gate(user: str, mailbox: str, writer: Any) -> None:
    """Conditions 1 and 2 (3 is the provider's answer). Raises a stable 403 otherwise."""
    if not operator_released():
        raise WriteError(403, "mail.write_disabled", "organising mail from ERI is not switched on for this server (MAIL_CLIENT_WRITES)")
    if not cfg.get(user, mailbox)["write_enabled"]:
        raise WriteError(403, "mail.write_off", "turn on «let ERI organise this mailbox» in its settings first")
    if writer is None or "write" not in getattr(writer, "caps", ()):
        raise WriteError(409, "mail.write_unsupported", "this kind of mailbox cannot be organised from ERI yet")


def validate(ops: Any) -> List[Dict[str, Any]]:
    if not isinstance(ops, list) or not ops or len(ops) > 20:
        raise WriteError(422, "mail.bad_ops", "give between 1 and 20 operations")
    out, total = [], 0
    for o in ops:
        if not isinstance(o, dict) or o.get("op") not in B.WRITE_OPS:
            raise WriteError(422, "mail.bad_op", "unknown operation")
        ids = o.get("message_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and _ID.match(i) for i in ids):
            raise WriteError(422, "mail.bad_ids", "give the messages as a list of ids")
        total += len(ids)
        if total > MAX_IDS:
            raise WriteError(422, "mail.too_many", f"at most {MAX_IDS} messages per call")
        tgt = o.get("target")
        if o["op"] in B.NEEDS_TARGET and not (isinstance(tgt, str) and _ID.match(tgt)):
            raise WriteError(422, "mail.bad_target", "this operation needs a target folder or label")
        out.append({"op": o["op"], "ids": list(dict.fromkeys(ids)), "target": tgt if o["op"] in B.NEEDS_TARGET else None})
    return out


async def _roles(be: Any) -> Dict[str, str]:
    try:
        return {f.role: f.id for f in await be.folders() if f.role != "none"}
    except B.MailError:
        return {}


def _store_update(st: Any, op: str, mid: str, target: Optional[str], roles: Dict[str, str]) -> None:
    """Mirror an accepted operation in the store (no store = a live mailbox: nothing to mirror)."""
    inbox, trash, spam, arch = roles.get("inbox", "INBOX"), roles.get("trash", "TRASH"), roles.get("spam", "SPAM"), roles.get("archive")
    if op in ("read", "unread"):
        st.set_flags(mid, seen=(op == "read"))
    elif op in ("star", "unstar"):
        st.set_flags(mid, flagged=(op == "star"))
    elif op == "archive":
        st.set_containers(mid, [arch] if arch else [], [inbox])
    elif op in ("unarchive", "restore", "not_spam"):
        st.set_containers(mid, [inbox], [x for x in (arch, trash, spam) if x])
    elif op == "trash":
        st.set_containers(mid, [trash], [x for x in st.containers_of(mid) if x != trash])
    elif op == "spam":
        st.set_containers(mid, [spam], [inbox])
    elif op == "move" and target:
        st.set_containers(mid, [target], [x for x in st.containers_of(mid) if x != target])
    elif op == "label_add" and target:
        st.set_containers(mid, [target], [])
    elif op == "label_remove" and target:
        st.set_containers(mid, [], [target])


async def apply(user: str, mailbox: str, writer: Any, be: Any, st: Optional[Any], ops_in: Any, *, undo_of: Optional[str] = None) -> Dict[str, Any]:
    gate(user, mailbox, writer)
    ops = validate(ops_in)
    roles = await _roles(be)
    before: Dict[str, List[str]] = {}
    if st is not None:                                          # for the undo of a `move`: where each message was
        for o in ops:
            for m in o["ids"]:
                before[m] = await asyncio.to_thread(st.containers_of, m)
    try:
        res = await writer.apply([{"op": o["op"], "ids": o["ids"], "target": o["target"]} for o in ops])
    except B.MailError as e:
        raise WriteError({"mail.scope_needed": 409, "mail.needs_reauth": 409, "mail.rate_limited": 429}.get(e.code, 502), e.code,
                         "the provider did not accept the change: nothing was changed") from None
    applied = set(res.get("applied") or [])
    failed = list(res.get("failed") or [])
    moved = dict(res.get("moved") or {})
    inverse: List[Dict[str, Any]] = []
    for o in ops:
        ok = [m for m in o["ids"] if m in applied]
        if not ok:
            continue
        if st is not None:
            for m in ok:
                await asyncio.to_thread(_store_update, st, o["op"], m, o["target"], roles)
                if m in moved:                                    # the message has a new id at the provider: forget the old row
                    await asyncio.to_thread(st.remove, [m])
        inv_target = o["target"]
        if o["op"] == "move":                                     # back to where it was (the first container it was in)
            prev = (before.get(ok[0]) or [roles.get("inbox", "INBOX")])[0]
            inv_target = prev
        if o["op"] in ("archive", "trash", "spam", "move") and any(moved.get(m) == "" for m in ok):
            continue                                              # the server did not say where it went: no undo for these
        inverse.append({"op": B.INVERSE[o["op"]], "ids": [moved.get(m) or m for m in ok], "target": inv_target})
    undo_id = None
    if inverse and st is not None:
        undo_id = "u" + secrets.token_hex(8)
        await asyncio.to_thread(lambda: (st.meta.execute("INSERT INTO undo(id, ts, ops) VALUES (?,?,?)", (undo_id, int(time.time()), json.dumps(inverse))), st.meta.commit()))
        await asyncio.to_thread(st.set_state, version=str(int(st.get_state("version", "0") or 0) + 1))
        await asyncio.to_thread(st.audit, "actions", len(applied))
    return {"undo_id": undo_id, "applied": sorted(applied), "failed": failed}


async def undo(user: str, mailbox: str, writer: Any, be: Any, st: Any, undo_id: str) -> Dict[str, Any]:
    gate(user, mailbox, writer)
    r = await asyncio.to_thread(lambda: st.meta.execute("SELECT * FROM undo WHERE id=?", (undo_id,)).fetchone())
    if r is None or int(time.time()) - int(r["ts"]) > UNDO_TTL_S:
        raise WriteError(404, "mail.undo_missing", "this action can no longer be undone")
    if r["done"]:
        raise WriteError(409, "mail.undo_done", "this action was already undone")
    ops = [{"op": o["op"], "message_ids": o["ids"], "target": o.get("target")} for o in json.loads(r["ops"])]
    out = await apply(user, mailbox, writer, be, st, ops)
    await asyncio.to_thread(lambda: (st.meta.execute("UPDATE undo SET done=1 WHERE id=?", (undo_id,)), st.meta.commit()))
    return out
