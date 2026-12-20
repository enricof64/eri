# SPDX-License-Identifier: MPL-2.0
"""HiNotes, Dawarich (GPS timeline) and Open-Wearables (health) sources."""

import asyncio
import logging
import socket
from datetime import datetime, timedelta
from urllib.parse import urlparse

import httpx

from ingest_core.config import TLS_VERIFY
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import is_known_unchanged, rag_delete_known_owners, rag_fetch_known, rag_ingest
from ingest_core.scopes import cfg_int, connections
from ingest_core.state import mark_full_scan, rolling_sync_window, stale_in_window
from ingest_core.text import _md5, is_configured
from ingest_core import outcome

log = logging.getLogger("ingest")

# ── Scheduler ──────────────────────────────────────────────────────────────

async def ingest_hinotes():
    """One pass per user who has connected their own HiNotes account."""
    for owner, cfg in connections("hinotes"):
        if not is_configured(cfg.get("url"), cfg.get("email"), cfg.get("password")):
            log.info(f"HiNotes[{owner}]: non configurato, skip"); continue
        await outcome.per_account("HiNotes", owner, _ingest_hinotes_one(owner, cfg))

async def _ingest_hinotes_one(HINOTES_OWNER: str, cfg: dict):
    """OpenHiNotes meeting/voice transcriptions (HiDock). Auth is the app's own
    JWT login; transcripts become RAG documents under the connecting user."""
    HINOTES_URL = cfg["url"]
    HINOTES_EMAIL = cfg["email"]
    HINOTES_PASSWORD = cfg["password"]
    # The configured service name has repeatedly failed DNS. Fail before auth
    # with an actionable message; no stale cleanup is ever performed on this path.
    host = urlparse(HINOTES_URL).hostname
    try:
        if host:
            await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror:
        outcome.failed(f"HiNotes: backend '{host}' non risolvibile; skip sicuro. Verifica HINOTES_URL/rete Docker.")
        return
    known = await rag_fetch_known("hinotes", only_user=HINOTES_OWNER)
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60, base_url=HINOTES_URL, verify=TLS_VERIFY) as c:
            r = await c.post("/api/auth/login",
                             json={"email": HINOTES_EMAIL, "password": HINOTES_PASSWORD})
            if r.status_code in (401, 403):
                # The account's own credentials were refused: nothing was read, nothing may be pruned.
                outcome.failed(f"HiNotes[{HINOTES_OWNER}]: login refused (HTTP {r.status_code}): "
                               "check the e-mail and password of this HiNotes connection")
                return
            r.raise_for_status()
            headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
            page = 1
            completed = True
            while True:
                r = await c.get(f"/api/transcriptions?page={page}&page_size=50",
                                headers=headers)
                if r.status_code != 200:
                    completed = False
                    log.warning(f"HiNotes transcriptions page {page}: HTTP {r.status_code}")
                    break
                data = r.json()
                items = data.get("items", [])
                for t in items:
                    if t.get("status") != "completed":
                        continue
                    tid    = str(t.get("id", ""))
                    doc_id = f"hinotes-{tid}"
                    title  = t.get("title") or t.get("original_filename") or f"registrazione {tid[:8]}"
                    speakers = t.get("speakers") or {}
                    parts = []
                    for seg in (t.get("segments") or []):
                        spk = speakers.get(seg.get("speaker") or "", seg.get("speaker") or "")
                        txt = (seg.get("text") or "").strip()
                        if txt:
                            parts.append(f"{spk}: {txt}" if spk else txt)
                    content = "\n".join(parts) or (t.get("text") or "")
                    notes = (t.get("notes") or "").strip()
                    if notes:
                        content = f"NOTE:\n{notes}\n\nTRASCRIZIONE:\n{content}"
                    when = (t.get("completed_at") or t.get("created_at") or "")[:10]
                    if when:
                        content = f"Registrazione del {when}.\n{content}"
                    content = content.strip()
                    if len(content) < 40:
                        continue
                    live_ids.add(doc_id)
                    h = _md5(content)
                    if is_known_unchanged(known, doc_id, h, HINOTES_OWNER) and md_exists("hinotes", title, doc_id, HINOTES_OWNER):
                        continue
                    write_markdown(content, "hinotes", title, doc_id, h, user=HINOTES_OWNER)
                    ok = await rag_ingest(content, "hinotes", title, doc_id,
                                          content_hash=h, user=HINOTES_OWNER)
                    if ok:
                        n += 1
                        log.info(f"HiNotes RAG: '{title}' → {HINOTES_OWNER} ({len(content)} chars)")
                        await enqueue_weekly_distill("hinotes", title, doc_id, h, HINOTES_OWNER, when)
                if len(items) < 50:
                    break
                page += 1
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning("HiNotes: scan incompleta, cancellazioni stale saltate")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "hinotes", known)
            delete_markdown("hinotes", doc_id)
            log.info(f"HiNotes: deleted stale doc_id={doc_id} ({deleted} chunks)")
        log.info(f"HiNotes[{HINOTES_OWNER}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        outcome.failed(f"HiNotes[{HINOTES_OWNER}] error: {e}")

async def ingest_dawarich():
    """One pass per user who has connected their own Dawarich."""
    for owner, cfg in connections("dawarich"):
        if not is_configured(cfg.get("url"), cfg.get("token")):
            log.info(f"Dawarich[{owner}]: non configurato, skip"); continue
        await outcome.per_account("Dawarich", owner, _ingest_dawarich_one(owner, cfg))

async def _ingest_dawarich_one(owner: str, cfg: dict):
    """Embed the location timeline (Dawarich) into RAG as per-day place docs from
    *visits* (stays), named via defined areas — 'where was I around <date>' /
    'when did I last go to <place>'. Time-anchored (feeds ask_brain recency)."""
    DAWARICH_URL = cfg["url"]
    DAWARICH_TOKEN = cfg["token"]
    # The scan window and the view of known documents are per user: elsewhere they are
    # shared per source, but here one user's pass would declare the other users' documents
    # stale and delete them.
    scan_days, full_scan = rolling_sync_window(f"dawarich:{owner}", cfg_int(cfg, "days", 60))
    end = datetime.now(); start = end - timedelta(days=scan_days)
    # An EMPTY Host header is a 400 from Dawarich (verified 2026-12-19 on a connection without `host`): the
    # override is sent only when the connection names one (direct access by IP to a proxied instance).
    hdr = {"X-Forwarded-Proto": "https", **({"Host": cfg["host"]} if cfg.get("host") else {})}
    def _q(extra=""):  # api_key as query param, per Dawarich API
        return f"?api_key={DAWARICH_TOKEN}" + extra
    known = await rag_fetch_known("dawarich", only_user=owner)
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60, base_url=DAWARICH_URL, headers=hdr) as c:
            # named areas → id→name map (visits reference area_id when matched)
            areas: dict = {}
            try:
                ra = await c.get(f"/api/v1/areas{_q()}")
                for a in (ra.json() if ra.status_code == 200 else []):
                    if a.get("id") is not None:
                        areas[a["id"]] = a.get("name") or ""
            except Exception:
                pass
            rv = await c.get(f"/api/v1/visits" + _q(
                f"&start_at={start.date().isoformat()}&end_at={end.date().isoformat()}"))
            if rv.status_code != 200:
                outcome.failed(f"Dawarich[{owner}] visits: HTTP {rv.status_code}, nothing read"); return
            days: dict = {}
            for v in (rv.json() or []):
                st = v.get("started_at") or ""
                day = st[:10]
                if not day:
                    continue
                name = areas.get(v.get("area_id")) or (v.get("name") or "").strip()
                if not name or name.lower() == "suggested place":
                    pl = v.get("place") or {}
                    name = (f"luogo {pl.get('latitude')},{pl.get('longitude')}"
                            if pl.get("latitude") else "luogo sconosciuto")
                dur = v.get("duration")  # minutes
                days.setdefault(day, []).append((name, dur))
            for day, visits in days.items():
                doc_id = f"dawarich-{day}"
                # dedupe/aggregate by place name, summing durations
                agg: dict = {}
                for name, dur in visits:
                    agg[name] = agg.get(name, 0) + (int(dur) if isinstance(dur, (int, float)) else 0)
                places = ", ".join(f"{nm}" + (f" ({mins}min)" if mins else "")
                                   for nm, mins in agg.items())
                content = (f"On {day}, places visited (location timeline via Dawarich): "
                           f"{places}.")
                live_ids.add(doc_id); h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("dawarich", day, doc_id, owner):
                    continue
                write_markdown(content, "dawarich", f"Places {day}", doc_id, h, user=owner)
                if await rag_ingest(content, "dawarich", f"Places {day}", doc_id,
                                    file_type="text", content_hash=h, user=owner, doc_date=day):
                    n += 1
        for doc_id in stale_in_window(known, live_ids, "dawarich-", start.date().isoformat(), full_scan):
            await rag_delete_known_owners(doc_id, "dawarich", known); delete_markdown("dawarich", doc_id)
        if full_scan: mark_full_scan(f"dawarich:{owner}")
        log.info(f"Dawarich[{owner}]: {n} giorni nuovi/aggiornati "
                 f"({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        outcome.failed(f"Dawarich[{owner}] error: {e}")

def _fmt_dur(mins):
    try:
        mins = int(round(float(mins)))
    except (TypeError, ValueError):
        return None
    return f"{mins//60}h{mins%60:02d}m"

async def ingest_wearables():
    """One pass per user who has connected their own health platform."""
    for owner, cfg in connections("wearables"):
        if not is_configured(cfg.get("url"), cfg.get("token"), cfg.get("user_id")):
            log.info(f"Wearables[{owner}]: non configurato, skip"); continue
        await outcome.per_account("Wearables", owner, _ingest_wearables_one(owner, cfg))

async def _ingest_wearables_one(owner: str, cfg: dict):
    """Embed daily health summaries (Open-Wearables) into RAG as readable per-day
    docs (sleep + recovery), so 'how did I sleep / recover around <date>' is
    answerable. Auth: X-Open-Wearables-API-Key; params start_date/end_date; the
    'data' array is per-day. Activity is empty for Whoop; body is a snapshot (not
    per-day) so it's not ingested here — the weekly insight job curates trends."""
    WEARABLES_TOKEN = cfg["token"]
    scan_days, full_scan = rolling_sync_window(f"wearables:{owner}", cfg_int(cfg, "days", 21))
    end = datetime.now(); start = end - timedelta(days=scan_days)
    hdr = {"X-Open-Wearables-API-Key": WEARABLES_TOKEN, "Accept": "application/json"}
    base = f"{cfg['url']}/api/v1/users/{cfg['user_id']}/summaries"
    # NB the summaries end_date is EXCLUSIVE — use tomorrow so *today* is included
    # as soon as Whoop has it.
    qp = {"start_date": start.date().isoformat(),
          "end_date": (end + timedelta(days=1)).date().isoformat(), "limit": 100}
    known = await rag_fetch_known("wearables", only_user=owner)
    live_ids: set = set()
    n = 0
    try:
        days: dict = {}   # date -> {"sleep": {...}, "recovery": {...}}
        completed = True
        async with httpx.AsyncClient(timeout=60) as c:
            for kind in ("sleep", "recovery"):
                try:
                    r = await c.get(f"{base}/{kind}", params=qp, headers=hdr)
                    if r.status_code != 200:
                        completed = False
                        log.warning(f"Wearables {kind}: HTTP {r.status_code}"); continue
                    for row in (r.json().get("data") or []):
                        day = (row.get("date") or "")[:10]
                        if day:
                            days.setdefault(day, {})[kind] = row
                except Exception as e:
                    completed = False
                    log.warning(f"Wearables {kind}: {e}")
        for day, k in days.items():
            bits = []
            s = k.get("sleep")
            if s:
                dur = _fmt_dur(s.get("duration_minutes"))
                st = s.get("stages") or {}
                stg = ", ".join(f"{name} {st[key]}m" for name, key in
                                (("deep", "deep_minutes"), ("REM", "rem_minutes"),
                                 ("light", "light_minutes"), ("awake", "awake_minutes"))
                                if isinstance(st.get(key), (int, float)))
                seg = "Slept " + (dur or "?")
                if s.get("efficiency_percent") is not None:
                    seg += f" (efficiency {round(s['efficiency_percent'])}%"
                    seg += f"; {stg})" if stg else ")"
                elif stg:
                    seg += f" ({stg})"
                bits.append(seg + ".")
            rc = k.get("recovery")
            if rc:
                rv = []
                if rc.get("recovery_score") is not None: rv.append(f"recovery score {rc['recovery_score']}")
                if rc.get("resting_heart_rate_bpm") is not None: rv.append(f"resting HR {rc['resting_heart_rate_bpm']}bpm")
                if rc.get("avg_hrv_sdnn_ms") is not None: rv.append(f"HRV {round(rc['avg_hrv_sdnn_ms'])}ms")
                if rc.get("avg_spo2_percent") is not None: rv.append(f"SpO2 {round(rc['avg_spo2_percent'])}%")
                if rv: bits.append("Recovery: " + ", ".join(rv) + ".")
            if not bits:
                continue
            content = f"On {day} (health via Open-Wearables/{(s or rc or {}).get('source',{}).get('provider','wearable')}): " + " ".join(bits)
            doc_id = f"wearables-{day}"
            live_ids.add(doc_id); h = _md5(content)
            if is_known_unchanged(known, doc_id, h, owner) and md_exists("wearables", day, doc_id, owner):
                continue
            write_markdown(content, "wearables", f"Health {day}", doc_id, h, user=owner)
            if await rag_ingest(content, "wearables", f"Health {day}", doc_id,
                                file_type="text", content_hash=h, user=owner, doc_date=day):
                n += 1
        stale = stale_in_window(known, live_ids, "wearables-", start.date().isoformat(), full_scan) if completed else set()
        if not completed:
            log.warning("Wearables: scan incompleta, cancellazioni stale e watermark saltati")
        for doc_id in stale:
            await rag_delete_known_owners(doc_id, "wearables", known); delete_markdown("wearables", doc_id)
        if full_scan and completed: mark_full_scan(f"wearables:{owner}")
        log.info(f"Wearables[{owner}]: {n} giorni nuovi/aggiornati "
                 f"({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        outcome.failed(f"Wearables[{owner}] error: {e}")
