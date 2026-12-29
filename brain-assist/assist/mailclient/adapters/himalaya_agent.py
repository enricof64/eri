# SPDX-License-Identifier: MPL-2.0
"""The assistant's own mailbox, READ ONLY, through the host's himalaya config (SPEC §941.5F).

The assistant's address is not a mailbox a person connected: it is set up on the server (`source == "legacy"`), so no IMAP login
lives in ERI Mail. This adapter reads it with the three himalaya verbs the job code already uses (`folder list`, `envelope list`,
`message read --preview`: the last one never marks anything read) and never touches a credential. It implements only the read half of
`MailBackend`; there is no write verb anywhere in it.

Message ids are `h.<folder hash>.<uid>`: a himalaya id means something only inside one folder, and a folder name may hold spaces, which
an id must not. A folder is reachable only if the server lists it, so a request cannot name an arbitrary one.
"""
from __future__ import annotations

import hashlib
import re
from datetime import timezone
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from ... import himalaya
from .. import backend as B, threads as T
from . import mime as M

_ROLES = (("inbox", "inbox"), ("sent", "sent"), ("draft", "drafts"), ("trash", "trash"), ("deleted", "trash"), ("junk", "spam"),
          ("spam", "spam"), ("archive", "archive"))
_ID = re.compile(r"^h\.([0-9a-f]{8})\.([0-9]{1,12})$")


