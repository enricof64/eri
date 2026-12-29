# SPDX-License-Identifier: MPL-2.0
"""Which app owns a notification (SPEC §769).

One table, read top to bottom, replaces the old guess from the deep link
(`notify.target_app` before §769). The question it answers: *which app on the
person's devices shows this event?* One event, one app: the owner.

Resolution order (first hit wins):

1. an **explicit** `app` (the caller knows: `notify(..., app=)` or `payload["app"]`);
2. **category** `approval`: always ERI Chat (§769; override `NOTIFY_APPROVALS_APP`).
   The approval flow still checks that a Chat device can really approve and
   falls back to Second Brain when none can (`approvals_pkg.delivery._approver_app`);
3. the **source** table `OWNER_BY_SOURCE` (exact name, else `<prefix>:*`);
   a row can say `LINK`: «the app where the content lives», read from the deep
   link (the briefing and the newsletter are chats, so they go to Chat; with no
   conversation to open they stay in Second Brain);
4. the **fallback** for a source with no row: the same link rule, then Second
   Brain. This is the old behaviour; it is counted (`notify.STATS["owner"]`) and
   a test forces every source in the code to have a row, so the fallback is for
   senders that do not exist yet, not for today's.

`NOTIFY_OWNERSHIP=legacy` skips 2 and 3 and restores the pre-§769 guess
(rollback without a deploy of code).
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

DEFAULT_APP = "brain"
LINK = "link"          # the owner is the app where the linked content lives

# source -> app (`name:*` matches `name:anything`). Brain rows are listed on
# purpose: the coverage test (tests/test_notify_owner.py) fails on a source that
# is in no row, so a new sender has to decide.
OWNER_BY_SOURCE: Dict[str, str] = {
    # ERI Chat: conversations, ERI Code, what ERI answers or reminds in a chat
    "chat_turn": "chat", "eri-code": "chat", "code": "chat", "follow_up": "chat",
    "timer": "chat", "chat_feedback": "chat", "self_review": "chat", "code_task": "chat",
    # SPEC §854.11: a crew run waits for the person (human gate), through its lead
    "crew": "chat",
    # SPEC §805: invitation, answer and new message of a shared chat folder
    "shared_folder:invite": "chat", "shared_folder:answer": "chat", "shared_folder:message": "chat",
    # approvals: their category already says Chat; listed so the sources have a row too
    "mcp": "chat", "azione_server": "chat", "approval_deferred": "chat",
    # the content is a chat when there is one, otherwise it is the text itself
    "job:briefing": LINK, "job:news": LINK, "delegate_task": LINK, "schedule": LINK,
    # ERI Note / ERI Task
    "note-reminder": "notes", "tasks:shared": "tasks",
    # Second Brain: everything about the person's day and the house
    "job:compleanni": "brain", "needs_you": "brain", "checkin": "tasks", "checkins": "tasks", "urgent_call": "chat", "assistant_call": "brain",
    "calls": "phone", "location": "brain", "secretary": "brain", "mail": "brain",
    "tickets": "brain", "work-budget": "brain", "paperless_upload": "brain",
    "ops_devices": "brain", "booking:*": "brain", "wa-bridge": "brain", "internal:notify": "brain",
    "server": "brain", "mcp:*": "brain", "agent:*": "brain", "mail-autoreply": "brain",
    "proactive:*": "brain", "people:*": "brain", "digest:*": "brain", "push:*": "brain", "job:*": "brain", "apns:test": "brain",
}

APPS = ("brain", "chat", "notes", "tasks", "mail", "phone", "finance")


# Apps that own their notifications: when one has no usable registration its alert is NOT shown in ERI Brain instead
# (docs/dev/notifications-per-app.md). ERI Chat is NOT in the default list on purpose: it also carries the briefing, the news and the
# approvals, and a person who has not enabled push in ERI Chat would lose them; switch it on with NOTIFY_NO_FALLBACK_APPS=mail,tasks,chat.
NO_FALLBACK_DEFAULT = "mail,tasks"


def no_fallback(app: Optional[str]) -> bool:
    raw = os.getenv("NOTIFY_NO_FALLBACK_APPS")
    apps = {a.strip().lower() for a in (NO_FALLBACK_DEFAULT if raw is None else raw).split(",") if a.strip()}
    return bool(app) and str(app).strip().lower() in apps and not legacy()


def legacy() -> bool:
    return os.getenv("NOTIFY_OWNERSHIP", "").strip().lower() == "legacy"


def approvals_app() -> str:
    """The app that owns approval requests and their outcome (default ERI Chat)."""
    if legacy():
        return "brain"
    v = os.getenv("NOTIFY_APPROVALS_APP", "chat").strip().lower()
    return v if v in APPS else "chat"


def by_link(link: str) -> str:
    """The app where the content of a `brain://` link lives (also the old guess)."""
    if link.startswith(("brain://chat/", "brain://code/")):
        return "chat"
    if link.startswith("brain://notes"):
        return "notes"
    if link.startswith("brain://tasks"):
        return "tasks"
    return DEFAULT_APP


def source_row(source: Optional[str]) -> Optional[str]:
    s = (source or "").strip()
    if not s:
        return None
    if s in OWNER_BY_SOURCE:
        return OWNER_BY_SOURCE[s]
    head = s.split(":")[0]
    return OWNER_BY_SOURCE.get(f"{head}:*") or OWNER_BY_SOURCE.get(head)


def resolve(payload: Dict[str, Any], source: Optional[str], category: Optional[str],
            explicit: Optional[str] = None) -> tuple[str, str]:
    """(app, how): how is `explicit`, `category`, `source`, `link` or `default`."""
    app = explicit or payload.get("app")
    if app:
        return str(app).strip().lower(), "explicit"
    link = str(payload.get("deep_link") or "")
    if legacy():
        # before §769: a chat/code link or a chat source -> Chat, notes/tasks by link
        if (source or "").split(":")[0] in ("chat_turn", "eri-code"):
            return "chat", "link"
        got = by_link(link)
        return got, "link" if got != DEFAULT_APP else "default"
    cat = category or payload.get("category")
    if cat == "approval":
        return approvals_app(), "category"
    row = source_row(source)
    if row and row != LINK:
        return row, "source"
    got = by_link(link)
    if row == LINK:
        return got, "link"
    return got, "link" if got != DEFAULT_APP else "default"
