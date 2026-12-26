# SPDX-License-Identifier: MPL-2.0
"""A minimal in-repo JMAP server (RFC 8620 core + RFC 8621 mail, the read subset plus EventSource push) for the tests.

It speaks real HTTP on 127.0.0.1 (a stdlib `ThreadingHTTPServer`), so the adapter is tested over a socket and the push latency
is measured for real. Synthetic mail only. It records every method call (`calls`) so a test can prove that a read connection never
issued a `*/set`. Nothing here is a mail server: no delivery, no auth beyond one bearer token, one account.
"""
from __future__ import annotations

import hashlib
import json
import queue
import threading
import time
from datetime import datetime, timezone
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

TOKEN = "test-token"
ACCOUNT = "a1"
CORE = "urn:ietf:params:jmap:core"
MAIL = "urn:ietf:params:jmap:mail"
SUBMISSION = "urn:ietf:params:jmap:submission"

ROLES = {"INBOX": ("Inbox", "inbox"), "Sent": ("Sent", "sent"), "Drafts": ("Drafts", "drafts"), "Trash": ("Trash", "trash"),
         "Junk": ("Junk", "junk")}


def _thread_key(msg) -> str:
    refs = (msg.get("References") or "").split()
    root = (refs[0] if refs else msg.get("In-Reply-To") or msg.get("Message-ID") or msg.get("Subject") or "").strip().lower()
    return "T" + hashlib.sha1(root.encode()).hexdigest()[:10]


def _resolve(value: Any, path: str) -> Any:
    """The tiny subset of JSON Pointer a back-reference needs: `/ids`, `/list/*/emailIds`."""
    cur = [value]
    for seg in [s for s in path.split("/") if s]:
        nxt: List[Any] = []
        for c in cur:
            if seg == "*":
                nxt.extend(c if isinstance(c, list) else [])
            elif isinstance(c, dict) and seg in c:
                nxt.append(c[seg])
        cur = nxt
    out: List[Any] = []
    for c in cur:
        out.extend(c if isinstance(c, list) else [c])
    return out


