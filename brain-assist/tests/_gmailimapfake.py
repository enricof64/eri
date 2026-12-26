# SPDX-License-Identifier: MPL-2.0
"""A tiny IMAP speaker on loopback that behaves like Gmail where the adapter cares (XOAUTH2, CONDSTORE, X-GM-* items, All Mail)
plus the hostile behaviours the tests need. Invented mail only (example.com), no network beyond 127.0.0.1, no real Google."""
import base64
import json
import re
import socket
import socketserver
import threading
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone
from typing import List, Optional


def eml(frm="Anna Rossi <anna@example.com>", subject="Hello", text="Plain body.", msgid="<a1@example.com>", date="2026-12-01 10:00:00",
        refs=None, atts=()):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = frm, "Owner <owner@example.com>", subject, msgid
    m["Date"] = format_datetime(datetime.strptime(date, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc))
    if refs:
        m["References"] = refs
    m.set_content(text)
    for name, data in atts:
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes()


class Msg:
    def __init__(self, uid, raw, msgid, thrid, labels=(), flags=(), modseq=1, internal="01-Dec-2026 10:00:00 +0000"):
        self.uid, self.raw, self.msgid, self.thrid = uid, raw, msgid, thrid
        self.labels, self.flags, self.modseq, self.internal = list(labels), list(flags), modseq, internal


class State:
    """What the fake Gmail holds. `token` is the only access token it accepts."""

    def __init__(self):
        self.token = "tok-1"
        self.user = "owner@example.com"
        self.uv = 11
        self.all: List[Msg] = []
        self.inbox: List[Msg] = []
        self.sent: List[Msg] = []
        self.modseq = 1
        self.folders = [('(\\HasNoChildren)', "INBOX"), ('(\\HasNoChildren \\Sent)', '"[Gmail]/Sent Mail"'),
                        ('(\\HasChildren \\Noselect)', '"[Gmail]"'), ('(\\HasNoChildren \\All)', '"[Gmail]/All Mail"'),
                        ('(\\HasNoChildren \\Junk)', '"[Gmail]/Spam"'), ('(\\HasNoChildren \\Trash)', '"[Gmail]/Trash"'),
                        ('(\\HasNoChildren)', "Bills")]
        self.log: List[str] = []                    # every command verb seen, e.g. "UID FETCH", "AUTHENTICATE"
        self.tokens_seen: List[str] = []
        self.connections = 0
        self.open_now = 0
        self.max_open = 0
        # behaviours
        self.reject_tokens = 0                       # the next N authentications fail
        self.busy = False
        self.hostile: Optional[str] = None           # huge_literal | drop_mid | bad_fetch | bye | bad_encoding | bad_challenge
        self.no_condstore = False
        self.enable_refused = False                   # announces CONDSTORE but answers BAD to ENABLE
        self.omit_selected = False
        self.all_name = "[Gmail]/All Mail"

    def add(self, raw, msgid, thrid, labels=("\\Inbox",), flags=(), inbox=True):
        uid = len(self.all) + 1
        self.modseq += 1
        m = Msg(uid, raw, msgid, thrid, labels, flags, self.modseq)
        self.all.append(m)
        if inbox:
            self.inbox.append(Msg(len(self.inbox) + 1, raw, msgid, thrid, labels, flags, self.modseq))
        return m


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


