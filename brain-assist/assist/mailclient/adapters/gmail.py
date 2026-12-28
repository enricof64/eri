# SPDX-License-Identifier: MPL-2.0
"""Gmail API adapter of ERI Mail (SPEC §941.2.1), READ ONLY: a `MailBackend` over the existing read client.

It wraps `gmail_api.GmailApiBackend` (concurrency cap, backoff, `HistoryGone`) and `gmail_token` (the access token
comes from eri-brain-api per call; this process never sees a refresh token). It adds no HTTP verb of its own: every
request goes through `GmailReadClient._get`, which refuses anything that is not an allow-listed GET.
Ids: message `g:<gmail id>`, thread `<gmail threadId>`. Labels are `Folder(kind="label")`.
"""
from __future__ import annotations

import re
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from .. import backend as B
from .. import query as Q
from . import mime as M
from .. import threads as T
from ... import gmail_api, gmail_errors, mail_text, mail_triage

_ROLE = {"INBOX": "inbox", "SENT": "sent", "DRAFT": "drafts", "TRASH": "trash", "SPAM": "spam", "STARRED": "starred",
         "IMPORTANT": "important"}
_HIDE = {"CHAT", "UNREAD", "CATEGORY_PERSONAL"}


def _gid(mid: str) -> str:
    if not mid.startswith("g:") or not gmail_api.ID_RX.match(mid[2:]):
        raise B.MailError("mail.not_found", "unknown message")
    return mid[2:]


def _wrap(e: Exception) -> B.MailError:
    """Gmail problems as stable `mail.*` codes with a text that never carries mail."""
    if isinstance(e, gmail_errors.NeedsReauth):
        return B.MailError("mail.needs_reauth", str(e))
    if isinstance(e, gmail_errors.NotFound):
        return B.MailError("mail.not_found", "not found")
    if isinstance(e, gmail_errors.MessageForbidden):
        return B.MailError("mail.forbidden_message", str(e))
    if isinstance(e, gmail_errors.RateLimited):
        return B.MailError("mail.rate_limited", str(e))
    if isinstance(e, (gmail_errors.NotEnabled, gmail_errors.ScopeMissing, gmail_errors.ApiDisabled)):
        return B.MailError("mail.not_enabled", str(e))
    return B.MailError("mail.provider", str(e))


