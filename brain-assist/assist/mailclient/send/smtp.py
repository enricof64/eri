# SPDX-License-Identifier: MPL-2.0
"""SMTP sender: the generic accounts, through the same himalaya path the card always used (credentials stay in the mailbox's own
sealed connector; nothing here reads or stores a password). For a Microsoft account the hook is the account's `env`/config the
CLI is given: the XOAUTH2 token provider is the later M7 slice, it would set that config, not change this class."""
from __future__ import annotations

import copy
from email.message import EmailMessage
from email.utils import getaddresses
from typing import Any, List, Optional

from ... import himalaya
from .base import SendError, SendResult


def split_bcc(msg: EmailMessage) -> "tuple[EmailMessage, List[EmailMessage]]":
    """(the message the visible recipients get, one copy per hidden recipient). The CLI takes the SMTP envelope from To, Cc AND Bcc but
    leaves the Bcc header in the message it transmits, so a Bcc header would be shown to everybody. The main message therefore has no
    Bcc at all; each hidden recipient gets a copy of their own whose To is the empty group («undisclosed-recipients:;», nothing
    for the envelope) and whose only recipient header is their own address."""
    addrs = [a for _n, a in getaddresses(msg.get_all("Bcc") or []) if a]
    main = copy.deepcopy(msg)
    del main["Bcc"]
    copies: List[EmailMessage] = []
    for a in dict.fromkeys(addrs):
        c = copy.deepcopy(main)
        del c["To"], c["Cc"]
        c["To"] = "undisclosed-recipients:;"
        c["Bcc"] = a
        copies.append(c)
    return main, copies


class SmtpSender:
    kind = "smtp"

    async def send(self, acc: himalaya.Account, msg: EmailMessage, *, authority: Any, thread_id: str = "") -> SendResult:
        if acc.source == "microsoft":                 # the CLI has no way into it: `MicrosoftSender` is the only door
            raise SendError("mail.not_enabled", "this mailbox sends through its own sender", outcome="not_sent")
        main, hidden = split_bcc(msg)
        note = ""
        for i, m in enumerate([main] + hidden):
            try:
                await himalaya.send_raw(acc, m, authority=authority)
            except himalaya.SentButNotSaved:
                note = "the copy in the Sent folder was not saved"
            except himalaya.MailError as e:
                # An SMTP error is not proof the message did not leave (a copy failure after delivery looks alike): never retried alone.
                # After the visible message went out, a failed hidden copy must not look like «nothing was sent».
                raise SendError("mail.unknown", (str(e)[:100] if i == 0 else "the message left, but a hidden copy could not be sent: check the Sent folder"),
                                outcome="unknown") from None
        return SendResult(note=note)

    async def find_sent(self, acc: himalaya.Account, message_id: str) -> Optional[bool]:
        return None                                  # the CLI has no search over Sent: «cannot tell» keeps the card in `unknown`
