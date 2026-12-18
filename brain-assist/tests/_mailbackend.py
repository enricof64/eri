# SPDX-License-Identifier: MPL-2.0
"""An in-memory `MailBackend` (read AND write halves) for the ERI Mail slice 2-5 tests (SPEC §941): invented mail at example.test,
no network, deterministic. It records every call, can be told to fail a message or to throttle, and implements the write contract
so the actions, the rules and the backfill can be exercised without a provider."""
from datetime import datetime, timedelta, timezone

from assist.mailclient import backend as B
from _mailfakes import make_eml


class FakeBackend:
    kind = "fake"
    caps = B.CAPS_READ | {"meta_by_id", "labels"}

    def __init__(self, n=0, *, folders=("INBOX",), start="2026-12-01 09:00:00", write=False, own="owner@example.test", spread=False):
        self.own = own
        self.raws = {}           # id -> raw bytes
        self.envs = {}           # id -> Envelope
        self.calls = []
        self.fail = {}           # id -> list of error codes to raise, one per attempt
        self.fail_list = []
        self.write_log = []
        self.seq = 0
        self.added = {}          # id -> seq
        self.write_fail = set()
        self.cap_write = write
        if write:
            self.caps = self.caps | {"write"}
        self.folder_ids = list(folders)
        t0 = datetime.strptime(start, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        for i in range(n):
            self.add(f"f:{i}", subject=f"Invented subject {i}", when=t0 + timedelta(minutes=i), container=folders[i % len(folders)] if spread else "INBOX")

    def add(self, mid, *, subject="Invented subject", frm="Anna Rossi <anna@example.test>", text="Invented body.", when=None,
            container="INBOX", containers=None, size=None, msgid=None, atts=(), seen=False, thread=None, extra=None):
        when = when or datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
        msgid = msgid or f"<{mid.replace(':', '-')}@example.test>"
        raw = make_eml(frm=frm, to=f"Owner <{self.own}>", subject=subject, text=text, msgid=msgid, date=when.strftime("%Y-%m-%d %H:%M:%S"),
                       atts=list(atts), extra=extra)
        name, addr = (frm.split("<")[0].strip(), frm.split("<")[1].rstrip(">")) if "<" in frm else ("", frm)
        e = B.Envelope(id=mid, thread_id=thread or "t-" + mid, from_name=name, from_addr=addr, to=[self.own], subject=subject,
                       snippet=text[:100], date=when.strftime("%Y-%m-%dT%H:%M:%S+00:00"), seen=seen,
                       has_attachment=bool(atts), containers=list(containers or [container]),
                       size=size if size is not None else len(raw), message_id=msgid)
        self.raws[mid], self.envs[mid] = raw, e
        self.seq += 1
        self.added[mid] = self.seq
        return e

    # ── read half ──────────────────────────────────────────────────────────
    async def folders(self):
        out = []
        for f in self.folder_ids:
            role = {"INBOX": "inbox", "SENT": "sent", "SPAM": "spam", "TRASH": "trash", "ARCHIVE": "archive"}.get(f, "none")
            out.append(B.Folder(id=f, name=f.title(), role=role, total=sum(1 for e in self.envs.values() if f in e.containers)))
        return out

    async def list(self, scope, cursor, limit):
        self.calls.append(("list", scope.container, scope.since, scope.until))
        if self.fail_list:
            raise B.MailError(self.fail_list.pop(0))
        items = [e for e in self.envs.values() if (not scope.container or scope.container in e.containers)
                 and (not scope.since or e.date[:10] >= scope.since) and (not scope.until or e.date[:10] < scope.until)
                 and (not scope.unread_only or not e.seen)]
        items.sort(key=lambda e: (e.date, e.id), reverse=True)
        st = B.read_cursor(cursor, scope.key()) or {}
        off = int(st.get("o", 0))
        page = items[off:off + limit]
        nxt = B.make_cursor(scope.key(), {"o": off + limit}) if off + limit < len(items) else None
        return B.Page(page, nxt)

    async def thread(self, thread_id):
        return sorted([e for e in self.envs.values() if e.thread_id == thread_id], key=lambda e: e.date)

    async def message(self, mid, *, fetch="text"):
        if mid not in self.envs:
            raise B.MailError("mail.not_found")
        return B.Message(self.envs[mid])

    async def raw(self, mid):
        self.calls.append(("raw", mid))
        errs = self.fail.get(mid)
        if errs:
            raise B.MailError(errs.pop(0))
        if mid not in self.raws:
            raise B.MailError("mail.not_found")
        return self.raws[mid]

    async def attachment(self, mid, att_id):
        yield b""

    async def search(self, q, cursor, limit):
        return B.Page([], None)

    async def changes(self, since):
        if since is None:
            return B.Changes(cursor=str(self.seq))
        return B.Changes(cursor=str(self.seq), added=[m for m, n in self.added.items() if n > int(since)])

    async def estimate(self):
        return B.Estimate(messages=len(self.envs), threads=len(self.envs), bytes=sum(len(r) for r in self.raws.values()))

    async def sent_container(self):
        return "SENT" if "SENT" in self.folder_ids else None

    # ── write half (SPEC §941.2.4) ─────────────────────────────────────────
    async def apply(self, ops):
        """ops: [{op, ids, target?}] -> {applied: [id], failed: [{id, code}]}"""
        applied, failed = [], []
        for o in ops:
            for mid in o["ids"]:
                if mid in self.write_fail or mid not in self.envs:
                    failed.append({"id": mid, "code": "mail.provider"})
                    continue
                e = self.envs[mid]
                op = o["op"]
                if op == "read":
                    e.seen = True
                elif op == "unread":
                    e.seen = False
                elif op == "star":
                    e.flagged = True
                elif op == "unstar":
                    e.flagged = False
                elif op in ("archive",):
                    e.containers = [c for c in e.containers if c != "INBOX"] + (["ARCHIVE"] if "ARCHIVE" not in e.containers else [])
                elif op == "unarchive":
                    e.containers = ["INBOX"]
                elif op == "trash":
                    e.containers = ["TRASH"]
                elif op == "restore":
                    e.containers = ["INBOX"]
                elif op == "spam":
                    e.containers = ["SPAM"]
                elif op == "not_spam":
                    e.containers = ["INBOX"]
                elif op == "move":
                    e.containers = [o["target"]]
                elif op == "label_add":
                    if o["target"] not in e.containers:
                        e.containers.append(o["target"])
                elif op == "label_remove":
                    e.containers = [c for c in e.containers if c != o["target"]]
                applied.append(mid)
                self.write_log.append((op, mid, o.get("target")))
        return {"applied": applied, "failed": failed}
