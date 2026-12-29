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


def extract() -> bool:
    """Extraction proposals (dates, tasks, commitments). Every one is accepted by the person before anything is created elsewhere."""
    return _on("MAIL_AI_EXTRACT")


def semantic() -> bool:
    """The opt-in semantic index (also needs the mailbox's own `semantic_index`)."""
    return _on("MAIL_AI_SEMANTIC")


def ask() -> bool:
    """Questions about a conversation (`.../ai/ask`, read-only). `MAIL_AI_ASK` decides when set; when unset it follows `MAIL_AI_REPLIES`."""
    if os.getenv("MAIL_AI_ASK", "").strip():
        return _on("MAIL_AI_ASK")
    return replies()


def translate() -> bool:
    """Translate one message (`.../messages/{id}/ai/translate`, read-only). `MAIL_AI_TRANSLATE` decides when set; when unset it follows `MAIL_AI_REPLIES`."""
    if os.getenv("MAIL_AI_TRANSLATE", "").strip():
        return _on("MAIL_AI_TRANSLATE")
    return replies()


def finance_order() -> bool:
    """«Send to the Finance agent»: an order mail becomes ONE approval card for the native portfolio (`.../messages/{id}/ai/finance-order`)."""
    return _on("MAIL_AI_FINANCE_ORDER")


def snapshot() -> dict:
    return {"agents_page": agents_page(), "explain": explain(), "triage_live": triage_live(), "replies": replies(), "extract": extract(), "semantic": semantic(),
            "ask": ask(), "translate": translate(), "finance_order": finance_order()}


def require(name: str) -> None:
    if not {"agents_page": agents_page, "explain": explain, "triage_live": triage_live, "replies": replies, "extract": extract, "semantic": semantic, "ask": ask, "translate": translate, "finance_order": finance_order}[name]():
        raise ApiError(404, "mail.feature_off", "this part of ERI Mail is not switched on on this server")
