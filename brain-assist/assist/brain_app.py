# SPDX-License-Identifier: MPL-2.0
"""Client towards eri-brain-api / eri-rag-api / Immich for the app's sections
(Memories, Diary, Documents, Tasks, Contacts, Map+Photos, Graph, System).

Same rule as `brain.py`: every function receives a `user_id` (or a list)
ALREADY checked against the token's scope with `principal.ensure()`. The service
token sees everything, so there is no default here.

Separate module from `brain.py` on purpose: the sections grow on their own and
must not touch the Assist path.
"""
from __future__ import annotations

import base64
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, unquote
from zoneinfo import ZoneInfo

import httpx

from . import http
from .brain import _m, _req
from .config import settings
from .errors import ApiError


# ── Memorie ─────────────────────────────────────────────────────────────────
async def memory_get(memory_id: str) -> dict:
    d = await _req("GET", _m(f"/v1/memories/{quote(memory_id, safe='')}"), timeout=10)
    if not isinstance(d, dict) or not d.get("id"):
        raise ApiError(404, "not_found", "memory not found")
    return d


async def memory_update(memory_id: str, text: str, confirm: bool = False) -> dict:
    body: Dict[str, Any] = {"memory": text}
    if confirm:
        body["confirm"] = True      # SPEC §166: «Correggi» — the person's own text
    return await _req("PATCH", _m(f"/v1/memories/{quote(memory_id, safe='')}"),
                      json=body, timeout=30)


async def memory_delete(memory_id: str) -> dict:
    return await _req("DELETE", _m(f"/v1/memories/{quote(memory_id, safe='')}"), timeout=20)


# ── SPEC §166: memory review ────────────────────────────────────────────────
async def memory_confirm(memory_id: str) -> dict:
    return await _req("POST", _m(f"/v1/memories/{quote(memory_id, safe='')}/confirm"), timeout=15)


async def memory_use_document(memory_id: str, doc_id: Optional[str]) -> dict:
    return await _req("POST", _m(f"/v1/memories/{quote(memory_id, safe='')}/use-document"),
                      json={"doc_id": doc_id} if doc_id else {}, timeout=30)


async def memory_review(user_id: str, limit: int = 100) -> dict:
    return await _req("GET", _m("/v1/memories/review"), params={"user_id": user_id, "limit": limit},
                      timeout=20)


async def memory_about(user_id: str, query: str, limit: int = 20) -> dict:
    return await _req("POST", _m("/v1/memories/about"), timeout=40,
                      json={"query": query, "user_id": user_id, "limit": limit, "check": True})


def _mtype(m: dict) -> str:
    # the "real" memories often have no `type`: missing means memory
    return (m.get("metadata") or {}).get("type") or "memory"


async def memories_filtered(user_id: str, q: str, limit: int, category: Optional[str],
                            tag: Optional[str], mtype: Optional[str] = "memory") -> List[dict]:
    """Semantic search or listing, with filters on category, tag and type.

    The type is filtered HERE and not in eri-brain-api: up there `type=memory` wants the
    explicit field, and most memories do not have it (verified
    on 2026-10-06: with the filter upstream the list came back empty). For the same
    reason more are requested and trimmed afterwards."""
    if q.strip():
        body: Dict[str, Any] = {"query": q.strip(), "user_id": user_id,
                                "limit": min(limit * (3 if mtype else 1), 100)}
        if category:
            body["category"] = category
        if tag:
            body["tags"] = [tag]
        d = await _req("POST", _m("/v1/memories/search/"), timeout=10, json=body)
        res = d.get("results") or []
        if mtype:
            res = [m for m in res if _mtype(m) == mtype]
        return res[:limit]
    params: Dict[str, Any] = {"user_id": user_id, "limit": 1000 if (tag or mtype) else limit}
    if category:
        params["category"] = category
    d = await _req("GET", _m("/v1/memories/"), params=params, timeout=20)
    res = d.get("results") or []
    if mtype:
        res = [m for m in res if _mtype(m) == mtype]
    if tag:
        res = [m for m in res if tag in ((m.get("metadata") or {}).get("tags") or [])]
    # most recent first: it is what one expects from a list
    res.sort(key=lambda m: m.get("updated_at") or m.get("created_at") or "", reverse=True)
    return res[:limit]


