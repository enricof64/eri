# SPDX-License-Identifier: AGPL-3.0-only
"""Open Wearables (self-hosted) — read-only client, with the CALLER's API key.

Routes used (verified on the running instance 2026-10-13, app/api/routes/v1):
- GET /api/v1/users/{id}/summaries/{sleep|recovery|activity}?start_date&end_date&limit&cursor
- GET /api/v1/users/{id}/health-scores?start_date&end_date&category&limit&offset
  (WHOOP cloud recovery/strain history: category recovery|strain, provider whoop)
- GET /api/v1/users/{id}/events/workouts?start_date&end_date&limit&cursor
Header `X-Open-Wearables-API-Key`. Pagination: {data, pagination{next_cursor, has_more}}.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx


class WearablesError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message, self.status = message, status


MAX_PAGES = 12


class OpenWearables:
    def __init__(self, base: str, token: str, user_id: str,
                 transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 20.0):
        self.user_id = user_id
        self._client = httpx.AsyncClient(base_url=base.rstrip("/"), timeout=timeout, transport=transport,
                                         headers={"X-Open-Wearables-API-Key": token})

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        try:
            r = await self._client.get(f"/api/v1/users/{self.user_id}/{path}", params=params)
        except httpx.HTTPError as e:
            raise WearablesError(f"Open Wearables non raggiungibile ({type(e).__name__})") from None
        if r.status_code in (401, 403):
            raise WearablesError("Open Wearables ha rifiutato la chiave del connettore «wearables»: "
                                 "controllala in Impostazioni → Moduli collegati", 401)
        if r.status_code == 404:
            raise WearablesError("utente non trovato su Open Wearables: controlla «ID utente» nel connettore", 404)
        if r.status_code >= 400:
            raise WearablesError(f"Open Wearables: errore {r.status_code}")
        try:
            d = r.json()
        except ValueError:
            raise WearablesError("Open Wearables: risposta non valida") from None
        return d if isinstance(d, dict) else {"data": d}

    async def _paged(self, path: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        p = dict(params, limit=100)
        for _ in range(MAX_PAGES):
            d = await self._get(path, p)
            out.extend(x for x in d.get("data") or [] if isinstance(x, dict))
            pg = d.get("pagination") or {}
            if not pg.get("has_more") or not pg.get("next_cursor"):
                break
            p["cursor"] = pg["next_cursor"]
        return out

    async def summaries(self, kind: str, start: str, end: str) -> List[Dict[str, Any]]:
        return await self._paged(f"summaries/{kind}", {"start_date": start, "end_date": end})

    async def workouts(self, start: str, end: str) -> List[Dict[str, Any]]:
        return await self._paged("events/workouts", {"start_date": start, "end_date": end})

    async def scores(self, category: str, start: str, end: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        off = 0
        for _ in range(MAX_PAGES):
            d = await self._get("health-scores", {"start_date": start, "end_date": end, "category": category,
                                                  "limit": 500, "offset": off})
            rows = [x for x in d.get("data") or [] if isinstance(x, dict)]
            out.extend(rows)
            if not (d.get("pagination") or {}).get("has_more") or not rows:
                break
            off += len(rows)
        return out
