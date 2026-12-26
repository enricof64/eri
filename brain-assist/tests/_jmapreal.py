# SPDX-License-Identifier: MPL-2.0
"""A REAL JMAP server for the conformance run (`jmap_real/stalwart.sh` starts a throwaway Stalwart). Same surface as the
in-repo `FakeJmap` where the shared suite needs it: `add`, `gone`, `calls`, `http`, `stop`. Everything is invented data.

Stalwart advertises URLs built from its configured hostname (`https://mail.example.test/...`), as a server behind a TLS proxy
does. The adapter's origin rule is NOT relaxed for the test: instead `RewriteTransport` plays the part of DNS + the proxy, mapping
that origin to the container's plain-HTTP port, and records every request so the read-only check works as on the fake."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from email import message_from_bytes, policy
from typing import Any, List, Optional

import httpx

HOST = "https://mail.example.test"
SESSION = HOST + "/.well-known/jmap"
USING = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]


def configured() -> bool:
    return bool(os.environ.get("ERI_JMAP_REAL_URL") and os.environ.get("ERI_JMAP_REAL_KEY"))


class RewriteTransport(httpx.AsyncBaseTransport):
    def __init__(self, owner: "RealJmap"):
        self.o = owner
        self.inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        o = self.o
        o.http.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path.rstrip("/").endswith("/jmap"):
            body = json.loads(request.content)
            for name, args, _cid in body["methodCalls"]:
                o.calls.append(name)
                if o.gone and name == "Email/changes":      # the server's own answer to a state it does not know
                    args["sinceState"] = "szzzzzzz"
            request = httpx.Request("POST", request.url, headers={k: v for k, v in request.headers.items() if k.lower() != "content-length"},
                                    content=json.dumps(body).encode())
        url = request.url.copy_with(scheme="http", host=o.base.host, port=o.base.port)
        fwd = httpx.Request(request.method, url, headers=request.headers, content=request.content, extensions=request.extensions)
        return await self.inner.handle_async_request(fwd)


class RealJmap:
    def __init__(self) -> None:
        self.base = httpx.URL(os.environ["ERI_JMAP_REAL_URL"])
        self.key = os.environ["ERI_JMAP_REAL_KEY"]
        self.calls: List[str] = []
        self.http: List[Any] = []
        self.gone = False
        self.account = self._session()["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        self.inbox = next(m["id"] for m in self.api([["Mailbox/get", {"accountId": self.account}, "m"]])[0][1]["list"] if m.get("role") == "inbox")
        self.n = 0

    # the seeding channel is separate from the adapter's: plain HTTP to the container, bearer = the invented API key
    def _req(self, path: str, data: Optional[bytes] = None, ctype: str = "application/json") -> bytes:
        r = urllib.request.Request(str(self.base.copy_with(path=path)), data, {"Authorization": "Bearer " + self.key, "Content-Type": ctype})
        with urllib.request.urlopen(r, timeout=30) as f:
            return f.read()

    def _session(self) -> dict:
        return json.loads(self._req("/jmap/session"))

    def api(self, calls: list) -> list:
        return json.loads(self._req("/jmap/", json.dumps({"using": USING, "methodCalls": calls}).encode()))["methodResponses"]

    def client_kwargs(self) -> dict:
        return {"transport": RewriteTransport(self)}

    def add(self, _eid: str, raw: bytes, mailbox: str = "", keywords=(), thread: Optional[str] = None) -> str:
        from datetime import timezone
        msg = message_from_bytes(raw, policy=policy.default)
        when = msg["Date"].datetime.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        blob = json.loads(self._req(f"/jmap/upload/{self.account}/", raw, "message/rfc822"))["blobId"]
        r = self.api([["Email/import", {"accountId": self.account, "emails": {"x": {
            "blobId": blob, "mailboxIds": {mailbox or self.inbox: True}, "keywords": {k: True for k in keywords}, "receivedAt": when}}}, "i"]])[0][1]
        if "created" not in r:
            raise RuntimeError(f"import refused: {r}")
        eid = r["created"]["x"]["id"]
        self._indexed(eid, str(msg["Subject"] or ""))
        return eid

    def _indexed(self, eid: str, subject: str, seconds: float = 30.0) -> None:
        """Stalwart indexes text in the background: a search right after an import can miss the message for about a second.
        A client must not assume read-your-writes on `text`, `subject`, `from` filters; the run waits until the message is found."""
        end = time.monotonic() + seconds
        while subject:
            ids = self.api([["Email/query", {"accountId": self.account, "filter": {"subject": subject}}, "q"]])[0][1].get("ids") or []
            if eid in ids:
                return
            if time.monotonic() > end:
                raise RuntimeError("the server did not index a message in time")
            time.sleep(0.2)

    def wipe(self) -> None:
        ids = self.api([["Email/query", {"accountId": self.account}, "q"]])[0][1]["ids"]
        if ids:
            self.api([["Email/set", {"accountId": self.account, "destroy": ids}, "d"]])

    def stop(self) -> None:
        self.wipe()


def adapter_for(real: RealJmap):
    """The production adapter, https origin as the server advertises it, the transport standing in for DNS and the TLS proxy."""
    from assist.mailclient import hostpolicy
    from assist.mailclient.adapters.jmap import JmapAdapter, JmapConfig
    # the transport below stands in for DNS: the host policy gets a public-looking answer for the advertised name (test-only seam)
    hostpolicy.resolver = lambda host, port: ["93.184.216.34"]
    ad = JmapAdapter(JmapConfig(SESSION, real.key, own="owner@example.com"))
    ad._client = lambda: httpx.AsyncClient(timeout=ad.cfg.timeout, follow_redirects=False, **real.client_kwargs(),
                                           headers={"Authorization": "Bearer " + ad.cfg.token, "User-Agent": "eri-mail"})
    return ad
