# SPDX-License-Identifier: MPL-2.0
"""Flags, move, archive, trash, labels on a selection of messages, with an undo record (SPEC §941.7, §941.2.4).

The three conditions, ALL of them, before a provider is asked anything:
  1. the operator released writes (`MAIL_CLIENT_WRITES=1`);
  2. the person turned them on for THIS mailbox (`write_enabled`, their own settings, never a tool or an agent);
  3. the provider granted the scope (Gmail `gmail.modify` through a separate consent; IMAP: the login already allows it). A
     provider that refuses answers `mail.scope_needed` and nothing is changed.
The kill switch is condition 1: `MAIL_CLIENT_WRITES` is a live admin switch (SPEC 0841), so turning it off stops every write, the
person's, a rule's and an approved agent proposal, on the next call, without a restart. Off by default; `write_enabled` is off by default per mailbox.
`dry_run` runs conditions 1-2 and the validation and answers what WOULD be sent (per operation, the labels Gmail would add and remove);
it asks no token, calls no provider and writes nothing in the store (no undo row, no audit row, no version bump).
Agents never reach `apply` directly: they PROPOSE (`write/propose.py`), a person approves, and the approval's executor calls `apply`
again through these same conditions.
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
from typing import Any, Dict, List, Optional, Tuple

from .. import backend as B
from .. import settings as cfg
from ... import instance as _inst
from . import ledger as _ledger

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
        if roles.get("starred"):                                  # Gmail keeps STARRED as a label too: the two forms must agree
            st.set_containers(mid, [roles["starred"]] if op == "star" else [], [] if op == "star" else [roles["starred"]])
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


def _already(item: Optional[Dict[str, Any]], op: str, target: Optional[str], roles: Dict[str, str]) -> bool:
    """True when the message is ALREADY in the state `op` would give it, so undoing it must not touch what the person had before."""
    if item is None:
        return False
    flags, cont = set(item.get("flags") or []), set(item.get("containers") or [])
    inbox = roles.get("inbox", "INBOX")
    return {"read": "seen" in flags, "unread": "seen" not in flags, "star": "flagged" in flags, "unstar": "flagged" not in flags,
            "archive": inbox not in cont, "unarchive": inbox in cont,
            "label_add": bool(target) and target in cont, "label_remove": bool(target) and target not in cont}.get(op, False)


def _dry(ops: List[Dict[str, Any]], writer: Any) -> Dict[str, Any]:
    plan = []
    for o in ops:
        row: Dict[str, Any] = {"op": o["op"], "ids": o["ids"], "target": o["target"]}
        fn = getattr(writer, "plan", None)
        if fn is not None:
            try:
                verb, add, rem = fn(o)
                row["provider"] = {"verb": verb, "add": add, "remove": rem}
            except B.MailError as e:
                row["refused"] = e.code
        plan.append(row)
    return {"dry_run": True, "plan": plan, "undo_id": None, "applied": [], "failed": []}


async def apply(user: str, mailbox: str, writer: Any, be: Any, st: Optional[Any], ops_in: Any, *, undo_of: Optional[str] = None,
                dry_run: bool = False, actor: str = "person") -> Dict[str, Any]:
    gate(user, mailbox, writer)
    ops = validate(ops_in)
    if dry_run:
        return _dry(ops, writer)
    roles = await _roles(be)
    before: Dict[str, List[str]] = {}
    items: Dict[str, Optional[Dict[str, Any]]] = {}
    if st is not None:                                          # where each message was (undo of a `move`) and its state (no-op undo)
        for o in ops:
            for m in o["ids"]:
                if m not in items:
                    items[m] = await asyncio.to_thread(st.get, m)
                before[m] = await asyncio.to_thread(st.containers_of, m)
    led = _ledger.of(st) if st is not None else None
    lrows: List[Tuple[int, str, str]] = []                      # (ledger row, op, mid): the pending row exists BEFORE the provider is asked
    if led is not None:
        flat = [(o, m) for o in ops for m in o["ids"]]
        lids = await asyncio.to_thread(led.begin, [(o["op"], m, o["target"] or "", actor) for o, m in flat])
        lrows = [(i, o["op"], m) for i, (o, m) in zip(lids, flat)]
    try:
        res = await writer.apply([{"op": o["op"], "ids": o["ids"], "target": o["target"]} for o in ops])
    except B.MailError as e:
        if led is not None:
            await asyncio.to_thread(led.settle, [(i, "failed", e.code) for i, _o, _m in lrows])
        if st is not None:
            await asyncio.to_thread(st.audit_actions, [(o["op"], m, o["target"] or "", actor, e.code) for o in ops for m in o["ids"]])
        raise WriteError({"mail.scope_needed": 409, "mail.needs_reauth": 409, "mail.rate_limited": 429}.get(e.code, 502), e.code,
                         "the provider did not accept the change: nothing was changed") from None
    applied = set(res.get("applied") or [])
    by_op = res.get("by_op")
    failed = list(res.get("failed") or [])
    moved = dict(res.get("moved") or {})
    inverse: List[Dict[str, Any]] = []
    audit: List[Tuple[str, str, str, str, str]] = []
    fcode = {f.get("id"): f.get("code", "mail.provider") for f in failed}
    if led is not None:
        done_by_op = [set(by_op[n]) if by_op is not None and n < len(by_op) else applied for n in range(len(ops))]
        out_rows, k = [], 0
        for n, o in enumerate(ops):
            for m in o["ids"]:
                out_rows.append((lrows[k][0], "done", "") if m in done_by_op[n] else (lrows[k][0], "failed", fcode.get(m, "mail.provider")))
                k += 1
        await asyncio.to_thread(led.settle, out_rows)
    for n, o in enumerate(ops):
        ok = [m for m in o["ids"] if m in (set(by_op[n]) if by_op is not None and n < len(by_op) else applied)]
        audit += [(o["op"], m, o["target"] or "", actor, "applied" if m in ok else fcode.get(m, "mail.provider")) for m in o["ids"]]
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
        undo_ids = [m for m in ok if not _already(items.get(m), o["op"], o["target"], roles)]   # already starred: undo must not unstar
        if undo_ids:
            inverse.append({"op": B.INVERSE[o["op"]], "ids": [moved.get(m) or m for m in undo_ids], "target": inv_target})
    undo_id = None
    if st is not None:
        await asyncio.to_thread(st.audit_actions, audit)
        if inverse:
            undo_id = "u" + secrets.token_hex(8)
            await asyncio.to_thread(lambda: (st.meta.execute("INSERT INTO undo(id, ts, ops) VALUES (?,?,?)", (undo_id, int(time.time()), json.dumps(inverse))), st.meta.commit()))
        if applied:
            await asyncio.to_thread(st.set_state, version=str(int(st.get_state("version", "0") or 0) + 1))
            await asyncio.to_thread(st.audit, "actions", len(applied))
    log.info("mail actions: mailbox=%s actor=%s applied=%d failed=%d", mailbox, actor.split(":")[0], len(applied), len(failed))
    return {"undo_id": undo_id, "applied": sorted(applied), "failed": failed}


BULK_MAX = 2000
MASS_DEFAULT = 500


def mass_threshold() -> int:
    """Above this many messages in ONE action (a bulk run, a rule applied to existing mail) the run stops and asks for a second, explicit
    confirmation. `MAIL_CLIENT_MASS_THRESHOLD`: a number, `0` switches the brake off. A mailbox that was emptied by mistake, or a rule
    that is far too wide, looks exactly like «tidy everything»: this is where it is caught."""
    try:
        return max(0, int((_inst.getenv("MAIL_CLIENT_MASS_THRESHOLD") or "").strip() or MASS_DEFAULT))
    except ValueError:
        return MASS_DEFAULT


def brake(count: int, confirm_mass: bool) -> Optional[Dict[str, Any]]:
    """None when the action may go ahead, else what the person is asked to confirm."""
    t = mass_threshold()
    if t and count > t and not confirm_mass:
        return {"count": count, "threshold": t}
    return None


async def bulk(user: str, mailbox: str, writer: Any, be: Any, st: Optional[Any], op: str, ids: Any, target: Optional[str] = None, *,
               confirm: bool = False, confirm_mass: bool = False, actor: str = "person") -> Dict[str, Any]:
    """ONE operation over up to BULK_MAX messages (ERI Mail M5, «bulk organise»), in chunks of MAX_IDS through `apply`, so each chunk
    has its own provider call, audit rows and undo record. The same three conditions as any organise (`gate`): an opt-in that is
    off refuses before anything is counted. Without `confirm` it only says how many messages and chunks it WOULD touch. A
    provider refusal that concerns the whole mailbox stops the run and reports what was already done (with its undo ids)."""
    gate(user, mailbox, writer)
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and _ID.match(i) for i in ids):
        raise WriteError(422, "mail.bad_ids", "give the messages as a list of ids")
    uniq = list(dict.fromkeys(ids))
    if len(uniq) > BULK_MAX:
        raise WriteError(422, "mail.too_many", f"at most {BULK_MAX} messages per bulk action")
    validate([{"op": op, "message_ids": uniq[:1], "target": target}])          # the operation and its target are checked once
    chunks = [uniq[i:i + MAX_IDS] for i in range(0, len(uniq), MAX_IDS)]
    held = brake(len(uniq), confirm_mass)
    if not confirm:
        return {"preview": True, "op": op, "count": len(uniq), "chunks": len(chunks),
                **({"needs_mass_confirm": True, "threshold": held["threshold"]} if held else {})}
    if held:                                                   # over the threshold: nothing is touched until `confirm_mass`
        raise WriteError(409, "mail.mass_confirm", f"this would touch {held['count']} messages: confirm it once more to run it",
                         count=held["count"], threshold=held["threshold"])
    applied: List[str] = []
    failed: List[Dict[str, Any]] = []
    undo_ids: List[str] = []
    stopped = ""
    for ch in chunks:
        try:
            r = await apply(user, mailbox, writer, be, st, [{"op": op, "message_ids": ch, "target": target}], actor=actor)
        except WriteError as e:
            stopped = e.code
            break
        applied += list(r.get("applied") or [])
        failed += list(r.get("failed") or [])
        if r.get("undo_id"):
            undo_ids.append(r["undo_id"])
    out: Dict[str, Any] = {"preview": False, "op": op, "count": len(uniq), "applied": sorted(applied), "failed": failed, "undo_ids": undo_ids}
    if stopped:
        out["stopped"] = stopped
    return out


async def undo(user: str, mailbox: str, writer: Any, be: Any, st: Any, undo_id: str) -> Dict[str, Any]:
    gate(user, mailbox, writer)
    r = await asyncio.to_thread(lambda: st.meta.execute("SELECT * FROM undo WHERE id=?", (undo_id,)).fetchone())
    if r is None or int(time.time()) - int(r["ts"]) > UNDO_TTL_S:
        raise WriteError(404, "mail.undo_missing", "this action can no longer be undone")
    if r["done"]:
        raise WriteError(409, "mail.undo_done", "this action was already undone")
    ops = [{"op": o["op"], "message_ids": o["ids"], "target": o.get("target")} for o in json.loads(r["ops"])]
    out = await apply(user, mailbox, writer, be, st, ops, actor="undo")
    await asyncio.to_thread(lambda: (st.meta.execute("UPDATE undo SET done=1 WHERE id=?", (undo_id,)), st.meta.commit()))
    return out
