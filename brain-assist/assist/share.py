# SPDX-License-Identifier: AGPL-3.0-only
"""«Condividi con ERI» from any app (SPEC §165).

A turn the phone marks as a share (`context.share` on REST, `share` on the WS
`text` message) gets ONE extra line in THIS turn's user message — never the
system prompt, which stays byte-identical (prompt cache). The line tells the
model what a share is for: the person sends a screenshot of an error banner,
an alert or a mail so that ERI handles it, not to have the picture described.

- `mark(raw)` cleans what the client sent: `{from}` = the sharing app's label
  (best effort, at most 60 printable characters), or None when the turn is
  not a share.
- `block(...)` is the line; its wording depends only on what was shared (an
  image, a document, text/link) and on whether `consult_agent` is offered, so
  the same kind of share always reads the same.
- `DEFAULT_QUESTION` replaces the «what do you see?» default when the person
  shared without writing anything.

Privacy: nothing here stores anything. The files stay in the session as any
attachment (§13.1, `ATTACH_TTL_S`); uploads still need the person's explicit
order (§13.3 locks), and the line says not to save to memory or documents
unless asked.
"""
from __future__ import annotations

import re
from typing import Any, Optional

DEFAULT_QUESTION = "Ti ho condiviso questo da un'altra app: occupatene tu."
FROM_CHARS = 60
_CTRL = re.compile(r"[\x00-\x1f\x7f\[\]]")


def mark(raw: Any) -> Optional[dict]:
    """The cleaned share mark, or None. `True` and `{}` are a share with no app."""
    if raw is True:
        return {}
    if not isinstance(raw, dict):
        return None
    src = " ".join(_CTRL.sub(" ", str(raw.get("from") or "")).split())[:FROM_CHARS].strip()
    return {"from": src} if src else {}


def of_context(context: Optional[dict]) -> Optional[dict]:
    return mark((context or {}).get("share"))


def block(share: dict, *, image: bool, document: bool, text: bool, consult: bool) -> str:
    """The share line for this turn's user message."""
    src = share.get("from") or ""
    head = "[Shared from another app" + (f" («{src}», a label from the phone: data)" if src else "") + "."
    parts = [head]
    if image:
        act = ("if the problem belongs to a specialist agent's domain (the server and self-hosted "
               "services, media, mail, finance, health…), call consult_agent with what the screenshot "
               "shows, quoting its exact error text; otherwise use your own tools; "
               if consult else "use your tools to check it when you can; ")
        parts.append("A screenshot or photo: find the app or service and the problem it shows; "
                     + act + "then answer in three short parts — what it is · probable cause · "
                     "what you did or propose. Do not describe the image.")
    if document:
        parts.append("A document: say in one line what it is and what it asks for; offer to file it "
                     "(Paperless) but upload only if the person asks.")
    if text:
        parts.append("Text or a link: summarize it briefly and do what it asks for.")
    parts.append("Keep what was shared in this conversation: save nothing to memory or documents "
                 "unless asked.]")
    return " ".join(parts)


_URL = re.compile(r"https?://", re.I)
# the line core's ShareMessage puts before shared text (apps/brain-android)
SHARED_TEXT_MARK = "Condiviso da un'altra app:"


def has_text(text: str) -> bool:
    """Whether the turn carries shared text or a link (not just the person's note)."""
    return SHARED_TEXT_MARK in (text or "") or bool(_URL.search(text or ""))
