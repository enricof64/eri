# SPDX-License-Identifier: MPL-2.0
"""Gmail sender (SPEC §941.7, M5): `users.messages.send`, nothing else.

Own allow-list: ONE POST endpoint (`/messages/send`) and ONE GET (`/messages?q=rfc822msgid:...`, the «did it leave?» check, with a
READ token). The send token is minted per call by eri-brain-api with `use="send"` (narrowed to `gmail.send`) and only when the
operator released it, the person enabled it and Google granted it; this process never holds a refresh token. The module has no
draft, no modify, no delete.

The caller's `SendAuthority` is checked HERE (`himalaya.authority_valid`): the himalaya CLI path cannot reach a Gmail-API mailbox,
so without this check the sender would be a door with no lock.
"""
from __future__ import annotations

import base64
import re
from email.message import EmailMessage
from typing import Any, Optional

import httpx

from ... import gmail_api, gmail_errors as GE, gmail_token, himalaya
from . import switch
from .base import SendError, SendResult

API = gmail_api.API
MAX_RAW = 25 * 1024 * 1024                    # Gmail refuses 35 MB; the card's own cap is lower, this is the backstop
_SEND = "/messages/send"
_THREAD = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MSGID = re.compile(r"^<[A-Za-z0-9._+=-]{1,80}@[A-Za-z0-9.-]{1,200}>$")


class GmailSender:
    kind = "gmail_api"

    def __init__(self, user: str, account_id: str):
        self.user, self.account_id = user, account_id

    async def _token(self, use: str, fresh: bool = False) -> str:
        try:
            return await gmail_token.fetch_token(self.user, self.account_id, fresh=fresh, use=use)
        except GE.NeedsReauth:
            raise SendError("mail.needs_reauth", "Google no longer accepts this connection: reconnect it") from None
        except GE.ScopeMissing:
            raise SendError("mail.scope_needed", "Google has not been allowed to send from this mailbox") from None
        except GE.NotEnabled:
            raise SendError("mail.not_enabled", "mail access is not enabled for this Google account") from None
        except GE.RateLimited:
            raise SendError("mail.rate_limited", "Google asked to slow down", retryable=True, retry_after=60.0) from None
        except GE.GmailError:
            raise SendError("mail.unreachable", "Google could not be reached to get a token", retryable=True, retry_after=30.0) from None

    async def send(self, acc: himalaya.Account, msg: EmailMessage, *, authority: Any, thread_id: str = "") -> SendResult:
        if acc.source != "google" or not himalaya.authority_valid(acc, authority) or authority.source not in ("card", "proposal"):
            raise SendError("mail.person_only", "sending needs the person's own click on this mailbox")
        try:
            switch.check(acc)                                      # ERI_MAIL_SEND=off, read at every call
        except switch.SendOff as e:
            raise SendError(switch.SendOff.code, str(e)) from None
        raw = bytes(msg)
        if len(raw) > MAX_RAW:
            raise SendError("mail.too_large", "the message is too large for Gmail")
        body = {"raw": base64.urlsafe_b64encode(raw).decode()}
        if thread_id:
            if not _THREAD.match(thread_id):
                raise SendError("mail.bad_thread", "unknown conversation")
            body["threadId"] = thread_id
        fresh = False
        for _ in range(2):
            tok = await self._token("send", fresh)
            try:
                async with gmail_api.http_client() as cl:
                    r = await cl.post(API + _SEND, json=body, headers={"Authorization": f"Bearer {tok}"})
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                raise SendError("mail.unreachable", "Google could not be reached", retryable=True, retry_after=30.0) from None
            except httpx.HTTPError:                              # the body may have gone out: we cannot know
                raise SendError("mail.unknown", "the answer from Google was lost: it may have been sent", outcome="unknown") from None
            if r.status_code == 200:
                try:
                    d = r.json()
                except ValueError:
                    d = {}
                return SendResult(provider_id=str(d.get("id") or ""), thread_id=str(d.get("threadId") or ""))
            if r.status_code == 401 and not fresh:
                gmail_token.forget_token(self.user, self.account_id, "send")
                fresh = True
                continue
            reason = gmail_api._reason(r)
            if r.status_code == 401:
                raise SendError("mail.needs_reauth", "Google no longer accepts this connection: reconnect it")
            if r.status_code == 403 and reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
                raise SendError("mail.scope_needed", "Google did not grant permission to send")
            if r.status_code in (401, 403) and reason in ("accessNotConfigured", "SERVICE_DISABLED"):
                raise SendError("mail.not_enabled", "the Gmail API is not enabled")
            if r.status_code == 429 or (r.status_code == 403 and reason in gmail_api.RATE_REASONS):
                try:
                    wait = max(1.0, min(3600.0, float(r.headers.get("Retry-After") or 60)))
                except ValueError:
                    wait = 60.0
                raise SendError("mail.rate_limited", "Google asked to slow down", retryable=True, retry_after=wait)
            if r.status_code >= 500:
                raise SendError("mail.unknown", "Gmail failed while sending: it may have been sent", outcome="unknown")
            raise SendError("mail.rejected", f"Gmail refused the message ({r.status_code})")
        raise SendError("mail.needs_reauth", "Google no longer accepts this connection: reconnect it")

    async def find_sent(self, acc: himalaya.Account, message_id: str) -> Optional[bool]:
        """Is a message with this Message-ID in this mailbox's SENT label? None when Google cannot be asked (no answer is not a «no»)."""
        if not _MSGID.match(message_id or ""):
            return None
        try:
            tok = await self._token("read")
            async with gmail_api.http_client() as cl:
                r = await cl.get(API + "/messages", params={"q": f"rfc822msgid:{message_id} in:sent", "maxResults": "1", "fields": "messages(id)"},
                                 headers={"Authorization": f"Bearer {tok}"})
        except (SendError, httpx.HTTPError):
            return None
        if r.status_code != 200:
            return None
        try:
            return bool(r.json().get("messages"))
        except ValueError:
            return None
