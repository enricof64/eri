# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/mailboxes/{mailbox}/attachment-text` (SPEC §941.3.7): the person's own switch for the text of attachments in the
search index of ONE mailbox, its visible state, and a bounded run. Person-only like every route of ERI Mail. Off by default and
refused unless the operator set `MAIL_ATTACHMENT_TEXT`. Turning it off deletes everything it kept."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import atext as AT
from . import atext_run as R
from . import service as V
from . import settings as cfg
from .routes_common import _box, _guard, _person, _rate

router = APIRouter()


async def _state(box: V.Box) -> dict:
    st = await asyncio.to_thread(V._open_store, box)
    return await asyncio.to_thread(R.view, st, box)


@router.get("/mailboxes/{mailbox}/attachment-text")
async def att_state(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _guard(_state(await _box(uid, mailbox)))


class AttIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    existing: bool = False                    # also queue the attachments of mail already stored (the runner reads them one by one)


@router.put("/mailboxes/{mailbox}/attachment-text")
async def att_set(mailbox: str, req: AttIn, p: Principal = Depends(require_principal)):
    """Switch attachment text on or off for this mailbox. On needs the operator's switch and a stored (index or full) mailbox; off
    DELETES the text, the word index and the links of this mailbox."""
    uid = _person(p)
    _rate(uid, "attachment_text", 10)
    box = await _box(uid, mailbox)
    if req.enabled:
        if not AT.operator_on():
            raise ApiError(409, "mail.attachment_text_off", "the server's operator has not turned attachment text on")
        st = await asyncio.to_thread(V._open_store, box)
        if st is None:
            raise ApiError(409, "mail.needs_index", "attachment text needs a mailbox kept in the index or full copy mode")
        await _guard(asyncio.to_thread(st.att_enable, backfill=req.existing))
        cfg.put(uid, box.id, attachment_text=True)
        R.kick(box, st)
    else:
        st = await asyncio.to_thread(V._open_store, box)
        if st is not None:
            await _guard(asyncio.to_thread(st.att_disable))
        cfg.put(uid, box.id, attachment_text=False)
    return await _guard(_state(box))


@router.post("/mailboxes/{mailbox}/attachment-text/run")
async def att_run(mailbox: str, p: Principal = Depends(require_principal)):
    """One bounded pass now (a few attachments). The state says what is left."""
    uid = _person(p)
    _rate(uid, "attachment_text", 10)
    box = await _box(uid, mailbox)
    done = await _guard(R.run_pass(box))
    return {"pass": done, "state": await _guard(_state(box))}


@router.post("/mailboxes/{mailbox}/attachment-text/retry")
async def att_retry(mailbox: str, p: Principal = Depends(require_principal)):
    """Queue the attachments that failed again (not the ones skipped for a reason that will not change)."""
    uid = _person(p)
    _rate(uid, "attachment_text", 10)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    n = 0
    if st is not None and st.att_enabled():
        n = await asyncio.to_thread(st.att.requeue, ("failed",))
    return {"requeued": n, "state": await _guard(_state(box))}
