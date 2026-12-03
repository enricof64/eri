# SPDX-License-Identifier: AGPL-3.0-only
"""Who is this unknown number? An online spam lookup for ERI Telefono (SPEC §189.12).

`GET /v1/app/caller/lookup?number=` (under the caller-card prefix: `/v1/calls/{cid}` would
swallow `/v1/calls/lookup`). Opt-in: the person's `phone_spam_lookup` app setting (§182,
default off) — without it the answer is 403 `caller.lookup_off`.

Privacy, in this order:
1. A number of the person's own contacts (the caller index) is NEVER searched: the answer
   is `verdict: "contact"` from the index, nothing leaves the server.
2. Only the number goes out, to ERI's own SearXNG (`SEARXNG_URL`; NOT to a hosted
   `WEB_SEARCH_PROVIDER`, SPEC §830.5: a phone number never goes to a third-party API), never the person's name, never the call log. Closed services (Truecaller,
   Hiya, Google) have no API that allows this; tellows has a paid partner API — not used.
3. Answers are cached 7 days per person, keyed by a hash of the number (`CALL_LOOKUP_STORE`).

The verdict is a heuristic over the results' titles and snippets, in Italian, French and
English (spam-report sites, «truffa», «démarchage», «scam»…): `spam` (several reports or a
report site), `likely_spam`, `business` (a company page names the number), `unknown`. It
never blocks a call: the phone only shows it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, Query

from . import app_settings, calls, http
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("assist.call_lookup")

TTL_S = 7 * 86400
MAX_ENTRIES = 2000
_LOCK = asyncio.Lock()

# sites whose whole purpose is user reports about phone numbers
REPORT_SITES = ("tellows", "shouldianswer", "chi-chiama", "chiamatemolestatrici", "numerospam", "telguarder",
                "callfilter", "numeroinconnu", "quiappelle", "doisjerepondre", "who-called", "whocallsme",
                "spamcalls", "unknownphone", "800notes", "numeroinfo", "infonumero")
SPAM_WORDS = ("spam", "truffa", "truffatori", "molest", "telemarketing", "call center", "callcenter", "pubblicit",
              "fastidios", "arnaque", "démarchage", "demarchage", "harcèlement", "harcelement", "indésirable",
              "indesirable", "escroquer", "scam", "robocall", "fraud", "phishing", "nuisance")
BUSINESS_WORDS = ("s.r.l", "srl", "s.p.a", "spa ", "sas ", "sarl", "contatti", "contact", "assistenza", "service client",
                  "servizio clienti", "customer service", "orari", "horaires")


def _path() -> str:
    return os.getenv("CALL_LOOKUP_STORE", "/data/call_lookup.json")


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("call lookup cache unreadable")
        return {}


def _save(d: Dict[str, Any]) -> None:
    p = _path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)


def _key(user_id: str, e164: str) -> str:
    return hashlib.sha256(f"{user_id}|{e164}".encode()).hexdigest()[:32]


def _forms(e164: str) -> List[str]:
    """The ways a page writes the number: +33612345678, 0612345678, 06 12 34 56 78."""
    out = [e164]
    cc = settings_cc()
    digits = e164.lstrip("+")
    if digits.startswith(cc):
        nat = "0" + digits[len(cc):]
        out.append(nat)
        if len(nat) == 10:
            out.append(" ".join(nat[i:i + 2] for i in range(0, 10, 2)))
    return out


def settings_cc() -> str:
    return calls._cfg()["default_cc"]


def classify(rows: List[Dict[str, Any]], forms: List[str]) -> Dict[str, Any]:
    """Pure: the verdict from search results (title, content, url). Unit-tested."""
    reports, spam_hits, business_hits = 0, 0, 0
    sources = []
    compact = [re.sub(r"\D", "", f) for f in forms]
    for r in rows:
        text = f"{r.get('title') or ''} {r.get('content') or ''}".lower()
        url = str(r.get("url") or "")
        host = urlparse(url).netloc.lower()
        digits = re.sub(r"\D", "", text)
        mentions = any(c and c in digits for c in compact)
        if not mentions:
            continue
        is_report = any(s in host for s in REPORT_SITES)
        spammy = any(w in text for w in SPAM_WORDS)
        reports += is_report
        spam_hits += spammy
        business_hits += any(w in text for w in BUSINESS_WORDS) and not spammy and not is_report
        if len(sources) < 4:
            sources.append({"title": str(r.get("title") or "")[:120], "url": url[:300], "host": host[:80],
                            "snippet": str(r.get("content") or "")[:240]})
    if spam_hits >= 2 or (reports and spam_hits):
        verdict = "spam"
    elif spam_hits == 1 or reports >= 2:
        verdict = "likely_spam"
    elif business_hits:
        verdict = "business"
    else:
        verdict = "unknown"
    label = sources[0]["title"] if sources and verdict in ("business", "spam", "likely_spam") else None
    return {"verdict": verdict, "label": label, "reports": reports, "spam_mentions": spam_hits, "sources": sources}


async def _search(query: str) -> List[Dict[str, Any]]:
    if not settings().searxng_url:
        return []
    try:
        r = await http.client().get(f"{settings().searxng_url}/search", timeout=8,
                                    params={"q": query, "format": "json", "safesearch": 0})
        r.raise_for_status()
        return [x for x in r.json().get("results", []) if isinstance(x, dict)][:10]
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as e:
        log.warning("call lookup search error=%s", type(e).__name__)
        return []


async def lookup_number(p: Principal, uid: str, number: str, refresh: bool = False) -> Dict[str, Any]:
    if not app_settings.view(uid)["settings"].get("phone_spam_lookup"):
        raise ApiError(403, "caller.lookup_off", "online number lookup is off (app setting phone_spam_lookup)")
    cc = settings_cc()
    e164 = calls.normalize_number(number, cc)
    if not e164:
        raise ApiError(422, "caller.bad_number", "not a phone number")
    # 1. the person's own contacts are never searched
    try:
        idx = await calls.phone_index(uid)
        known = calls.lookup(idx, e164)
    except ApiError:
        known = []
    if known:
        return {"number": number, "e164": e164, "verdict": "contact", "label": known[0].get("name"),
                "sources": [], "cached": False}
    k = _key(uid, e164)
    if not refresh:
        hit = (_load().get(k) or {})
        if hit and hit.get("at", 0) + TTL_S > time.time():
            return dict(hit["result"], number=number, e164=e164, cached=True)
    forms = _forms(e164)
    rows = await _search(" OR ".join(f'"{f}"' for f in forms[:2]))
    res = classify(rows, forms)
    res["searched"] = bool(rows)
    async with _LOCK:
        d = _load()
        d[k] = {"at": int(time.time()), "result": res}
        if len(d) > MAX_ENTRIES:
            for old in sorted(d, key=lambda x: d[x].get("at", 0))[: len(d) - MAX_ENTRIES]:
                d.pop(old, None)
        _save(d)
    return dict(res, number=number, e164=e164, cached=False)


router = APIRouter(prefix="/v1/app/caller")


@router.get("/lookup")
async def caller_lookup(number: str = Query(..., min_length=3, max_length=40), refresh: bool = False,
                        user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await lookup_number(p, p.ensure_own(user_id, shared=True), number, refresh)