class _H(socketserver.StreamRequestHandler):
    def send(self, line: str):
        self.wfile.write(line.encode("utf-8", "replace") + b"\r\n")
        self.wfile.flush()

    def raw(self, b: bytes):
        self.wfile.write(b)
        self.wfile.flush()

    def readline(self) -> Optional[str]:
        b = self.rfile.readline(70000)
        return b.decode("utf-8", "replace").rstrip("\r\n") if b else None

    def handle(self):
        st: State = self.server.state
        st.connections += 1
        st.open_now += 1
        st.max_open = max(st.max_open, st.open_now)
        sel: Optional[List[Msg]] = None
        selname = ""
        authed = False
        try:
            self.send("* OK Gimap ready for requests from 127.0.0.1")
            while True:
                line = self.readline()
                if line is None:
                    return
                tag, _, rest = line.partition(" ")
                verb, _, args = rest.partition(" ")
                v = verb.upper()
                # a client literal ({n}) in the arguments: ask for it, read it, and carry on with the rest of the line
                lit: Optional[bytes] = None
                m = re.search(r"\{(\d+)\}$", args)
                if m:
                    self.send("+ go ahead")
                    lit = self.rfile.read(int(m.group(1)))
                    args = args[:m.start()] + '"' + lit.decode("utf-8", "replace").replace('"', "") + '"' + (self.readline() or "")
                full = v + (" " + args.split(" ", 1)[0].upper() if v == "UID" else "")
                st.log.append(full)
                if v == "CAPABILITY":
                    cap = "IMAP4rev1 UNSELECT IDLE NAMESPACE QUOTA ID XLIST CHILDREN X-GM-EXT-1 UIDPLUS COMPRESS=DEFLATE ENABLE MOVE" \
                          " CONDSTORE ESEARCH UTF8=ACCEPT LIST-EXTENDED LIST-STATUS LITERAL- SPECIAL-USE APPENDLIMIT=35651584"
                    cap = cap if not st.no_condstore else cap.replace(" CONDSTORE", "").replace(" ENABLE", "")
                    self.send(f"* CAPABILITY {cap} AUTH=XOAUTH2 AUTH=OAUTHBEARER")
                    self.send(f"{tag} OK Thats all she wrote!")
                elif v == "AUTHENTICATE":
                    mech = args.strip().upper()
                    self.send("+ ")
                    resp = self.readline() or ""
                    try:
                        payload = base64.b64decode(resp).decode("utf-8", "replace")
                    except Exception:  # noqa: BLE001
                        payload = ""
                    tok = ""
                    if mech == "XOAUTH2":
                        mm = re.fullmatch(r"user=(.*)\x01auth=Bearer (.*)\x01\x01", payload)
                        ok_user = bool(mm) and mm.group(1) == st.user
                        tok = mm.group(2) if mm else ""
                    else:
                        mm = re.fullmatch(r"n,a=(.*),\x01host=imap\.gmail\.com\x01port=993\x01auth=Bearer (.*)\x01\x01", payload)
                        ok_user = bool(mm) and mm.group(1) == st.user
                        tok = mm.group(2) if mm else ""
                    st.tokens_seen.append(tok)
                    if st.busy:
                        self.send(f"{tag} NO [ALERT] Too many simultaneous connections. (Failure)")
                    elif st.reject_tokens > 0 or tok != st.token or not ok_user:
                        st.reject_tokens = max(0, st.reject_tokens - 1)
                        chal = b"\xff\xfe not json" if st.hostile == "bad_challenge" else json.dumps(
                            {"status": "400", "schemes": "Bearer", "scope": "https://mail.google.com/"}).encode()
                        self.send("+ " + base64.b64encode(chal).decode())
                        self.readline()                                     # the client's empty answer
                        self.send(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)")
                    else:
                        authed = True
                        self.send(f"{tag} OK {st.user} authenticated (Success)")
                elif not authed:
                    self.send(f"{tag} BAD not authenticated")
                elif v == "ENABLE":
                    if st.no_condstore or st.enable_refused:
                        self.send(f"{tag} BAD unknown command")
                    else:
                        self.send("* ENABLED CONDSTORE")
                        self.send(f"{tag} OK Success")
                elif v == "LIST":
                    for fl, name in st.folders:
                        self.send(f'* LIST {fl} "/" {name}')
                    self.send(f"{tag} OK Success")
                elif v == "STATUS":
                    name = re.match(r'"((?:[^"\\]|\\.)*)"|(\S+)', args).group(1) or re.match(r'"((?:[^"\\]|\\.)*)"|(\S+)', args).group(2)
                    box = self._box(st, name)
                    if box is None:
                        self.send(f"{tag} NO [NONEXISTENT] Unknown Mailbox (Failure)")
                        continue
                    ms = max([x.modseq for x in box] or [1])
                    self.send(f"* STATUS {_q(name)} (MESSAGES {len(box)} UIDNEXT {len(box) + 1} UIDVALIDITY {st.uv} "
                              f"HIGHESTMODSEQ {ms})")
                    self.send(f"{tag} OK Success")
                elif v in ("EXAMINE", "SELECT"):
                    name = args.strip().strip('"')
                    box = self._box(st, name)
                    if box is None:
                        self.send(f"{tag} NO [NONEXISTENT] Unknown Mailbox (Failure)")
                        continue
                    sel, selname = box, name
                    self.send(f"* {len(box)} EXISTS")
                    self.send(f"{tag} OK [READ-ONLY] {name} selected. (Success)")
                elif v == "UID":
                    sub, _, a2 = args.partition(" ")
                    if sel is None:
                        self.send(f"{tag} BAD no mailbox selected")
                    elif sub.upper() == "SEARCH":
                        self._search(tag, a2, sel)
                    elif sub.upper() == "FETCH":
                        if not self._fetch(tag, a2, sel, st, selname):
                            return
                    else:
                        self.send(f"{tag} NO {sub} refused by the test server")
                elif v == "NOOP":
                    self.send(f"{tag} OK Success")
                elif v == "LOGOUT":
                    self.send("* BYE Logging out")
                    self.send(f"{tag} OK Success")
                    return
                else:
                    self.send(f"{tag} BAD unknown {v}")
        except (ConnectionError, OSError):
            return
        finally:
            st.open_now -= 1

    @staticmethod
    def _box(st: State, name: str) -> Optional[List[Msg]]:
        if name == "INBOX":
            return st.inbox
        if name == st.all_name:
            return st.all
        if name == "[Gmail]/Sent Mail":
            return st.sent
        if name in ("[Gmail]/Spam", "[Gmail]/Trash"):
            return []
        return None

    def _search(self, tag: str, crit: str, box: List[Msg]):
        c = crit.strip()
        hits = list(box)
        m = re.search(r"X-GM-MSGID (\d+)", c)
        if m:
            hits = [x for x in hits if x.msgid == int(m.group(1))]
        m = re.search(r"X-GM-THRID (\d+)", c)
        if m:
            hits = [x for x in hits if x.thrid == int(m.group(1))]
        m = re.search(r'X-GM-LABELS "([^"]*)"', c)
        if m:
            hits = [x for x in hits if m.group(1) in x.labels]
        m = re.search(r'X-GM-RAW "([^"]*)"', c)
        if m:
            words = [w for w in m.group(1).split() if ":" not in w]
            hits = [x for x in hits if all(w.lower() in x.raw.decode("utf-8", "replace").lower() for w in words)]
        if "UNSEEN" in c:
            hits = [x for x in hits if "\\Seen" not in x.flags]
        m = re.search(r"UID (\d+):\*", c)
        if m:
            hits = [x for x in hits if x.uid >= int(m.group(1))]
        self.send("* SEARCH " + " ".join(str(x.uid) for x in hits))
        self.send(f"{tag} OK SEARCH completed (Success)")

    def _fetch(self, tag: str, a2: str, box: List[Msg], st: State, selname: str = "") -> bool:
        setp, _, items = a2.partition(" ")
        since = 0
        mm = re.search(r"\(CHANGEDSINCE (\d+)\)\s*$", items)
        if mm:
            since = int(mm.group(1))
            items = items[:mm.start()].strip()
        uids = set()
        top = max([x.uid for x in box] or [0])
        for part in setp.split(","):
            a, _, b = part.partition(":")
            lo = top if a == "*" else int(a or 0)
            hi = (top if b == "*" else int(b)) if b else lo
            if lo > hi:
                lo, hi = hi, lo
            uids |= set(range(lo, hi + 1))
        if st.hostile == "bye":
            self.send("* BYE server shutting down")
            return False
        n = 0
        for x in box:
            if x.uid not in uids or (since and x.modseq <= since):
                continue
            n += 1
            seq = box.index(x) + 1
            parts = [f"UID {x.uid}"]
            up = items.upper()
            if "FLAGS" in up:
                parts.append("FLAGS (" + " ".join(x.flags) + ")")
            if "RFC822.SIZE" in up:
                parts.append(f"RFC822.SIZE {len(x.raw)}")
            if "INTERNALDATE" in up:
                parts.append(f'INTERNALDATE "{x.internal}"')
            if "X-GM-MSGID" in up:
                parts.append(f"X-GM-MSGID {x.msgid}")
            if "X-GM-THRID" in up:
                parts.append(f"X-GM-THRID {x.thrid}")
            if "X-GM-LABELS" in up:
                labs = x.labels
                if st.omit_selected:                       # reported Gmail quirk: the selected folder's own label is not listed
                    labs = [lb for lb in labs if not ((selname == "INBOX" and lb == "\\Inbox") or (selname.endswith("Sent Mail") and lb == "\\Sent"))]
                parts.append("X-GM-LABELS (" + " ".join(_q(lb) if not lb.startswith("\\") else lb for lb in labs) + ")")
            if "MODSEQ" in up:
                parts.append(f"MODSEQ ({x.modseq})")
            head, _sep, body = x.raw.partition(b"\r\n\r\n")
            if st.hostile == "bad_encoding" and n == 1:
                head = head.replace(b"Subject: Hello", b"Subject: =?utf-8?b?!!notbase64!!?= \xff\xfe\x80 =?bogus-charset?q?abc?=")
            lits = []
            for sec in re.finditer(r"BODY\.PEEK\[([^\]]*)\](<\d+\.\d+>)?", items, re.I):
                name, part = sec.group(1).upper(), sec.group(2) or ""
                if name.startswith("HEADER"):
                    data = head + b"\r\n\r\n"
                    lits.append((f"BODY[{sec.group(1)}]", data))
                elif name == "TEXT":
                    lim = int(re.search(r"\.(\d+)>", part).group(1)) if part else len(body)
                    lits.append(("BODY[TEXT]<0>" if part else "BODY[TEXT]", body[:lim]))
                else:
                    data = x.raw
                    if part:
                        data = data[:int(re.search(r"\.(\d+)>", part).group(1))]
                    lits.append(("BODY[]<0>" if part else "BODY[]", data))
            out = f"* {seq} FETCH ("
            if st.hostile == "bad_fetch" and n == 1:
                # malformed: unbalanced parens, a huge number, a label bomb, a stray NIL UID
                self.send(f"* {seq} FETCH (UID {x.uid} FLAGS (\\Seen X-GM-MSGID 99999999999999999999999 ((((((((((((((")
                self.send(f"* {seq + 100} FETCH (UID NIL X-GM-MSGID abc)")
                self.send(f"* {seq + 101} FETCH (X-GM-MSGID 5 X-GM-LABELS (" + " ".join(['"' + "L" * 5000 + '"'] * 3) + "))")
                continue
            if st.hostile == "huge_literal":
                self.send(out + " ".join(parts) + " BODY[TEXT]<0> {999999999999}")
                return True
            if st.hostile == "drop_mid" and n == 1:
                self.raw((out + " ".join(parts) + " BODY[TEXT]<0> {5000}\r\nabc").encode())
                self.wfile.flush()
                try:
                    self.request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return False
            self.raw((out + " ".join(parts)).encode())
            for name, data in lits:
                self.raw(f" {name} {{{len(data)}}}\r\n".encode() + data)
            self.raw(b")\r\n")
        self.send(f"{tag} OK Success")
        return True


