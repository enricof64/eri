# SPDX-License-Identifier: MPL-2.0
"""Outlook.com / Microsoft 365 sender (M7): SMTP submission with XOAUTH2 to `smtp.office365.com:587`, nothing else.

* **The host is pinned** in code (never a row, never a setting): the bearer token must not be sendable anywhere else. STARTTLS with
  a verified context comes before the login; there is no plaintext option.
* **The proof comes first.** `himalaya.authority_valid` is checked HERE, before a token is asked for: the himalaya CLI cannot reach
  this mailbox, so without this check the sender would be a door with no lock (same rule as the Gmail sender).
* **The token** is minted per call by eri-brain-api with `use="send"` (narrowed to `SMTP.Send`), only when the operator enabled
  Microsoft mail and the person granted that permission; this process never holds a refresh token.
* **Did it leave?** A refusal before the body went out is `not_sent`; a connection that breaks after the body, or a timeout waiting
  for the answer, is `unknown` and is never retried blindly. `find_sent` answers `None` (cannot tell): SMTP has no search, and
  whether Exchange files a copy in Sent Items for a submission like this is NOT verified here.
"""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Callable, Optional

from ... import himalaya, microsoft_mail_token as T
from .. import backend as B
from . import switch
from .base import SendError, SendResult

HOST, PORT = "smtp.office365.com", 587
MAX_RAW = 25 * 1024 * 1024
_BAD = set("\x00\r\n")


def _smtp() -> Any:
    return smtplib.SMTP(HOST, PORT, timeout=60)


def xoauth2(user: str, token: str) -> str:
    if not user or not token or any(c in _BAD or ord(c) < 33 for c in token) or any(c in _BAD or ord(c) < 32 for c in user) or not token.isascii():
        raise SendError("mail.needs_reauth", "the sign-in could not be built: reconnect the account")
    return f"user={user}\x01auth=Bearer {token}\x01\x01"


class MicrosoftSender:
    kind = "microsoft_smtp"

    def __init__(self, user: str, account_id: str, *, smtp_factory: Optional[Callable[[], Any]] = None):
        self.user, self.account_id = user, account_id
        self._factory = smtp_factory or _smtp

    async def _token(self, fresh: bool = False) -> str:
        try:
            return await T.fetch_token(self.user, self.account_id, "send", fresh=fresh)
        except B.MailError as e:
            msg = {"mail.needs_reauth": "Microsoft no longer accepts this connection: reconnect the account",
                   "mail.not_enabled": "Microsoft has not been allowed to send from this mailbox",
                   "mail.rate_limited": "Microsoft asked to slow down"}.get(e.code, "Microsoft could not be reached to get a token")
            code = "mail.scope_needed" if e.code == "mail.not_enabled" else e.code if e.code != "mail.provider" else "mail.unreachable"
            raise SendError(code, msg, retryable=e.code in ("mail.rate_limited", "mail.provider"), retry_after=60.0 if e.code == "mail.rate_limited" else 30.0) from None

    def _deliver(self, sender: str, token: str, msg: EmailMessage) -> None:
        """Blocking, in a thread. Raises SendError with the outcome the stage allows: before the body is sent nothing left."""
        stage = "connect"
        s: Any = None
        try:
            s = self._factory()
            s.ehlo()
            s.starttls(context=ssl.create_default_context())
            s.ehlo()
            stage = "auth"
            s.auth("XOAUTH2", lambda challenge=None: xoauth2(sender, token), initial_response_ok=True)
            stage = "body"
            s.send_message(msg, from_addr=sender)
        except SendError:
            raise
        except smtplib.SMTPAuthenticationError as e:
            text = (e.smtp_error or b"").decode("ascii", "replace").lower() if isinstance(e.smtp_error, bytes) else str(e.smtp_error).lower()
            if "disabled" in text:
                raise SendError("mail.not_enabled", "SMTP sending is switched off for this Microsoft mailbox or tenant: its administrator must allow it") from None
            raise SendError("mail.needs_reauth", "Microsoft refused the sign-in: reconnect the account", retryable=True, retry_after=1.0) from None
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPHeloError, smtplib.SMTPNotSupportedError) as e:
            raise SendError("mail.rejected", f"Microsoft refused the message ({getattr(e, 'smtp_code', 0) or 'refused'})") from None
        except smtplib.SMTPDataError as e:                           # the server answered the end of the data: it did NOT accept it
            raise SendError("mail.rejected", f"Microsoft refused the message ({e.smtp_code})", retryable=400 <= e.smtp_code < 500, retry_after=300.0) from None
        except (smtplib.SMTPServerDisconnected, TimeoutError, ssl.SSLError, OSError):
            if stage == "body":
                raise SendError("mail.unknown", "the answer from Microsoft was lost: it may have been sent", outcome="unknown") from None
            raise SendError("mail.unreachable", "Microsoft could not be reached", retryable=True, retry_after=30.0) from None
        except smtplib.SMTPException:
            raise SendError("mail.unknown" if stage == "body" else "mail.unreachable", "Microsoft did not answer correctly",
                            outcome="unknown" if stage == "body" else "not_sent") from None
        finally:
            if s is not None:
                try:
                    s.quit()
                except Exception:  # noqa: BLE001
                    pass

    async def send(self, acc: himalaya.Account, msg: EmailMessage, *, authority: Any, thread_id: str = "") -> SendResult:
        if acc.source != "microsoft" or not himalaya.authority_valid(acc, authority) or authority.source not in ("card", "proposal"):
            raise SendError("mail.person_only", "sending needs the person's own click on this mailbox")
        try:
            switch.check(acc)                                      # ERI_MAIL_SEND=off, read at every call
        except switch.SendOff as e:
            raise SendError(switch.SendOff.code, str(e)) from None
        raw = bytes(msg)
        if len(raw) > MAX_RAW:
            raise SendError("mail.too_large", "the message is too large to send from here")
        sender = (acc.email or "").strip()
        fresh = False
        for _ in range(2):
            tok = await self._token(fresh)
            try:
                await asyncio.to_thread(self._deliver, sender, tok, msg)
                return SendResult()
            except SendError as e:
                if e.code == "mail.needs_reauth" and e.retryable and not fresh:
                    T.forget(self.user, self.account_id, "send")
                    fresh = True
                    continue
                if e.code == "mail.needs_reauth":
                    raise SendError("mail.needs_reauth", str(e)) from None
                raise
        raise SendError("mail.needs_reauth", "Microsoft no longer accepts this connection: reconnect the account")

    async def find_sent(self, acc: himalaya.Account, message_id: str) -> Optional[bool]:
        return None                                  # SMTP has no search: «cannot tell» keeps the card in `unknown`
