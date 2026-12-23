# SPDX-License-Identifier: MPL-2.0
"""Gmail writer (SPEC §941.2.4, §941.2.1): label changes and trash through `users.messages.modify|trash|untrash`.

NOT the read client: this module has its own allow-list of exactly three POST endpoints (no send, no drafts, no delete, no
import, no settings), and it needs the `gmail.modify` scope, which the person grants separately («Allow ERI to organise»). Without
it Google answers 403 `insufficientPermissions` and the writer raises `mail.scope_needed`; nothing else is attempted. The access
token comes from eri-brain-api per call as for reads: this process never holds a refresh token.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional

import httpx

from ... import gmail_api, gmail_errors, gmail_token
from .. import backend as B

API = gmail_api.API
_PATH = re.compile(r"^/messages/[A-Za-z0-9_-]{1,64}/(modify|trash|untrash)$")
# op -> (labels to add, labels to remove) or the verb for trash/untrash
_LABELS = {"read": ([], ["UNREAD"]), "unread": (["UNREAD"], []), "star": (["STARRED"], []), "unstar": ([], ["STARRED"]),
           "archive": ([], ["INBOX"]), "unarchive": (["INBOX"], []), "spam": (["SPAM"], ["INBOX"]), "not_spam": (["INBOX"], ["SPAM"])}


class GmailWriter:
    kind = "gmail_api"
    caps = B.CAPS_WRITE

    def __init__(self, user: str, account_id: str):
        self.user, self.account_id = user, account_id

    async def _post(self, path: str, body: Optional[Dict[str, Any]]) -> None:
        if not _PATH.match(path):
            raise B.MailError("mail.provider", "refused: not an organising endpoint")
        refreshed = False
        for _ in range(3):
            try:
                tok = await gmail_token.fetch_token(self.user, self.account_id, fresh=refreshed, use="modify")
            except gmail_errors.NeedsReauth:
                raise B.MailError("mail.needs_reauth", "Google no longer accepts this connection") from None
            except gmail_errors.ScopeMissing:
                raise B.MailError("mail.scope_needed", "Google did not grant permission to organise mail") from None
            except gmail_errors.RateLimited:
                raise B.MailError("mail.rate_limited", "Google asked to slow down") from None
            except gmail_errors.GmailError:
                raise B.MailError("mail.provider", "Google could not be reached") from None
            try:
                async with gmail_api.http_client() as cl:
                    r = await cl.post(API + path, json=body or {}, headers={"Authorization": f"Bearer {tok}"})
            except httpx.HTTPError:
                raise B.MailError("mail.unreachable", "Google could not be reached") from None
            if r.status_code == 200:
                return
            if r.status_code == 401 and not refreshed:
                gmail_token.forget_token(self.user, self.account_id, "modify")
                refreshed = True
                continue
            reason = gmail_api._reason(r)
            if r.status_code == 403 and reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
                raise B.MailError("mail.scope_needed", "Google did not grant permission to organise mail")
            if r.status_code in (401, 403) and reason == "accessNotConfigured":
                raise B.MailError("mail.not_enabled", "the Gmail API is not enabled")
            if r.status_code == 404:
                raise B.MailError("mail.not_found", "not found")
            if r.status_code == 429 or (r.status_code == 403 and reason in gmail_api.RATE_REASONS):
                raise B.MailError("mail.rate_limited", "Google asked to slow down")
            raise B.MailError("mail.provider", f"Gmail answered {r.status_code}")
        raise B.MailError("mail.needs_reauth", "Google no longer accepts this connection")

    async def _one(self, op: Dict[str, Any], mid: str) -> None:
        if not mid.startswith("g:") or not gmail_api.ID_RX.match(mid[2:]):
            raise B.MailError("mail.not_found", "unknown message")
        gid, name, target = mid[2:], op["op"], op.get("target")
        if name == "trash":
            return await self._post(f"/messages/{gid}/trash", None)
        if name == "restore":
            return await self._post(f"/messages/{gid}/untrash", None)
        if name in _LABELS:
            add, rem = _LABELS[name]
        elif name == "label_add":
            add, rem = [target], []
        elif name == "label_remove":
            add, rem = [], [target]
        elif name == "move":                               # Gmail has labels, not folders: «move» = put the label on, take the Inbox off
            add, rem = [target], ["INBOX"]
        else:
            raise B.MailError("mail.bad_op", "unknown operation")
        await self._post(f"/messages/{gid}/modify", {"addLabelIds": add, "removeLabelIds": rem})

    async def apply(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        applied: List[str] = []
        failed: List[Dict[str, str]] = []
        for op in ops:
            for mid in op["ids"]:
                try:
                    await self._one(op, mid)
                    applied.append(mid)
                except B.MailError as e:
                    if e.code in ("mail.scope_needed", "mail.needs_reauth", "mail.not_enabled"):
                        raise                               # whole-provider refusals stop the batch
                    failed.append({"id": mid, "code": e.code})
        return {"applied": applied, "failed": failed, "moved": {}}
