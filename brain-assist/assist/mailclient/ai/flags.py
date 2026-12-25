# SPDX-License-Identifier: MPL-2.0
"""The switches of the agents page, Explain and the live smart inbox (M6). Both are OFF unless the operator sets them: a route behind a switch that is off
answers 404 `mail.feature_off`, and the screens keep their «coming soon» state (they ask `GET /v1/mail/ai/features` first)."""
from __future__ import annotations

import os

from ...errors import ApiError


def _on(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def agents_page() -> bool:
    return _on("MAIL_AI_AGENTS_PAGE")


def explain() -> bool:
    return _on("MAIL_AI_EXPLAIN")


def triage_live() -> bool:
    """The operator's half of the smart inbox: triage verdicts become local labels and priorities. The person's half is the mailbox's own `triage_live` setting."""
    return _on("MAIL_AI_TRIAGE_LIVE")


def replies() -> bool:
    """Smart replies (short suggestions). Reply drafting itself is merged and unchanged."""
    return _on("MAIL_AI_REPLIES")


def snapshot() -> dict:
    return {"agents_page": agents_page(), "explain": explain(), "triage_live": triage_live(), "replies": replies()}


def require(name: str) -> None:
    if not {"agents_page": agents_page, "explain": explain, "triage_live": triage_live, "replies": replies}[name]():
        raise ApiError(404, "mail.feature_off", "this part of ERI Mail is not switched on on this server")