class FakeJmap:
    def __init__(self) -> None:
        self.emails: Dict[str, Dict[str, Any]] = {}
        self.order: List[str] = []
        self.state = 1
        self.changelog: List[Any] = []           # (state, "created"|"updated"|"destroyed", id)
        self.relative = False                    # the session answers relative URLs (Stalwart does)
        self.wellknown_redirect = ""            # `/.well-known/jmap` answers 307 to this location
        self.gone = False                        # `Email/changes` answers cannotCalculateChanges
        self.calls: List[str] = []               # JMAP method names, in order
        self.http: List[Any] = []                # (HTTP method, path)
        self.identities = [{"id": "id1", "email": "owner@example.com", "name": "Owner", "mayDelete": False},
                           {"id": "id2", "email": "info@example.com", "name": "Info desk", "mayDelete": True}]
        self._subs: List["queue.Queue[Any]"] = []
        self._lock = threading.Lock()
        self.server: Optional[ThreadingHTTPServer] = None
        self.url = ""

    # ── data ────────────────────────────────────────────────────────────────
    def add(self, eid: str, raw: bytes, mailbox: str = "INBOX", keywords=(), thread: Optional[str] = None) -> None:
        msg = message_from_bytes(raw, policy=policy.default)
        try:
            when = msg["Date"].datetime.astimezone(timezone.utc)
        except Exception:  # noqa: BLE001
            when = datetime.now(timezone.utc)
        with self._lock:
            self.emails[eid] = {"raw": raw, "blobId": "B" + eid, "threadId": thread or _thread_key(msg), "mailboxIds": {mailbox: True},
                                "keywords": {k: True for k in keywords}, "receivedAt": when.strftime("%Y-%m-%dT%H:%M:%SZ")}
            self.order.append(eid)
            self._bump("created", eid)

    def set_keyword(self, eid: str, kw: str, on: bool = True) -> None:
        with self._lock:
            (self.emails[eid]["keywords"].__setitem__(kw, True) if on else self.emails[eid]["keywords"].pop(kw, None))
            self._bump("updated", eid)

    def destroy(self, eid: str) -> None:
        with self._lock:
            self.emails.pop(eid, None)
            self.order.remove(eid)
            self._bump("destroyed", eid)

    def _bump(self, kind: str, eid: str) -> None:
        self.state += 1
        self.changelog.append((self.state, kind, eid))
        ev = {"@type": "StateChange", "changed": {ACCOUNT: {"Email": f"s{self.state}", "Thread": f"s{self.state}"}}}
        for q in list(self._subs):
            q.put(ev)

    # ── JMAP methods ────────────────────────────────────────────────────────
    def _email_json(self, eid: str) -> Dict[str, Any]:
        e = self.emails[eid]
        msg = message_from_bytes(e["raw"], policy=policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        try:
            preview = " ".join(str(body.get_content()).split())[:256] if body is not None else ""
        except Exception:  # noqa: BLE001
            preview = ""
        has_att = any(p.get_filename() for p in msg.walk())
        heads = [{"name": k, "value": " " + v.replace("\r\n", "").replace("\n", "")} for k, v in
                 ((k, msg.get(k) and str(msg.get(k))) for k in dict.fromkeys(msg.keys())) if v is not None]
        return {"id": eid, "blobId": e["blobId"], "threadId": e["threadId"], "mailboxIds": dict(e["mailboxIds"]),
                "keywords": dict(e["keywords"]), "size": len(e["raw"]), "receivedAt": e["receivedAt"], "preview": preview,
                "hasAttachment": has_att, "headers": heads}

    def _match(self, eid: str, f: Dict[str, Any]) -> bool:
        if f.get("operator") == "AND":
            return all(self._match(eid, c) for c in f.get("conditions") or [])
        e = self.emails[eid]
        msg = message_from_bytes(e["raw"], policy=policy.default)
        if "inMailbox" in f and f["inMailbox"] not in e["mailboxIds"]:
            return False
        if "after" in f and e["receivedAt"] < f["after"]:
            return False
        if "before" in f and e["receivedAt"] >= f["before"]:
            return False
        if f.get("hasKeyword") and f["hasKeyword"] not in e["keywords"]:
            return False
        if f.get("notKeyword") and f["notKeyword"] in e["keywords"]:
            return False
        if "hasAttachment" in f and bool(f["hasAttachment"]) != any(p.get_filename() for p in msg.walk()):
            return False
        for k, hdr in (("from", "From"), ("to", "To"), ("subject", "Subject")):
            if k in f and f[k].lower() not in str(msg.get(hdr) or "").lower():
                return False
        if "text" in f and f["text"].lower().encode() not in e["raw"].lower():
            return False
        if "header" in f and f["header"][1] != str(msg.get(f["header"][0]) or ""):
            return False
        return True

    def method(self, name: str, a: Dict[str, Any]) -> Any:
        self.calls.append(name)
        if name == "Mailbox/get":
            lst = []
            for mid, (nm, role) in ROLES.items():
                ids = [i for i in self.order if mid in self.emails[i]["mailboxIds"]]
                lst.append({"id": mid, "name": nm, "role": role, "totalEmails": len(ids),
                            "unreadEmails": sum(1 for i in ids if "$seen" not in self.emails[i]["keywords"]), "sortOrder": 1})
            return {"accountId": ACCOUNT, "state": f"s{self.state}", "list": lst, "notFound": []}
        if name == "Mailbox/changes":
            return {"accountId": ACCOUNT, "oldState": a.get("sinceState"), "newState": f"s{self.state}", "hasMoreChanges": False,
                    "created": [], "updated": [], "destroyed": []}
        if name == "Email/query":
            f = a.get("filter") or {}
            ids = sorted((i for i in self.order if self._match(i, f)), key=lambda i: (self.emails[i]["receivedAt"], i), reverse=True)
            pos, lim = int(a.get("position") or 0), int(a.get("limit") or 100)
            return {"accountId": ACCOUNT, "queryState": f"s{self.state}", "canCalculateChanges": False, "position": pos,
                    "ids": ids[pos:pos + lim], "total": len(ids)}
        if name == "Email/get":
            ids = a.get("ids")
            if ids is None:
                ids = list(self.order)
            props = a.get("properties")
            out, nf = [], []
            for i in ids:
                if i in self.emails:
                    d = self._email_json(i)
                    out.append({k: v for k, v in d.items() if k == "id" or not props or k in props})
                else:
                    nf.append(i)
            return {"accountId": ACCOUNT, "state": f"s{self.state}", "list": out, "notFound": nf}
        if name == "Email/changes":
            try:
                since = int(str(a.get("sinceState"))[1:])
            except ValueError:               # a state the server never issued: Stalwart says invalidArguments, not cannotCalculateChanges
                return ("error", {"type": "invalidArguments", "description": "invalid JMAP State"})
            if self.gone or since > self.state:
                return ("error", {"type": "cannotCalculateChanges"})
            created = [i for s, k, i in self.changelog if s > since and k == "created"]
            destroyed = [i for s, k, i in self.changelog if s > since and k == "destroyed"]
            updated = [i for s, k, i in self.changelog if s > since and k == "updated" and i not in created and i not in destroyed]
            return {"accountId": ACCOUNT, "oldState": a["sinceState"], "newState": f"s{self.state}", "hasMoreChanges": False,
                    "created": [i for i in created if i not in destroyed], "updated": updated, "destroyed": destroyed}
        if name == "Thread/get":
            lst, nf = [], []
            for t in a.get("ids") or []:
                ids = sorted((i for i in self.order if self.emails[i]["threadId"] == t), key=lambda i: self.emails[i]["receivedAt"])
                (lst if ids else nf).append({"id": t, "emailIds": ids} if ids else t)
            return {"accountId": ACCOUNT, "state": f"s{self.state}", "list": lst, "notFound": nf}
        if name == "Email/set":
            if a.get("create") or a.get("destroy"):
                return ("error", {"type": "forbidden"})                       # the writer never sends these: the fake refuses them
            updated, not_updated = {}, {}
            for eid, patch in (a.get("update") or {}).items():
                if eid not in self.emails:
                    not_updated[eid] = {"type": "notFound"}
                    continue
                e = self.emails[eid]
                new_boxes = None
                for k, v in patch.items():
                    if k == "mailboxIds":
                        new_boxes = dict(v)
                    elif k.startswith("keywords/"):
                        (e["keywords"].__setitem__(k[9:], True) if v else e["keywords"].pop(k[9:], None))
                    else:
                        not_updated[eid] = {"type": "invalidProperties", "properties": [k]}
                if eid in not_updated:
                    continue
                if new_boxes is not None:
                    if not new_boxes or any(b not in ROLES for b in new_boxes):
                        not_updated[eid] = {"type": "invalidProperties", "properties": ["mailboxIds"]}
                        continue
                    e["mailboxIds"] = new_boxes
                self._bump("updated", eid)
                updated[eid] = None
            return {"accountId": ACCOUNT, "oldState": f"s{self.state - len(updated)}", "newState": f"s{self.state}",
                    "updated": updated, "notUpdated": not_updated}
        if name == "Identity/get":
            return {"accountId": ACCOUNT, "state": "i1", "list": list(self.identities), "notFound": []}
        return ("error", {"type": "unknownMethod"})

    def api(self, body: Dict[str, Any]) -> Dict[str, Any]:
        out: List[Any] = []
        for name, args, cid in body.get("methodCalls") or []:
            args = dict(args)
            for k in [k for k in args if k.startswith("#")]:
                ref = args.pop(k)
                prev = next((r for r in out if r[2] == ref["resultOf"]), None)
                args[k[1:]] = _resolve(prev[1], ref["path"]) if prev else []
            res = self.method(name, args)
            out.append(list(res) + [cid] if isinstance(res, tuple) else [name, res, cid])
        return {"methodResponses": out, "sessionState": "ss1"}

    # ── HTTP ────────────────────────────────────────────────────────────────
    def session(self) -> Dict[str, Any]:
        s = self._session()
        if self.relative:
            for k in ("apiUrl", "downloadUrl", "uploadUrl", "eventSourceUrl"):
                s[k] = s[k][len(self.url):]
        return s

    def _session(self) -> Dict[str, Any]:
        return {"capabilities": {CORE: {"maxSizeRequest": 10_000_000}, MAIL: {}, SUBMISSION: {}},
                "accounts": {ACCOUNT: {"name": "owner@example.com", "isPersonal": True, "accountCapabilities": {MAIL: {}, SUBMISSION: {}}}},
                "primaryAccounts": {MAIL: ACCOUNT, SUBMISSION: ACCOUNT}, "username": "owner@example.com",
                "apiUrl": self.url + "/api", "downloadUrl": self.url + "/dl/{accountId}/{blobId}/{name}?accept={type}",
                "uploadUrl": self.url + "/up/{accountId}/", "eventSourceUrl": self.url + "/events/?types={types}&closeafter={closeafter}&ping={ping}",
                "state": "ss1"}

    def start(self) -> "FakeJmap":
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a: Any) -> None:
                pass

            def _auth(self) -> bool:
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    self._json(401, {"type": "about:blank", "status": 401})
                    return False
                return True

            def _json(self, code: int, obj: Any) -> None:
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self) -> None:  # noqa: N802
                u = urlparse(self.path)
                fake.http.append(("GET", u.path))
                if not self._auth():
                    return
                if u.path == "/.well-known/jmap" and fake.wellknown_redirect:
                    self.send_response(307)
                    self.send_header("Location", fake.wellknown_redirect)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if u.path in ("/.well-known/jmap", "/jmap/session"):
                    return self._json(200, fake.session())
                if u.path.startswith("/dl/"):
                    bid = u.path.split("/")[3]
                    e = next((x for x in fake.emails.values() if x["blobId"] == bid), None)
                    if e is None:
                        return self._json(404, {"status": 404})
                    self.send_response(200)
                    self.send_header("Content-Type", "message/rfc822")
                    self.send_header("Content-Length", str(len(e["raw"])))
                    self.end_headers()
                    self.wfile.write(e["raw"])
                    return
                if u.path.startswith("/events/"):
                    return self._events(parse_qs(u.query))
                self._json(404, {"status": 404})

            def do_POST(self) -> None:  # noqa: N802
                fake.http.append(("POST", self.path))
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b"{}"
                if not self._auth():
                    return
                if self.path != "/api":
                    return self._json(404, {"status": 404})
                self._json(200, fake.api(json.loads(body)))

            def _events(self, q: Dict[str, List[str]]) -> None:
                ping = int((q.get("ping") or ["0"])[0] or 0)
                sub: "queue.Queue[Any]" = queue.Queue()
                fake._subs.append(sub)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    self.wfile.write(b": open\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            ev = sub.get(timeout=ping or 30)
                        except queue.Empty:
                            self.wfile.write(b"event: ping\ndata: {\"interval\": %d}\n\n" % ping)
                            self.wfile.flush()
                            continue
                        if ev is None:
                            break
                        self.wfile.write(b"event: state\ndata: " + json.dumps(ev).encode() + b"\n\n")
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    if sub in fake._subs:
                        fake._subs.remove(sub)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        for q in list(self._subs):
            q.put(None)
        time.sleep(0.05)
        if self.server:
            self.server.shutdown()
            self.server.server_close()
