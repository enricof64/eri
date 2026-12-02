# SPDX-License-Identifier: AGPL-3.0-only
"""Request bodies, cursors and router constants of the ticket API."""
from __future__ import annotations

import base64
import re
from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

from pydantic import BaseModel, Field

from brain_core.scopes import assignments as asg
from brain_core.scopes import tickets as tk
from .common import _err


# ── Request bodies ───────────────────────────────────────────────────────────

#: outer bound in characters on free text (the exact byte limits are checked in the handlers)
_BODY_CAP = 4 * tk.MAX_BODY_BYTES

class TicketCreate(BaseModel):
    title: str = Field(max_length=400)
    # SPEC §58: ≤ 64 KiB. The handlers enforce the BYTE limit with a precise error code;
    # this is only the outer bound on what gets parsed (a character is at most 4 bytes)
    body: str = Field(default="", max_length=_BODY_CAP)
    type: str = "task"
    priority: str = "none"
    status: Optional[str] = None
    assignee: Optional[str] = None
    labels: List[str] = Field(default_factory=list, max_length=50)
    parent_id: Optional[str] = None
    due: Optional[date] = None
    estimate: Optional[int] = None
    # SPEC §106.1: goal this ticket serves
    goal_id: Optional[str] = None
    # SPEC §69: «Pubblica su GitHub» — publish to the project's tracker when its
    # export setting is `ask` (ignored for `all` / `none`)
    export: Optional[bool] = None


class TicketPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=400)
    body: Optional[str] = Field(default=None, max_length=_BODY_CAP)
    type: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    assignee: Optional[str] = None
    labels: Optional[List[str]] = Field(default=None, max_length=50)
    parent_id: Optional[str] = None
    due: Optional[date] = None
    estimate: Optional[int] = None
    goal_id: Optional[str] = None
    # SPEC §778.3: extra instructions for the agent (≤ 8 KiB); empty = the description is used
    agent_prompt: Optional[str] = Field(default=None, max_length=4 * 8192)
    version: Optional[int] = None


class GoalCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4 * 4000)   # SPEC §106: ≤ 4000 bytes (handler); outer cap
    target_date: Optional[date] = None
    status: str = "active"


class GoalPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=4 * 4000)
    target_date: Optional[date] = None
    status: Optional[str] = None
    position: Optional[int] = None


class TransitionBody(BaseModel):
    status: str
    version: Optional[int] = None


class CommentBody(BaseModel):
    body: str = Field(max_length=_BODY_CAP)
    # SPEC §85: brain-assist writes ERI's own replies (internal door, `via`
    # eri…): the author is ERI, the rights stay the person's
    as_eri: bool = False


class LinkBody(BaseModel):
    kind: str
    ref: str = Field(min_length=1, max_length=500)
    relation: Optional[str] = None
    meta: Dict[str, Any] = Field(default_factory=dict)


class StatusBody(BaseModel):
    id: str
    name: str
    category: str


class WorkflowBody(BaseModel):
    statuses: List[StatusBody] = Field(max_length=tk.MAX_STATUSES + 1)


class AttachmentBody(BaseModel):
    id: str
    name: str = Field(max_length=400)
    mime: str = Field(default="application/octet-stream", max_length=100)
    size: int = Field(ge=0, le=104857600)
    sha256: str
    comment_id: Optional[str] = None


class HandoffBody(BaseModel):
    to: str = Field(max_length=80)
    mode: str = Field(default="work", max_length=10)
    done_when: Optional[str] = Field(default=None, max_length=asg.MAX_TEXT)
    parent_assignment: Optional[str] = Field(default=None, max_length=40)
    origin: Optional[str] = Field(default=None, max_length=10)


class ReportBody(BaseModel):
    status: str = Field(max_length=12)
    result: Optional[str] = Field(default=None, max_length=8000)
    outcome: Optional[str] = Field(default=None, max_length=500)


class LabelBody(BaseModel):
    color: Optional[str] = None
    new_name: Optional[str] = None


# ── Cursor ───────────────────────────────────────────────────────────────────

def _enc_cursor(t: Mapping[str, Any]) -> str:
    raw = f"{t['updated_at']}|{t['id']}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _dec_cursor(c: str) -> Tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode()
        ts, tid = raw.rsplit("|", 1)
        datetime.fromisoformat(ts)
        if not tk.is_ticket_id(tid):
            raise ValueError
        return ts, tid
    except Exception:  # noqa: BLE001
        raise _err(422, "tickets.bad_cursor", "invalid cursor")


def _version(if_match: Optional[str], body_version: Optional[int]) -> Optional[int]:
    if body_version is not None:
        return int(body_version)
    v = (if_match or "").strip()
    if v.startswith("W/"):
        v = v[2:]
    v = v.strip('"')
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        raise _err(422, "tickets.bad_version", "If-Match: the ticket's version number")


_SECRETISH = ("token", "secret", "password", "authorization", "cookie")


#: SPEC §61: attachments per ticket, ids and digests.
MAX_ATTACHMENTS = 50


_ATT_ID_RE = re.compile(r"\Ata_[0-9A-HJKMNP-TV-Z]{26}\Z")


_SHA_RE = re.compile(r"\A[0-9a-f]{64}\Z")


#: The feed's long-poll (SPEC §59): at most this long, checking this often.
FEED_MAX_WAIT_S = 25.0


FEED_POLL_S = 1.0


#: /v1/me/work: per list and space; «due soon» = within this many days.
WORK_LIST_MAX = 20


DUE_SOON_DAYS = 3


#: `via` of an internal call (who acted for the person): ERI, an ERI agent,
#: an MCP token (Phase 2 PR 7). Recorded in the events, never trusted for rights.
_VIA_RE = re.compile(r"\A(?:eri|eri:[a-z0-9_-]{1,40}|mcp:[A-Za-z0-9._-]{1,60})\Z")


class KnownAttachments(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=1000)


class PurgeBody(BaseModel):
    #: override of TRASH_RETENTION_DAYS (≥ 1: the purge never empties a fresh trash)
    days: Optional[int] = Field(default=None, ge=1, le=3650)
