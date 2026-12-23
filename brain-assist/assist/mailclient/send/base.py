# SPDX-License-Identifier: MPL-2.0
"""The provider-agnostic sending contract.

A `Sender` takes a finished RFC 5322 message and the person's proof (`himalaya.SendAuthority`) and hands the message to ONE
provider. It never decides WHETHER to send (the card, its undo window, the caps and the policy do), only HOW, and it tells
the caller the one thing the caller needs to stay safe: did the message leave or not.

`SendError.outcome`:
  * `not_sent`: the provider refused before accepting anything (auth, scope, quota, a malformed request, a connection that never
    opened). Nothing left. `retryable` says whether the same message may be offered again later.
  * `unknown`: the provider may have accepted it (a 5xx after the body went out, a timeout while reading the answer). NEVER
    retried blindly: the caller first asks `find_sent` and only a clean `False` allows another attempt.
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Optional, Protocol

from ... import himalaya


class SendError(Exception):
    def __init__(self, code: str, message: str, *, outcome: str = "not_sent", retryable: bool = False, retry_after: float = 0.0):
        super().__init__(message)
        self.code, self.outcome, self.retryable, self.retry_after = code, outcome, retryable, retry_after


@dataclass(frozen=True)
class SendResult:
    provider_id: str = ""          # Gmail's message id; empty for SMTP
    thread_id: str = ""
    note: str = ""                 # e.g. «the copy in Sent was not saved» (delivered all the same)


class Sender(Protocol):
    kind: str

    async def send(self, acc: himalaya.Account, msg: EmailMessage, *, authority: Any, thread_id: str = "") -> SendResult: ...

    async def find_sent(self, acc: himalaya.Account, message_id: str) -> Optional[bool]:
        """True: the message with this Message-ID is in the sent mail. False: it is not. None: this sender cannot tell."""
        ...


def message_id_for(acc: himalaya.Account, card_id: str, attempt: int) -> str:
    """A Message-ID that is the SAME for the same card and attempt (a retry of one attempt carries the same id, so the provider
    or `find_sent` can recognise it) and different for the next attempt. Opaque: no address, no subject."""
    dom = (acc.email.rsplit("@", 1)[-1] if "@" in (acc.email or "") else "") or "localhost"
    h = hmac.new(b"eri-mail-msgid", f"{card_id}:{attempt}".encode(), hashlib.sha256).hexdigest()[:28]
    return f"<eri.{h}@{dom}>"
