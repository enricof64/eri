# SPDX-License-Identifier: MPL-2.0
"""The kill switch of ERI Mail sending: `ERI_MAIL_SEND` (same name and values as the Rust outbox, `docs/dev/eri-mail-send-contract.md`).

    off      nothing leaves from ERI Mail, whatever the mailbox: cards cannot be sent or scheduled, a due or retried send is
             held, the Gmail sender refuses, drafts are not synced.
    dry_run  everything runs except the provider call; the card ends `sent` with the result `dry_run`.
    live     real sending.
    unset    the mailboxes that always sent cards (generic IMAP/SMTP through himalaya) keep doing so; a Gmail-API mailbox (new
             in M5) does NOT send: it needs an explicit `live`. Any other value is read as `off` (a typo must not open a door).

Scope of the switch (decided, not accidental): the person-mailbox sends of ERI Mail, i.e. the composer card and a «proposal»
click, plus the Gmail sender and Gmail drafts. NOT covered: the assistant's own mailbox (`mail-autoreply`, SPEC §263, its own
`MAIL_AUTOREPLY_*` switches) and the booking confirmation (SPEC 952.8, one fixed recipient, its own owner choice): they are
other features that happen to share a transport.

Read at every call, never cached: flipping it takes effect inside an undo window, before a due time and between retries.
"""
from __future__ import annotations

import os
from typing import Any

OFF, DRY_RUN, LIVE = "off", "dry_run", "live"


class SendOff(Exception):
    """Sending is switched off (or not yet allowed for this mailbox kind). `code` is the stable error code."""
    code = "mail.send_off"


def raw() -> str:
    return (os.environ.get("ERI_MAIL_SEND") or "").strip().lower()


def mode(acc: Any = None) -> str:
    v = raw()
    if v in (OFF, DRY_RUN, LIVE):
        return v
    if v:                                        # unknown value: closed
        return OFF
    return OFF if (acc is not None and getattr(acc, "source", "") in ("google", "microsoft")) else LIVE


def check(acc: Any = None) -> str:
    """The effective mode, or `SendOff` when it is `off`."""
    m = mode(acc)
    if m == OFF:
        raise SendOff("sending from ERI Mail is switched off (ERI_MAIL_SEND)")
    return m