async def memory_facets(user_id: str) -> dict:
    """Categorie e tag in uso (sulle ultime 1.000 memorie), per i filtri."""
    d = await _req("GET", _m("/v1/memories/"), timeout=20,
                   params={"user_id": user_id, "limit": 1000})
    cats: Dict[str, int] = {}
    tags: Dict[str, int] = {}
    for m in d.get("results") or []:
        if _mtype(m) != "memory":
            continue
        meta = m.get("metadata") or {}
        c = (meta.get("category") or "").strip().lower()
        if c:
            cats[c] = cats.get(c, 0) + 1
        for t in meta.get("tags") or []:
            t = str(t).strip().lower()
            if t:
                tags[t] = tags.get(t, 0) + 1
    top = lambda d_, n: [{"name": k, "count": v} for k, v in
                         sorted(d_.items(), key=lambda x: (-x[1], x[0]))[:n]]
    return {"categories": top(cats, 40), "tags": top(tags, 60)}


# ── Diario vocale ───────────────────────────────────────────────────────────
async def journal_audio(audio: bytes, filename: str, user_id: str, day: Optional[str],
                        analyze: bool = True) -> dict:
    """STT + diario + analisi in eri-brain-api (`/v1/journal/audio`). Lento apposta:
    trascrizione, correzione e analisi LLM in fila, fino a qualche decina di s."""
    return await _req("POST", _m("/v1/journal/audio"), timeout=240, json={
        "audio_b64": base64.b64encode(audio).decode(), "filename": filename or "diario.m4a",
        "date": day, "user_id": user_id, "analyze": analyze})


# ── Documenti / file ────────────────────────────────────────────────────────
def _pub(name: str) -> str:
    return (os.getenv(name) or "").strip().rstrip("/")


def source_link(source: str, doc_id: str) -> Optional[str]:
    """Link to the original source, if its public URL is configured.

    The bases come from environment variables (PUBLIC_*_URL): there are no host
    names in the code, and without the variable the link simply is not there."""
    s = (source or "").lower()
    did = doc_id or ""
    if s == "paperless":
        m = re.match(r"paperless:(\d+)$", did)
        base = _pub("PUBLIC_PAPERLESS_URL")
        return f"{base}/documents/{m.group(1)}/details" if (m and base) else None
    if s == "nextcloud":
        base = _pub("PUBLIC_NEXTCLOUD_URL")
        m = re.match(r"/?remote\.php/dav/files/[^/]+(/.*)$", did)
        if not (m and base):
            return None
        path = unquote(m.group(1))
        folder = path.rsplit("/", 1)[0] or "/"
        return f"{base}/index.php/apps/files/?dir={quote(folder)}&scrollto={quote(path.rsplit('/', 1)[-1])}"
    if s == "siyuan":
        # SiYuan's protocol opens the block in the app, if installed.
        bid = did.split(":")[-1]
        return f"siyuan://blocks/{bid}" if re.match(r"^\d{14}-[a-z0-9]{7}$", bid) else None
    if s == "wiki":
        # Native wiki page (SPEC 806): the dashboard opens it at `#wp/<id>`; needs WEB_PUBLIC_URL.
        base = _pub("WEB_PUBLIC_URL")
        pid = did.split(":")[-1]
        return f"{base}/#wp/{pid}" if (base and re.match(r"^[0-9A-HJKMNP-TV-Z]{26}$", pid)) else None
    if s == "immich":
        base = _pub("PUBLIC_IMMICH_URL")
        return f"{base}/photos" if base else None
    return None


