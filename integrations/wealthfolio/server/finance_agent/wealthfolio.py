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
  POST /activities/import/check          POST /activities/import
  GET  /assets                           PUT  /market-data/quotes/{assetId}   (manual quotes)
  GET  /custom-providers                 GET  /assets/profile?assetId=   PUT /assets/profile/{assetId}
  PUT  /assets/pricing-mode/{assetId}    GET  /market-data/quotes/history?symbol=   POST /market-data/sync
  DELETE /market-data/quotes/id/{id}
Writes (verified on a throwaway 3.13.1, 2026-12-11): the activity import, edit/delete of an activity, a manual quote, and
binding an asset to a price source (profile PUT, pricing mode, stale-quote delete, sync). The generic `put` / `delete`
helpers carry the last group; creating the custom providers themselves is NOT done here (integrations/wealthfolio/providers).
`filter` is an AccountScope: {"type":"all"} | {"type":"account","accountId"}.
"""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from urllib.parse import quote as quote_path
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

    # ── edit / delete / backup (verified on a throwaway 3.13.1, 2026-12-11) ─
    async def find_activity(self, ident: str) -> Optional[Dict[str, Any]]:
        """By full id or by a unique prefix of at least 8 characters (what the tools print)."""
        ident = (ident or "").strip().lower()
        if len(ident) < 8:
            return None
        hits = [a for a in await self.activities(limit=3000) if str(a.get("id", "")).lower().startswith(ident)]
        return hits[0] if len(hits) == 1 else None

    async def update_activity(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """PUT /activities: needs activityDate (not date), symbol as {"id": assetId} (omitted for cash rows)."""
        return await self.req("PUT", "/activities", json=payload) or {}

    async def delete_activity(self, activity_id: str) -> None:
        await self.req("DELETE", f"/activities/{quote_path(activity_id)}")

    async def backup(self) -> str:
        """Database backup file BEFORE a destructive write; returns its file name."""
        res = await self.req("POST", "/utilities/database/backup", json={}) or {}
        return str(res.get("filename") or "")

    # ── internal cash transfers (verified on a throwaway 3.13.1, 2026-12-11; SPEC §877) ──
    async def spending_rows(self, dal: str, al: str) -> List[Dict[str, Any]]:
        """The Spending view's own rows (POST /spending/cash-activities/search, accounts enabled for spending, no pagination):
        `cashFlowBucket` spending|saving|income|neutral, `transferLinkStatus`, `visibleSpendingAmount`, `sourceGroupId`."""
        res = await self.req("POST", "/spending/cash-activities/search", json={"dateFrom": dal, "dateTo": al}) or {}
        return res.get("items") or []

    async def transfer_pair(self, activity_id: str) -> Optional[Dict[str, Any]]:
        """{transferOut, transferIn} of a linked transfer, None when the row is not part of one."""
        try:
            return await self.req("GET", f"/activities/{quote_path(activity_id)}/transfer-pair") or None
        except WealthfolioError as e:
            if e.status in (400, 404, 405):
                return None
            raise

    async def convert_effects(self, activity_id: str, account_id: str) -> List[Dict[str, Any]]:
        """Read-only review of what converting would discard (category splits)."""
        return await self.req("POST", "/activities/convert-to-transfer/split-effects",
                              json={"activityId": activity_id, "counterpartAccountId": account_id}) or []

    async def convert_to_transfer(self, activity_id: str, account_id: str) -> Dict[str, Any]:
        """An imported cash WITHDRAWAL becomes TRANSFER_OUT and Wealthfolio CREATES the TRANSFER_IN leg in `account_id`
        (same amount and date, same note), both with one sourceGroupId: a LINKED internal transfer."""
        return await self.req("POST", "/activities/convert-to-transfer",
                              json={"activityId": activity_id, "counterpartAccountId": account_id}) or {}

    async def unlink(self, a_id: str, b_id: str) -> None:
        await self.req("POST", "/activities/unlink", json={"activityAId": a_id, "activityBId": b_id})

    # ── manual quotes (instruments the market-data providers do not cover) ─
    async def find_asset(self, symbol: str) -> Optional[Dict[str, Any]]:
        sym = (symbol or "").strip().upper()
        for a in await self.req("GET", "/assets") or []:
            if sym and sym in ((a.get("instrumentSymbol") or "").upper(), (a.get("displayCode") or "").upper()):
                return a
        return None

    async def latest_quote(self, asset_id: str) -> Optional[Dict[str, Any]]:
        """Latest stored quote of an asset (None = no price at all yet)."""
        res = await self.req("POST", "/market-data/quotes/latest", json={"assetIds": [asset_id]}) or {}
        return ((res.get(asset_id) or {}).get("quote")) or None

    async def put_manual_quote(self, asset_id: str, day: str, price: float, currency: str) -> None:
        """The shape the Wealthfolio web UI sends when you edit a manual price (204, no body)."""
        quote = {"id": f"{asset_id}_{day}_MANUAL", "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "dataSource": "MANUAL", "timestamp": f"{day}T00:00:00Z", "assetId": asset_id,
                 "open": price, "high": price, "low": price, "close": price, "adjclose": price, "volume": 0,
                 "currency": currency}
        await self.req("PUT", f"/market-data/quotes/{quote_path(asset_id)}", json=quote)


    # ── price source of an asset (custom providers, verified on a throwaway 3.13.1, 2026-12-11) ──
    async def put(self, path: str, body: Any) -> Any:
        return await self.req("PUT", path, json=body)

    async def delete(self, path: str) -> Any:
        return await self.req("DELETE", path)

    async def custom_providers(self) -> List[Dict[str, Any]]:
        return await self.req("GET", "/custom-providers") or []

    async def asset_profile(self, asset_id: str) -> Dict[str, Any]:
        return await self.req("GET", "/assets/profile", params={"assetId": asset_id}) or {}

    async def set_quote_mode(self, asset_id: str, mode: str) -> None:
        await self.put(f"/assets/pricing-mode/{quote_path(asset_id)}", {"quoteMode": mode})

    async def bind_provider(self, asset_id: str, profile: Dict[str, Any], code: str) -> None:
        """PUT the asset's own profile back with providerConfig set to a CUSTOM_SCRAPER code.
        Read-only fields of the GET are dropped (Wealthfolio refuses them on the PUT)."""
        body = {k: v for k, v in profile.items() if k not in PROFILE_READONLY}
        body["providerConfig"] = {"preferred_provider": "CUSTOM_SCRAPER", "custom_provider_code": code}
        await self.put(f"/assets/profile/{quote_path(asset_id)}", body)

    async def quote_history(self, asset_id: str) -> List[Dict[str, Any]]:
        return await self.req("GET", "/market-data/quotes/history", params={"symbol": asset_id}) or []

    async def delete_quote(self, quote_id: str) -> None:
        await self.delete(f"/market-data/quotes/id/{quote_path(quote_id)}")

    async def sync_asset(self, asset_id: str) -> None:
        await self.req("POST", "/market-data/sync", json={"assetIds": [asset_id], "refetchAll": True})


PROFILE_READONLY = ("kind", "isActive", "instrumentSymbol", "instrumentKey", "exchangeName", "createdAt", "updatedAt",
                    "valuationMarketPrice", "valuationMarketCurrency")


def scope(account: str = "") -> Dict[str, Any]:
    return {"type": "account", "accountId": account} if account else {"type": "all"}