class GmailAdapter:
    kind = "gmail_api"
    caps = B.CAPS_READ | {"labels", "meta_by_id"}

    def __init__(self, user: str, account_id: str, *, email: str = "", client: Any = None):
        self.be = gmail_api.GmailApiBackend(user, account_id, email=email, client=client)
        self.own = (email or "").lower()
        self.fail_streak = gmail_api.FAIL_STREAK
        self.gaps = gmail_api.Gaps()                 # what an isolated read skipped (the sync takes it)

    def error_counters(self) -> List[Dict[str, Any]]:
        """Failed answers per (operation, HTTP status, reason) since this client was made: counts only, nothing from the mail."""
        stats = getattr(self.be.c, "stats", None) or {}
        return [{"op": op, "status": st, "reason": rs, "count": n} for (op, st, rs), n in sorted(stats.items())]

    # ── Gmail JSON → Envelope ──────────────────────────────────────────────
    def envelope(self, d: Dict[str, Any]) -> B.Envelope:
        h = gmail_api.headers_of(d)
        name, addr = M.from_parts(h.get("from", ""))
        ids = [str(x) for x in d.get("labelIds") or []]
        try:
            size = int(d.get("sizeEstimate") or 0)
        except (TypeError, ValueError):
            size = 0
        return B.Envelope(
            id="g:" + str(d.get("id") or ""), thread_id=str(d.get("threadId") or ""), from_name=name, from_addr=addr,
            to=M.addrs(h.get("to", "")), cc=M.addrs(h.get("cc", "")), bcc=M.addrs(h.get("bcc", "")), subject=h.get("subject", ""),
            snippet=B.clip(mail_text.clean_mail_text(str(d.get("snippet") or "")), 200),
            date=gmail_api._iso(d.get("internalDate")) or M.iso_date(h.get("date", "")),
            seen="UNREAD" not in ids, flagged="STARRED" in ids,
            has_attachment="multipart/mixed" in str((d.get("payload") or {}).get("mimeType") or "").lower(),
            containers=[i for i in ids if i not in _HIDE], size=size, message_id=h.get("message-id", ""),
            in_reply_to=h.get("in-reply-to", ""), list_id=h.get("list-id", ""),
            references=T.message_ids(h.get("references", "")), msg=gmail_api.msg_from_gmail(d))

    # ── the contract ───────────────────────────────────────────────────────
    async def sent_container(self) -> Optional[str]:
        return "SENT"

    async def folders(self) -> List[B.Folder]:
        try:
            names = await self.be.labels()
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        out = [B.Folder(id="", name="All mail", role="all", kind="label")]
        for lid, name in names.items():
            if lid in _HIDE or lid.startswith("CATEGORY_") or lid in ("CHAT",):
                continue
            out.append(B.Folder(id=lid, name=name, role=_ROLE.get(lid, "none"), kind="label"))
        order = {r: i for i, r in enumerate(("inbox", "starred", "important", "sent", "drafts", "all", "spam", "trash", "none"))}
        return sorted(out, key=lambda f: (order.get(f.role, 9), f.name.lower()))

    async def _page(self, q: str, labels: List[str], cursor: Optional[str], limit: int, scope_key: str,
                    spam_trash: bool = False) -> B.Page:
        st = B.read_cursor(cursor, scope_key) or {}
        try:
            d = await self.be.c.messages_list(q=q, label_ids=labels, page_token=str(st.get("t") or ""),
                                              max_results=max(1, min(limit, 100)), include_spam_trash=spam_trash)
            ids = [str(m["id"]) for m in d.get("messages") or [] if m.get("id")]
            metas, failed = await self.be.metadata_isolated(ids)       # one unreadable message is a gap, not a failed page
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        by = {str(m.get("id")): m for m in metas}
        items = [self.envelope(by[i]) for i in ids if i in by]
        nxt = str(d.get("nextPageToken") or "")
        for i, c in failed:
            self.gaps.note("g:" + i, c)                                 # store-style ids, for the sync to keep and retry
        self.be.gaps.take()                                            # the backend's own note is raw ids: not kept twice
        return B.Page(items, B.make_cursor(scope_key, {"t": nxt}) if nxt else None, failed=[("g:" + i, c) for i, c in failed])

    async def list(self, scope: B.Scope, cursor: Optional[str], limit: int) -> B.Page:
        parts = []
        if scope.since:
            parts.append("after:" + scope.since.replace("-", "/"))
        if scope.until:
            parts.append("before:" + scope.until.replace("-", "/"))
        if scope.unread_only:
            parts.append("is:unread")
        labels = [scope.container] if scope.container else []
        return await self._page(" ".join(parts), labels, cursor, limit, scope.key(),
                                spam_trash=scope.container in ("SPAM", "TRASH"))

    async def list_ids(self, scope: B.Scope, limit: int, also_label: str = "") -> Tuple[List[str], bool]:
        """Ids only (store-style `g:<id>`), newest first, at most `limit`: 5 units per 100 instead of 20 per message. The bool is
        «the listing reached the end of the scope», so a caller may treat what is missing as gone. Used to reconcile after
        Google dropped the history a cursor pointed at (SPEC §941.2.1): nothing is read that the store already holds."""
        parts = []
        if scope.since:
            parts.append("after:" + scope.since.replace("-", "/"))
        if scope.until:
            parts.append("before:" + scope.until.replace("-", "/"))
        if scope.unread_only:
            parts.append("is:unread")
        labels = ([scope.container] if scope.container else []) + ([also_label] if also_label else [])
        out: List[str] = []
        token = ""
        try:
            while len(out) < limit:
                d = await self.be.c.messages_list(q=" ".join(parts), label_ids=labels, page_token=token,
                                                  max_results=max(1, min(limit - len(out), 500)),
                                                  include_spam_trash=scope.container in ("SPAM", "TRASH"))
                out += ["g:" + str(m["id"]) for m in d.get("messages") or [] if m.get("id")]
                token = str(d.get("nextPageToken") or "")
                if not token or not d.get("messages"):
                    break
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        return out[:limit], not token

    async def search(self, q: Any, cursor: Optional[str], limit: int) -> B.Page:
        q = q if isinstance(q, Q.Query) else Q.parse(str(q))
        key = "search|" + Q.to_gmail(q) + "|" + str(q.container)
        return await self._page(Q.to_gmail(q), [q.container] if q.container else [], cursor, limit, key,
                                spam_trash=q.container in ("SPAM", "TRASH"))

    async def thread(self, thread_id: str) -> List[B.Envelope]:
        try:
            d = await self.be.c.thread_metadata(thread_id)
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        return sorted((self.envelope(m) for m in d.get("messages") or []), key=lambda e: e.date)

    async def _full(self, mid: str) -> Dict[str, Any]:
        try:
            return await self.be.c.message_full(_gid(mid))
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None

    async def message(self, mid: str, *, fetch: str = "text") -> B.Message:
        if fetch == "raw":
            raw = await self.raw(mid)
            text, html, atts, inline, hdrs, _ = M.body_parts(raw)
            return B.Message(self.envelope({"id": mid[2:]}), text, html, atts, hdrs, inline)
        if fetch == "metadata":
            try:
                d = await self.be.c.message_metadata(_gid(mid))
            except gmail_errors.GmailError as e:
                raise _wrap(e) from None
            return B.Message(self.envelope(d), headers=gmail_api.headers_of(d))
        d = await self._full(mid)
        plain: List[str] = []
        html: List[str] = []
        names: List[str] = []
        gmail_api._walk(d.get("payload") or {}, plain, html, names)
        parts = gmail_api.attachment_parts(d)
        atts = [B.Attachment(id=f"p{i}", name=n, size=sz, mime=m) for i, (n, sz, _aid, _inl, m) in enumerate(_with_mime(d, parts))]
        env = self.envelope(d)
        env.attachments = atts
        env.has_attachment = bool(atts)
        inline = await self._inline_images(d, "\n".join(html))
        return B.Message(env, "\n".join(plain).strip(), "\n".join(html) or None, atts, gmail_api.headers_of(d), inline)

    async def _inline_images(self, d: Dict[str, Any], html: str) -> Dict[str, Any]:
        """The `cid:` images the HTML refers to (raster, small), so the sanitiser can inline them. Bounded: 8 images."""
        want = {c.lower() for c in re.findall(r"cid:([^\"'\s>)]{1,200})", html or "", re.I)}
        if not want:
            return {}
        out: Dict[str, Any] = {}

        async def walk(part: Dict[str, Any]) -> None:
            body = part.get("body") or {}
            hdr = {str(h.get("name") or "").lower(): str(h.get("value") or "") for h in part.get("headers") or []}
            cid = hdr.get("content-id", "").strip().strip("<>").lower()
            mt = str(part.get("mimeType") or "").lower()
            if cid in want and mt.startswith("image/") and len(out) < 8:
                data = gmail_api._b64bytes(body.get("data") or "")
                if not data and body.get("attachmentId") and int(body.get("size") or 0) <= 400_000:
                    try:
                        data = gmail_api._b64bytes((await self.be.c.attachment(str(d["id"]), body["attachmentId"])).get("data") or "")
                    except gmail_errors.GmailError:
                        data = b""
                if data:
                    out[cid] = (mt, data)
            for p in part.get("parts") or []:
                await walk(p)
        await walk(d.get("payload") or {})
        return out

    async def raw(self, mid: str) -> bytes:
        try:
            d = await self.be.c.message_raw(_gid(mid))
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        return gmail_api._b64bytes(str(d.get("raw") or ""))

    async def attachment(self, mid: str, att_id: str) -> AsyncIterator[bytes]:
        d = await self._full(mid)
        parts = gmail_api.attachment_parts(d)
        m = re.fullmatch(r"p(\d{1,3})", att_id or "")
        if not m or int(m.group(1)) >= len(parts):
            raise B.MailError("mail.not_found", "unknown attachment")
        _name, _size, aid, inline = parts[int(m.group(1))]
        try:
            data = gmail_api._b64bytes(inline) if inline else gmail_api._b64bytes(
                (await self.be.c.attachment(str(d["id"]), aid)).get("data") or "")
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        for i in range(0, len(data), 65536):
            yield data[i:i + 65536]

    async def changes(self, since: Optional[str]) -> B.Changes:
        try:
            if not since:
                return B.Changes(cursor=await self.be.current_history_id())
            if not re.fullmatch(r"\d{1,20}", str(since)):         # a cursor of another transport (Gmail over IMAP): start over
                return B.Changes(cursor=await self.be.current_history_id(), reset=True)
            c = await self.be.changes(since)
        except gmail_errors.HistoryGone:
            try:
                return B.Changes(cursor=await self.be.current_history_id(), reset=True)
            except gmail_errors.GmailError as e:
                raise _wrap(e) from None
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        return B.Changes(cursor=str(c["history_id"]), added=["g:" + i for i in c["added"]],
                         updated=["g:" + i for i in c["relabeled"]], removed=["g:" + i for i in c["deleted"]])

    async def estimate(self) -> B.Estimate:
        try:
            p = await self.be.c.profile()
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None
        return B.Estimate(messages=int(p.get("messagesTotal") or 0), threads=int(p.get("threadsTotal") or 0))


def _with_mime(d: Dict[str, Any], parts):
    """`attachment_parts` plus each part's MIME type, in the same order (the walk is the same)."""
    mimes: List[str] = []

    def walk(part: Dict[str, Any]) -> None:
        body = part.get("body") or {}
        if str(part.get("filename") or "") and (body.get("attachmentId") or body.get("data")):
            mimes.append(str(part.get("mimeType") or ""))
        for p in part.get("parts") or []:
            walk(p)
    walk(d.get("payload") or {})
    for i, (n, sz, aid, inl) in enumerate(parts):
        yield n, sz, aid, inl, mimes[i] if i < len(mimes) else ""