def _fid(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8", "replace")).hexdigest()[:8]


def thread_key(subject: str, from_addr: str) -> str:
    """The conversation key of an INBOX mail: its subject without reply prefixes + its sender. The assistant's mailbox keeps no Message-ID index
    (it is read live through himalaya, which lists no headers), so this is the grouping: a bare «Invoice» from two strangers never joins."""
    return "hs." + hashlib.sha1(f"{T.norm_subject(subject)}|{(from_addr or '').lower()}".encode("utf-8", "replace")).hexdigest()[:14]


def _role(name: str) -> str:
    low = name.lower()
    return next((r for k, r in _ROLES if k in low), "none")


def _iso(value: str) -> str:
    from datetime import datetime
    try:
        d = datetime.fromisoformat((value or "").strip().replace(" ", "T", 1))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    except ValueError:
        return M.iso_date(value)


_THREAD_MAX = 12


class HimalayaReadAdapter:
    kind = "imap"
    caps = frozenset({"read"})

    def __init__(self, acc: himalaya.Account):
        self.acc = acc

    async def _names(self) -> List[str]:
        data = await himalaya.run(["folder", "list", "--account", self.acc.name], acc=self.acc)
        rows = data if isinstance(data, list) else []
        return [str(r["name"]) for r in rows if isinstance(r, dict) and r.get("name")]

    async def _folder(self, container: Optional[str]) -> str:
        names = await self._names()
        want = container or "INBOX"
        if want in names:
            return want
        raise B.MailError("mail.not_found", "no such folder")

    async def folders(self) -> List[B.Folder]:
        out = [B.Folder(id=n, name=n, role="inbox" if n.upper() == "INBOX" else _role(n)) for n in await self._names()]
        order = {"inbox": 0, "sent": 1, "drafts": 2, "archive": 3, "spam": 4, "trash": 5}
        return sorted(out, key=lambda f: (order.get(f.role, 9), f.name.lower()))

    def _env(self, e: himalaya.Envelope, folder: str) -> B.Envelope:
        mid = f"h.{_fid(folder)}.{e.id}"
        sent = _role(folder) in ("sent", "drafts")
        return B.Envelope(id=mid, thread_id=mid if sent else thread_key(e.subject, e.from_addr), from_name=e.from_name, from_addr=e.from_addr, subject=e.subject, date=_iso(e.date),
                          seen=e.seen, flagged="flagged" in e.flags, has_attachment=e.has_attachment, containers=[folder])

    async def list(self, scope: B.Scope, cursor: Optional[str], limit: int) -> B.Page:
        folder = await self._folder(scope.container)
        state = B.read_cursor(cursor, scope.key()) or {}
        page_no = max(1, min(50, int(state.get("p") or 1)))
        size = max(1, min(limit, 100))
        envs = await himalaya.list_envelopes(self.acc, folder=folder, page_size=size, page=page_no)
        items = [self._env(e, folder) for e in envs if not (scope.unread_only and e.seen)]
        nxt = B.make_cursor(scope.key(), {"p": page_no + 1}) if len(envs) >= size and page_no < 50 else None
        return B.Page(items=items, next_cursor=nxt)

    async def _resolve(self, mid: str) -> Tuple[str, str]:
        m = _ID.match(mid or "")
        if not m:
            raise B.MailError("mail.not_found", "no such message")
        for n in await self._names():
            if _fid(n) == m.group(1):
                return n, m.group(2)
        raise B.MailError("mail.not_found", "no such message")

    async def message(self, mid: str, *, fetch: str = "text") -> B.Message:
        if fetch == "raw":
            raise B.MailError("mail.unsupported", "the assistant's mailbox has no raw view")
        folder, uid = await self._resolve(mid)
        try:
            m = await himalaya.read_message(self.acc, uid, folder=folder)
        except himalaya.MailError:
            raise B.MailError("mail.not_found", "no such message") from None
        h = m.headers
        fname, faddr = M.from_parts(h.get("from", ""))
        atts = [B.Attachment(id=f"p{i}", name=n) for i, n in enumerate(m.attachments or [])]
        env = B.Envelope(id=mid, thread_id=mid, from_name=fname, from_addr=faddr, to=M.addrs(h.get("to", "")), cc=M.addrs(h.get("cc", "")),
                         subject=h.get("subject", ""), date=_iso(h.get("date", "")), seen=True, has_attachment=bool(atts), attachments=atts,
                         containers=[folder], message_id=h.get("message-id", ""), in_reply_to=h.get("in-reply-to", ""), list_id=h.get("list-id", ""))
        return B.Message(env, m.body, None, atts, dict(h), {})

    async def thread(self, thread_id: str) -> List[B.Envelope]:
        """One conversation: the INBOX mails with this key and, in the sent folders, the replies (`Re:` + the same subject) that went to the same
        correspondent. Oldest first, at most `_THREAD_MAX`. An id of one mail (a sent one, or an older client) is a conversation of one."""
        if not thread_id.startswith("hs."):
            m = await self.message(thread_id)
            return await self.thread(m.envelope.thread_id) if m.envelope.thread_id.startswith("hs.") else [m.envelope]
        names = await self._names()
        inbox = next((n for n in names if n.upper() == "INBOX"), None)
        if inbox is None:
            raise B.MailError("mail.not_found", "no such conversation")
        mine = [e for e in await himalaya.list_envelopes(self.acc, folder=inbox, page_size=100) if thread_key(e.subject, e.from_addr) == thread_id]
        if not mine:
            raise B.MailError("mail.not_found", "no such conversation")
        subject = T.norm_subject(mine[0].subject)
        sender = mine[0].from_addr.lower()
        ids = [f"h.{_fid(inbox)}.{e.id}" for e in mine[:_THREAD_MAX]]
        for n in names:
            if _role(n) != "sent":
                continue
            for e in await himalaya.list_envelopes(self.acc, folder=n, page_size=100):
                if len(ids) >= _THREAD_MAX or not T.is_reply_subject(e.subject) or T.norm_subject(e.subject) != subject:
                    continue
                try:
                    to = (await himalaya.read_message(self.acc, e.id, folder=n)).headers.get("to", "").lower()
                except himalaya.MailError:
                    continue
                if not to or sender in to:                       # a server that does not give the recipient: the subject match stands
                    ids.append(f"h.{_fid(n)}.{e.id}")
        envs = [(await self.message(i)).envelope for i in ids]
        for e in envs:
            e.thread_id = thread_id
        return sorted(envs, key=lambda e: e.date)

    async def raw(self, mid: str) -> bytes:
        raise B.MailError("mail.unsupported", "the assistant's mailbox has no raw view")

    async def attachment(self, mid: str, att_id: str) -> AsyncIterator[bytes]:        # type: ignore[override]
        raise B.MailError("mail.unsupported", "attachments of the assistant's mailbox are not opened here")
        yield b""

    async def search(self, q: Any, cursor: Optional[str], limit: int) -> B.Page:
        raise B.MailError("mail.unsupported", "search is not available on the assistant's mailbox")

    async def changes(self, since: Optional[str]) -> B.Changes:
        raise B.MailError("mail.unsupported", "no sync for the assistant's mailbox")

    async def estimate(self) -> B.Estimate:
        return B.Estimate()
