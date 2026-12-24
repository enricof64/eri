# SPDX-License-Identifier: MPL-2.0
"""MIME helpers shared by the adapters: headers and snippets from bytes, addresses, thread keys. Pure."""
from __future__ import annotations

import os
import re
from datetime import timezone
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from typing import Dict, List, Optional, Tuple

from .. import backend as B

_RE_PREFIX = re.compile(r"^(?:\s*(?:re|fwd?|tr|r|aw|sv|vs|rv)\s*:\s*)+", re.I)


def addrs(value: str) -> List[str]:
    """`Name <a@b>` strings of an address header (a malformed one yields what could be read, never an error)."""
    out = []
    for name, a in getaddresses([value or ""])[:30]:
        if a:
            out.append(f"{name} <{a}>" if name else a)
    return out


def from_parts(value: str) -> Tuple[str, str]:
    (name, a), = (getaddresses([value or ""])[:1] or [("", "")])
    return name.strip(), a.strip().lower()


def iso_date(value: str) -> str:
    try:
        d = parsedate_to_datetime(value)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    except (TypeError, ValueError, IndexError):
        return ""


def headers_of(raw: bytes) -> Dict[str, str]:
    msg = message_from_bytes(raw, policy=policy.default)
    d: Dict[str, str] = {}
    for k, v in msg.items():
        try:
            d.setdefault(k.lower(), " ".join(str(v).split()))
        except Exception:  # noqa: BLE001 - a malformed header must not stop a list
            d.setdefault(k.lower(), "")
    return d


def norm_subject(s: str) -> str:
    return re.sub(r"\s+", " ", _RE_PREFIX.sub("", s or "")).strip().lower()


def thread_root(message_id: str, in_reply_to: str, references: str, subject: str) -> Tuple[str, str]:
    """The thread key of a provider without one (SPEC §941.2): ("m", the ROOT Message-ID: first of References, else
    In-Reply-To, else the message's own) or, with none of those, ("s", the normalised subject)."""
    ids = re.findall(r"<[^<>\s]{1,200}>", references or "") or re.findall(r"<[^<>\s]{1,200}>", in_reply_to or "")
    root = (ids[0] if ids else (message_id or "")).strip().lower()
    return ("m", root) if root else ("s", norm_subject(subject))


def invites_on() -> bool:
    """M9: keep an inline calendar part as the attachment `invite.ics` (last, so ids do not move). With the switch off, nothing changes."""
    return (os.getenv("MAIL_INVITES_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def body_parts(raw: bytes, *, max_text: int = 2_000_000) -> Tuple[str, Optional[str], List[B.Attachment], Dict[str, Tuple[str, bytes]], Dict[str, str], List[EmailMessage]]:
    """(text, html, attachments, inline images by content-id, headers, the attachment parts in order) of a message.
    Attachment ids are `p<n>`: the position in part order, stable for a given message."""
    msg = message_from_bytes(raw, policy=policy.default)
    text: List[str] = []
    html: List[str] = []
    atts: List[B.Attachment] = []
    parts: List[EmailMessage] = []
    inline: Dict[str, Tuple[str, bytes]] = {}
    inline_cal: List[EmailMessage] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disp = (part.get_content_disposition() or "").lower()
        fname = part.get_filename() or ""
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if ctype in ("text/plain", "text/html") and disp != "attachment" and not fname:
            try:
                body = part.get_content()
            except (LookupError, ValueError):
                body = ""
            (text if ctype == "text/plain" else html).append(str(body)[:max_text])
            continue
        if cid and ctype.startswith("image/") and disp != "attachment":
            payload = part.get_payload(decode=True) or b""
            if payload and len(inline) < 12:
                inline[cid.lower()] = (ctype, payload)
            continue
        if ctype == "text/calendar" and not fname and disp != "attachment":
            if invites_on() and len(inline_cal) < 1:
                inline_cal.append(part)                  # M9: appended AFTER the walk, so no existing attachment id moves
            continue
        if fname or disp == "attachment" or not ctype.startswith("text/"):
            payload = part.get_payload(decode=True) or b""
            atts.append(B.Attachment(id=f"p{len(atts)}", name=(fname or "attachment")[:120], size=len(payload), mime=ctype))
            parts.append(part)
    if inline_cal and not any((a.mime or "").lower() in ("text/calendar", "application/ics") or a.name.lower().endswith(".ics") for a in atts):
        payload = inline_cal[0].get_payload(decode=True) or b""
        atts.append(B.Attachment(id=f"p{len(atts)}", name="invite.ics", size=len(payload), mime="text/calendar"))
        parts.append(inline_cal[0])
    return "\n".join(text).strip(), ("\n".join(html) if html else None), atts, inline, headers_of(raw), parts
