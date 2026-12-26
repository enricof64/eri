# SPDX-License-Identifier: MPL-2.0
"""Which sender serves a mailbox, and whether a Gmail-API mailbox may send at all."""
from __future__ import annotations

from typing import Any, Optional

from ... import himalaya
from .. import settings as cfg
from ..write import actions as W
from .gmail import GmailSender
from .base import SendError
from .gmail_drafts import GmailDrafts
from .microsoft import MicrosoftSender
from .smtp import SmtpSender

sender_factory = None             # tests: `lambda person, acc: Sender`
drafts_factory = None             # tests: `lambda person, acc: drafts client`


def gmail_send_allowed(person: str, acc: himalaya.Account) -> bool:
    """A Gmail-API mailbox sends only when the operator released writes AND the person switched SENDING on for this mailbox (the
    «organise» switch does not count). Google's own grant is checked by the token call: if it is missing the send answers
    `mail.scope_needed` and nothing leaves."""
    return bool(acc.source == "google" and W.operator_released() and cfg.get(person, acc.name)["send_enabled"])


def microsoft_send_allowed(person: str, acc: himalaya.Account) -> bool:
    """A Microsoft mailbox sends only when the operator released writes, the person switched SENDING on for this mailbox, AND
    Microsoft's grant for the account holds the send permission (the registry says so per account: `can`). Anything less and the
    mailbox is read only, as in the read slice."""
    if acc.source != "microsoft" or not W.operator_released() or not cfg.get(person, acc.name)["send_enabled"]:
        return False
    from ... import mailboxes
    return "send" in mailboxes.microsoft_can(person, acc.ref)


def may_send_from(person: str, acc: himalaya.Account) -> bool:
    """Whether the ERI Mail client may offer sending from this mailbox: Gmail-API and Microsoft each need the release, the person's
    switch and the provider's own grant; anything else is as before."""
    if acc.source == "microsoft":
        return microsoft_send_allowed(person, acc)
    return acc.source != "google" or gmail_send_allowed(person, acc)


def sender_for(person: str, acc: himalaya.Account) -> Any:
    if sender_factory is not None:
        return sender_factory(person, acc)
    if acc.source == "google":
        return GmailSender(person, acc.ref)
    if acc.source == "microsoft":
        return MicrosoftSender(person, acc.ref)
    return SmtpSender()


def drafts_for(person: str, acc: himalaya.Account) -> Any:
    if drafts_factory is not None:
        return drafts_factory(person, acc)
    if acc.source == "microsoft":                        # no provider-side drafts for Microsoft yet: nothing is ever stored there
        raise SendError("mail.not_enabled", "Drafts on Microsoft are not available yet")
    return GmailDrafts(person, acc.ref)
