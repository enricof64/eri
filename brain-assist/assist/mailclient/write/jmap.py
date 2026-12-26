# SPDX-License-Identifier: MPL-2.0
"""JMAP writer (SPEC §941.2.4): flags, moves and labels through `Email/set` (RFC 8621 §4.6), NOT the read adapter.

This module has its own allow-list of exactly ONE method, `Email/set`, and only its `update` member: no `create`, no `destroy`, no
`Mailbox/set`, no submission. A message is never deleted: «trash» moves it to the Trash mailbox. It reuses the read adapter only for
what is already vetted there (the session with its same-origin rule, the mailbox list); the token never leaves the adapter's client.

Mapping (JMAP ids are stable across mailboxes, so `moved` stays empty and the undo record keeps the message id):
  read/unread -> keyword `$seen` on/off        star/unstar -> `$flagged` on/off       label_add/label_remove -> a keyword
  archive -> mailboxIds = {the role `archive` mailbox}      unarchive/restore/not_spam -> {inbox}      trash -> {trash}
  spam -> {junk}      move -> {the named mailbox}
A move REPLACES the mailbox set (folder semantics, like IMAP MOVE); the server refuses an empty set, so a message is never orphaned.
A mailbox without the needed role answers `mail.no_folder` for that operation and nothing is attempted.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import httpx

from .. import backend as B
from ..adapters import jmap as J

_KEYWORD = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_FLAG = {"read": ("$seen", True), "unread": ("$seen", False), "star": ("$flagged", True), "unstar": ("$flagged", False)}
_DEST_ROLE = {"archive": "archive", "trash": "trash", "spam": "junk", "unarchive": "inbox", "restore": "inbox", "not_spam": "inbox"}
_SET = "Email/set"
CHUNK = 200                                             # ids per request: well under any server's maxObjectsInSet


class JmapWriter:
    kind = "jmap"
    caps = B.CAPS_WRITE

    def __init__(self, adapter: J.JmapAdapter):
        self.a = adapter

    async def _roles(self, c: httpx.AsyncClient) -> Dict[str, str]:
        """mailbox id -> role, fresh for each batch (a person can create the Archive mailbox at any time)."""
        self.a._roles = {}
        return dict(await self.a._role_map(c))

    @staticmethod
    def _dest(op: Dict[str, Any], roles: Dict[str, str]) -> str:
        name = op["op"]
        if name == "move":
            tgt = str(op.get("target") or "")
            if tgt not in roles:
                raise B.MailError("mail.bad_target", "this is not a mailbox of the account")
            return tgt
        want = _DEST_ROLE[name]
        got = next((i for i, r in roles.items() if r == want), "")
        if not got:
            raise B.MailError("mail.no_folder", "this mailbox has no such folder")
        return got

    def patch(self, op: Dict[str, Any], roles: Dict[str, str]) -> Dict[str, Any]:
        """The `Email/set` update for one message. Pure: the dry-run and `apply` share it."""
        name = op["op"]
        if name in _FLAG:
            kw, on = _FLAG[name]
            return {"keywords/" + kw: True if on else None}
        if name in ("label_add", "label_remove"):
            kw = str(op.get("target") or "")
            if not _KEYWORD.match(kw) or kw.startswith("$"):
                raise B.MailError("mail.bad_target", "a label is letters, digits, - or _")
            return {"keywords/" + kw: True if name == "label_add" else None}
        if name in _DEST_ROLE or name == "move":
            return {"mailboxIds": {self._dest(op, roles): True}}
        raise B.MailError("mail.bad_op", "unknown operation")

    async def _set(self, c: httpx.AsyncClient, update: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        s = await self.a._session(c)
        call = [[_SET, {"accountId": s["_account"], "update": update}, "s"]]
        if any(m[0] != _SET for m in call) or any(set(m[1]) - {"accountId", "update"} for m in call):
            raise B.MailError("mail.provider", "refused: not an organising call")
        try:
            r = await c.post(s["apiUrl"], json={"using": [J.CORE, J.MAIL], "methodCalls": call})
        except httpx.HTTPError:
            raise B.MailError("mail.unreachable", "the JMAP server did not answer") from None
        if r.status_code != 200:
            if r.status_code in (401, 403):
                self.a._sess = None
            raise self.a._fail(r)
        try:
            name, args, _cid = r.json()["methodResponses"][0]
        except (ValueError, KeyError, IndexError, TypeError):
            raise B.MailError("mail.provider", "the JMAP answer is not usable") from None
        if name == "error":
            raise B.MailError("mail.rate_limited" if args.get("type") == "serverUnavailable" else "mail.provider",
                              "the JMAP server refused the change")
        return args

    async def apply(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        applied: List[str] = []
        failed: List[Dict[str, str]] = []
        by_op: List[List[str]] = []
        stop: Optional[str] = None
        async with self.a._client() as c:
            roles = await self._roles(c)
            for op in ops:
                by_op.append([])
                try:
                    patch = self.patch(op, roles)
                except B.MailError as e:                      # a bad target / missing folder fails every id of this op, nothing is sent
                    failed += [{"id": m, "code": e.code} for m in op["ids"]]
                    continue
                for i in range(0, len(op["ids"]), CHUNK):
                    chunk = op["ids"][i:i + CHUNK]
                    if stop:
                        failed += [{"id": m, "code": stop} for m in chunk]
                        continue
                    upd = {m[2:]: dict(patch) for m in chunk if _ok(m)}
                    try:
                        res = await self._set(c, upd) if upd else {}
                    except B.MailError as e:
                        if e.code in ("mail.needs_reauth", "mail.rate_limited"):
                            if not applied:
                                raise
                            stop = e.code
                        failed += [{"id": m, "code": e.code} for m in chunk]
                        continue
                    done = set((res.get("updated") or {}).keys())
                    nu = res.get("notUpdated") or {}
                    for m in chunk:
                        if not _ok(m):
                            failed.append({"id": m, "code": "mail.not_found"})
                        elif m[2:] in done:
                            applied.append(m)
                            by_op[-1].append(m)
                        else:
                            t = str((nu.get(m[2:]) or {}).get("type") or "")
                            failed.append({"id": m, "code": "mail.not_found" if t == "notFound" else "mail.provider"})
        return {"applied": applied, "failed": failed, "moved": {}, "by_op": by_op}


def _ok(mid: str) -> bool:
    return mid.startswith("j:") and bool(J.ID_RX.match(mid[2:]))
