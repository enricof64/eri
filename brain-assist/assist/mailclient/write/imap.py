# SPDX-License-Identifier: MPL-2.0
"""IMAP writer (SPEC §941.2.4): flags, move, archive, trash, spam on a folder by UID, on ITS OWN connection (never the read
adapter's guarded one). A fixed set of commands only: SELECT, UID STORE of `\\Seen`/`\\Flagged`/a keyword, UID MOVE (or UID COPY +
`\\Deleted` + UID EXPUNGE when the server has no MOVE), CAPABILITY, LIST, STATUS. No APPEND (nothing is written into a folder from
here), no folder is created, renamed or deleted, no EXPUNGE of a folder, never a message's content.

A message that moves gets a new UID: when the server says so (UIDPLUS `COPYUID`) the new id is returned in `moved`, otherwise the
id is `""` and the caller forgets the old one (the next sync finds the message in its new place). Not verified against a real
server of each family yet (SPEC §941.10).
"""
from __future__ import annotations

import asyncio
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import backend as B
from ..adapters import imap as I

_KEYWORD = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_COPYUID = re.compile(rb"COPYUID\s+(\d+)\s+[\d:,]+\s+(\d+)")
_FLAG = {"read": ("+", "\\Seen"), "unread": ("-", "\\Seen"), "star": ("+", "\\Flagged"), "unstar": ("-", "\\Flagged")}
_DEST_ROLE = {"archive": "archive", "trash": "trash", "spam": "spam"}
_TO_INBOX = ("unarchive", "restore", "not_spam")


class ImapWriter:
    kind = "imap"
    caps = B.CAPS_WRITE

    def __init__(self, adapter: Any, *, connect: Optional[Callable[[Any], Any]] = None):
        self.a = adapter
        self._connect = connect or adapter._connect
        self._c: Any = None
        self._lock = threading.Lock()

    def close(self) -> None:
        c, self._c = self._c, None
        if c is not None:
            try:
                c.logout()
            except Exception:  # noqa: BLE001
                pass

    def _conn(self) -> Any:
        if self._c is None:
            try:
                self._c = self._connect(self.a.cfg)
            except I.imaplib.IMAP4.error:
                raise B.MailError("mail.login_failed", "the mail server refused the login") from None
            except (OSError, I.ssl.SSLError):
                raise B.MailError("mail.unreachable", "the mail server could not be reached") from None
        return self._c

    @staticmethod
    def _copyuid(c: Any, data: Any) -> Optional[str]:
        blobs: List[bytes] = [d for d in (data or []) if isinstance(d, bytes)]
        blobs += [x for v in getattr(c, "untagged_responses", {}).values() for x in v if isinstance(x, bytes)]
        for b in blobs:
            m = _COPYUID.search(b)
            if m:
                return m.group(2).decode()
        return None

    def _dest(self, c: Any, op: Dict[str, Any]) -> str:
        name = op["op"]
        if name == "move":
            return self.a._by_hash(c, str(op.get("target") or ""))
        if name in _TO_INBOX:
            return "INBOX"
        folder = self.a._role_folder(c, _DEST_ROLE[name])
        if not folder:
            raise B.MailError("mail.no_folder", "this mailbox has no such folder")
        return folder

    def _move(self, c: Any, uid: str, dest: str, has_move: bool, has_uidplus: bool) -> Optional[str]:
        if has_move:
            typ, data = c.uid("MOVE", uid, I._q(dest))
            if typ != "OK":
                raise B.MailError("mail.provider", "the server refused the move")
            return self._copyuid(c, data)
        typ, data = c.uid("COPY", uid, I._q(dest))
        if typ != "OK":
            raise B.MailError("mail.provider", "the server refused the copy")
        new = self._copyuid(c, data)
        c.uid("STORE", uid, "+FLAGS.SILENT", "(\\Deleted)")
        if has_uidplus:
            c.uid("EXPUNGE", uid)                                   # only this UID, never the whole folder
        return new

    def _run(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        applied: List[str] = []
        failed: List[Dict[str, str]] = []
        moved: Dict[str, str] = {}
        c = self._conn()
        typ, caps_raw = c.capability()
        caps = " ".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in (caps_raw or [])).upper()
        has_move, has_uidplus = " MOVE" in " " + caps, "UIDPLUS" in caps
        for op in ops:
            name = op["op"]
            for mid in op["ids"]:
                try:
                    fh, uv, uid = self.a._split(mid)
                    folder = self.a._by_hash(c, fh)
                    if self.a._status(c, folder).get("uidvalidity", 0) != uv:
                        raise B.MailError("mail.not_found", "the folder was renumbered: refresh the list")
                    c.select(I._q(folder))
                    if name in _FLAG:
                        sign, flag = _FLAG[name]
                        typ, _d = c.uid("STORE", uid, sign + "FLAGS.SILENT", f"({flag})")
                        if typ != "OK":
                            raise B.MailError("mail.provider", "the server refused the change")
                    elif name in ("label_add", "label_remove"):
                        kw = str(op.get("target") or "")
                        if not _KEYWORD.match(kw):
                            raise B.MailError("mail.bad_target", "a label is letters, digits, - or _")
                        c.uid("STORE", uid, ("+" if name == "label_add" else "-") + "FLAGS.SILENT", f"({kw})")
                    else:
                        dest = self._dest(c, op)
                        if dest == folder:
                            applied.append(mid)
                            continue
                        new = self._move(c, uid, dest, has_move, has_uidplus)
                        moved[mid] = f"i:{I._fh(dest)}.{self.a._status(c, dest).get('uidvalidity', 0)}.{new}" if new else ""
                    applied.append(mid)
                except B.MailError as e:
                    failed.append({"id": mid, "code": e.code})
        return {"applied": applied, "failed": failed, "moved": moved}

    async def apply(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        def go() -> Dict[str, Any]:
            with self._lock:
                try:
                    return self._run(ops)
                except (I.imaplib.IMAP4.error, OSError, I.ssl.SSLError, EOFError):
                    self._c = None
                    raise B.MailError("mail.provider", "the mail server did not answer correctly") from None
        return await asyncio.to_thread(go)
