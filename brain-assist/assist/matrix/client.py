# SPDX-License-Identifier: AGPL-3.0-only
"""A minimal Matrix Client-Server REST client for brain-assist's own account
(SPEC doc: Matrix message reading).

Why a hand-rolled client and not an SDK: brain-assist only ever needs to read
(joined rooms, a room's timeline, one event, a room's state) and join a room
it was invited to. No sync loop, no E2E crypto, no device verification. The
bridged portals on this homeserver are unencrypted on purpose (`encryption:
allow: false` in both mautrix-whatsapp and mautrix-gmessages, verified
2026-11-10: zero rooms carry `m.room.encryption`), so a plain REST client
sees real message bodies, not `m.room.encrypted` ciphertext. If that ever
changes, this client will start seeing ciphertext and must not be trusted to
decrypt it.

Auth: `MATRIX_TOKEN` (or `MATRIX_TOKEN_FILE`, a 600 root-only file — the same
`_FILE` convention as `INTERNAL_TOKEN_FILE`/`OPS_APPROVAL_KEY_FILE`). The
token belongs to `@brain-assist:<homeserver>`, a dedicated non-admin account
(created with `register_new_matrix_user --no-admin`) — never the owner's own
token, which stays for the person's own client.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from .. import http
from ..errors import ApiError

def _read_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def homeserver() -> str:
    """`MATRIX_HOMESERVER`, no baked-in default: every deployment has its own
    domain, and a self-hosted Matrix server is not something to guess (unlike
    the in-cluster service names the rest of this file's siblings default to).
    Empty = not configured; `configured()` and `_headers()` surface that."""
    return os.getenv("MATRIX_HOMESERVER", "").strip().rstrip("/")


def token() -> str:
    t = os.getenv("MATRIX_TOKEN", "").strip()
    if t:
        return t
    f = os.getenv("MATRIX_TOKEN_FILE", "").strip()
    return _read_file(f) if f else ""


def configured() -> bool:
    return bool(token()) and bool(homeserver())


def _quote(room_or_event_id: str) -> str:
    return quote(str(room_or_event_id), safe="")


class MatrixError(ApiError):
    """A Matrix `errcode`/`error` surfaced as an ApiError (code = the Matrix
    errcode, e.g. `M_FORBIDDEN`, lower-cased, prefixed `matrix.`)."""

    def __init__(self, status: int, errcode: str, error: str):
        super().__init__(status, f"matrix.{(errcode or 'unknown').lower()}", error or errcode or "matrix error")
        self.errcode = errcode


class MatrixClient:
    """One HTTP call per method. Pass `http_client` in tests (an
    `httpx.AsyncClient(transport=httpx.MockTransport(...))`); production
    code opens and closes a short-lived client per call, same as the rest of
    brain-assist's outbound HTTP (no long-lived pool to manage at shutdown)."""

    def __init__(self, *, base_url: Optional[str] = None, access_token: Optional[str] = None,
                 http_client: Optional[httpx.AsyncClient] = None, timeout: float = 15.0):
        self.base_url = (base_url or homeserver()).rstrip("/")
        self.access_token = access_token if access_token is not None else token()
        self._client = http_client
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        if not self.access_token:
            raise ApiError(500, "matrix.no_token", "MATRIX_TOKEN(_FILE) is not set")
        return {"Authorization": f"Bearer {self.access_token}"}

    async def _request(self, method: str, path: str, *, params: Optional[Dict[str, Any]] = None,
                        json_body: Optional[Dict[str, Any]] = None) -> Any:
        # Default to brain-assist's own shared pool (`http.client()`), not a
        # throwaway client: it is the one place `http.TRANSPORT` points at in
        # tests (README: "every HTTP call goes through httpx.MockTransport"),
        # and in production it is the pool already open for everything else.
        c = self._client or http.client()
        r = await c.request(method, f"{self.base_url}{path}", headers=self._headers(),
                            params=params, json=json_body, timeout=self.timeout)
        if r.status_code >= 300:
            try:
                body = r.json()
            except ValueError:
                body = {}
            raise MatrixError(r.status_code, body.get("errcode", ""),
                              body.get("error", f"HTTP {r.status_code}"))
        if not r.content:
            return {}
        return r.json()

    # ── reading ──────────────────────────────────────────────────────────

    async def whoami(self) -> str:
        """`GET /account/whoami`: this account's own mxid, straight from the
        homeserver rather than assumed from the configured localpart — a
        server whose `server_name` differs from its HTTP host would silently
        break a guess."""
        d = await self._request("GET", "/_matrix/client/v3/account/whoami")
        return str(d.get("user_id") or "")

    async def joined_rooms(self) -> List[str]:
        """`GET /joined_rooms`: every room this account currently sits in."""
        d = await self._request("GET", "/_matrix/client/v3/joined_rooms")
        return list(d.get("joined_rooms") or [])

    async def room_state(self, room_id: str) -> List[Dict[str, Any]]:
        """`GET /rooms/{roomId}/state`: the full current state (members,
        `m.bridge`, name, topic, create...). Used to decide whether a room
        is a 1:1 bridged portal before reading any message (`monica_sync`)."""
        d = await self._request("GET", f"/_matrix/client/v3/rooms/{_quote(room_id)}/state")
        return list(d or [])

    async def room_messages(self, room_id: str, *, from_token: Optional[str] = None,
                            direction: str = "b", limit: int = 50) -> Dict[str, Any]:
        """`GET /rooms/{roomId}/messages`: one page of the timeline.
        `direction`: "b" (backwards, the default — newest first, matches a
        human scrolling up) or "f" (forwards, from a stored `from_token`
        towards now — what the nightly job uses to read only what is new).
        Returns the raw response (`chunk`, `start`, `end`, `state`): callers
        page by re-calling with `from_token=result["end"]` until `chunk` is
        short or `end` is missing."""
        params: Dict[str, Any] = {"dir": direction, "limit": limit}
        if from_token:
            params["from"] = from_token
        return await self._request("GET", f"/_matrix/client/v3/rooms/{_quote(room_id)}/messages",
                                    params=params)

    async def room_event(self, room_id: str, event_id: str) -> Dict[str, Any]:
        """`GET /rooms/{roomId}/event/{eventId}`: one event, verbatim."""
        return await self._request("GET", f"/_matrix/client/v3/rooms/{_quote(room_id)}/event/{_quote(event_id)}")

    # ── writing (only the web SMS reply, SPEC 440, with the OWNER's own token) ──

    async def send_text(self, room_id: str, text: str, txn_id: str) -> str:
        """`PUT /rooms/{roomId}/send/m.room.message/{txnId}`: one plain text message. The
        homeserver deduplicates by (access token, txn id), so a retry with the same `txn_id`
        returns the SAME event id and sends nothing twice. Returns the event id."""
        d = await self._request("PUT", f"/_matrix/client/v3/rooms/{_quote(room_id)}/send/m.room.message/{_quote(txn_id)}",
                                json_body={"msgtype": "m.text", "body": text})
        return str(d.get("event_id") or "")

    async def upload_media(self, data: bytes, content_type: str, filename: str) -> str:
        """`POST /_matrix/media/v3/upload`: raw bytes, returns the `mxc://` uri. Same identity as the phone's own upload
        (this is the OWNER's token), so the bridge fetches it like any file the owner sent himself."""
        c = self._client or http.client()
        r = await c.post(f"{self.base_url}/_matrix/media/v3/upload", params={"filename": filename},
                         headers={**self._headers(), "Content-Type": content_type}, content=data, timeout=max(self.timeout, 60.0))
        if r.status_code >= 300:
            try:
                body = r.json()
            except ValueError:
                body = {}
            raise MatrixError(r.status_code, body.get("errcode", ""), body.get("error", f"HTTP {r.status_code}"))
        return str(r.json().get("content_uri") or "")

    # ── joining (invites are accepted explicitly, never by sitting here) ──

    async def join_room(self, room_id: str) -> str:
        """`POST /rooms/{roomId}/join`. Returns the (possibly canonicalised)
        room id. Call only after `monica_sync.should_autojoin` approved the
        inviter — never on an unattended whim."""
        d = await self._request("POST", f"/_matrix/client/v3/rooms/{_quote(room_id)}/join", json_body={})
        return d.get("room_id") or room_id

    async def sync_once(self, *, since: Optional[str] = None, timeout_ms: int = 0) -> Dict[str, Any]:
        """One `/sync` call (no long-poll by default: `timeout_ms=0`), just
        to discover pending invites cheaply. `since=None` is a fresh initial
        sync (heavier — only ever done once, its `next_batch` is then
        persisted); every later call passes the stored token and gets only
        what changed. A minimal filter keeps the payload small: no timeline,
        no account data, invite state only."""
        filt = ('{"room":{"rooms":[],"timeline":{"limit":0},"ephemeral":{"limit":0},'
                '"state":{"lazy_load_members":true}},"presence":{"types":[]},'
                '"account_data":{"types":[]}}')
        params: Dict[str, Any] = {"filter": filt, "timeout": timeout_ms}
        if since:
            params["since"] = since
        return await self._request("GET", "/_matrix/client/v3/sync", params=params)
