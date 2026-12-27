# SPDX-License-Identifier: MPL-2.0
"""The collectors: read a channel, return day counts. **Read only**: nothing is marked read, replied to or written to a channel,
and no text leaves this module (an item is `{person_id | email, day, n_in, n_out}`)."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..errors import ApiError
from . import rules

log = logging.getLogger(__name__)
MAX_MAIL = 20000           # messages looked at per mailbox and run
MAX_PAGES = 6              # pages of 100 events per room and run
PAGE = 100


async def mail_items(uid: str, window_days: int, texts: Optional[Dict[Tuple[str, str], list]] = None) -> List[Dict[str, Any]]:
    """Day counts per address from the person's own mail stores (only messages the triage calls `people`). With `texts` (the person
    turned summaries on) the subject and the preview of each message are also kept IN MEMORY for the model, by (`e:<address>`, day)."""
    from ..mailclient import service
    since = (datetime.now(timezone.utc) - timedelta(days=window_days)).strftime("%Y-%m-%d")
    rows: List[Dict[str, Any]] = []
    own: List[str] = []
    for box in await service.boxes_of(uid):
        if not rules.box_allowed(box):
            continue                # a work or shared mailbox, the agent's own, an imported archive: never feeds the CRM
        try:
            st = service.store_for(box)
            ids = (await asyncio.to_thread(st.all_ids, since))[:MAX_MAIL]
            own += [a for a in [box.address] + ([box.acc.twin.email] if box.acc.twin is not None else []) if a]
            for mid in ids:
                r = await asyncio.to_thread(st.get, mid)
                if r:
                    rows.append(r)
        except Exception as e:  # noqa: BLE001 - one unreadable mailbox must not stop the others; the code only, never the text
            log.warning("people-ingest: a mailbox could not be read (%s)", type(e).__name__)
    return rules.mail_counts(rows, own, texts)


async def messaging_items(uid: str, window_days: int, texts: Optional[Dict[Tuple[str, str], list]] = None) -> List[Dict[str, Any]]:
    """Day counts per contact from the bridged 1:1 rooms the Matrix sync already maps to a contact EXACTLY (a room with no match, a
    group, a newsletter or an excluded contact is skipped). With `texts` (summaries on) the text of each message is also kept IN
    MEMORY for the model, by (`p<contact id>`, day); a picture or a file is only noted as such."""
    from ..matrix import client as mx
    from ..matrix import monica_sync as ms
    if not mx.configured() or not ms.owner_mxid():
        return []
    owner = ms.owner_mxid()
    c = mx.MatrixClient()
    self_mxid = await c.whoami()
    rooms = await c.joined_rooms()
    sem = asyncio.Semaphore(4)

    async def state(r: str):
        async with sem:
            try:
                return r, await c.room_state(r)
            except ApiError:
                return r, None

    states = dict(await asyncio.gather(*(state(r) for r in rooms)))
    keys = ms.own_login_keys_union(list(states.values()))
    cutoff_ms = (time.time() - window_days * 86400) * 1000
    acc: Dict[Tuple[int, str], List[int]] = {}

    async def room(r: str) -> None:
        st = states.get(r)
        if st is None:
            return
        async with sem:
            try:
                m = await ms.eligible_contact(r, st, self_mxid, [uid], owner_mxid_=owner, own_login_keys=keys)
                if m is None or m[0] != uid or m[1] is None:
                    return
                pid = int(m[1])
                humans = ms.human_members(st, self_mxid)
                token = None
                for _ in range(MAX_PAGES):
                    page = await c.room_messages(r, from_token=token, direction="b", limit=PAGE)
                    chunk = page.get("chunk") or []
                    for ev in chunk:
                        ts = ev.get("origin_server_ts")
                        if ev.get("type") != "m.room.message" or ts is None or str(ev.get("sender")) not in humans:
                            continue
                        if ((ev.get("content") or {}).get("m.relates_to") or {}).get("rel_type") == "m.replace":
                            continue            # an edit is not a message
                        if float(ts) < cutoff_ms:
                            return
                        mine = ms.is_own_sender(str(ev["sender"]), st, owner, keys)
                        day = rules.day_of_ts(float(ts), ms=True)
                        acc.setdefault((pid, day), [0, 0])[1 if mine else 0] += 1
                        if texts is not None:
                            cont = ev.get("content") or {}
                            body = cont.get("body") if cont.get("msgtype") in ("m.text", "m.notice", "m.emote") else "[attachment]"
                            rules.add_text(texts, f"p{pid}", day, float(ts) / 1000, "out" if mine else "in", str(body or ""))
                    token = page.get("end")
                    if not token or len(chunk) < PAGE:
                        return
            except (ApiError, ValueError) as e:
                log.warning("people-ingest: a room could not be read (%s)", getattr(e, "code", type(e).__name__))

    await asyncio.gather(*(room(r) for r in rooms))
    return [{"person_id": p, "day": d, "n_in": v[0], "n_out": v[1]} for (p, d), v in sorted(acc.items())]