async def files_search(query: str, user_ids: List[str], limit: int,
                       source: Optional[str] = None) -> List[dict]:
    """Single search over the WHOLE readable scope (e.g. alice + family), a
    single call: eri-rag-api accepts `user_ids` and does a single rerank,
    so scores are comparable (see SearchRequest in rag-api)."""
    body: Dict[str, Any] = {"query": query, "user_id": user_ids[0], "user_ids": user_ids,
                            "limit": limit}
    if source:
        body["source"] = source
    d = await _req("POST", f"{settings().rag_api}/v1/search", timeout=25, json=body)
    out, seen = [], set()
    for r in d.get("results") or []:
        key = (r.get("user_id"), r.get("doc_id"))
        if key in seen:      # several chunks of the same document: keep the best
            continue
        seen.add(key)
        out.append({"doc_id": r.get("doc_id"), "title": unquote(r.get("title") or ""),
                    "source": r.get("source"), "user_id": r.get("user_id"),
                    "score": r.get("score"), "snippet": (r.get("text") or "")[:400],
                    "link": source_link(r.get("source") or "", r.get("doc_id") or "")})
    return out


DOC_TEXT_CAP = 60_000


async def file_doc(doc_id: str, user_id: str, source: Optional[str]) -> dict:
    params = {"doc_id": doc_id, "user_id": user_id}
    if source:
        params["source"] = source
    d = await _req("GET", f"{settings().rag_api}/v1/document", params=params, timeout=20)
    chunks = d.get("chunks") or []
    text = "\n\n".join((c.get("text") or "") for c in chunks)
    return {"doc_id": d.get("doc_id") or doc_id, "title": unquote(d.get("title") or ""),
            "source": d.get("source"), "user_id": user_id, "chunks": len(chunks),
            "text": text[:DOC_TEXT_CAP], "truncated": len(text) > DOC_TEXT_CAP,
            "link": source_link(d.get("source") or "", d.get("doc_id") or doc_id)}


# ── Task, contatti ──────────────────────────────────────────────────────────
async def contact_note(user_id: str, contact_id: int, body: str) -> dict:
    return await _req("POST", _m("/v1/crm/notes"), timeout=20,
                      json={"contact_id": int(contact_id), "body": body, "user_id": user_id})


async def contact_note_delete(user_id: str, note_id: int) -> dict:
    """eri-brain-api already has `DELETE /v1/crm/notes/{id}` (P7 clean-up); no
    caller used it from here yet. `matrix.monica_sync` needs it to rewrite
    its one marked note per contact instead of piling up duplicates."""
    return await _req("DELETE", _m(f"/v1/crm/notes/{int(note_id)}"), timeout=20,
                      params={"user_id": user_id})


async def birthdays_today(user_id: str) -> dict:
    # only the contacts the person asked to be reminded of (the default tag): no switch, no reminder
    return await _req("GET", _m("/v1/crm/birthdays-today"), timeout=30,
                      params={"user_id": user_id})


async def crm_reminders(user_id: str, days: int) -> dict:
    return await _req("GET", _m("/v1/crm/reminders"), timeout=30,
                      params={"user_id": user_id, "days": days})


# ── Mappa ───────────────────────────────────────────────────────────────────
async def location_points(user_id: str, start: Optional[str], end: Optional[str],
                          max_points: int) -> dict:
    params: Dict[str, Any] = {"user_id": user_id, "max_points": max_points}
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    return await _req("GET", _m("/v1/location/points"), params=params, timeout=40)


async def photo_days(user_id: str) -> dict:
    return await _req("GET", _m("/v1/location/photodays"), params={"user_id": user_id}, timeout=20)


# ── Immich (the keys stay on the server) ────────────────────────────────────
_IMMICH: Dict[str, Any] = {"exp": 0.0, "users": {}}
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


