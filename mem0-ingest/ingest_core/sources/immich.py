# SPDX-License-Identifier: AGPL-3.0-only
"""Immich photo metadata source and the photo-to-Monica linking."""

import logging
import os
from datetime import datetime, timedelta

import httpx

from ingest_core.config import _IMMICH_SELF_NAMES
from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import is_known_unchanged, rag_delete_known_owners, rag_fetch_known, rag_ingest
from ingest_core.scopes import cfg_int, connections
from ingest_core.state import mark_full_scan, rolling_sync_window, stale_in_window
from ingest_core.text import _md5, is_configured

log = logging.getLogger("ingest")

async def ingest_immich():
    """One pass per user who has connected their own Immich."""
    for owner, cfg in connections("immich"):
        if not is_configured(cfg.get("url"), cfg.get("token")):
            log.info(f"Immich[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_immich_one(owner, cfg)
        except Exception as e:
            log.error(f"Immich[{owner}] error: {e}")

async def _ingest_immich_one(owner: str, cfg: dict):
    """Embed photo metadata (Immich) into RAG as per-day docs — dates, places and
    captions of photos taken — so visual memories are searchable in ask_brain."""
    IMMICH_URL = cfg["url"]
    IMMICH_TOKEN = cfg["token"]
    scan_days, full_scan = rolling_sync_window(f"immich:{owner}", cfg_int(cfg, "days", 45))
    end = datetime.now(); start = end - timedelta(days=scan_days)
    known = await rag_fetch_known("immich", only_user=owner)
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            items, page, page_size = [], 1, 1000
            while True:
                r = await c.post(f"{IMMICH_URL}/api/search/metadata",
                    json={"takenAfter": start.strftime("%Y-%m-%dT00:00:00.000Z"),
                          "takenBefore": end.strftime("%Y-%m-%dT23:59:59.000Z"),
                          "page": page, "size": page_size,
                          # search/metadata omits exifInfo and people unless asked
                          "withExif": True, "withPeople": True},
                    headers={"x-api-key": IMMICH_TOKEN, "Accept": "application/json"})
                if r.status_code != 200:
                    log.warning(f"Immich search page {page}: HTTP {r.status_code}"); return
                batch = (r.json().get("assets", {}) or {}).get("items", []) or []
                items.extend(batch)
                if len(batch) < page_size:
                    break
                page += 1
            days: dict = {}
            for a in items:
                ex = a.get("exifInfo") or {}
                when = (a.get("localDateTime") or ex.get("dateTimeOriginal")
                        or a.get("fileCreatedAt") or "")[:10]
                if not when: continue
                d = days.setdefault(when, {"n": 0, "cities": set(), "caps": [], "people": set()})
                d["n"] += 1
                if ex.get("city"): d["cities"].add(ex["city"])
                cap = (ex.get("description") or "").strip()
                # skip camera-generated noise (e.g. "Screenshot") and dupes
                if cap and cap.lower() not in ("screenshot",) and cap not in d["caps"]:
                    d["caps"].append(cap)
                for pers in (a.get("people") or []):
                    if pers.get("name"): d["people"].add(pers["name"])
            for day, d in days.items():
                doc_id = f"immich-{day}"
                try:
                    wd = datetime.fromisoformat(day).strftime("%A")
                except Exception:
                    wd = ""
                bits = [f"On {day}{f' ({wd})' if wd else ''}, {d['n']} photo(s) were "
                        f"taken and saved to the photo library (Immich)"]
                if d["cities"]: bits.append("in " + ", ".join(sorted(d["cities"])))
                if d["people"]: bits.append("with " + ", ".join(sorted(d["people"])))
                content = " ".join(bits) + "."
                if d["caps"]:
                    content += " Captions: " + " | ".join(d["caps"][:20])
                live_ids.add(doc_id); h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("immich", day, doc_id, owner):
                    continue
                write_markdown(content, "immich", f"Photos {day}", doc_id, h, user=owner)
                if await rag_ingest(content, "immich", f"Photos {day}", doc_id,
                                    file_type="text", content_hash=h, user=owner, doc_date=day):
                    n += 1
        for doc_id in stale_in_window(known, live_ids, "immich-", start.date().isoformat(), full_scan):
            await rag_delete_known_owners(doc_id, "immich", known); delete_markdown("immich", doc_id)
        if full_scan: mark_full_scan(f"immich:{owner}")
        log.info(f"Immich[{owner}]: {n} giorni nuovi/aggiornati "
                 f"({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Immich[{owner}] error: {e}")

async def link_photos_to_monica():
    """Runs for each user who has connected *both* Monica and Immich: a person's photos
    are noted on the contacts of that same user's own account."""
    immich_by_user = dict(connections("immich"))
    for owner, m_cfg in connections("monica"):
        i_cfg = immich_by_user.get(owner)
        if not i_cfg:
            continue
        try:
            await _link_photos_to_monica_one(owner, m_cfg, i_cfg)
        except Exception as e:
            log.error(f"Monica-link[{owner}] error: {e}")

async def _link_photos_to_monica_one(owner: str, m_cfg: dict, i_cfg: dict):
    """Active photo-linking: for each (day, named person) in the last IMMICH_DAYS
    of Immich photos, create a Monica activity '📸 N foto insieme' on the matched
    contact (happened_at = day). Idempotent via the 📸 prefix; unmatched names
    are logged only. Failures never break the ingest cycle."""
    if not is_configured(m_cfg.get("url"), m_cfg.get("token")) or \
       not is_configured(i_cfg.get("url"), i_cfg.get("token")):
        log.info(f"Monica-link[{owner}]: non configurato, skip"); return
    MONICA_URL, MONICA_TOKEN = m_cfg["url"], m_cfg["token"]
    IMMICH_URL, IMMICH_TOKEN = i_cfg["url"], i_cfg["token"]
    m_hdr = {"Authorization": f"Bearer {MONICA_TOKEN}", "Accept": "application/json"}
    end = datetime.now()
    link_days, link_full_scan = rolling_sync_window(f"monica-photo-link:{owner}",
                                                    cfg_int(i_cfg, "days", 45))
    # Recent photos can still change metadata; older reconciliation is weekly.
    link_days = link_days if link_full_scan else min(link_days, int(os.getenv("PHOTO_LINK_INCREMENTAL_DAYS", "3")))
    start = end - timedelta(days=link_days)
    created = existing = 0
    unmatched: set = set()
    try:
        # 1) Immich: per-day per-person photo counts + cities of the day
        async with httpx.AsyncClient(timeout=60) as c:
            items, page, page_size = [], 1, 1000
            while True:
                r = await c.post(f"{IMMICH_URL}/api/search/metadata",
                    json={"takenAfter": start.strftime("%Y-%m-%dT00:00:00.000Z"),
                          "takenBefore": end.strftime("%Y-%m-%dT23:59:59.000Z"),
                          "page": page, "size": page_size, "withExif": True, "withPeople": True},
                    headers={"x-api-key": IMMICH_TOKEN, "Accept": "application/json"})
                if r.status_code != 200:
                    log.warning(f"Monica-link: Immich search page {page} HTTP {r.status_code}"); return
                batch = (r.json().get("assets", {}) or {}).get("items", []) or []
                items.extend(batch)
                if len(batch) < page_size:
                    break
                page += 1
        days: dict = {}   # day -> {person_name: {"count": n, "cities": set()}}
        for a in items:
            ex = a.get("exifInfo") or {}
            when = (a.get("localDateTime") or ex.get("dateTimeOriginal")
                    or a.get("fileCreatedAt") or "")[:10]
            if not when: continue
            for pers in (a.get("people") or []):
                name = (pers.get("name") or "").strip()
                # Skip yourself: appearing in every one of your own photos carries no
                # information. The names come from IMMICH_SELF_NAMES (comma-separated)
                # because they are the label *you* gave your own face in Immich, not a
                # project datum.
                if not name or name.lower() in _IMMICH_SELF_NAMES:
                    continue
                p = days.setdefault(when, {}).setdefault(name, {"count": 0, "cities": set()})
                p["count"] += 1
                if ex.get("city"): p["cities"].add(ex["city"])
        if not days:
            log.info("Monica-link: nessuna foto con persone nel periodo"); return
        async with httpx.AsyncClient(timeout=45, base_url=MONICA_URL) as c:
            # 2) Monica contacts → name→id map (complete_name + unambiguous first_name)
            name_map: dict = {}
            first_names: dict = {}   # lowercase first_name -> set of ids
            page = 1
            while True:
                r = await c.get(f"/api/contacts?page={page}&limit=100", headers=m_hdr)
                if r.status_code != 200:
                    log.warning(f"Monica-link: contacts page {page} HTTP {r.status_code}"); break
                body = r.json()
                for ct in body.get("data", []):
                    cid = ct.get("id")
                    if not cid: continue
                    full = (ct.get("complete_name") or "").strip().lower()
                    first = (ct.get("first_name") or "").strip().lower()
                    if full: name_map[full] = cid
                    if first: first_names.setdefault(first, set()).add(cid)
                meta = body.get("meta", {}) or {}
                if page >= int(meta.get("last_page") or page):
                    break
                page += 1
            full_keys = list(name_map)   # complete_name keys, before first-name aliases
            for first, ids in first_names.items():
                if len(ids) == 1 and first not in name_map:
                    name_map[first] = next(iter(ids))

            def match_contact(person: str):
                """Exact complete_name / unambiguous first_name, else a strict
                fuzzy match on complete_name (handles spelling variants like
                'Maria Rossi' vs 'Maria Rosi'). Unique best match only."""
                key = person.strip().lower()
                if key in name_map:
                    return name_map[key]
                import difflib
                close = difflib.get_close_matches(key, full_keys, n=2, cutoff=0.88)
                if len(close) == 1 or (len(close) > 1 and
                        difflib.SequenceMatcher(None, key, close[0]).ratio() -
                        difflib.SequenceMatcher(None, key, close[1]).ratio() > 0.05):
                    return name_map[close[0]]
                return None
            # 3) Per contact: cached existing 📸 activity dates for idempotency
            act_cache: dict = {}   # contact_id -> set of happened_at days with 📸
            async def photo_days(cid) -> set:
                if cid in act_cache: return act_cache[cid]
                found: set = set()
                p = 1
                while True:
                    try:
                        ra = await c.get(f"/api/contacts/{cid}/activities?page={p}&limit=100",
                                         headers=m_hdr)
                        if ra.status_code != 200:
                            log.warning(f"Monica-link: activities contact={cid} HTTP {ra.status_code}")
                            break
                        ab = ra.json()
                        for act in ab.get("data", []):
                            if (act.get("summary") or "").startswith("📸"):
                                found.add((act.get("happened_at") or "")[:10])
                        if p >= int((ab.get("meta", {}) or {}).get("last_page") or p):
                            break
                        p += 1
                    except Exception as e:
                        log.warning(f"Monica-link: activities contact={cid}: {e}"); break
                act_cache[cid] = found
                return found
            # 4) Create missing activities
            for day in sorted(days):
                for person, info in days[day].items():
                    cid = match_contact(person)
                    if not cid:
                        unmatched.add(person); continue
                    try:
                        if day in await photo_days(cid):
                            existing += 1; continue
                        summary = f"📸 {info['count']} foto insieme"
                        if info["cities"]:
                            summary += " a " + ", ".join(sorted(info["cities"]))
                        rp = await c.post("/api/activities", headers=m_hdr,
                            json={"activity_type_id": None, "summary": summary,
                                  "description": None, "happened_at": day,
                                  "contacts": [cid]})
                        if rp.status_code in (200, 201):
                            created += 1
                            act_cache[cid].add(day)
                            log.info(f"Monica-link: '{summary}' → {person} ({day})")
                        else:
                            log.warning(f"Monica-link: POST activity {person}/{day} "
                                        f"HTTP {rp.status_code}: {rp.text[:200]}")
                    except Exception as e:
                        log.warning(f"Monica-link: {person}/{day}: {e}")
        if unmatched:
            log.info("Monica-link: nessun contatto per: " + ", ".join(sorted(unmatched)))
        if link_full_scan:
            mark_full_scan(f"monica-photo-link:{owner}")
        log.info(f"Monica-link: {created} attività create, {existing} già esistenti, "
                 f"{len(unmatched)} persone senza contatto ({link_days}g{' full' if link_full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Monica-link error: {e}")
