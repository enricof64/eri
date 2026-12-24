# SPDX-License-Identifier: MPL-2.0
"""Which sender serves a mailbox, and whether a Gmail-API mailbox may send at all."""
from __future__ import annotations

from typing import Any, Optional

from ... import himalaya
from .. import settings as cfg
from ..write import actions as W
from .gmail import GmailSender
from .gmail_drafts import GmailDrafts
from .smtp import SmtpSender

sender_factory = None             # tests: `lambda person, acc: Sender`
drafts_factory = None             # tests: `lambda person, acc: drafts client`


def gmail_send_allowed(person: str, acc: himalaya.Account) -> bool:
    """A Gmail-API mailbox sends only when the operator released writes AND the person switched SENDING on for this mailbox (the
    «organise» switch does not count). Google's own grant is checked by the token call: if it is missing the send answers
    `mail.scope_needed` and nothing leaves."""
    return bool(acc.source == "google" and W.operator_released() and cfg.get(person, acc.name)["send_enabled"])


def may_send_from(person: str, acc: himalaya.Account) -> bool:
    """Whether the ERI Mail client may offer sending from this mailbox: Gmail-API needs the release and the switch, Microsoft
    sends in a later slice of M7 (never offered before), anything else is as before."""
    if acc.source == "microsoft":
        return False
    return acc.source != "google" or gmail_send_allowed(person, acc)


def sender_for(person: str, acc: himalaya.Account) -> Any:
    if sender_factory is not None:
        return sender_factory(person, acc)
    if acc.source == "google":
        return GmailSender(person, acc.ref)
    return SmtpSender()


def drafts_for(person: str, acc: himalaya.Account) -> Any:
    if drafts_factory is not None:
        return drafts_factory(person, acc)
    return GmailDrafts(person, acc.ref)