async def immich_conf(user_id: str) -> Tuple[str, str]:
    """The user's Immich URL and API key, from eri-brain-api's connector
    registry (internal route, service token). 10 min cache."""
    if _IMMICH["exp"] < time.time():
        d = await _req("GET", _m("/v1/internal/connections/immich"), timeout=10)
        _IMMICH["users"] = {u: c for u, c in (d.get("users") or {}).items()
                            if c.get("url") and c.get("token")}
        _IMMICH["exp"] = time.time() + 600
    c = _IMMICH["users"].get(user_id)
    if not c:
        raise ApiError(404, "photos.not_configured", f"Immich is not configured for '{user_id}'")
    return c["url"].rstrip("/"), c["token"]


def reset_cache() -> None:
    _IMMICH.update({"exp": 0.0, "users": {}})
    _GRAPH.clear()


def _day_bounds_utc(day: str) -> Tuple[str, str]:
    try:
        d = date.fromisoformat(day[:10])
    except ValueError:
        raise ApiError(422, "request.invalid", f"invalid date: {day!r}")
    tz = ZoneInfo(settings().timezone)
    a = datetime.combine(d, datetime.min.time(), tz).astimezone(ZoneInfo("UTC"))
    b = a + timedelta(days=1)
    f = "%Y-%m-%dT%H:%M:%S.000Z"
    return a.strftime(f), b.strftime(f)


async def photos_of_day(user_id: str, day: str, limit: int = 200) -> List[dict]:
    url, key = await immich_conf(user_id)
    after, before = _day_bounds_utc(day)
    try:
        r = await http.client().post(
            f"{url}/api/search/metadata", timeout=20,
            headers={"x-api-key": key, "Accept": "application/json"},
            json={"takenAfter": after, "takenBefore": before, "size": min(limit, 250),
                  "withExif": True, "withPeople": True})
    except httpx.HTTPError as e:
        raise ApiError(502, "upstream.unreachable", f"Immich: {type(e).__name__}")
    if r.status_code >= 400:
        raise ApiError(502, "upstream.error", f"Immich HTTP {r.status_code}")
    items = ((r.json().get("assets") or {}).get("items")) or []
    out = []
    for a in items:
        ex = a.get("exifInfo") or {}
        out.append({
            "id": a.get("id"), "type": (a.get("type") or "IMAGE").lower(),
            "taken_at": a.get("localDateTime") or ex.get("dateTimeOriginal") or a.get("fileCreatedAt"),
            "city": ex.get("city"), "country": ex.get("country"),
            "lat": ex.get("latitude"), "lon": ex.get("longitude"),
            "description": (ex.get("description") or "").strip() or None,
            "people": [p.get("name") for p in (a.get("people") or []) if p.get("name")],
            "thumb": f"/v1/app/photos/thumb/{a.get('id')}",
        })
    out.sort(key=lambda x: x.get("taken_at") or "")
    return out


async def photo_thumb(user_id: str, asset_id: str, size: str) -> Tuple[bytes, str]:
    if not UUID_RE.match(asset_id or ""):
        raise ApiError(422, "request.invalid", "invalid asset id")
    url, key = await immich_conf(user_id)
    try:
        r = await http.client().get(f"{url}/api/assets/{asset_id}/thumbnail",
                                    params={"size": size}, headers={"x-api-key": key}, timeout=20)
    except httpx.HTTPError as e:
        raise ApiError(502, "upstream.unreachable", f"Immich: {type(e).__name__}")
    if r.status_code in (400, 404):
        raise ApiError(404, "not_found", "photo not found")
    if r.status_code >= 400:
        raise ApiError(502, "upstream.error", f"Immich HTTP {r.status_code}")
    return r.content, r.headers.get("content-type", "image/jpeg")


