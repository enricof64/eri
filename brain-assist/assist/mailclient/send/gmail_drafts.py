# SPDX-License-Identifier: MPL-2.0
"""Gmail drafts (ERI Mail M5, contract §3b): the provider copy of a draft card, so the person's other clients see it.

Own allow-list, separate from the sender: `POST /drafts`, `PUT /drafts/{id}`, `DELETE /drafts/{id}`; nothing else (no send, no list,
no read). The token is minted per call with `use="compose"` (narrowed to `gmail.compose`), and only when the operator released
it, the person enabled it and Google granted it. The card is the source of truth for the text: a failed sync never loses it.
The same proof as a send is required (`himalaya.authority_valid`) and the kill switch is read on every call.
"""
from __future__ import annotations

import base64
import re
from email.message import EmailMessage
from typing import Any

import httpx

from ... import gmail_api, gmail_errors as GE, gmail_token, himalaya
from . import switch
from .base import SendError

API = gmail_api.API
_PATH = re.compile(r"^/drafts(/[A-Za-z0-9_-]{1,64})?$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_THREAD = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_RAW = 25 * 1024 * 1024


class GmailDrafts:
    kind = "gmail_api"

    def __init__(self, user: str, account_id: str):
        self.user, self.account_id = user, account_id

    async def _token(self, fresh: bool) -> str:
        try:
            return await gmail_token.fetch_token(self.user, self.account_id, fresh=fresh, use="compose")
        except GE.NeedsReauth:
            raise SendError("mail.needs_reauth", "Google no longer accepts this connection: reconnect it") from None
        except GE.ScopeMissing:
            raise SendError("mail.scope_needed", "Google has not been allowed to save drafts for this mailbox") from None
        except GE.NotEnabled:
            raise SendError("mail.not_enabled", "mail access is not enabled for this Google account") from None
        except GE.RateLimited:
            raise SendError("mail.rate_limited", "Google asked to slow down", retryable=True, retry_after=60.0) from None
        except GE.GmailError:
            raise SendError("mail.unreachable", "Google could not be reached", retryable=True, retry_after=30.0) from None

    def _guard(self, acc: himalaya.Account, authority: Any) -> None:
        if acc.source != "google" or not himalaya.authority_valid(acc, authority) or authority.source not in ("card", "proposal"):
            raise SendError("mail.person_only", "drafts are saved only from the person's own click")
        try:
            switch.check(acc)
        except switch.SendOff as e:
            raise SendError(switch.SendOff.code, str(e)) from None

    async def _call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        if not _PATH.match(path) or method not in ("POST", "PUT", "DELETE"):
            raise SendError("mail.provider", "refused: not a drafts endpoint")
        fresh = False
        for _ in range(2):
            tok = await self._token(fresh)
            try:
                async with gmail_api.http_client() as cl:
                    r = await cl.request(method, API + path, json=body, headers={"Authorization": f"Bearer {tok}"})
            except httpx.HTTPError:
                raise SendError("mail.unreachable", "Google could not be reached", retryable=True, retry_after=30.0) from None
            if r.status_code == 401 and not fresh:
                gmail_token.forget_token(self.user, self.account_id, "compose")
                fresh = True
                continue
            return r
        raise SendError("mail.needs_reauth", "Google no longer accepts this connection: reconnect it")

    @staticmethod
    def _raise(r: httpx.Response) -> None:
        reason = gmail_api._reason(r)
        if r.status_code == 401:
            raise SendError("mail.needs_reauth", "Google no longer accepts this connection: reconnect it")
        if r.status_code == 403 and reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            raise SendError("mail.scope_needed", "Google did not grant permission to save drafts")
        if r.status_code == 429 or (r.status_code == 403 and reason in gmail_api.RATE_REASONS):
            raise SendError("mail.rate_limited", "Google asked to slow down", retryable=True, retry_after=60.0)
        raise SendError("mail.draft", f"Gmail answered {r.status_code}")

    async def upsert(self, acc: himalaya.Account, msg: EmailMessage, *, authority: Any, draft_id: str = "", thread_id: str = "") -> str:
        """Create the draft, or replace it when `draft_id` exists. A draft that was deleted elsewhere (404) is created again."""
        self._guard(acc, authority)
        raw = bytes(msg)
        if len(raw) > MAX_RAW:
            raise SendError("mail.too_large", "the message is too large for Gmail")
        message = {"raw": base64.urlsafe_b64encode(raw).decode()}
        if thread_id:
            if not _THREAD.match(thread_id):
                raise SendError("mail.bad_thread", "unknown conversation")
            message["threadId"] = thread_id
        if draft_id:
            if not _ID.match(draft_id):
                raise SendError("mail.draft", "unknown draft")
            r = await self._call("PUT", f"/drafts/{draft_id}", {"message": message})
            if r.status_code != 404:
                if r.status_code != 200:
                    self._raise(r)
                return str((r.json() or {}).get("id") or draft_id)
        r = await self._call("POST", "/drafts", {"message": message})
        if r.status_code != 200:
            self._raise(r)
        return str((r.json() or {}).get("id") or "")

    async def delete(self, acc: himalaya.Account, draft_id: str, *, authority: Any) -> None:
        self._guard(acc, authority)
        if not _ID.match(draft_id or ""):
            raise SendError("mail.draft", "unknown draft")
        r = await self._call("DELETE", f"/drafts/{draft_id}")
        if r.status_code not in (200, 204, 404):                  # already gone is as good as deleted
            self._raise(r)
