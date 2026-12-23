# SPDX-License-Identifier: MPL-2.0
"""The two switches of the agents page and Explain (M6). Both are OFF unless the operator sets them: a route behind a switch that is off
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


def snapshot() -> dict:
    return {"agents_page": agents_page(), "explain": explain()}


def require(name: str) -> None:
    if not (agents_page() if name == "agents_page" else explain()):
        raise ApiError(404, "mail.feature_off", "this part of ERI Mail is not switched on on this server")