# ── Graph (from the precomputed snapshot) ───────────────────────────────────
# eri-brain-api's entity explorer (`/v1/graph/entity`) goes through Kuzu,
# which currently answers 503 ("kuzu graph unavailable", verified on 2026-10-06).
# The snapshot instead is always there: ~2 MB, 6,600 nodes, regenerated at night.
# It is kept in memory for 10 minutes and answers are served from the indexes.
_GRAPH: Dict[str, Dict[str, Any]] = {}
GRAPH_TTL = 600.0


async def graph_index(user_id: str) -> Dict[str, Any]:
    hit = _GRAPH.get(user_id)
    if hit and hit["exp"] > time.time():
        return hit
    d = await _req("GET", _m("/v1/graph/snapshot"), params={"user_id": user_id}, timeout=60)
    nodes = {n.get("id"): n for n in (d.get("nodes") or []) if n.get("id")}
    adj: Dict[str, List[Tuple[str, str, float, bool]]] = {}
    for l in d.get("links") or []:
        s, t = l.get("source"), l.get("target")
        if isinstance(s, dict):
            s = s.get("id")
        if isinstance(t, dict):
            t = t.get("id")
        if s not in nodes or t not in nodes:
            continue
        w = float(l.get("weight") or 1)
        lab = l.get("label") or ""
        adj.setdefault(s, []).append((t, lab, w, True))
        adj.setdefault(t, []).append((s, lab, w, False))
    idx = {"exp": time.time() + GRAPH_TTL, "nodes": nodes, "adj": adj,
           "generated_at": d.get("generated_at")}
    _GRAPH[user_id] = idx
    return idx


def _node_out(n: dict) -> dict:
    return {"name": n.get("id"), "type": n.get("type") or "Entity",
            "mentions": n.get("count") or 0, "user_id": n.get("user_id"),
            "doc_id": n.get("doc_id"), "hpath": n.get("hpath")}


def graph_search(idx: Dict[str, Any], q: str, allowed: Iterable[str], limit: int) -> List[dict]:
    ql = q.strip().lower()
    ok = set(allowed)
    scored = []
    for n in idx["nodes"].values():
        if n.get("user_id") and n["user_id"] not in ok:
            continue
        name = (n.get("label") or n.get("id") or "")
        nl = name.lower()
        if ql and ql not in nl:
            continue
        rank = 0 if nl == ql else 1 if nl.startswith(ql) else 2
        scored.append((rank, -(n.get("count") or 0), name, n))
    scored.sort(key=lambda x: x[:3])
    return [dict(_node_out(n), degree=len(idx["adj"].get(n["id"], []))) for *_, n in scored[:limit]]


def graph_entity(idx: Dict[str, Any], name: str, allowed: Iterable[str], limit: int) -> Optional[dict]:
    ok = set(allowed)
    n = idx["nodes"].get(name)
    if n is None:
        hits = graph_search(idx, name, ok, 1)
        n = idx["nodes"].get(hits[0]["name"]) if hits else None
    if n is None or (n.get("user_id") and n["user_id"] not in ok):
        return None
    best: Dict[str, dict] = {}
    for other, lab, w, outgoing in idx["adj"].get(n["id"], []):
        m = idx["nodes"][other]
        if m.get("user_id") and m["user_id"] not in ok:
            continue
        prev = best.get(other)
        if prev is None or w > prev["weight"]:
            best[other] = dict(_node_out(m), relation=lab, weight=w, outgoing=outgoing)
    neigh = sorted(best.values(), key=lambda x: -x["weight"])
    ents = [x for x in neigh if x["type"] != "Document"][:limit]
    docs = [x for x in neigh if x["type"] == "Document"][:limit]
    return {"entity": dict(_node_out(n), degree=len(best)), "related": ents, "documents": docs}


# ── Sistema ─────────────────────────────────────────────────────────────────
async def services_health() -> dict:
    return await _req("GET", _m("/v1/health/services"), timeout=10)


async def ingest_overview() -> dict:
    return await _req("GET", _m("/v1/ingest/overview"), timeout=20)
