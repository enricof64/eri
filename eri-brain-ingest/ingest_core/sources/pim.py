# SPDX-License-Identifier: MPL-2.0
"""People (ERI PIM) source: each contact of the address book, its confirmed notes and its timeline, as one document.

The successor of the `monica` source for an install whose contacts live in eri-pim (`CRM_BACKEND=pim`). It reads the
Brain's own REST (`/v1/crm/...`, which hands the call to eri-pim): never the database, never eri-pim directly.

* **Off by default.** `INGEST_PIM=on` turns it on (see `switch.off_names`); off, the cycle publishes the status `retired`
  and nothing is listed, fetched or purged. It only makes sense with `CRM_BACKEND=pim`: a probe of the Brain (a route that
  answers `people.pim_required` before it looks at anything) stops the pass otherwise, so the source can never index the
  external CRM under the name `pim`.
* **What a document holds**, as the `monica` document did: the names (and nickname), job and company, the birthday when the
  year is known, the relationships, and the description; **no phone number and no e-mail address** (they were not in the
  `monica` document either: a number in a RAG chunk is a number in every answer). Then the notes and the timeline:
  - only **confirmed** notes: eri-pim withholds a `to_review` or sensitive note from this route, and a note whose text carries
    the sensitive fact marker is dropped here again (belt and braces, as the `monica` source did);
  - the timeline is the one-line summary and the date of each interaction (a call note, a manual entry, a counts-only
    line "x3 (in 2 out 1)" of the message/mail ingest), newest 30; never a description, a subject or a message body.
* **Scope.** One pass per active person of the registry, and the shared scope (`family`...): each reads its own address book with
  `user_id`, so a person's contacts never land in another's index. A scope without a contacts service (503) is skipped.
* **Incremental.** `last_updated` of the list is NOT a cursor here: adding a note or an interaction does not touch the person
  row (the same trap the `monica` source documents for its activities). The cursor is the content hash of the document
  (`is_known_unchanged`) plus the Markdown mirror check: the contact list is one request and the detail of a contact one local
  request, and only a document whose text changed is embedded again.
* **Removed people.** A document whose person is no longer in the list is deleted (RAG and mirror), but only after a pass that
  read the whole list and every detail: a failed list or detail turns pruning off for that scope, never a deletion.
"""

import logging

import httpx
from brain_core import crm_facts

from ingest_core import outcome
from ingest_core.config import ERI_BRAIN_API_URL, _REST_H
from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import is_known_unchanged, rag_delete_known_owners, rag_fetch_known, rag_ingest
from ingest_core.scopes import all_users
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5

log = logging.getLogger("ingest")

SOURCE = "pim"
#: newest interactions kept in a document
TIMELINE_MAX = 30
#: a card with less text than this is only a name: nothing to find in it (the `monica` source's own floor)
MIN_CHARS = 40


async def ingest_pim():
    """One pass per scope (each person of the registry and the shared scope), its own address book each."""
    for owner in all_users():
        await outcome.per_account("People", owner, _ingest_pim_one(owner))


def _line(value) -> str:
    return " ".join(str(value or "").split())


def _relationships(info: dict) -> str:
    out = []
    for kind, v in sorted((info.get("relationships") or {}).items()):
        names = [_line((c.get("contact") or {}).get("complete_name")) for c in ((v or {}).get("contacts") or [])]
        names = [n for n in names if n]
        if names:
            out.append(f"{_line(kind)}: {', '.join(names)}")
    return "; ".join(out)


def _birthday(info: dict) -> str:
    date = (((info.get("dates") or {}).get("birthdate")) or {}).get("date") or ""
    return str(date)[:10]


def note_lines(notes: list) -> list:
    """The text of the notes that may be indexed: confirmed ones (the service already withheld the rest), and never a
    note whose text carries the sensitive fact marker."""
    out = []
    for n in notes or []:
        body = str(n.get("body") or "")
        if not body.strip() or crm_facts.is_sensitive(body):
            continue
        fact = n.get("fact") or {}
        text = str(fact.get("text") or body).strip()
        if text:
            out.append("Note: " + text)
    return out


def timeline_lines(activities: list) -> list:
    """`date summary` of the newest interactions: the one-line summary only."""
    rows = []
    for a in activities or []:
        summary = _line(a.get("summary"))
        if not summary:
            continue
        rows.append((str(a.get("happened_at") or "")[:10], summary))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [f"Timeline: {day} {summary}".strip() for day, summary in rows[:TIMELINE_MAX]]


