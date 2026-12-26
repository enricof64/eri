# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/mail/mailboxes/{mailbox}/messages/{mid}/signals` (ERI Mail M9 slice 6): the deterministic phishing signals of one message
(`signals.py`). Person-only like every mail route, rate limited, off (404 `mail.signals_disabled`) unless `MAIL_SIGNALS_ENABLED`.
Read only: it changes nothing and the answer holds facts (a host, a name), never mail text."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as V, signals as G
from .routes_common import _box, _check_ref, _guard, _person, _rate

router = APIRouter()


def enabled() -> bool:
    return (os.getenv("MAIL_SIGNALS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


@router.get("/mailboxes/{mailbox}/messages/{mid}/signals")
async def message_signals(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    if not enabled():
        raise ApiError(404, "mail.signals_disabled", "the safety signals are not enabled on this server")
    _rate(uid, "signals", 240)
    box = await _box(uid, mailbox)
    m = await _guard(V._message(box, _check_ref(mid)))
    e = m.envelope
    found = G.analyze(from_name=e.from_name, from_addr=e.from_addr, headers=m.headers or {}, text=m.text or "", html=m.html, attachments=m.attachments)
    return {"signals": found}
