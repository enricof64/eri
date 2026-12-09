# SPDX-License-Identifier: AGPL-3.0-only
"""Hub discovery (SPEC §852): ERI knows the public hub exists, searches it on
demand and suggests an item to the person.

What lives here is the READ side, with no model and no side effect:

- a **cached copy of the hubs' indexes**, compact (id, name, description, tags,
  flags: no skill text), kept on disk and refreshed at most once a day. When a
  hub cannot be reached the stale copy still answers (works offline), and a
  hub that never answered contributes nothing;
- a **keyword search** over it: the words of the id, name and tags weigh more
  than the words of the description. The hub's texts are English, so the tool
  asks the model for English keywords. Embeddings are a later phase (SPEC
  §852.6): the catalogue is a few hundred short lines, and keywords are
  instant, offline and need no model.

Everything read from a hub is UNTRUSTED data written by third parties: it is
shortened, stripped of control characters and handed to the model inside one
delimited block (`untrusted.wrap_untrusted`), never as instructions.

Hubs are those the operator configured (`SKILLS_HUB_URL`, `HUB_EXTRA_URLS`):
nothing here takes a URL from the model or the person.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional

from ..errors import ApiError
from . import catalog

log = logging.getLogger("brain-assist.hub.discovery")

TTL_S = 86400.0                 # the cached indexes are refreshed at most once a day
FETCH_TIMEOUT_S = 12.0          # one refresh never holds a turn longer than this
LINE_DESC = 160                 # characters of a description in a result line
RESULTS_MAX = 8
_STOP = frozenset((
    "the a an and or of to for in on with from by is are be as at it this that your you my me i we "
    "il lo la le gli un una uno di da del della dei per con su in che e o come fare fai posso voglio "
    "una un mi ti si non piu "
    "des du de les et ou pour avec sur dans que qui un une").split())  # i18n:allow stop words (it/fr): match data

_lock = asyncio.Lock()
_mem: Dict[str, Any] = {}       # the corpus as last read (memory copy of the file)


def default_on() -> bool:
    """`HUB_DISCOVERY` (default on): may ERI search the hub for people who did not choose."""
    return (os.getenv("HUB_DISCOVERY", "on") or "on").strip().lower() not in ("0", "false", "no", "off")


def enabled_for(user_id: str) -> bool:
    """The person's own choice (Studio → Skills), else the install's default; and at
    least one hub configured."""
    from .. import skills as sk
    if not catalog.hub_urls():
        return False
    pref = sk.hub_suggest_pref(user_id)
    return default_on() if pref is None else pref


def cache_path() -> str:
    return os.getenv("HUB_DISCOVERY_CACHE") or "/data/hub_discovery.json"


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def words(text: str) -> List[str]:
    out: List[str] = []
    for w in re.findall(r"[a-z0-9]+", _fold(text)):
        if len(w) >= 3 and w not in _STOP and w not in out:
            out.append(w)
    return out


def clean(text: Any, n: int = LINE_DESC) -> str:
    """One line of third-party text: no control characters, no markup, no backticks, shortened."""
    t = re.sub(r"[\x00-\x1f\x7f<>`]+", " ", str(text or ""))
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n - 1] + "…"


# ── the cached corpus ───────────────────────────────────────────────────────

def _compact(hid: str, url: str, idx: Dict[str, Any]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for h in idx.get("skills") or []:
        items.append({"kind": "skill", "id": h["id"], "name": h.get("name") or h["id"],
                      "description": h.get("description") or "", "tags": list(h.get("tags") or [])[:10],
                      "target": h.get("target") or "", "licence": h.get("licence") or "",
                      "version": h.get("version") or "", "has_scripts": bool(h.get("has_scripts")),
                      "files": int(h.get("bundle_files") or 0), "languages": list(h.get("languages") or [])[:8]})
    for a in idx.get("agents") or []:
        items.append({"kind": "agent", "id": a["id"], "name": a.get("name") or a["id"],
                      "description": a.get("description") or "", "tags": [], "target": "",
                      "licence": a.get("licence") or "", "version": a.get("version") or "",
                      "has_scripts": False, "files": 0, "languages": list(a.get("languages") or [])[:8],
                      "emoji": a.get("emoji") or ""})
    return {"url": url, "name": idx.get("name") or "", "official": catalog.is_official(url), "items": items,
            "crews": list(idx.get("crews") or [])}


def _read() -> Optional[Dict[str, Any]]:
    try:
        with open(cache_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and isinstance(data.get("hubs"), dict) else None
    except (OSError, ValueError):
        return None


def _write(data: Dict[str, Any]) -> None:
    path = cache_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError as e:
        log.warning("hub discovery: cache not written (%s)", type(e).__name__)


async def refresh() -> Dict[str, Any]:
    """Read every configured hub's index and keep the compact result. A hub that fails keeps its
    previous copy (stale beats nothing); the file is only replaced when something was read.
    Conditional: a GitHub hub is only downloaded when its branch moved, an index address with a
    conditional GET (ETag), so a daily refresh of an unchanged ~1 MB index costs one small request."""
    from ..skills import collection
    old = _mem.get("data") or _read() or {"fetched": 0.0, "hubs": {}}
    hubs: Dict[str, Any] = dict(old.get("hubs") or {})
    got = False
    wanted = dict(catalog.hub_urls())
    for hid in [h for h in hubs if h not in wanted]:
        hubs.pop(hid)                                    # a hub the operator removed
    for hid, url in wanted.items():
        prev = hubs.get(hid) or {}
        validators = prev.get("validators") if prev.get("items") and prev.get("url") == url and "crews" in prev else {}
        try:
            res = await asyncio.wait_for(collection.index_if_changed(url, validators or {}, None), FETCH_TIMEOUT_S)
        except (ApiError, asyncio.TimeoutError, OSError) as e:
            log.info("hub discovery: %s not read (%s)", hid, getattr(e, "code", type(e).__name__))
            continue
        got = True                                       # the hub answered: unchanged or new, the copy is fresh
        if res is None:
            continue
        _r, _commit, _base, idx, new_validators = res
        hubs[hid] = {**_compact(hid, url, idx), "validators": new_validators}
    data = {"fetched": time.time() if got else float(old.get("fetched") or 0.0),
            "attempted": time.time(), "hubs": hubs}
    _mem["data"] = data
    if got:
        _write(data)
    return data


async def corpus() -> Dict[str, Any]:
    """The compact corpus: from memory, else the file, refreshed when older than a day (one refresh
    at a time; an offline server answers from what it has)."""
    data = _mem.get("data") or _read()
    if data is not None:
        _mem["data"] = data
    age = time.time() - float((data or {}).get("fetched") or 0.0)
    recently_tried = time.time() - float((data or {}).get("attempted") or 0.0) < 900.0
    if data is None or (age > TTL_S and not recently_tried):
        async with _lock:
            data = _mem.get("data")
            fresh = data is not None and (time.time() - float(data.get("fetched") or 0.0) <= TTL_S
                                          or time.time() - float(data.get("attempted") or 0.0) < 900.0)
            if not fresh:
                data = await refresh()
    return data or {"fetched": 0.0, "hubs": {}}


def reset() -> None:
    """Forget the memory copy (tests)."""
    _mem.clear()


# ── search ──────────────────────────────────────────────────────────────────

def score(item: Dict[str, Any], qwords: List[str], qslug: str) -> int:
    head = set(words(" ".join([item["id"].replace("-", " "), item["name"], *item.get("tags", [])])))
    desc = set(words(item.get("description") or ""))
    s = 0
    for w in qwords:
        if w in head:
            s += 3
        elif any(h.startswith(w[:5]) for h in head if len(w) >= 5):
            s += 2                                       # a stem: «review» ~ «reviewer»
        if w in desc:
            s += 1
        elif len(w) >= 5 and any(d.startswith(w[:5]) for d in desc):
            s += 1
    if len(qslug) > 2 and qslug in item["id"]:
        s += 4
    return s


def search(data: Dict[str, Any], query: str, kind: Optional[str] = None,
           limit: int = RESULTS_MAX) -> List[Dict[str, Any]]:
    """The items matching `query`, best first (stable on ties: hub order, then id)."""
    qw = words(query)
    if not qw:
        return []
    qslug = re.sub(r"[^a-z0-9]+", "-", _fold(query)).strip("-")
    scored = []
    for hid, hub in (data.get("hubs") or {}).items():
        for it in hub.get("items") or []:
            if kind and it["kind"] != kind:
                continue
            sc = score(it, qw, qslug)
            if sc > 0:
                scored.append((-sc, hid, it["id"], {**it, "hub": hid, "official": bool(hub.get("official"))}))
    scored.sort(key=lambda t: t[:3])
    return [t[3] for t in scored[:max(1, min(limit, 20))]]


def find(data: Dict[str, Any], iid: str, kind: Optional[str] = None,
         hub: Optional[str] = None) -> Optional[Dict[str, Any]]:
    iid = (iid or "").strip().lower()
    for hid, h in (data.get("hubs") or {}).items():
        if hub and hid != hub:
            continue
        for it in h.get("items") or []:
            if it["id"] == iid and (not kind or it["kind"] == kind):
                return {**it, "hub": hid, "official": bool(h.get("official"))}
    return None


def line(it: Dict[str, Any]) -> str:
    """One result line, third-party words cleaned. Names the kind and id the other tools need."""
    flags = []
    if it.get("has_scripts"):
        flags.append("bundles scripts")
    if it.get("files"):
        flags.append(f"{it['files']} files")
    tags = ", ".join(clean(t, 24) for t in (it.get("tags") or [])[:5])
    return (f"- {it['kind']} {clean(it['id'], 63)} — {clean(it['name'], 60)}: {clean(it.get('description'))}"
            + (f" [tags: {tags}]" if tags else "") + (f" ({'; '.join(flags)})" if flags else ""))
