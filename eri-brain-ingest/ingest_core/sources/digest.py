# SPDX-License-Identifier: MPL-2.0
"""The daily digest, built last from the cycle's fresh data."""

import logging
import re
from datetime import datetime

import httpx

from ingest_core.config import _REST_H, DIGEST_DAYS, INGEST_USER, ERI_BRAIN_API_URL
from ingest_core.files import delete_markdown, md_exists, md_find_path, write_markdown
from ingest_core.rag import is_known_unchanged, rag_delete_known_owners, rag_fetch_known, rag_ingest
from ingest_core.state import mark_full_scan, rolling_sync_window, stale_in_window
from ingest_core.text import _md5
from ingest_core import outcome

log = logging.getLogger("ingest")

async def ingest_daily_digest():
    """Aggregate the per-day sources (dawarich/immich/wearables markdown mirrors
    + journal entries) into one plain-text daily digest doc per day — no LLM.
    Runs LAST in run_all so it sees the cycle's fresh data. Skips today (day not
    finished) and days with no data at all."""
    from datetime import timedelta
    owner = INGEST_USER
    today = datetime.now().date()
    scan_days, full_scan = rolling_sync_window("digest", DIGEST_DAYS)
    start = today - timedelta(days=scan_days)
    known = await rag_fetch_known("digest")
    live_ids: set = set()
    n = 0

    def _day_body(source: str, prefix: str, day: str) -> str:
        """Body of the day's mirror doc: frontmatter stripped, leading
        'On YYYY-MM-DD (...),' time anchor removed."""
        try:
            path = md_find_path(source, f"{source}-{day}")
            if not path:
                return ""
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if text.startswith("---"):
                text = text.partition("\n---\n")[2]
            text = re.sub(r"^On \d{4}-\d{2}-\d{2}(?:\s*\([^)]*\))?,?\s*", "", text.strip())
            return text.strip()
        except Exception as e:
            log.warning(f"Digest: lettura {source} {day} fallita: {e}")
            return ""

    # Journal entries for the whole window in one call, grouped by day
    journal: dict = {}
    journal_complete = True
    try:
        async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c:
            r = await c.get(f"{ERI_BRAIN_API_URL}/v1/journal/", params={
                "user_id": owner, "date_from": start.isoformat(),
                "date_to": today.isoformat(), "limit": 1000})
            r.raise_for_status()
            for e in (r.json().get("results") or []):
                day = ((e.get("metadata") or {}).get("date") or "")[:10]
                txt = (e.get("memory") or "").strip()
                txt = re.sub(r"^\[\d{4}-\d{2}-\d{2}\]\s*", "", txt)
                txt = re.sub(r"\s*\n\s*", " ", txt)
                if day and txt:
                    journal.setdefault(day, []).append(txt)
    except Exception as e:
        journal_complete = False
        log.warning(f"Digest: journal fetch failed, preservo i digest esistenti: {e}")
    if not journal_complete:
        return

    try:
        for i in range(1, scan_days + 1):
            d = today - timedelta(days=i)
            day = d.isoformat()
            try:
                sections = []
                luoghi = _day_body("dawarich", "Places", day)
                foto   = _day_body("immich", "Photos", day)
                salute = _day_body("wearables", "Health", day)
                if luoghi: sections.append(f"Luoghi: {luoghi}")
                if foto:   sections.append(f"Foto: {foto}")
                if salute: sections.append(f"Salute: {salute}")
                if journal.get(day):
                    sections.append("Journal: " + " | ".join(journal[day]))
                if not sections:
                    continue
                content = f"Diario di {day} ({d.strftime('%A')}).\n" + "\n".join(sections)
                doc_id = f"digest-{day}"
                title = f"Diario {day}"
                live_ids.add(doc_id); h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("digest", title, doc_id, owner):
                    continue
                write_markdown(content, "digest", title, doc_id, h, user=owner)
                if await rag_ingest(content, "digest", title, doc_id,
                                    file_type="text", content_hash=h, user=owner):
                    n += 1
            except Exception as e:
                log.warning(f"Digest {day}: {e}")
        for doc_id in stale_in_window(known, live_ids, "digest-", start.isoformat(), full_scan):
            await rag_delete_known_owners(doc_id, "digest", known); delete_markdown("digest", doc_id)
        if full_scan: mark_full_scan("digest")
        log.info(f"Digest: {n} giorni nuovi/aggiornati ({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        outcome.failed(f"Digest error: {e}")