class _Srv(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class FakeGmailImap:
    """`with FakeGmailImap() as srv:` then `srv.factory` builds an unauthenticated plain-socket client on the loopback."""

    def __init__(self):
        self.state = State()
        self.srv = _Srv(("127.0.0.1", 0), _H)
        self.srv.state = self.state
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()

    def factory(self):
        from assist.mailclient.adapters import gmail_imap as G
        class Strict(G._BoundedPlain):
            def uid(self, command, *args):
                # Python 3.14.10's imaplib takes exactly (set, parts) for UID FETCH: a third argument raises ValueError there
                if command.upper() == "FETCH" and len(args) != 2:
                    raise ValueError("not enough/too many values to unpack (3.14.10 imaplib)")
                return super().uid(command, *args)
        return Strict("127.0.0.1", self.port, timeout=10)


def seeded() -> FakeGmailImap:
    f = FakeGmailImap()
    s = f.state
    s.add(eml(subject="Invoice December", msgid="<inv1@example.com>", text="Please pay the invoice."), 1111111111111111111, 2222222222222222222,
          labels=("\\Inbox", "Bills"))
    s.add(eml(frm="Bruno Bianchi <bruno@example.com>", subject="Lunch?", msgid="<lun1@example.com>", text="Lunch on Friday?",
              date="2026-12-02 09:00:00"), 3333333333333333333, 4444444444444444444, labels=("\\Inbox", "\\Important"), flags=("\\Seen",))
    s.add(eml(subject="Re: Lunch?", msgid="<lun2@example.com>", refs="<lun1@example.com>", text="Friday works.", date="2026-12-02 11:00:00"),
          5555555555555555555, 4444444444444444444, labels=("\\Sent",), inbox=False)
    s.add(eml(subject="Old archived note", msgid="<arch1@example.com>", text="Archived, no label.", date="2026-01-05 08:00:00"),
          6666666666666666666, 7777777777777777777, labels=(), flags=("\\Seen",), inbox=False)
    return f
