# SPDX-License-Identifier: MPL-2.0
"""JMAP adapter of ERI Mail (SPEC §941.2.3), READ ONLY: a `MailBackend` over RFC 8620 (core) and RFC 8621 (mail).

Methods used: `Mailbox/get`, `Mailbox/changes`, `Email/query`, `Email/get`, `Email/changes`, `Thread/get`, `Identity/get`, the blob
download, and the EventSource push (`watch`). A guard refuses every other method name before the request leaves, so a bug here
can never become a `*/set` (the write half is a separate module, as for the other adapters). Sending is not here: it lives in
the Rust sender (`eri-mail-send`, `jmap.rs`).

Ids: message `j:<JMAP email id>`, thread = the server's `threadId`. Mailboxes are `Folder(kind="folder")`. Opt-in: nothing
builds this adapter unless a mailbox is configured for it. The server's URLs must share the session URL's origin (no redirect is
followed and a session that points elsewhere is refused), and plain HTTP is accepted only with `allow_http` (loopback tests).
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit

import httpx

from .. import backend as B
from .. import query as Q
from .. import threads as T
from . import mime as M
from ... import mail_text, mail_triage

CORE = "urn:ietf:params:jmap:core"
MAIL = "urn:ietf:params:jmap:mail"
SUBMISSION = "urn:ietf:params:jmap:submission"
MAX_RAW = 50_000_000
ID_RX = re.compile(r"^[A-Za-z0-9_-]{1,255}$")
READ_METHOD = re.compile(r"^(Mailbox|Email|Thread|Identity)/(get|query|changes|queryChanges)$")
LIST_PROPS = ["id", "threadId", "mailboxIds", "keywords", "size", "receivedAt", "preview", "hasAttachment", "headers"]
_ROLE = {"inbox": "inbox", "sent": "sent", "drafts": "drafts", "trash": "trash", "junk": "spam", "archive": "archive",
         "all": "all", "important": "important", "flagged": "starred"}


@dataclass(frozen=True)
class JmapConfig:
    session_url: str                          # https://host/.well-known/jmap (or the server's own session resource)
    token: str                                # a bearer token (`jmap_token`), sealed by the caller, never logged
    own: str = ""
    allow_http: bool = False                  # tests on loopback only
    timeout: float = 20.0


def name_of(calls: List[List[Any]], cid: str) -> str:
    return next((str(c[0]) for c in calls if c[2] == cid), "")


class _Stale(Exception):
    """`cannotCalculateChanges`: the cursor is too old, the caller must resync."""


def _mid(mid: str) -> str:
    if not mid.startswith("j:") or not ID_RX.match(mid[2:]):
        raise B.MailError("mail.not_found", "unknown message")
    return mid[2:]


def _iso(utc: str) -> str:
    return (utc[:-1] + "+00:00") if utc.endswith("Z") else (utc or "")


def _origin(u: str) -> Tuple[str, str]:
    p = urlsplit(u)
    return p.scheme.lower(), p.netloc.lower()


def _headers(items: List[Dict[str, Any]]) -> Dict[str, str]:
    """The `headers` property (raw name/value pairs) as the same decoded, lower-cased dict the other adapters build."""
    raw = "".join(f"{h.get('name', '')}:{h.get('value', '')}\r\n" for h in items if h.get("name")).encode("utf-8", "replace")
    return M.headers_of(raw)


class JmapAdapter:
    kind = "jmap"
    caps = B.CAPS_READ | {"push", "identities"}

    def __init__(self, cfg: JmapConfig):
        self.cfg = cfg
        self.own = (cfg.own or "").lower()
        self._sess: Optional[Dict[str, Any]] = None
        self._roles: Dict[str, str] = {}

    # ── transport ───────────────────────────────────────────────────────────
    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.cfg.timeout, follow_redirects=False,
                                 headers={"Authorization": "Bearer " + self.cfg.token, "User-Agent": "eri-mail"})

    @staticmethod
    def _fail(r: httpx.Response) -> B.MailError:
        if r.status_code in (401, 403):
            return B.MailError("mail.needs_reauth", "the server refused the token")
        if r.status_code == 404:
            return B.MailError("mail.not_found", "not found")
        if r.status_code == 429:
            return B.MailError("mail.rate_limited", "the server asked to slow down")
        return B.MailError("mail.provider", f"the server answered {r.status_code}")

    async def _session(self, c: httpx.AsyncClient) -> Dict[str, Any]:
        if self._sess is not None:
            return self._sess
        u = self.cfg.session_url
        if _origin(u)[0] != "https" and not self.cfg.allow_http:
            raise B.MailError("mail.tls_required", "a JMAP server must be reached over https")
        if not self.cfg.allow_http:                    # the same host policy as IMAP, at every new session (not for the loopback tests)
            from .. import hostpolicy
            parts = urlsplit(u)
            await asyncio.to_thread(hostpolicy.pin, parts.hostname or "", parts.port or 443)
        base = u
        try:
            for _hop in range(4):                      # RFC 8620 §2.2: `/.well-known/jmap` redirects to the session resource
                r = await c.get(base)
                if r.status_code not in (301, 302, 303, 307, 308):
                    break
                nxt = urljoin(base, r.headers.get("location") or "")
                if _origin(nxt) != _origin(u):          # only on the same origin: the token never follows a redirect elsewhere
                    raise B.MailError("mail.provider", "the server's session resource is not usable")
                base = nxt
            else:
                raise B.MailError("mail.provider", "the server's session resource is not usable")
        except httpx.HTTPError:
            raise B.MailError("mail.unreachable", "the JMAP server did not answer") from None
        if r.status_code != 200:
            raise self._fail(r)
        try:
            s = r.json()
            caps = s["capabilities"]
            acc = s["primaryAccounts"][MAIL]
            for k in ("apiUrl", "downloadUrl", "eventSourceUrl"):
                if not s.get(k):
                    raise ValueError(k)
                s[k] = urljoin(base, str(s[k]))                # a server may answer a relative URL (Stalwart does in some modes)
                if _origin(s[k]) != _origin(u):                # a session may not send us to another host
                    raise ValueError(k)
        except (ValueError, KeyError, TypeError):
            raise B.MailError("mail.provider", "the server's session resource is not usable") from None
        if MAIL not in caps:
            raise B.MailError("mail.not_enabled", "the server does not offer JMAP mail")
        s["_account"] = str(acc)
        s["_submission_account"] = str((s.get("primaryAccounts") or {}).get(SUBMISSION) or acc)
        self._sess = s
        return s

    async def _call(self, c: httpx.AsyncClient, calls: List[List[Any]], *, submission: bool = False) -> Dict[str, Any]:
        """One batched request. Returns `{call id: arguments}`; a method-level error is raised as a stable code."""
        s = await self._session(c)
        for name, _a, _cid in calls:
            if not READ_METHOD.match(name):
                raise mail_triage.ReadOnlyViolation(f"JMAP method refused on a read connection: {name}")
        using = [CORE, MAIL] + ([SUBMISSION] if submission else [])
        try:
            r = await c.post(s["apiUrl"], json={"using": using, "methodCalls": calls})
        except httpx.HTTPError:
            raise B.MailError("mail.unreachable", "the JMAP server did not answer") from None
        if r.status_code != 200:
            self._sess = None if r.status_code in (401, 403) else self._sess
            raise self._fail(r)
        try:
            resp = r.json()["methodResponses"]
            out: Dict[str, Any] = {}
            for name, args, cid in resp:
                if name == "error":
                    t = str(args.get("type") or "")
                    # `invalidArguments` on a `*/changes` call is a state string the server cannot read (Stalwart answers that for
                    # a state it never issued): a resync is always right, so it is the same as `cannotCalculateChanges`
                    if t == "cannotCalculateChanges" or (t == "invalidArguments" and name_of(calls, cid).endswith("/changes")):
                        raise _Stale()
                    raise B.MailError("mail.not_found" if t in ("notFound", "invalidArguments") else "mail.provider",
                                      "the JMAP server refused a method")
                out[cid] = args
            return out
        except (ValueError, KeyError, TypeError):
            raise B.MailError("mail.provider", "the JMAP answer is not usable") from None

    async def _account(self, c: httpx.AsyncClient) -> str:
        return (await self._session(c))["_account"]

    # ── JMAP → Envelope ─────────────────────────────────────────────────────
    async def _role_map(self, c: httpx.AsyncClient) -> Dict[str, str]:
        if not self._roles:
            got = await self._call(c, [["Mailbox/get", {"accountId": await self._account(c), "properties": ["name", "role"]}, "m"]])
            self._roles = {str(m["id"]): str(m.get("role") or "") for m in got["m"].get("list") or []}
        return self._roles

    def _envelope(self, d: Dict[str, Any], roles: Dict[str, str]) -> B.Envelope:
        hdr = _headers(d.get("headers") or [])
        fname, faddr = M.from_parts(hdr.get("from", ""))
        kw = d.get("keywords") or {}
        boxes = [str(k) for k in (d.get("mailboxIds") or {})]
        thread = str(d.get("threadId") or "")
        folder = "spam" if any(roles.get(b) == "junk" for b in boxes) else "inbox" if any(roles.get(b) == "inbox" for b in boxes) else "all"
        msg = mail_triage.Msg(headers=hdr, folder=folder, thrid=thread, uid=str(d.get("id") or ""))
        return B.Envelope(
            id="j:" + str(d.get("id") or ""), thread_id=thread, from_name=fname, from_addr=faddr, to=M.addrs(hdr.get("to", "")),
            cc=M.addrs(hdr.get("cc", "")), bcc=M.addrs(hdr.get("bcc", "")), subject=hdr.get("subject", ""),
            snippet=B.clip(mail_text.clean_mail_text(str(d.get("preview") or "")), 200),
            date=_iso(str(d.get("receivedAt") or "")) or M.iso_date(hdr.get("date", "")), seen="$seen" in kw, flagged="$flagged" in kw,
            has_attachment=bool(d.get("hasAttachment")), containers=boxes, size=int(d.get("size") or 0),
            message_id=hdr.get("message-id", ""), in_reply_to=hdr.get("in-reply-to", ""), list_id=hdr.get("list-id", ""),
            references=T.message_ids(hdr.get("references", "")), msg=msg)

    # ── the contract ────────────────────────────────────────────────────────
    async def folders(self) -> List[B.Folder]:
        async with self._client() as c:
            got = await self._call(c, [["Mailbox/get", {"accountId": await self._account(c)}, "m"]])
        out = []
        for m in got["m"].get("list") or []:
            role = str(m.get("role") or "")
            out.append(B.Folder(id=str(m["id"]), name=str(m.get("name") or ""), role=_ROLE.get(role, "none"), kind="folder",
                                unread=int(m.get("unreadEmails") or 0), total=int(m.get("totalEmails") or 0)))
        order = {r: i for i, r in enumerate(("inbox", "starred", "important", "sent", "drafts", "archive", "all", "spam", "trash", "none"))}
        return sorted(out, key=lambda f: (order.get(f.role, 9), f.name.lower()))

    async def sent_container(self) -> Optional[str]:
        return next((f.id for f in await self.folders() if f.role == "sent"), None)

    async def _page(self, flt: Dict[str, Any], cursor: Optional[str], limit: int, scope_key: str) -> B.Page:
        st = B.read_cursor(cursor, scope_key) or {}
        pos, limit = max(0, int(st.get("p") or 0)), max(1, min(limit, 100))
        async with self._client() as c:
            acc = await self._account(c)
            roles = await self._role_map(c)
            got = await self._call(c, [
                ["Email/query", {"accountId": acc, "filter": flt, "sort": [{"property": "receivedAt", "isAscending": False}],
                                 "position": pos, "limit": limit, "calculateTotal": True}, "q"],
                ["Email/get", {"accountId": acc, "#ids": {"resultOf": "q", "name": "Email/query", "path": "/ids"},
                               "properties": LIST_PROPS}, "g"]])
        by = {str(e["id"]): e for e in got["g"].get("list") or []}
        ids = [str(i) for i in got["q"].get("ids") or []]
        total = int(got["q"].get("total") or 0)
        nxt = pos + len(ids)
        return B.Page([self._envelope(by[i], roles) for i in ids if i in by],
                      B.make_cursor(scope_key, {"p": nxt}) if ids and nxt < total else None)

    @staticmethod
    def _day(d: str) -> str:
        return d + "T00:00:00Z"

    async def list(self, scope: B.Scope, cursor: Optional[str], limit: int) -> B.Page:
        flt: Dict[str, Any] = {}
        if scope.container:
            flt["inMailbox"] = scope.container
        if scope.since:
            flt["after"] = self._day(scope.since)
        if scope.until:
            flt["before"] = self._day(scope.until)
        if scope.unread_only:
            flt["notKeyword"] = "$seen"
        return await self._page(flt, cursor, limit, scope.key())

    async def search(self, q: Any, cursor: Optional[str], limit: int) -> B.Page:
        q = q if isinstance(q, Q.Query) else Q.parse(str(q))
        # one condition per term: JMAP's flat filter holds one value per key, so several terms are an AND of conditions
        conds: List[Dict[str, Any]] = [{"text": t} for t in q.text] + [{"from": v} for v in q.from_] + [{"to": v} for v in q.to] \
            + [{"subject": v} for v in q.subject]
        if q.container:
            conds.append({"inMailbox": q.container})
        if q.has_attachment:
            conds.append({"hasAttachment": True})
        if q.before:
            conds.append({"before": self._day(q.before)})
        if q.after:
            conds.append({"after": self._day(q.after)})
        if q.unread:
            conds.append({"notKeyword": "$seen"})
        if q.starred:
            conds.append({"hasKeyword": "$flagged"})
        if q.important:
            conds.append({"hasKeyword": "$important"})
        flt: Dict[str, Any] = conds[0] if len(conds) == 1 else {"operator": "AND", "conditions": conds} if conds else {}
        return await self._page(flt, cursor, limit, "search|" + repr(q) + "|" + str(q.container))

    async def thread(self, thread_id: str) -> List[B.Envelope]:
        if not ID_RX.match(thread_id or ""):
            raise B.MailError("mail.not_found", "unknown thread")
        async with self._client() as c:
            acc = await self._account(c)
            roles = await self._role_map(c)
            got = await self._call(c, [
                ["Thread/get", {"accountId": acc, "ids": [thread_id]}, "t"],
                ["Email/get", {"accountId": acc, "#ids": {"resultOf": "t", "name": "Thread/get", "path": "/list/*/emailIds"},
                               "properties": LIST_PROPS}, "g"]])
        return sorted((self._envelope(e, roles) for e in got["g"].get("list") or []), key=lambda e: e.date)

    async def _blob_of(self, c: httpx.AsyncClient, mid: str) -> Dict[str, Any]:
        got = await self._call(c, [["Email/get", {"accountId": await self._account(c), "ids": [_mid(mid)],
                                                  "properties": ["id", "blobId", "size"]}, "g"]])
        lst = got["g"].get("list") or []
        if not lst:
            raise B.MailError("mail.not_found", "unknown message")
        return lst[0]

    async def _download(self, c: httpx.AsyncClient, blob_id: str, name: str = "message.eml") -> bytes:
        s = await self._session(c)
        if not ID_RX.match(blob_id):
            raise B.MailError("mail.provider", "the server gave a blob id this client will not use")
        url = (s["downloadUrl"].replace("{accountId}", quote(s["_account"], safe="")).replace("{blobId}", quote(blob_id, safe=""))
               .replace("{name}", quote(name, safe="")).replace("{type}", quote("message/rfc822", safe="")))
        try:
            r = await c.get(url)
        except httpx.HTTPError:
            raise B.MailError("mail.unreachable", "the JMAP server did not answer") from None
        if r.status_code != 200:
            raise self._fail(r)
        if len(r.content) > MAX_RAW:
            raise B.MailError("mail.too_large", "the message is larger than this client reads")
        return r.content

    async def raw(self, mid: str) -> bytes:
        async with self._client() as c:
            return await self._download(c, str((await self._blob_of(c, mid)).get("blobId") or ""))

    async def message(self, mid: str, *, fetch: str = "text") -> B.Message:
        if fetch == "metadata":
            async with self._client() as c:
                got = await self._call(c, [["Email/get", {"accountId": await self._account(c), "ids": [_mid(mid)],
                                                          "properties": LIST_PROPS}, "g"]])
                lst = got["g"].get("list") or []
                if not lst:
                    raise B.MailError("mail.not_found", "unknown message")
                env = self._envelope(lst[0], await self._role_map(c))
            return B.Message(env, headers=_headers(lst[0].get("headers") or []))
        async with self._client() as c:
            acc = await self._account(c)
            got = await self._call(c, [["Email/get", {"accountId": acc, "ids": [_mid(mid)], "properties": LIST_PROPS + ["blobId"]}, "g"]])
            lst = got["g"].get("list") or []
            if not lst:
                raise B.MailError("mail.not_found", "unknown message")
            env = self._envelope(lst[0], await self._role_map(c))
            raw = await self._download(c, str(lst[0].get("blobId") or ""))
        text, html, atts, inline, hdrs, _parts = M.body_parts(raw)
        env.attachments = atts
        env.has_attachment = bool(atts) or env.has_attachment
        return B.Message(env, text, html, atts, hdrs, inline)

    async def attachment(self, mid: str, att_id: str) -> AsyncIterator[bytes]:
        raw = await self.raw(mid)
        _t, _h, _atts, _i, _hd, parts = M.body_parts(raw)
        m = re.fullmatch(r"p(\d{1,3})", att_id or "")
        if not m or int(m.group(1)) >= len(parts):
            raise B.MailError("mail.not_found", "unknown attachment")
        data = parts[int(m.group(1))].get_payload(decode=True) or b""
        for i in range(0, len(data), 65536):
            yield data[i:i + 65536]

    # ── sync ────────────────────────────────────────────────────────────────
    @staticmethod
    def _cur(state: str) -> str:
        return json.dumps({"j": state}, separators=(",", ":"))

    async def _state(self, c: httpx.AsyncClient) -> str:
        got = await self._call(c, [["Email/get", {"accountId": await self._account(c), "ids": [], "properties": ["id"]}, "g"]])
        return str(got["g"].get("state") or "")

    async def changes(self, since: Optional[str]) -> B.Changes:
        async with self._client() as c:
            if not since:
                return B.Changes(cursor=self._cur(await self._state(c)))
            try:
                old = str(json.loads(since)["j"])
            except (ValueError, KeyError, TypeError):             # a cursor of another transport: start over
                return B.Changes(cursor=self._cur(await self._state(c)), reset=True)
            acc = await self._account(c)
            added: List[str] = []
            updated: List[str] = []
            removed: List[str] = []
            try:
                for _ in range(50):
                    got = (await self._call(c, [["Email/changes", {"accountId": acc, "sinceState": old, "maxChanges": 500}, "c"]]))["c"]
                    added += ["j:" + str(i) for i in got.get("created") or []]
                    updated += ["j:" + str(i) for i in got.get("updated") or []]
                    removed += ["j:" + str(i) for i in got.get("destroyed") or []]
                    old = str(got.get("newState") or old)
                    if not got.get("hasMoreChanges"):
                        break
                else:
                    return B.Changes(cursor=self._cur(await self._state(c)), reset=True)
            except _Stale:
                return B.Changes(cursor=self._cur(await self._state(c)), reset=True)
        return B.Changes(cursor=self._cur(old), added=added, updated=updated, removed=removed)

    async def mailbox_changes(self, since_state: str) -> Dict[str, Any]:
        """`Mailbox/changes` since a state string: `{state, created, updated, destroyed, reset}` (folders appeared or went)."""
        async with self._client() as c:
            try:
                got = (await self._call(c, [["Mailbox/changes", {"accountId": await self._account(c), "sinceState": since_state}, "c"]]))["c"]
            except _Stale:
                return {"state": "", "created": [], "updated": [], "destroyed": [], "reset": True}
        return {"state": str(got.get("newState") or ""), "created": list(got.get("created") or []),
                "updated": list(got.get("updated") or []), "destroyed": list(got.get("destroyed") or []), "reset": False}

    async def estimate(self) -> B.Estimate:
        async with self._client() as c:
            got = await self._call(c, [["Email/query", {"accountId": await self._account(c), "limit": 1, "calculateTotal": True}, "q"]])
        return B.Estimate(messages=int(got["q"].get("total") or 0))

    # ── identities and push ─────────────────────────────────────────────────
    async def identities(self) -> List[Dict[str, Any]]:
        """The addresses the person may send from (`Identity/get`): `[{id, email, name}]`. Used to pick the From of a reply."""
        async with self._client() as c:
            s = await self._session(c)
            if SUBMISSION not in (s.get("capabilities") or {}):
                return []
            got = await self._call(c, [["Identity/get", {"accountId": s["_submission_account"], "properties": ["id", "name", "email"]}, "i"]],
                                   submission=True)
        return [{"id": str(i["id"]), "email": str(i.get("email") or "").lower(), "name": str(i.get("name") or "")}
                for i in got["i"].get("list") or []]

    async def watch(self, types: str = "Email,Mailbox,Thread", ping: int = 30) -> AsyncIterator[Dict[str, str]]:
        """EventSource push (RFC 8620 §7.3): yields `{type: state}` for this account on each `state` event, until the server
        closes the stream or the caller stops iterating. The caller resyncs with `changes()` on each event and reconnects on
        end (a lost connection is a `mail.unreachable`)."""
        async with self._client() as c:
            s = await self._session(c)
            url = (s["eventSourceUrl"].replace("{types}", quote(types, safe=",*")).replace("{closeafter}", "no")
                   .replace("{ping}", str(max(0, int(ping)))))
            try:
                async with c.stream("GET", url, headers={"Accept": "text/event-stream"}, timeout=httpx.Timeout(10.0, read=None)) as r:
                    if r.status_code != 200:
                        raise self._fail(r)
                    event, data = "", []
                    async for line in r.aiter_lines():
                        if line == "":
                            if event == "state" and data:
                                try:
                                    ch = (json.loads("\n".join(data)).get("changed") or {}).get(s["_account"]) or {}
                                except ValueError:
                                    ch = {}
                                if ch:
                                    yield {str(k): str(v) for k, v in ch.items()}
                            event, data = "", []
                        elif line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:"):
                            data.append(line[5:].lstrip())
            except httpx.HTTPError:
                raise B.MailError("mail.unreachable", "the JMAP push stream ended") from None
