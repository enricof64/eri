# SPDX-License-Identifier: MPL-2.0
"""SMTP sender: the generic accounts, through the same himalaya path the card always used (credentials stay in the mailbox's own
sealed connector; nothing here reads or stores a password). For a Microsoft account the hook is the account's `env`/config the
CLI is given: the XOAUTH2 token provider is the later M7 slice, it would set that config, not change this class."""
from __future__ import annotations

from email.message import EmailMessage
from typing import Any, Optional

from ... import himalaya
from .base import SendError, SendResult


class SmtpSender:
    kind = "smtp"

    async def send(self, acc: himalaya.Account, msg: EmailMessage, *, authority: Any, thread_id: str = "") -> SendResult:
        if acc.source == "microsoft":                 # the CLI has no way into it: its own sender is the next slice, never this one
            raise SendError("mail.not_enabled", "sending from a Microsoft mailbox is not available yet", outcome="not_sent")
        try:
            await himalaya.send_raw(acc, msg, authority=authority)
        except himalaya.SentButNotSaved:
            return SendResult(note="the copy in the Sent folder was not saved")
        except himalaya.MailError as e:
            # An SMTP error is not proof the message did not leave (a copy failure after delivery looks alike): never retried alone.
            raise SendError("mail.unknown", str(e)[:100], outcome="unknown") from None
        return SendResult()

    async def find_sent(self, acc: himalaya.Account, message_id: str) -> Optional[bool]:
        return None                                  # the CLI has no search over Sent: «cannot tell» keeps the card in `unknown`
