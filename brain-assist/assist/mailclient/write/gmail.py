# SPDX-License-Identifier: MPL-2.0
"""Gmail writer (SPEC §941.2.4, §941.2.1): label changes and trash through `users.messages.modify|trash|untrash`.

NOT the read client: this module has its own allow-list of exactly three POST endpoints (no send, no drafts, no delete, no
import, no settings), and it needs the `gmail.modify` scope, which the person grants separately («Allow ERI to organise»). Without
it Google answers 403 `insufficientPermissions` and the writer raises `mail.scope_needed`; nothing else is attempted. The access
token comes from eri-brain-api per call as for reads: this process never holds a refresh token.

Backoff (same rules as the read client): 429 and 403 `rateLimitExceeded|userRateLimitExceeded|RESOURCE_EXHAUSTED` and 5xx are retried
`gmail_api.MAX_ATTEMPTS` times with jitter and `Retry-After`. A throttle that does not clear is a property of the whole mailbox, so
the rest of the batch is NOT attempted: what Google already accepted is returned in `applied` (the caller mirrors it in the store and
in the undo record), every other id comes back in `failed` with the code that stopped the batch.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import gmail_api, gmail_errors, gmail_token
from .. import backend as B

API = gmail_api.API
# Ids of Gmail's own labels: they change only through the named operations (read, star, archive, trash, spam), never as «a label».
SYSTEM_LABELS = {"INBOX", "TRASH", "SPAM", "STARRED", "UNREAD", "SENT", "DRAFT", "IMPORTANT", "CHAT", "CATEGORY_PERSONAL",
                 "CATEGORY_SOCIAL", "CATEGORY_PROMOTIONS", "CATEGORY_UPDATES", "CATEGORY_FORUMS"}
_LABEL_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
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
        delay = 1.0
        attempt = 0
        while True:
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
            if r.status_code == 401:
                gmail_token.forget_token(self.user, self.account_id, "modify")
                if refreshed:
                    raise B.MailError("mail.needs_reauth", "Google no longer accepts this connection")
                refreshed = True
                continue
            reason, gstatus = gmail_api._google_error(r)
            if r.status_code == 403 and reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
                raise B.MailError("mail.scope_needed", "Google did not grant permission to organise mail")
            if r.status_code in (401, 403) and reason == "accessNotConfigured":
                raise B.MailError("mail.not_enabled", "the Gmail API is not enabled")
            if r.status_code == 404:
                raise B.MailError("mail.not_found", "not found")
            rate = r.status_code == 429 or (r.status_code == 403 and (reason in gmail_api.RATE_REASONS or gstatus in gmail_api.RATE_STATUSES))
            if rate or r.status_code in (500, 502, 503, 504):
                attempt += 1
                if attempt >= gmail_api.MAX_ATTEMPTS:
                    raise B.MailError("mail.rate_limited" if rate else "mail.provider",
                                      "Google asked to slow down" if rate else f"Gmail answered {r.status_code}")
                try:
                    wait = float(r.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0.0
                await gmail_api._sleep(min(gmail_api._jitter(max(wait, delay)), 60.0))
                delay *= 2
                continue
            raise B.MailError("mail.provider", f"Gmail answered {r.status_code}")

    @staticmethod
    def plan(op: Dict[str, Any]) -> Tuple[str, List[str], List[str]]:
        """What one operation does at Gmail: (verb, labels to add, labels to remove). Pure: the dry-run and `_one` share it."""
        name, target = op["op"], op.get("target")
        if name in ("trash", "restore"):
            return ("trash" if name == "trash" else "untrash"), [], []
        if name in _LABELS:
            add, rem = _LABELS[name]
            return "modify", list(add), list(rem)
        if name in ("label_add", "label_remove", "move"):
            if not isinstance(target, str) or not _LABEL_ID.match(target) or target in SYSTEM_LABELS:
                raise B.MailError("mail.bad_target", "this is not a label ERI may add or remove")
            if name == "label_add":
                return "modify", [target], []
            if name == "label_remove":
                return "modify", [], [target]
            return "modify", [target], ["INBOX"]           # Gmail has labels, not folders: «move» = put the label on, take the Inbox off
        raise B.MailError("mail.bad_op", "unknown operation")

    async def _one(self, op: Dict[str, Any], mid: str) -> None:
        if not mid.startswith("g:") or not gmail_api.ID_RX.match(mid[2:]):
            raise B.MailError("mail.not_found", "unknown message")
        gid = mid[2:]
        verb, add, rem = self.plan(op)
        if verb in ("trash", "untrash"):
            return await self._post(f"/messages/{gid}/{verb}", None)
        await self._post(f"/messages/{gid}/modify", {"addLabelIds": add, "removeLabelIds": rem})

    async def apply(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        applied: List[str] = []
        failed: List[Dict[str, str]] = []
        by_op: List[List[str]] = []                     # what was accepted, operation by operation (a message can be in two)
        stop: Optional[str] = None                      # the code that ended the batch early; the rest is not attempted
        for op in ops:
            by_op.append([])
            for mid in op["ids"]:
                if stop:
                    failed.append({"id": mid, "code": stop})
                    continue
                try:
                    await self._one(op, mid)
                    applied.append(mid)
                    by_op[-1].append(mid)
                except B.MailError as e:
                    if e.code in ("mail.scope_needed", "mail.needs_reauth", "mail.not_enabled", "mail.rate_limited"):
                        if not applied:
                            raise                       # nothing was accepted: the whole call is refused, nothing to mirror
                        stop = e.code                   # whole-provider refusal after some success: keep what was accepted
                    failed.append({"id": mid, "code": e.code})
        return {"applied": applied, "failed": failed, "moved": {}, "by_op": by_op}
