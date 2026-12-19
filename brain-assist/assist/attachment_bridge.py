# SPDX-License-Identifier: MPL-2.0
"""From a file the person attached to the chat to the bytes of a bank statement (SPEC §936).

Statement import (SPEC §919) takes the raw body of an upload from the apps. A chat has no such upload: the person attached a file
to a message, and the model must never re-type it. This module turns a reference the model passes (`#2`, an id prefix, a file name,
or nothing when only one file is attached) into the ORIGINAL bytes, which the caller then hands to the finance service for its
read-only check and stages exactly as an app upload would be (`finance_writes._stage`, 0600, sha256 frozen on the card).

- the attachment is the turn's own: the session's copy first (kept for ten minutes), then the stored copy of THIS conversation
  (`ctx.conversation`, set by the server, never an argument), so a statement attached a few messages ago is still reachable;
- only a person's own session reads files here (the same rule as `attachment_view`): no secretary, no channel token;
- only a statement file: csv, tsv, txt, ofx, qfx, qif (the formats the finance importer reads), at most `finance_writes.MAX_FILE`;
  a picture or a PDF is refused with what to do instead, never guessed at;
- nothing is read for content here, logged or returned to the model: the result is the bytes, a name and a digest.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from . import attachment_files as af
from . import attachments
from .tool_core import ToolContext
from .tools import files as ftools

STATEMENT_EXT = (".csv", ".tsv", ".txt", ".ofx", ".qfx", ".qif")


@dataclass
class Statement:
    data: bytes
    name: str
    sha256: str


def _stored_rows(ctx: ToolContext) -> List[dict]:
    cid = str((ctx.conversation or {}).get("id") or "")
    if not cid or cid.startswith("eph-"):
        return []
    try:
        from .history import service as history
        return history.store().conversation_attachments(cid)
    except Exception:  # noqa: BLE001 - an unreadable history is "no stored copy", not a crash
        return []


def _pick_live(atts: List[Any], want: str) -> Tuple[Optional[Any], str]:
    want = (want or "").strip()
    if not want:
        return (atts[-1], "") if len(atts) == 1 else (None, "several files are attached: say which one (its name or #n)")
    m = re.fullmatch(r"#?(\d{1,2})", want)
    if m and 1 <= int(m.group(1)) <= len(atts) and not re.fullmatch(r"[0-9a-f]{6,}", want):
        return atts[int(m.group(1)) - 1], ""
    hit = [a for a in atts if a.id == want or (len(want) >= 6 and a.id.startswith(want.lower())) or a.name.lower() == want.lower()]
    return (hit[0], "") if len(hit) == 1 else (None, "no attached file matches that reference")


def _statement_ok(name: str, kind: str) -> str:
    low = (name or "").lower()
    if low.endswith(STATEMENT_EXT) or kind == "text":      # a text file whatever its name: the importer says what it cannot read
        return ""
    if kind in ("image", "pdf"):
        return (f"«{attachments.safe_filename(name)[:80]}» is a {kind}, not a statement file. Ask the person for the bank's "
                "CSV, OFX or QIF export of the statement; a PDF or a screenshot cannot be imported here.")
    return f"«{attachments.safe_filename(name)[:80]}» is not a csv, ofx or qif statement file."


def resolve(ctx: ToolContext, ref: str, max_bytes: int) -> Tuple[Optional[Statement], str]:
    """(statement, "") or (None, a sentence for the model that says what to tell the person)."""
    if not ftools.allowed(ctx):
        return None, "Statements can be imported from a person's own chat only."
    live = attachments.current(ctx.session) if ctx.session is not None else []
    data: Optional[bytes] = None
    name = ""
    if live:
        a, why = _pick_live(live, ref)
        if a is None:
            return None, why + "."
        bad = _statement_ok(a.name, a.kind)
        if bad:
            return None, bad
        data, name = a.data, a.name
    else:
        rows = _stored_rows(ctx)
        if not rows:
            return None, "No file is attached to this conversation (or it expired): ask the person to attach the statement again."
        class _R:                                                   # the stored row shaped like a live attachment, for one picker
            def __init__(self, r): self.id, self.name, self.kind = r["id"], r["name"], r.get("kind") or ""
        picked, why = _pick_live([_R(r) for r in rows], ref)
        if picked is None:
            return None, why + "."
        bad = _statement_ok(picked.name, picked.kind)
        if bad:
            return None, bad
        data, name = af.read_bytes(picked.id), picked.name
        if not data:
            return None, "The stored copy of that file is no longer available: ask the person to attach it again."
    if not data:
        return None, "The attached file is empty."
    if len(data) > max_bytes:
        return None, f"The file is {attachments.human_size(len(data))}; the limit for a statement is {attachments.human_size(max_bytes)}."
    return Statement(data, attachments.safe_filename(name), hashlib.sha256(data).hexdigest()), ""
