# SPDX-License-Identifier: MPL-2.0
"""The chat and voice layer of the kill switch (SPEC §999.7): «smetti di archiviare» / «stop filing».

A KILL SWITCH must not depend on a model choosing to call a tool, so this is code at the start of the turn, not a tool: when the person's message IS the
stop phrase (`session_routes.is_stop_phrase`) the turn answers with ONE line («Do you want me to stop filing? What I already filed stays where it is.»)
and a Yes/No (`confirm`), no model runs. The person's NEXT message decides: a yes turns the filer off (`session_routes.stop_now`, the same function as
`POST /v1/filing/stop`), anything else forgets the question and goes on as a normal turn. Nothing is undone.

Only for a person's own session (never a shared account or a channel profile of someone else), only while `FILING_MODE` is not `off` and the person has
the filer on: otherwise the phrase is an ordinary message. The pending question lives in memory for `ASK_TTL_S`, per user and session, like the other
one-yes confirmations.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from .. import mail_rules
from ..errors import ApiError
from ..server_texts import t
from . import session_routes as SR, store as S

ASK_TTL_S = 300.0
PENDING: Dict[Tuple[str, str], Tuple[float, str]] = {}
_NO = frozenset({"no", "non", "non ancora", "annulla", "lascia stare", "nope", "cancel", "non", "non voglio"})  # i18n:allow words a person types to refuse, matched on the incoming message


@dataclass
class Reply:
    text: str
    confirm: Optional[Dict[str, Any]] = None


def _own(p: Any, channel: Optional[Dict[str, Any]]) -> bool:
    uid = getattr(p, "user_id", "") or ""
    if not uid or uid in ("family", "secretary"):
        return False
    return ((channel or {}).get("role") in (None, "", "owner", "partner"))


def _purge(now: float) -> None:
    for k in [k for k, (ts, _i) in PENDING.items() if now - ts > ASK_TTL_S]:
        PENDING.pop(k, None)


def _active(who: str) -> bool:
    if S.mode() == "off":
        return False
    try:
        return bool(S.settings_of(who)["enabled"])
    except ApiError:
        return False


async def handle(p: Any, sess: Any, text: str, *, lang: str = "en", channel: Optional[Dict[str, Any]] = None, now: Optional[float] = None) -> Optional[Reply]:
    """A `Reply` when this turn is the stop question or its answer, else None (the turn goes on as usual)."""
    who = getattr(p, "user_id", "") or ""
    key = (who, getattr(sess, "id", ""))
    t0 = float(now if now is not None else time.time())
    _purge(t0)
    if key in PENDING:
        _ts, ident = PENDING.pop(key)
        if mail_rules.is_confirmation(text) and _own(p, channel) and _active(who):
            await SR.stop_now(who)
            return Reply(t("filing_stop_done", lang))
        if " ".join((text or "").casefold().split()).strip(" .!?") in _NO:
            return Reply(t("filing_stop_kept", lang))
        return None                                                         # not an answer: the question is forgotten, the message is an ordinary one
    if not SR.is_stop_phrase(text) or not _own(p, channel) or not _active(who):
        return None
    ident = uuid.uuid4().hex[:8]
    PENDING[key] = (t0, ident)
    q = t("filing_stop_ask", lang)
    return Reply(q, {"id": ident, "tool": "filing_stop", "text": q})
