# SPDX-License-Identifier: AGPL-3.0-only
"""Wealthfolio 3.x REST client (verified against 3.5.3, 2026-10-12).

Auth: `POST /api/v1/auth/login {"password"}` sets the `wf_session` cookie
(`expiresIn` seconds). One Wealthfolio instance = one person's portfolio, so
the client is built per request with the CALLER's URL and password (from their
Second Brain connector). Session cookies are cached per (URL, password hash)
in memory, never on disk, never logged.

Endpoints used (all under /api/v1):
  GET  /accounts                         GET /net-worth[?date]
  POST /valuations/current/query         GET /net-worth/history?startDate&endDate
  POST /holdings/query {filter}          POST /allocations/query {filter}
  POST /performance/summary              POST /income/summary/query {filter}
  GET  /goals                            POST /activities/search
  GET  /exchange-rates/latest            GET /settings
  POST /activities/import/check          POST /activities/import   (the only write)
`filter` is an AccountScope: {"type":"all"} | {"type":"account","accountId"}.
"""
from __future__ import annotations

import hashlib
import time
from typing import Any, Dict, List, Optional

import httpx

_SESSIONS: Dict[str, tuple] = {}


class WealthfolioError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def reset_sessions() -> None:
    _SESSIONS.clear()


def _key(base: str, password: str) -> str:
    return base + "#" + hashlib.sha256(password.encode()).hexdigest()


class Wealthfolio:
    def __init__(self, base: str, password: str, transport: Optional[httpx.AsyncBaseTransport] = None,
                 timeout: float = 45.0):
        self.base = base.rstrip("/")
        self._pw = password
        self._http = httpx.AsyncClient(base_url=self.base + "/api/v1", timeout=timeout, transport=transport,
                                       follow_redirects=False)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _login(self) -> None:
        r = await self._http.post("/auth/login", json={"password": self._pw})
        if r.status_code in (400, 401, 403):
            raise WealthfolioError(401, "Wealthfolio ha rifiutato la password del connettore "
                                        "(Impostazioni → Moduli collegati → Wealthfolio)")
        if r.status_code >= 400:
            raise WealthfolioError(502, f"login Wealthfolio fallito (HTTP {r.status_code})")
        cookie = r.cookies.get("wf_session") or self._http.cookies.get("wf_session")
        try:
            ttl = float((r.json() or {}).get("expiresIn") or 3000)
        except ValueError:
            ttl = 3000.0
        if cookie:
            _SESSIONS[_key(self.base, self._pw)] = (cookie, time.time() + max(60.0, ttl - 60))

    async def _ensure(self) -> None:
        hit = _SESSIONS.get(_key(self.base, self._pw))
        if hit and hit[1] > time.time():
            self._http.cookies.set("wf_session", hit[0])
            return
        await self._login()

    async def req(self, method: str, path: str, **kw) -> Any:
        await self._ensure()
        try:
            r = await self._http.request(method, path, **kw)
            if r.status_code == 401:                 # expired session: once more
                _SESSIONS.pop(_key(self.base, self._pw), None)
                self._http.cookies.clear()
                await self._login()
                r = await self._http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise WealthfolioError(502, f"Wealthfolio non raggiungibile ({type(e).__name__})") from None
        if r.status_code >= 400:
            try:
                msg = (r.json() or {}).get("message") or r.text
            except ValueError:
                msg = r.text
            raise WealthfolioError(r.status_code if r.status_code < 500 else 502,
                                   f"Wealthfolio: {str(msg)[:300]}")
        if not r.content:
            return None
        return r.json()

    # ── reads ────────────────────────────────────────────────────────────
    async def accounts(self) -> List[Dict[str, Any]]:
        return await self.req("GET", "/accounts") or []

    async def current(self, account: str = "") -> Dict[str, Any]:
        return await self.req("POST", "/valuations/current/query",
                              json={"filter": scope(account), "includeAccounts": True}) or {}

    async def holdings(self, account: str = "") -> List[Dict[str, Any]]:
        return await self.req("POST", "/holdings/query", json={"filter": scope(account)}) or []

    async def allocations(self, account: str = "") -> Dict[str, Any]:
        return await self.req("POST", "/allocations/query", json={"filter": scope(account)}) or {}

    async def net_worth(self, day: str = "") -> Dict[str, Any]:
        return await self.req("GET", "/net-worth", params={"date": day} if day else None) or {}

    async def net_worth_history(self, start: str, end: str) -> List[Dict[str, Any]]:
        return await self.req("GET", "/net-worth/history", params={"startDate": start, "endDate": end}) or []

    async def performance(self, account: str, start: str = "", end: str = "") -> Dict[str, Any]:
        body: Dict[str, Any] = {"itemType": "account", "itemId": account}
        if start:
            body["startDate"] = start
        if end:
            body["endDate"] = end
        return await self.req("POST", "/performance/summary", json=body) or {}

    async def goals(self) -> List[Dict[str, Any]]:
        return await self.req("GET", "/goals") or []

    async def fx(self) -> List[Dict[str, Any]]:
        return await self.req("GET", "/exchange-rates/latest") or []

    async def activities(self, account: str = "", types: Optional[List[str]] = None, dal: str = "",
                         al: str = "", limit: int = 500) -> List[Dict[str, Any]]:
        """All matching activities, newest first, up to `limit`. Page size 50:
        Wealthfolio paginates date-filtered searches wrongly with bigger pages
        (seen with the old wealthfolio-mcp)."""
        out: List[Dict[str, Any]] = []
        page = 0
        while len(out) < limit:
            body: Dict[str, Any] = {"page": page, "pageSize": 50,
                                    "sort": {"id": "date", "desc": True}}
            if account:
                body["accountIdFilter"] = [account]
            if types:
                body["activityTypeFilter"] = list(types)
            if dal:
                body["dateFrom"] = dal
            if al:
                body["dateTo"] = al
            d = await self.req("POST", "/activities/search", json=body) or {}
            batch = d.get("data") or []
            out += batch
            total = int((d.get("meta") or {}).get("totalRowCount") or 0)
            if len(batch) < 50 or len(out) >= total:
                break
            page += 1
        return out[:limit]

    # ── the one write ────────────────────────────────────────────────────
    async def check_import(self, activity: Dict[str, Any]) -> List[Dict[str, Any]]:
        return await self.req("POST", "/activities/import/check", json={"activities": [activity]}) or []

    async def do_import(self, activity: Dict[str, Any]) -> Dict[str, Any]:
        return await self.req("POST", "/activities/import", json={"activities": [activity]}) or {}


def scope(account: str = "") -> Dict[str, Any]:
    return {"type": "account", "accountId": account} if account else {"type": "all"}
