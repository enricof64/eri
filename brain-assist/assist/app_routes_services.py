# SPDX-License-Identifier: MPL-2.0
"""«Services» sections of the app (2026-10-07): Finance, Health, Wiki, Weather.

All READ ONLY and within the token's scope: every `user_id` goes through
`principal.ensure()`; wiki notebooks are filtered by owner.
The keys (Wealthfolio, SiYuan) stay on the server (`services_app`).
The calendar is not here: `/v1/app/calendar` already exists in `gateway.py`.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import brain, services_app
from .app_routes_brain import _personal_scope
from .auth import Principal, require_principal, tasks_allowed
from .errors import ApiError

router = APIRouter(prefix="/v1/app")


# ── Finanza (Wealthfolio) ───────────────────────────────────────────────────
@router.get("/finance")
async def app_finance(user_id: Optional[str] = None,
                      history_days: int = Query(180, ge=0, le=1825),
                      p: Principal = Depends(require_principal)):
    """Net worth, accounts and groups live; with `history_days` > 0 also
    the net worth trend (sum of the accounts' valuations). The history
    fails on its own: `history_error` in place of the points, the rest stays."""
    uid = p.ensure_own(user_id)
    ov = await services_app.finance_overview(uid)
    out: Dict[str, Any] = {
        "user_id": uid, "total": ov.get("totale"), "as_of": ov.get("as_of"),
        "as_of_oldest": ov.get("as_of_piu_vecchia"),
        "accounts": [{"id": c.get("id"), "name": c.get("nome"), "group": c.get("gruppo"),
                      "currency": c.get("valuta"), "value": c.get("valore"), "as_of": c.get("as_of")}
                     for c in ov.get("conti") or []],
        "groups": [{"name": g.get("gruppo"), "value": g.get("valore")} for g in ov.get("per_gruppo") or []],
    }
    if history_days:
        try:
            h = await services_app.finance_history(uid, history_days, [a["id"] for a in out["accounts"] if a["id"]])
            out["history"] = h["points"]
            out["change_30d"] = services_app.change_over(h["points"], 30)
            out["change_period"] = services_app.change_over(h["points"], history_days)
        except ApiError as e:
            out["history"], out["history_error"] = [], e.message
    return out


# ── Salute (Open-Wearables) ─────────────────────────────────────────────────
@router.get("/health")
async def app_health(user_id: Optional[str] = None, limit: int = Query(30, ge=1, le=200),
                     p: Principal = Depends(require_principal)):
    uid = p.ensure_own(user_id)
    d = await services_app.health_scores(uid, limit)
    return {"user_id": uid, "categories": d.get("categorie") or [],
            "latest": {k: _score(v) for k, v in (d.get("ultimi") or {}).items() if v},
            "series": {k: [_score(x) for x in v] for k, v in (d.get("serie") or {}).items()}}


def _score(x: dict) -> dict:
    return {"value": x.get("valore"), "at": x.get("quando"), "provider": x.get("provider"),
            "components": x.get("componenti") or {}}


# ── Wiki (SiYuan) ───────────────────────────────────────────────────────────
async def _wiki_scope(p: Principal):
    reg = await brain.registry()
    return _personal_scope(p), bool(tasks_allowed(p, reg.get("primary", "")))


@router.get("/wiki/notebooks")
async def app_wiki_notebooks(p: Principal = Depends(require_principal)):
    scope, household = await _wiki_scope(p)
    return {"notebooks": await services_app.wiki_notebooks(scope, household)}


@router.get("/wiki/docs")
async def app_wiki_docs(notebook: str = Query(..., min_length=1, max_length=64),
                        path: str = Query("/", max_length=400),
                        p: Principal = Depends(require_principal)):
    scope, household = await _wiki_scope(p)
    return await services_app.wiki_docs(notebook, path, scope, household)


@router.get("/wiki/search")
async def app_wiki_search(q: str = Query(..., min_length=1, max_length=500),
                          limit: int = Query(20, ge=1, le=50),
                          p: Principal = Depends(require_principal)):
    scope, household = await _wiki_scope(p)
    return {"query": q, "results": await services_app.wiki_search(q.strip(), scope, household, limit)}


@router.get("/wiki/doc/{doc_id}")
async def app_wiki_doc(doc_id: str, p: Principal = Depends(require_principal)):
    scope, household = await _wiki_scope(p)
    return await services_app.wiki_doc(doc_id, scope, household)


# ── Meteo ───────────────────────────────────────────────────────────────────
@router.get("/weather")
async def app_weather(lat: Optional[float] = Query(None, ge=-90, le=90),
                      lon: Optional[float] = Query(None, ge=-180, le=180),
                      user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    """Weather for the given coordinates; without them, for the profile's last
    known position (if it is less than 12 hours old), otherwise for home."""
    uid = p.ensure(user_id)
    place, source = None, "coords"
    if lat is None or lon is None:
        h = services_app.home()
        if h is not None:
            lat, lon, place, source = h["lat"], h["lon"], h["name"], "home"
        else:
            lat = lon = None
        # Only the caller's own position: another profile's would leak where
        # they are without their consent (finding 12) -> home.
        try:
            loc = (await asyncio.wait_for(brain.location_current(uid), 4)
                   if uid == p.user_id else {})
            if loc.get("found") and loc.get("lat") is not None and (loc.get("age_seconds") or 1e9) < 12 * 3600:
                lat, lon, source = float(loc["lat"]), float(loc["lon"]), "location"
                place = (loc.get("place") or "").split(",")[0].strip() or None
        except (ApiError, asyncio.TimeoutError):
            pass
    if lat is None or lon is None:
        raise ApiError(404, "weather.no_location",
                       "no recent position and no home set (WEATHER_HOME_LAT/WEATHER_HOME_LON)")
    d = await services_app.weather(lat, lon, place)
    return dict(d, source=source)


# ── Read aloud (2026-12-10) ─────────────────────────────────────────────────
class SpeechIn(BaseModel):
    text: str = Field(min_length=1, max_length=1500)
    lang: Optional[str] = None


@router.post("/speech")
async def app_speech(body: SpeechIn, p: Principal = Depends(require_principal)):
    """One short piece of text in ERI's own voice (the server TTS the voice chat
    uses), for the apps' per-message «read aloud». PCM16 mono, rate in
    `X-Sample-Rate` (the same 24 kHz as the voice socket). The app cuts the answer
    into pieces of a sentence or two and asks for them one after the other, so
    the first sound comes after ~1 s and a stop cancels the next requests."""
    from . import llm
    from . import voice as _voice
    from .lang import default_lang
    OUT_RATE, WavStripper = _voice.OUT_RATE, _voice.WavStripper

    lang = body.lang or default_lang()
    text = _voice.speakable(body.text.strip(), lang)
    if not text.strip():
        raise ApiError(400, "speech.empty", "nothing to say")
    # SPEC §853.7: the body is streamed as the voice renders it (the voice sends a sentence at a
    # time), so the app starts playing after the first sentence and not after the whole piece.
    # Errors before the first sample are still a proper HTTP error; after it the connection is cut.
    strip = WavStripper()
    stream = llm.speech_stream(text, fmt="wav", lang=lang)
    first = b""
    try:
        async for chunk in stream:
            first = strip.feed(chunk)
            if first:
                break
    except BaseException:
        await stream.aclose()
        raise
    if not first:
        await stream.aclose()
        raise ApiError(502, "tts.empty", "the voice returned no audio")

    async def body():
        try:
            yield first
            async for chunk in stream:
                pcm = strip.feed(chunk)
                if pcm:
                    yield pcm
        finally:
            await stream.aclose()          # the app stopped: close the request to the voice too

    return StreamingResponse(body(), media_type="audio/L16",
                             headers={"X-Sample-Rate": str(OUT_RATE), "Cache-Control": "no-store"})
