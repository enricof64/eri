# SPDX-License-Identifier: MPL-2.0
"""Fakes for the ERI Mail tests (SPEC §941): a Gmail over `httpx.MockTransport` and an IMAP client that records every
command. Synthetic mail only: invented people at example.com, no network, no real mailbox."""
import base64
import json
import re
from email.message import EmailMessage
import email.utils as email_utils
from email.utils import format_datetime
from datetime import datetime, timezone

import httpx


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def make_eml(frm="Anna Rossi <anna@example.com>", to="Owner <owner@example.com>", subject="Hello", text="Plain body.",
             html=None, atts=(), msgid=None, refs=None, date="2026-12-01 10:00:00", cc=None, extra=None, inline=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, subject
    if cc:
        m["Cc"] = cc
    m["Date"] = format_datetime(datetime.strptime(date, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc))
    if msgid:
        m["Message-ID"] = msgid
    if refs:
        m["References"] = refs
        m["In-Reply-To"] = refs.split()[-1]
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(text)
    if html:
        m.add_alternative(html, subtype="html")
        if inline:
            for cid, (mime, data) in inline.items():
                m.get_payload()[-1].add_related(data, *mime.split("/"), cid=f"<{cid}>")
    for name, data, mime in atts:
        m.add_attachment(data, maintype=mime.split("/")[0], subtype=mime.split("/")[1], filename=name)
    return m.as_bytes()


# ── Gmail ────────────────────────────────────────────────────────────────────

class FakeGmail:
    """Gmail's REST, GET only. Anything else is recorded and answered 405 (a test then fails on `writes`)."""

    def __init__(self):
        self.msgs = {}                     # id -> {"raw": bytes, "labels": [...], "thread": str, "ms": int}
        self.order = []
        self.labels = [{"id": "INBOX", "name": "INBOX", "type": "system"}, {"id": "SENT", "name": "SENT", "type": "system"},
                       {"id": "Label_7", "name": "Bills", "type": "user"}]
        self.log = []
        self.writes = []
        self.history = {"history": [], "historyId": "500"}
        self.gone = False

    def add(self, mid, raw, labels=("INBOX", "UNREAD"), thread=None, ms=1764000000000):
        self.msgs[mid] = {"raw": raw, "labels": list(labels), "thread": thread or "t" + mid, "ms": ms}
        self.order.append(mid)
        self.order.sort(key=lambda i: -self.msgs[i]["ms"])

    def _payload(self, mid, full):
        from email import message_from_bytes, policy
        m = self.msgs[mid]
        msg = message_from_bytes(m["raw"], policy=policy.default)
        hs = [{"name": k, "value": str(v)} for k, v in msg.items()]
        d = {"id": mid, "threadId": m["thread"], "labelIds": m["labels"], "snippet": "snippet of " + mid,
             "internalDate": str(m["ms"]), "historyId": "100", "sizeEstimate": len(m["raw"]),
             "payload": {"mimeType": msg.get_content_type(), "headers": hs}}
        if full:
            parts = []
            for i, p in enumerate(msg.walk()):
                if p.is_multipart():
                    continue
                body = p.get_payload(decode=True) or b""
                part = {"mimeType": p.get_content_type(), "headers": [{"name": "Content-ID", "value": p["Content-ID"]}] if p["Content-ID"] else [],
                        "filename": p.get_filename() or "", "body": {"size": len(body)}}
                if p.get_filename():
                    part["body"]["attachmentId"] = f"AT{mid}_{i}"
                else:
                    part["body"]["data"] = b64u(body)
                if p["Content-ID"] and p.get_content_type().startswith("image/"):
                    part["body"] = {"size": len(body), "attachmentId": f"AT{mid}_{i}"}
                parts.append(part)
            d["payload"]["parts"] = parts
        return d

    def _att(self, mid, aid):
        from email import message_from_bytes, policy
        msg = message_from_bytes(self.msgs[mid]["raw"], policy=policy.default)
        for i, p in enumerate(msg.walk()):
            if aid == f"AT{mid}_{i}":
                return p.get_payload(decode=True) or b""
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/gmail/v1/users/me")
        q = dict(request.url.params.multi_items()) if False else {}
        params = {}
        for k, v in request.url.params.multi_items():
            params.setdefault(k, []).append(v)
        self.log.append((request.method, path, params))
        if request.method != "GET":
            self.writes.append((request.method, path))
            return httpx.Response(405, json={"error": {"code": 405}})
        if path == "/profile":
            return httpx.Response(200, json={"emailAddress": "owner@example.com", "historyId": "500",
                                             "messagesTotal": len(self.msgs), "threadsTotal": len({m["thread"] for m in self.msgs.values()})})
        if path == "/labels":
            return httpx.Response(200, json={"labels": self.labels})
        if path == "/messages":
            ids = list(self.order)
            for lab in params.get("labelIds", []):
                ids = [i for i in ids if lab in self.msgs[i]["labels"]]
            if not (set(params.get("labelIds", [])) & {"SPAM", "TRASH"}) and not params.get("includeSpamTrash"):
                ids = [i for i in ids if not ({"SPAM", "TRASH"} & set(self.msgs[i]["labels"]))]
            for w in (params.get("q", [""])[0]).split():
                if w == "is:unread":
                    ids = [i for i in ids if "UNREAD" in self.msgs[i]["labels"]]
                elif w == "has:attachment":
                    ids = [i for i in ids if b"filename=" in self.msgs[i]["raw"]]
                elif re.match(r"^(from|to|subject):", w):
                    key, _, val = w.partition(":")
                    from email import message_from_bytes, policy as _p
                    ids = [i for i in ids if val.strip('"').lower() in str(message_from_bytes(self.msgs[i]["raw"], policy=_p.default)[key] or "").lower()]
                elif ":" not in w:
                    ids = [i for i in ids if w.strip('"').lower().encode() in self.msgs[i]["raw"].lower()]
            n = int(params.get("maxResults", ["100"])[0])
            start = int(params.get("pageToken", ["0"])[0] or 0)
            page = ids[start:start + n]
            out = {"messages": [{"id": i, "threadId": self.msgs[i]["thread"]} for i in page]}
            if start + n < len(ids):
                out["nextPageToken"] = str(start + n)
            return httpx.Response(200, json=out)
        m = re.fullmatch(r"/messages/([A-Za-z0-9_-]+)", path)
        if m:
            mid = m.group(1)
            if mid not in self.msgs:
                return httpx.Response(404, json={"error": {"code": 404}})
            fmt = params.get("format", ["metadata"])[0]
            if fmt == "raw":
                return httpx.Response(200, json={"id": mid, "raw": b64u(self.msgs[mid]["raw"])})
            return httpx.Response(200, json=self._payload(mid, fmt == "full"))
        m = re.fullmatch(r"/messages/([A-Za-z0-9_-]+)/attachments/([A-Za-z0-9_-]+)", path)
        if m:
            data = self._att(m.group(1), m.group(2))
            return httpx.Response(200 if data is not None else 404, json={"size": len(data or b""), "data": b64u(data or b"")})
        m = re.fullmatch(r"/threads/([A-Za-z0-9_-]+)", path)
        if m:
            ms = [self._payload(i, False) for i in self.order if self.msgs[i]["thread"] == m.group(1)]
            return httpx.Response(200 if ms else 404, json={"id": m.group(1), "messages": ms})
        if path == "/history":
            return httpx.Response(404, json={"error": {"code": 404}}) if self.gone else httpx.Response(200, json=self.history)
        return httpx.Response(404, json={"error": {"code": 404}})


def install_gmail(monkeypatch, fake):
    from assist import gmail_api, gmail_token

    async def tok(user, account, fresh=False, use="read"):
        fake.token_uses = getattr(fake, "token_uses", []) + [use]
        return "test-access-token"
    monkeypatch.setattr(gmail_token, "fetch_token", tok)
    monkeypatch.setattr(gmail_api, "http_client",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), timeout=5))


