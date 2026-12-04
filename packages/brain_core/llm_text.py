# SPDX-License-Identifier: AGPL-3.0-only
"""The answer text of a chat-completion message: one policy for every service.

A thinking model puts its thought in `reasoning_content` (or `reasoning`) and the answer in `content`. The
thought is never the answer: when the token budget runs out inside the thought, `content` is empty and the
caller must treat that as "no answer" (retry, skip, report), not store the thought as if it were one.
Before this helper existed about a dozen call sites each decided differently (some fell back to the
thought, some did not), so the same reply was read differently by ingest, graph and distill.
"""
from __future__ import annotations

from typing import Any


def completion_text(message: Any) -> str:
    """`message["content"]` (or the `.content` attribute) as a string, "" when absent, null or not text.

    Not stripped: callers keep their own `.strip()`. Never reads `reasoning_content` / `reasoning`.
    """
    if message is None:
        return ""
    content = message.get("content") if isinstance(message, dict) else getattr(message, "content", None)
    return content if isinstance(content, str) else ""
