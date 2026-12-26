# SPDX-License-Identifier: MPL-2.0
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
  POST /market-data/quotes/latest {assetIds}   (batch; also read by SPEC 922 `assets`/`latest_quotes`, read only)
  GET  /exchange-rates/latest            GET /settings
  POST /activities/import/check          POST /activities/import
  GET  /assets                           PUT  /market-data/quotes/{assetId}   (manual quotes)
  GET  /custom-providers                 GET  /assets/profile?assetId=   PUT /assets/profile/{assetId}
  PUT  /assets/pricing-mode/{assetId}    GET  /market-data/quotes/history?symbol=   POST /market-data/sync
  DELETE /market-data/quotes/id/{id}
Writes (verified on a throwaway 3.13.1, 2026-12-11): the activity import, edit/delete of an activity, a manual quote, and
binding an asset to a price source (profile PUT, pricing mode, stale-quote delete, sync). The generic `put` / `delete`
helpers carry the last group; creating the custom providers themselves is NOT done here (integrations/portfolio-tracker/providers).
Native MCP (SPEC §879): when the instance has a `WfMcp` (the operator's token is bound to THIS Wealthfolio), the WRITES below go
through Wealthfolio's own `prepare_*` then `commit_*` tools instead of REST: `check_import`/`do_import`, `update_activity`,
`delete_activity`, `unlink`, `put_manual_quote`, `bind_source`, `set_quote_mode`, `sync_asset`. Every method keeps its REST-shaped
result, so the callers (validation, ERI-ownership guard, bond arithmetic, backups, previews) are written once. A token the server
refuses (or whose scopes do not cover the tool) drops that client back to REST before anything was written. Reads, the backup,
convert-to-transfer, custom providers and the deletion of a same-day quote of another source stay REST (not in the MCP server).
`filter` is an AccountScope: {"type":"all"} | {"type":"account","accountId"}.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote as quote_path
from typing import Any, Dict, List, Optional

import httpx

from .wfmcp import McpAuthError, McpError, McpToolError, WfMcp

log = logging.getLogger("finance-agent")

_SESSIONS: Dict[str, tuple] = {}
SYNC_WAIT = 3.0          # native path: seconds to let the queued price sync run before looking for the first quote


class NoQuoteError(Exception):
    """Native asset update: the price provider returned no quote, so Wealthfolio saved NOTHING (REST would have bound anyway)."""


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
                 timeout: float = 45.0, mcp: Optional[WfMcp] = None):
        self.base = base.rstrip("/")
        self._pw = password
        self._mcp = mcp
        self._http = httpx.AsyncClient(base_url=self.base + "/api/v1", timeout=timeout, transport=transport,
                                       follow_redirects=False)

    async def aclose(self) -> None:
        await self._http.aclose()
        if self._mcp is not None:
            await self._mcp.aclose()

    @property
    def native(self) -> bool:
        """Writes go through the native MCP server for this client."""
        return self._mcp is not None

    def _drop_native(self, why: Exception) -> None:
        log.warning("Wealthfolio native MCP refused (%s): this request continues on REST", type(why).__name__)
        self._mcp = None

    async def _nat(self, tool: str, args: Dict[str, Any]) -> Any:
        """One native call. Wealthfolio's own refusal text becomes a WealthfolioError (the same type REST raises)."""
        assert self._mcp is not None
        try:
            return await self._mcp.call(tool, args)
        except McpAuthError:
            raise
        except McpToolError as e:
            raise WealthfolioError(400, f"Wealthfolio: {str(e)[:300]}") from None
        except McpError as e:
            raise WealthfolioError(502, f"Wealthfolio: {str(e)[:200]}") from None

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

    async def assets(self) -> List[Dict[str, Any]]:
        """Every asset of the instance with its `kind` (INVESTMENT, PROPERTY, VEHICLE, COLLECTIBLE, LIABILITY...). Read only."""
        return await self.req("GET", "/assets") or []

    async def latest_quotes(self, asset_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """{assetId: latest quote} in ONE call (an asset with no quote is absent). For an alternative asset the quote IS its valuation."""
        if not asset_ids:
            return {}
        res = await self.req("POST", "/market-data/quotes/latest", json={"assetIds": list(asset_ids)}) or {}
        return {i: v["quote"] for i, v in res.items() if isinstance(v, dict) and v.get("quote")}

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

    # ── the import (REST, or native prepare_activity_import / commit_activity_import) ─────────────
    async def check_import(self, activity: Dict[str, Any]) -> List[Dict[str, Any]]:
        if self._mcp is not None:
            try:
                return [await self._native_check(activity)]
            except McpAuthError as e:
                self._drop_native(e)
        return await self.req("POST", "/activities/import/check", json={"activities": [activity]}) or []

    async def do_import(self, activity: Dict[str, Any]) -> Dict[str, Any]:
        if self._mcp is not None:
            try:
                return await self._native_import(activity)
            except McpAuthError as e:
                self._drop_native(e)
        return await self.req("POST", "/activities/import", json={"activities": [activity]}) or {}

    async def _native_check(self, act: Dict[str, Any]) -> Dict[str, Any]:
        res = await self._nat("prepare_activity_import", {"activities": [native_row(act)]})
        row = ((res or {}).get("rows") or [{}])[0]
        out = dict(act)
        out.update({k: row[k] for k in _RESOLVED if row.get(k) not in (None, "")})
        errs = split_messages(row.get("errors"))
        out["errors"] = errs or None
        out["warnings"] = split_messages(row.get("warnings")) or None
        out["isValid"] = bool(row.get("isValid", not errs))
        if row.get("isDuplicate"):
            out["duplicateOfId"] = str(row.get("duplicateOfId") or "duplicate")
        return out

    async def _native_import(self, act: Dict[str, Any]) -> Dict[str, Any]:
        res = await self._nat("commit_activity_import", {"activities": [native_row(act)]}) or {}
        s = res.get("summary") or {}
        rows = res.get("financialRows") or []
        if s.get("success") is False or s.get("errorMessage"):
            raise WealthfolioError(400, f"Wealthfolio: {str(s.get('errorMessage') or 'import failed')[:300]}")
        done = [r for r in rows if r.get("financialStatus") == "imported" and r.get("activityId")]
        return {"importRunId": res.get("importRunId"),
                "persistedRows": [{"index": r.get("index", i), "activityId": r["activityId"]} for i, r in enumerate(done)],
                "summary": {"total": s.get("total", len(rows)), "imported": len(done), "skipped": s.get("skipped", 0),
                            "duplicates": s.get("duplicates", 0)}}

    # ── edit / delete / backup (verified on a throwaway 3.13.1, 2026-12-11) ─
    async def find_activity(self, ident: str) -> Optional[Dict[str, Any]]:
        """By full id or by a unique prefix of at least 8 characters (what the tools print)."""
        ident = (ident or "").strip().lower()
        if len(ident) < 8:
            return None
        hits = [a for a in await self.activities(limit=3000) if str(a.get("id", "")).lower().startswith(ident)]
        return hits[0] if len(hits) == 1 else None

    async def update_activity(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """REST: PUT /activities (needs activityDate, symbol as {"id": assetId}). Native: prepare_activity_updates then
        commit_activity_updates with the same fields (`date`, `notes`), the preview's `splitReview` passed through."""
        if self._mcp is not None:
            try:
                return await self._native_update(payload)
            except McpAuthError as e:
                self._drop_native(e)
        return await self.req("PUT", "/activities", json=payload) or {}

    async def _native_update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        row: Dict[str, Any] = {"activityId": payload["id"]}
        for src, dst in (("activityDate", "date"), ("accountId", "accountId"), ("activityType", "activityType"),
                         ("quantity", "quantity"), ("unitPrice", "unitPrice"), ("amount", "amount"), ("currency", "currency"),
                         ("fee", "fee"), ("comment", "notes")):
            if payload.get(src) is not None:
                row[dst] = payload[src]
        prep = await self._nat("prepare_activity_updates", {"updates": [row]}) or {}
        got = (prep.get("rows") or [{}])[0]
        if got.get("status") != "ready":
            raise WealthfolioError(400, f"Wealthfolio: {str(got.get('error') or 'the edit is not valid')[:300]}")
        if got.get("splitReview"):
            row["splitReview"] = got["splitReview"]
        res = await self._nat("commit_activity_updates", {"updates": [row]}) or {}
        if res.get("errors") or not res.get("updated"):
            raise WealthfolioError(400, f"Wealthfolio: {_first_error(res)}")
        return {"id": payload["id"]}

    async def delete_activity(self, activity_id: str) -> None:
        """REST: DELETE /activities/{id}. Native: prepare_activity_deletions then commit_activity_deletions; one leg of a linked
        transfer is named together with the other, as the tool demands."""
        if self._mcp is not None:
            try:
                return await self._native_delete(activity_id)
            except McpAuthError as e:
                self._drop_native(e)
        await self.req("DELETE", f"/activities/{quote_path(activity_id)}")

    async def _native_delete(self, activity_id: str) -> None:
        ids = [activity_id]
        pair = await self.transfer_pair(activity_id)
        if pair:
            other = [str((pair.get(k) or {}).get("id")) for k in ("transferOut", "transferIn")]
            ids += [i for i in other if i and i != activity_id and i != "None"]
        prep = await self._nat("prepare_activity_deletions", {"activityIds": ids}) or {}
        bad = [r for r in prep.get("rows") or [] if r.get("status") != "ready"]
        if bad or not prep.get("rows"):
            raise WealthfolioError(400, f"Wealthfolio: {str((bad or [{}])[0].get('error') or 'the deletion is not valid')[:300]}")
        res = await self._nat("commit_activity_deletions", {"activityIds": ids}) or {}
        gone = len(res.get("deleted") or []) + len(res.get("deletedWithPair") or [])     # the 2nd leg of a pair is listed apart
        if res.get("errors") or gone < len(ids):
            raise WealthfolioError(400, f"Wealthfolio: {_first_error(res)}")

    async def backup(self) -> str:
        """Database backup file BEFORE a destructive write; returns its file name. REST only (not in the MCP server)."""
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
        if self._mcp is not None:
            try:
                res = await self._nat("unlink_transfer_activities", {"pairs": [{"activityAId": a_id, "activityBId": b_id}]}) or {}
                if res.get("errors") or not res.get("unlinked"):
                    raise WealthfolioError(400, f"Wealthfolio: {_first_error(res)}")
                return
            except McpAuthError as e:
                self._drop_native(e)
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
        """REST: the shape the Wealthfolio web UI sends when you edit a manual price (204, no body). Native:
        prepare_quote_import then commit_quote_import with `overwrite` (the person asked for THIS price on that day)."""
        if self._mcp is not None:
            try:
                return await self._native_quote(asset_id, day, price, currency)
            except McpAuthError as e:
                self._drop_native(e)
        quote = {"id": f"{asset_id}_{day}_MANUAL", "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "dataSource": "MANUAL", "timestamp": f"{day}T00:00:00Z", "assetId": asset_id,
                 "open": price, "high": price, "low": price, "close": price, "adjclose": price, "volume": 0,
                 "currency": currency}
        await self.req("PUT", f"/market-data/quotes/{quote_path(asset_id)}", json=quote)

    async def _native_quote(self, asset_id: str, day: str, price: float, currency: str) -> None:
        args = {"quotes": [{"assetId": asset_id, "date": day, "price": price, "currency": currency, "overwrite": True}]}
        prep = await self._nat("prepare_quote_import", args) or {}
        row = (prep.get("rows") or [{}])[0]
        if row.get("outcome") not in ("create", "update", "skip"):
            raise WealthfolioError(400, f"Wealthfolio: {_first_error(row)}")
        res = await self._nat("commit_quote_import", args) or {}
        if res.get("committed") is not True:
            raise WealthfolioError(400, f"Wealthfolio: {_first_error((res.get('rows') or [{}])[0])}")


    # ── price source of an asset (custom providers, verified on a throwaway 3.13.1, 2026-12-11) ──
    async def put(self, path: str, body: Any) -> Any:
        return await self.req("PUT", path, json=body)

    async def delete(self, path: str) -> Any:
        return await self.req("DELETE", path)

    async def custom_providers(self) -> List[Dict[str, Any]]:
        return await self.req("GET", "/custom-providers") or []

    async def custom_provider_codes(self) -> set:
        """The codes of the custom providers. A 3.13.1 throwaway lists them with `id` (the code you POSTed); older answers `code`."""
        return {str(p.get("code") or p.get("id")) for p in await self.custom_providers()}

    async def asset_profile(self, asset_id: str) -> Dict[str, Any]:
        return await self.req("GET", "/assets/profile", params={"assetId": asset_id}) or {}

    async def set_quote_mode(self, asset_id: str, mode: str) -> None:
        if self._mcp is not None:
            try:
                return await self._native_asset_update({"assetId": asset_id, "quoteMode": mode})
            except McpAuthError as e:
                self._drop_native(e)
        await self.put(f"/assets/pricing-mode/{quote_path(asset_id)}", {"quoteMode": mode})

    async def bind_source(self, asset: Dict[str, Any], code: str) -> None:
        """Bind an asset to the custom provider `code` (MARKET mode). REST: pricing-mode PUT when it was MANUAL, then the profile
        PUT with providerConfig. Native: ONE prepare_asset_update + commit_asset_update, which also asks the provider for a quote
        first and saves NOTHING when it returns none (REST bound anyway and the caller found out afterwards)."""
        aid = asset["id"]
        if self._mcp is not None:
            try:
                return await self._native_asset_update({"assetId": aid, "quoteMode": "MARKET", "preferredProvider": f"CUSTOM:{code}"})
            except McpAuthError as e:
                self._drop_native(e)
        if (asset.get("quoteMode") or "").upper() == "MANUAL":
            await self.set_quote_mode(aid, "MARKET")        # a MANUAL asset ignores every provider
        await self.bind_provider(aid, await self.asset_profile(aid), code)

    async def _native_asset_update(self, args: Dict[str, Any]) -> None:
        prep = await self._nat("prepare_asset_update", args) or {}
        if prep.get("errors") or prep.get("ready") is False:
            raise _asset_refusal(prep)
        res = await self._nat("commit_asset_update", args) or {}
        if res.get("committed") is not True:
            raise _asset_refusal(res)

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
        """REST: POST /market-data/sync. Native: refresh_market_data (queued job) and a short wait for the first quote."""
        if self._mcp is not None:
            try:
                await self._nat("refresh_market_data", {"mode": "latest", "assetIds": [asset_id]})
                await asyncio.sleep(SYNC_WAIT)
                return
            except McpAuthError as e:
                self._drop_native(e)
        await self.req("POST", "/market-data/sync", json={"assetIds": [asset_id], "refetchAll": True})


# fields prepare_activity_import resolves for a row; merged back before the commit ("review identity fields", per the tool)
_RESOLVED = ("assetId", "symbol", "symbolName", "exchangeMic", "quoteCcy", "instrumentType", "quoteMode", "providerId", "providerSymbol")
# what a row of prepare_/commit_activity_import accepts of ours (isDraft/isValid/lineNumber and the like are REST-only)
_ROW_KEYS = ("date", "activityType", "currency", "symbol", "symbolName", "assetId", "instrumentType", "exchangeMic", "quoteCcy",
             "quoteMode", "isin", "providerId", "providerSymbol", "quantity", "unitPrice", "amount", "fee", "tax", "fxRate",
             "subtype", "accountId", "comment")


def native_row(act: Dict[str, Any]) -> Dict[str, Any]:
    """A REST activity as a row of the native import tools: only known keys, no nulls, no empty symbol."""
    row = {k: act[k] for k in _ROW_KEYS if act.get(k) is not None and act.get(k) != ""}
    if act.get("assetId") and row.get("symbol") == act.get("assetId"):
        row.pop("symbol", None)
    return row


def split_messages(msgs: Any) -> Dict[str, List[str]]:
    """["symbol: Could not find ..."] (native) or {"symbol": [...]} (REST) as {"symbol": [...]}."""
    if isinstance(msgs, dict):
        return {k: list(v) for k, v in msgs.items() if v}
    out: Dict[str, List[str]] = {}
    for m in msgs or []:
        field, sep, rest = str(m).partition(": ")
        if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", field):
            field, rest = "general", str(m)
        out.setdefault(field, []).append(rest)
    return out


def _asset_refusal(res: Any) -> Exception:
    why = _first_error(res)
    return NoQuoteError(why) if "returned no quote" in why else WealthfolioError(400, f"Wealthfolio: {why}")


def _first_error(res: Any) -> str:
    """The first reason a native result gives for a refusal that did not come as `isError`."""
    if isinstance(res, dict):
        for key in ("errors", "error", "message"):
            v = res.get(key)
            if isinstance(v, list) and v:
                v = v[0]
            if isinstance(v, dict):
                v = v.get("message") or v.get("error")
            if v:
                return str(v)[:300]
    return "the change was not applied"


PROFILE_READONLY = ("kind", "isActive", "instrumentSymbol", "instrumentKey", "exchangeName", "createdAt", "updatedAt",
                    "valuationMarketPrice", "valuationMarketCurrency")


def scope(account: str = "") -> Dict[str, Any]:
    return {"type": "account", "accountId": account} if account else {"type": "all"}
