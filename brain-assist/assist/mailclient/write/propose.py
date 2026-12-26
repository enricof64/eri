# SPDX-License-Identifier: MPL-2.0
"""Agents PROPOSE mailbox changes; only a person's approval carries them out (SPEC §941.7, §941.2.4).

No agent tool reaches `actions.apply`. `propose` freezes a list of operations (message ids, never content) into an approval card for
the mailbox's owner; if they approve, the executor below re-checks the three conditions of `actions.gate` AT THAT MOMENT (the operator
may have switched writes off, or the person the mailbox opt-in, since the proposal) and applies the frozen operations as the owner.
Applying twice is impossible: the audit row of the first run carries the approval id and a second run finds it and does nothing.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from ... import approvals
from .. import service as V
from . import actions as W

log = logging.getLogger("brain-assist.mailclient.write.propose")
KIND = "mail_organise"
MAX_PROPOSED_IDS = 50


def _principal(person: str):
    from ...auth import Principal
    return Principal(user_id=person, scopes=(person,), token_name="mail-organise", declared_scope=person, display_name=person.capitalize())


def _summary(ops: List[Dict[str, Any]]) -> str:
    return "; ".join(f"{o['op']} ×{len(o['ids'])}" for o in ops)[:200]


async def propose(person: str, mailbox: str, ops_in: Any, *, agent: str = "", channel: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ask `person` to approve these operations. Nothing is changed here. Returns the approvals result (`status` ...) or
    `{"status": "refused", "code": ...}` when the changes could not be carried out anyway (writes off): the person is not asked in vain."""
    box = await V.box_of(person, mailbox)
    if box is None:
        return {"status": "refused", "code": "mail.mailbox"}
    try:
        W.gate(person, mailbox, V.writer_for(box))
        ops = W.validate(ops_in)
    except W.WriteError as e:
        return {"status": "refused", "code": e.code}
    if sum(len(o["ids"]) for o in ops) > MAX_PROPOSED_IDS:
        return {"status": "refused", "code": "mail.too_many"}
    payload = {"user": person, "mailbox": mailbox, "agent": agent[:60],
               "ops": [{"op": o["op"], "message_ids": o["ids"], "target": o["target"]} for o in ops]}
    what = _summary(ops)
    return await approvals.create_custom(
        _principal(person), channel or {"channel": "mail", "client": "mail", "agent": agent[:60]}, None, KIND, "mail_organise",
        f"{mailbox}:{what}"[:120], f"Organise mail: {what}", payload, "ERI Mail: organise messages",
        f"{agent or 'An agent'} proposes to change messages in one of your mailboxes ({what}). Nothing was changed: it happens only if you approve.",
        "mail-organise", params={"mailbox": mailbox, "ops": [{"op": o["op"], "count": len(o["ids"])} for o in ops]})


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    label = str(row.get("label") or "mail changes")
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return False, f"Not done: {label}", "the request is unreadable"
    person, mailbox = str(pl.get("user") or ""), str(pl.get("mailbox") or "")
    if not person or person != str(row.get("owner")):
        return False, f"Not done: {label}", "the request does not belong to this person"
    box = await V.box_of(person, mailbox)
    if box is None:
        return False, f"Not done: {label}", "the mailbox is not available"
    actor = f"approval:{row['id']}"[:60]
    st = await asyncio.to_thread(V._open_store, box)
    if st is not None and await asyncio.to_thread(st.audit_has_actor, actor):
        return True, f"Already done: {label}", "this approval was already carried out; nothing was repeated"
    try:
        out = await W.apply(person, mailbox, V.writer_for(box), V.backend_for(box), st, pl.get("ops"), actor=actor)
    except W.WriteError as e:
        return False, f"Not done: {label}", f"refused: {e.code}"
    V._CACHE.clear()
    n, bad = len(out["applied"]), len(out["failed"])
    return bad == 0 and n > 0, (f"Done: {label}" if not bad else f"Partly done: {label}"), f"{n} changed, {bad} not changed"


approvals.register_executor(KIND, execute_approved)