# ── IMAP ─────────────────────────────────────────────────────────────────────

class FakeImap:
    """What an `imaplib` client returns, from in-memory folders, and a record of every command that reached the
    'server' (`log`: verb strings). A write verb in `log` fails the read-only tests."""

    def __init__(self, folders=None):
        # name -> {"uv": int, "flags": [...], "msgs": {uid: (raw, [flags])}}
        self.folders = folders or {"INBOX": {"uv": 7, "flags": [], "msgs": {}}}
        self.log = []
        self.arrival = {}               # uid -> an INTERNALDATE ("01-Dec-2026 10:00:00 +0000") different from the Date header
        self.literal = None
        self.selected = None
        self.readonly = None
        self.logged_out = False
        # "malice knobs": every one is off by default, and a test turns on exactly what it wants to see survived
        self.fail_uids = {}             # uid -> "NO" (tagged NO answer) | "BAD" (raises, as imaplib does on a tagged BAD)
        self.drop_on_fetch = 0          # the Nth FETCH (1-based) loses the connection (imaplib.IMAP4.abort)
        self.truncate_literals = False  # literals come back shorter than announced
        self.uv_bump_after_status = 0   # after N STATUS calls the folder's UIDVALIDITY changes (renumbered)
        self.slow_s = 0.0               # seconds each FETCH takes
        self.fetches = []               # the uid set of every FETCH, to count round trips
        self._n_fetch = self._n_status = 0
        # "sync knobs" (M3): what a server may announce and do while a client waits. All off by default, so `capability()`
        # still says `IMAP4rev1 UIDPLUS` and a client that never asks for more sees the server it always saw.
        self.caps_extra = ()            # e.g. ("IDLE", "ENABLE", "CONDSTORE", "QRESYNC"): appended to CAPABILITY
        self.idle_events = []           # what each IDLE answers, in order: True = «something changed», False = quiet timeout
        self.idle_drop = 0              # the Nth IDLE (1-based) loses the connection (imaplib.IMAP4.abort)
        self._n_idle = 0
        self.idle_seconds = []          # the wait each IDLE was asked for
        self.modseq = 1                 # the server-wide HIGHESTMODSEQ; every flag change or expunge made through the helpers bumps it
        self.msg_modseq = {}            # (folder, uid) -> modseq of its last change
        self.vanished_log = []          # (modseq, folder, uid) of expunges made through `expunge_msg`
        self._pending_vanished = []
        self.enabled = []               # what the client ENABLEd

    def add(self, folder, uid, raw, flags=("\\Seen",)):
        self.folders[folder]["msgs"][uid] = (raw, list(flags))

    def add_duplicate(self, folder, uid, of_uid, other_folder=None):
        """The same Message-ID again (a copy in another folder, or a second delivery): the raw bytes are shared."""
        self.folders[folder]["msgs"][uid] = (self.folders[other_folder or folder]["msgs"][of_uid][0], ["\\Seen"])

    def login(self, u, p):
        self.log.append("LOGIN")
        return "OK", [b"ok"]

    def capability(self):
        self.log.append("CAPABILITY")
        return "OK", [" ".join(("IMAP4rev1", "UIDPLUS") + tuple(self.caps_extra)).encode()]

    # ── server-side changes made «by someone else» (another client), and the CONDSTORE/QRESYNC/IDLE side of the server ──
    def change_flags(self, folder, uid, flags):
        raw, _old = self.folders[folder]["msgs"][uid]
        self.folders[folder]["msgs"][uid] = (raw, list(flags))
        self.modseq += 1
        self.msg_modseq[(folder, uid)] = self.modseq

    def expunge_msg(self, folder, uid):
        del self.folders[folder]["msgs"][uid]
        self.modseq += 1
        self.vanished_log.append((self.modseq, folder, uid))

    def enable(self, cap):
        self.log.append("ENABLE " + cap)
        self.enabled.append(cap)
        return "OK", [b"ENABLED"]

    def response(self, code):
        if code.upper() == "VANISHED":
            out, self._pending_vanished = self._pending_vanished, []
            return code, ([("(EARLIER) " + ",".join(str(u) for u in out)).encode()] if out else [None])
        return code, [None]

    def idle_wait(self, seconds):
        self.log.append("IDLE")
        self._n_idle += 1
        self.idle_seconds.append(seconds)
        if self.idle_drop and self._n_idle == self.idle_drop:
            import imaplib
            raise imaplib.IMAP4.abort("socket error: EOF")
        return bool(self.idle_events.pop(0)) if self.idle_events else False

    def noop(self):
        self.log.append("NOOP")
        return "OK", []

    def logout(self):
        self.log.append("LOGOUT")
        self.logged_out = True
        return "BYE", []

    def list(self, *a):
        self.log.append("LIST")
        out = []
        for name, f in self.folders.items():
            out.append(f'({" ".join(f["flags"])}) "/" "{name}"'.encode())
        return "OK", out

    def status(self, name, items):
        self.log.append("STATUS")
        f = self.folders[name.strip('"')]
        self._n_status += 1
        if self.uv_bump_after_status and self._n_status > self.uv_bump_after_status:
            f["uv"] += 1
            self.uv_bump_after_status = 0
        n = len(f["msgs"])
        un = sum(1 for _r, fl in f["msgs"].values() if "\\Seen" not in fl)
        nxt = (max(f["msgs"]) + 1) if f["msgs"] else 1
        ms = f" HIGHESTMODSEQ {self.modseq}" if "HIGHESTMODSEQ" in items.upper() else ""
        return "OK", [f'"{name.strip(chr(34))}" (MESSAGES {n} UIDNEXT {nxt} UIDVALIDITY {f["uv"]} UNSEEN {un}{ms})'.encode()]

    def select(self, name, readonly=False):
        self.log.append("EXAMINE" if readonly else "SELECT")
        self.selected, self.readonly = name.strip('"'), readonly
        return "OK", [str(len(self.folders[self.selected]["msgs"])).encode()]

    # criteria: a tiny evaluator over the tokens
    def _match(self, tokens, raw, flags, uid):
        from email import message_from_bytes, policy
        msg = message_from_bytes(raw, policy=policy.default)
        i = 0
        ok = True
        lit = self.literal

        def hay(field):
            return {"TEXT": raw.decode("utf-8", "replace"), "FROM": str(msg["From"]), "TO": str(msg["To"]),
                    "SUBJECT": str(msg["Subject"])}[field].lower()

        def term(t, last):
            if last and lit is not None:
                return lit.decode().lower()
            return t.strip('"').lower()

        def parse(i):
            t = tokens[i].upper()
            if t == "ALL":
                return True, i + 1
            if t == "UNSEEN":
                return "\\Seen" not in flags, i + 1
            if t in ("SINCE", "BEFORE"):
                return True, i + 2
            if t == "UID":
                lo = int(tokens[i + 1].split(":")[0])
                return uid >= lo, i + 2
            if t in ("TEXT", "FROM", "TO", "SUBJECT"):
                return term(tokens[i + 1], i + 1 == len(tokens) - 1 and False) in hay(t), i + 2
            if t == "HEADER":
                name, val = tokens[i + 1].upper(), tokens[i + 2].strip('"').lower()
                return val in str(msg[name] or "").lower(), i + 3
            if t == "OR":
                a, j = parse(i + 1)
                b, k = parse(j)
                return a or b, k
            return True, i + 1
        while i < len(tokens):
            if tokens[i].upper() == "CHARSET":
                i += 2
                continue
            # a literal term sits as the LAST bare field token: handle `FIELD` with the literal as its value
            if tokens[i].upper() in ("TEXT", "FROM", "TO", "SUBJECT") and i == len(tokens) - 1 and lit is not None:
                ok = ok and lit.decode().lower() in hay(tokens[i].upper())
                i += 1
                continue
            r, i = parse(i)
            ok = ok and r
        return ok

    def uid(self, cmd, *args):
        cmd = cmd.upper()
        self.log.append("UID " + cmd)
        f = self.folders[self.selected]
        if cmd == "SEARCH":
            hits = [str(u) for u, (raw, fl) in sorted(f["msgs"].items()) if self._match(list(args), raw, fl, u)]
            return "OK", [" ".join(hits).encode()]
        if cmd == "FETCH" and "CHANGEDSINCE" in str(args[1]):
            since = int(re.search(r"CHANGEDSINCE (\d+)", str(args[1])).group(1))
            hi = int(str(args[0]).split(":")[-1])
            self.fetches.append(["changedsince", since])
            if "VANISHED" in str(args[1]):
                self._pending_vanished = [u for ms, fo, u in self.vanished_log if fo == self.selected and ms > since]
            out = []
            for n, (u, (_raw, fl)) in enumerate(sorted(f["msgs"].items()), 1):
                m = self.msg_modseq.get((self.selected, u), 0)
                if u <= hi and m > since:
                    out.append(f"{n} (UID {u} FLAGS ({' '.join(fl)}) MODSEQ ({m}))".encode())
            return "OK", out
        if cmd == "FETCH":
            uids = [int(x) for x in str(args[0]).split(",") if x]
            spec = str(args[1])
            self.fetches.append(list(uids))
            self._n_fetch += 1
            if self.slow_s:
                import time as _t
                _t.sleep(self.slow_s)
            if self.drop_on_fetch and self._n_fetch == self.drop_on_fetch:
                import imaplib
                raise imaplib.IMAP4.abort("socket error: EOF")
            for u in uids:
                if u in self.fail_uids:
                    if self.fail_uids[u] == "BAD":
                        import imaplib
                        raise imaplib.IMAP4.error("UID command error: BAD [CLIENTBUG] cannot parse")
                    return "NO", [b"[SERVERBUG] temporary failure on this message"]
            out = []
            for n, u in enumerate(uids, 1):
                if u not in f["msgs"]:
                    continue
                raw, fl = f["msgs"][u]
                head, _, body = raw.partition(b"\r\n\r\n")
                if not _:
                    head, _, body = raw.partition(b"\n\n")
                from email import message_from_bytes, policy as _p
                dt = email_utils.parsedate_to_datetime(str(message_from_bytes(raw, policy=_p.default)["Date"])).astimezone(timezone.utc)
                idate = self.arrival.get(u) or f"{dt.strftime('%d-%b-%Y %H:%M:%S')} +0000"
                attrs = f"UID {u} FLAGS ({' '.join(fl)}) RFC822.SIZE {len(raw)} INTERNALDATE \"{idate}\""
                if "HEADER.FIELDS" in spec:
                    out.append((f"{n} ({attrs} BODY[HEADER.FIELDS (FROM)] {{{len(head)}}}".encode(), head + b"\r\n\r\n"))
                    m = re.search(r"BODY\.PEEK\[TEXT\]<0\.(\d+)>", spec)
                    if m:
                        part = body[: int(m.group(1))]
                        out.append((f" BODY[TEXT]<0> {{{len(part)}}}".encode(), part))
                    out.append(b")")
                else:
                    m = re.search(r"<0\.(\d+)>", spec)
                    full = raw[: int(m.group(1))] if m else raw
                    out.append((f"{n} ({attrs} BODY[]<0> {{{len(full)}}}".encode(), full))
                    out.append(b")")
            if self.truncate_literals:
                out = [(it[0], it[1][: max(1, len(it[1]) // 2)]) if isinstance(it, tuple) else it for it in out]
            return "OK", out
        raise AssertionError("unexpected UID verb " + cmd)

    # anything else would reach the server: record it and fail loudly
    def store(self, *a, **k):
        self.log.append("STORE")

    def copy(self, *a, **k):
        self.log.append("COPY")

    def expunge(self, *a, **k):
        self.log.append("EXPUNGE")

    def append(self, *a, **k):
        self.log.append("APPEND")


WRITE_VERBS = {"STORE", "COPY", "MOVE", "EXPUNGE", "APPEND", "DELETE", "RENAME", "CREATE", "SELECT", "UID STORE",
               "UID COPY", "UID MOVE", "UID EXPUNGE"}