def person_document(detail: dict) -> tuple:
    """`(title, text, doc_date)` of one contact from the detail the Brain returns; the text is '' when there is too little."""
    ct = detail.get("contact") or {}
    name = _line(ct.get("complete_name")) or "unknown"
    info = ct.get("information") or {}
    parts = [f"# {name}"]
    if ct.get("nickname"):
        parts.append(f"Nickname: {_line(ct['nickname'])}")
    career = info.get("career") or {}
    work = ", ".join(x for x in (_line(career.get("job")), _line(career.get("company"))) if x)
    if work:
        parts.append(f"Work: {work}")
    if ct.get("description"):
        parts.append(str(ct["description"]).strip())
    bday = _birthday(info)
    if bday:
        parts.append(f"Birthday: {bday}")
    rel = _relationships(info)
    if rel:
        parts.append(f"Relationships: {rel}")
    parts += note_lines(detail.get("notes"))
    for r in (detail.get("reminders") or [])[:20]:
        if r.get("title"):
            parts.append(f"Reminder: {_line(r['title'])} ({r.get('next_expected_date', '')})")
    parts += timeline_lines(detail.get("activities"))
    text = "\n".join(parts).strip()
    return name, (text if len(text) >= MIN_CHARS else ""), str(ct.get("updated_at") or "")


async def _pim_backend(c, owner: str) -> bool:
    """Is the Brain's CRM served by eri-pim? The person card answers 503 `people.pim_required` before it reads anything."""
    r = await c.get("/v1/people/1/card", params={"user_id": owner})
    return not (r.status_code == 503 and r.headers.get("X-Error-Code") == "people.pim_required")


async def _ingest_pim_one(owner: str):
    known = await rag_fetch_known(SOURCE, only_user=owner)
    state = load_state()
    live_ids: set = set()
    n = 0
    completed = True
    async with httpx.AsyncClient(timeout=45, base_url=ERI_BRAIN_API_URL, headers=_REST_H) as c:
        if not await _pim_backend(c, owner):
            log.info(f"People[{owner}]: the CRM is not served by eri-pim (CRM_BACKEND), skip")
            return
        r = await c.get("/v1/crm/contacts", params={"user_id": owner})
        if r.status_code == 503:
            log.info(f"People[{owner}]: no contacts service for this scope, skip")
            return
        if r.status_code != 200:
            outcome.failed(f"People[{owner}]: contact list HTTP {r.status_code}")
            return
        contacts = (r.json() or {}).get("contacts") or []
        for ct in contacts:
            raw_id = str(ct.get("id", ""))
            if not raw_id:
                continue
            cid = f"pim:{raw_id}"
            d = await c.get(f"/v1/crm/contacts/{raw_id}", params={"user_id": owner})
            if d.status_code != 200:
                completed = False
                log.warning(f"People[{owner}]: contact {raw_id} HTTP {d.status_code}")
                live_ids.add(cid)          # not seen this time is not removed
                continue
            detail = d.json() or {}
            if detail.get("notes_error"):
                # an empty list that is NOT "no notes": keep what is indexed rather than replace it with a thinner document
                completed = False
                live_ids.add(cid)
                log.warning(f"People[{owner}]: notes of contact {raw_id} unavailable, kept as indexed")
                continue
            name, content, stamp = person_document(detail)
            if not content:
                continue
            live_ids.add(cid)
            hh = _md5(content)
            if is_known_unchanged(known, cid, hh, owner) and md_exists(SOURCE, name, cid, owner):
                continue
            write_markdown(content, SOURCE, name, cid, hh, user=owner)
            if await rag_ingest(content, SOURCE, name, cid, file_type="text", content_hash=hh, user=owner, doc_date=stamp):
                n += 1
                log.info(f"People RAG: '{name}' -> {owner}")
            state[f"pim:{owner}:contact:{raw_id}"] = {"source_version": stamp, "content_hash": hh}
    stale = set(known) - live_ids if completed else set()
    if not completed:
        log.warning(f"People[{owner}]: incomplete pass, stale deletions skipped")
    for cid in stale:
        deleted = await rag_delete_known_owners(cid, SOURCE, known)
        # the owner's own mirror only: the same doc id can exist under two scopes
        delete_markdown(SOURCE, cid, user=owner)
        state.pop(f"pim:{owner}:contact:{cid.removeprefix('pim:')}", None)
        log.info(f"People: deleted stale doc={cid} ({deleted} chunks)")
    if completed:
        save_state(state)
    log.info(f"People[{owner}]: {n} new/updated, {len(stale)} deleted")
