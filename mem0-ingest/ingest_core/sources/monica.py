# SPDX-License-Identifier: AGPL-3.0-only
"""Monica CRM source."""

import asyncio
import json
import logging

import httpx
from brain_core import crm_facts

from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import is_known_unchanged, rag_delete_known_owners, rag_fetch_known, rag_ingest
from ingest_core.scopes import connections
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5, is_configured

log = logging.getLogger("ingest")

async def ingest_monica():
    """One pass per user: in Monica each person has their own account and
    sees only their own contacts."""
    for owner, cfg in connections("monica"):
        if not is_configured(cfg.get("url"), cfg.get("token")):
            log.info(f"Monica[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_monica_one(owner, cfg)
        except Exception as e:
            log.error(f"Monica[{owner}] error: {e}")

async def _ingest_monica_one(owner: str, cfg: dict):
    """Embed Monica CRM contacts (with notes + reminders) into RAG so people,
    relationships and important dates are retrievable via ask_brain."""
    MONICA_URL = cfg["url"]
    MONICA_TOKEN = cfg["token"]
    h_hdr = {"Authorization": f"Bearer {MONICA_TOKEN}", "Accept": "application/json"}
    known = await rag_fetch_known("monica", only_user=owner)
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=45, base_url=MONICA_URL) as c:
            async def monica_get(path: str):
                for attempt in range(4):
                    r = await c.get(path, headers=h_hdr)
                    if r.status_code != 429:
                        return r
                    retry_after = r.headers.get("Retry-After", "")
                    try:
                        delay = min(max(float(retry_after), 1), 60)
                    except ValueError:
                        delay = min(2 ** attempt, 30)
                    log.warning(f"Monica rate limited: retry in {delay:.0f}s ({path})")
                    await asyncio.sleep(delay)
                return r

            completed = True
            page = 1
            while True:
                r = await monica_get(f"/api/contacts?page={page}&limit=60")
                if r.status_code != 200:
                    completed = False
                    log.warning(f"Monica contacts page {page}: HTTP {r.status_code}"); break
                body = r.json()
                for ct in body.get("data", []):
                    raw_cid = str(ct.get("id", ""))
                    cid = f"monica:{raw_cid}" if raw_cid else ""
                    name = ct.get("complete_name") or "unknown"
                    if not cid:
                        continue
                    live_ids.add(cid)
                    # Contact-list updated_at is a cheap, server-provided cursor.
                    # If it is unchanged, do not make the two expensive per-contact
                    # notes/reminders requests; the stored RAG/mirror is still valid.
                    stamp = ct.get("updated_at") or ""
                    # Contact ids restart from 1 in every Monica account: without the user in the key two
                    # people would overwrite each other's state. The historical key without the user is
                    # still read, otherwise the first pass after the update would re-embed the whole address
                    # book without anything having changed.
                    state_key = f"monica:{owner}:contact:{raw_cid}"
                    seen = state.get(state_key, state.get(f"monica:contact:{raw_cid}"))
                    seen = seen if isinstance(seen, dict) else {"source_version": seen}
                    if stamp and seen.get("source_version") == stamp and cid in known \
                       and md_exists("monica", name, cid, owner):
                        continue
                    # build a readable per-contact document
                    parts = [f"# {name}"]
                    if ct.get("description"): parts.append(ct["description"])
                    info = ct.get("information", {}) or {}
                    dates = (info.get("dates") or {})
                    if dates.get("birthdate", {}).get("date"):
                        parts.append(f"Birthday: {dates['birthdate']['date']}")
                    rel = (info.get("relationships") or {})
                    if rel:
                        parts.append("Relationships: " + json.dumps(rel)[:400])
                    # notes
                    try:
                        rn = await monica_get(f"/api/contacts/{raw_cid}/notes?limit=20")
                        for nt in (rn.json().get("data", []) if rn.status_code == 200 else []):
                            # SPEC §190.4: a `sensibile` fact note never enters RAG or the
                            # markdown mirror: from there it would reach every search.
                            if nt.get("body") and not crm_facts.is_sensitive(str(nt["body"])):
                                parts.append("Note: " + nt["body"])
                    except Exception:
                        pass
                    # reminders
                    try:
                        rr = await monica_get(f"/api/contacts/{raw_cid}/reminders?limit=20")
                        for rm in (rr.json().get("data", []) if rr.status_code == 200 else []):
                            if rm.get("title"):
                                parts.append(f"Reminder: {rm['title']} ({rm.get('next_expected_date','')})")
                    except Exception:
                        pass
                    content = "\n".join(parts).strip()
                    if len(content) < 40:
                        continue
                    hh = _md5(content)
                    if is_known_unchanged(known, cid, hh, owner) and md_exists("monica", name, cid, owner):
                        continue
                    write_markdown(content, "monica", name, cid, hh, user=owner)
                    ok = await rag_ingest(content, "monica", name, cid,
                                          file_type="text", content_hash=hh, user=owner,
                                          doc_date=stamp)
                    if ok:
                        n += 1
                        log.info(f"Monica RAG: '{name}' → {owner}")
                    if stamp:
                        state[state_key] = {"source_version": stamp, "content_hash": hh}
                if not (body.get("links", {}) or {}).get("next"):
                    break
                page += 1

            # ── activities: the interactions, which so far were not ingested at all ──
            #
            # The defect: `source='monica'` documents were contact cards whose useful text was just
            # the name - "Bob", "Bob Esempio (Bob)". Monica DOES have the interactions, verified by
            # calling it:
            #   GET /api/activities → {"summary": "📸 2 foto insieme",
            #     "happened_at": "2026-03-02",
            #     "attendees": {"contacts": [{"first_name": "Bob", …}]}}
            # Nobody was asking for them. The hole only showed from the other end: "when did I see X"
            # found no answer here nor in the calendar.
            #
            # WHY ONE DOCUMENT PER ACTIVITY and not extra lines in the contact card. It is not a
            # taste, it is a measurement: the contact card's short-circuit is `contact.updated_at`,
            # and an activity does NOT touch it. A contact can have `updated_at` unchanged for weeks
            # while an activity about them has a much more recent `updated_at`. Appended to the card,
            # new activities would never have triggered a reindex: the `continue` above skips the
            # contact before even asking for notes and reminders. It would have been yet another
            # silent defect, with the connector green and the corpus stuck.
            # The other two reasons: an activity has several attendees (`attendees.total`) and
            # appended to the cards it would be duplicated on each one; and a document per activity
            # has its own DATE, which is exactly what "when did I see X" asks for.
            # They are also attempted if the contact scan failed: they are two independent
            # collections, and `completed` is already False, so pruning stays off anyway. Giving up
            # would lose the interactions for a failure that does not concern them.
            page = 1
            while True:
                r = await monica_get(f"/api/activities?page={page}&limit=60")
                if r.status_code != 200:
                    # Same discipline as contacts: an incomplete scan turns pruning off instead of
                    # deleting what it could not see. It applies to the whole pass, contacts included,
                    # because `live_ids` is a single one.
                    completed = False
                    log.warning(f"Monica activities page {page}: HTTP {r.status_code}"); break
                body = r.json()
                for act in body.get("data", []):
                    raw_aid = str(act.get("id", ""))
                    if not raw_aid:
                        continue
                    # `monica:activity:<id>` and not `monica:<id>`: activity ids and contact ids are two
                    # different sequences that both restart from 1, and without the discriminator activity 2
                    # and contact 2 would be the same document - one would delete the other on every pass.
                    aid = f"monica:activity:{raw_aid}"
                    live_ids.add(aid)
                    stamp = act.get("updated_at") or ""
                    state_key = f"monica:{owner}:activity:{raw_aid}"
                    seen = state.get(state_key)
                    seen = seen if isinstance(seen, dict) else {"source_version": seen}

                    when = str(act.get("happened_at") or "")[:10]
                    people = [str(c.get("complete_name") or "").strip()
                              for c in ((act.get("attendees") or {}).get("contacts") or [])]
                    people = [p for p in people if p]
                    summary = " ".join(str(act.get("summary") or "").split())
                    title = f"{when} {summary}".strip() or f"Attività {raw_aid}"

                    # The people's names and the date go in the BODY, not only in the metadata: whoever
                    # consumes the RAG lays out the text, and a document that says "2 foto insieme" without
                    # saying with whom or when answers no question. It is the same reason `event_text` puts
                    # the date inside the text.
                    parts = [f"# {title}"]
                    if when:
                        parts.append(f"Data: {when}")
                    if people:
                        parts.append("Con: " + ", ".join(people))
                    if summary:
                        parts.append(summary)
                    if act.get("description"):
                        parts.append(" ".join(str(act["description"]).split()))
                    if act.get("activity_type"):
                        t = act["activity_type"]
                        label = t.get("name") if isinstance(t, dict) else str(t)
                        if label:
                            parts.append(f"Tipo: {label}")
                    content = "\n".join(parts).strip()

                    hh = _md5(content)
                    # Two conditions in AND, as for contacts: the server cursor avoids the work, the hash
                    # avoids re-embedding what has not really changed, and `md_exists` repairs the mirror if
                    # it was deleted underneath.
                    if stamp and seen.get("source_version") == stamp \
                       and aid in known and md_exists("monica", title, aid, owner):
                        continue
                    if is_known_unchanged(known, aid, hh, owner) \
                       and md_exists("monica", title, aid, owner):
                        continue
                    write_markdown(content, "monica", title, aid, hh, user=owner)
                    ok = await rag_ingest(content, "monica", title, aid,
                                          file_type="text", content_hash=hh, user=owner,
                                          doc_date=when)
                    if ok:
                        n += 1
                        log.info(f"Monica RAG: attività '{title}' → {owner}")
                    if stamp:
                        state[state_key] = {"source_version": stamp, "content_hash": hh}
                if not (body.get("links", {}) or {}).get("next"):
                    break
                page += 1
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning("Monica: scan incompleta, cancellazioni stale saltate")
        for cid in stale:
            deleted = await rag_delete_known_owners(cid, "monica", known)
            # `user=owner` and not the wildcard: Monica is a PER-USER connector
            # (`connections("monica")`), so the same doc_id can exist under two owners, and pruning
            # one person's pass used to delete the other's Markdown mirror. The RAG did not have the
            # problem - `rag_delete_known_owners` already filters by owner - which is why the hole
            # went unseen: it repairs itself on the next cycle, but meanwhile the readable copy of
            # the corpus has a gap that nobody reports. It is the prescription written in the
            # docstring of `delete_markdown`, never applied here.
            delete_markdown("monica", cid, user=owner)
            raw = cid.removeprefix("monica:")
            if raw.startswith("activity:"):
                state.pop(f"monica:{owner}:activity:{raw.removeprefix('activity:')}", None)
            else:
                state.pop(f"monica:{owner}:contact:{raw}", None)
                state.pop(f"monica:contact:{raw}", None)   # legacy key
            log.info(f"Monica: deleted stale doc={cid} ({deleted} chunks)")
        if completed:
            save_state(state)
        log.info(f"Monica[{owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        log.error(f"Monica[{owner}] error: {e}")
