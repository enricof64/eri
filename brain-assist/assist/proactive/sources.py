# SPDX-License-Identifier: AGPL-3.0-only
"""The sources of proactive ERI that are polled (SPEC §164.1). The infra
alerts are pushed by the host (`internal.py`), the calendar is checked in
`engine.check_calendar`.

A first poll only sets the baseline: what is already there is marked as
seen, nothing is triaged (no burst on the backlog when a source is turned on).
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from ..errors import ApiError
from . import engine, store

log = logging.getLogger("brain-assist.proactive")
SEEN_MAX = 600
MAIL_ACCOUNTS_MAX = 5
MAIL_PAGE = 50


def _seen(uid: str, name: str) -> Optional[List[str]]:
    raw = store.cursor(uid, name)
    if raw is None:
        return None
    try:
        v = json.loads(raw)
        return [str(x) for x in v] if isinstance(v, list) else []
    except ValueError:
        return []


def _save_seen(uid: str, name: str, ids: List[str]) -> None:
    store.set_cursor(uid, name, json.dumps(ids[-SEEN_MAX:]))


async def poll_mail(uid: str, p: Dict[str, Any], now: Optional[float] = None) -> int:
    """New mail of the person's own mailboxes (never the assistant's own,
    which has its auto-reply job). Envelopes first; a message is read (peek,
    never marked as read) only when it is new."""
    from .. import himalaya, mailboxes
    now = time.time() if now is None else now
    try:
        # a Gmail connected through Google (SPEC §824) is read by the triage job, not polled through himalaya
        accs = [a for a in await mailboxes.for_user(uid, twins=True) if not himalaya.is_autoreply(a) and a.source != "google"]
    except Exception as e:  # noqa: BLE001 - a broken mail config must not stop the tick
        log.warning("proactive: mailboxes of %s unavailable (%s)", uid, type(e).__name__)
        return 0
    own = tuple(sorted(set(himalaya.own_addresses()) | {a.email.lower() for a in accs if a.email}))
    since = (date.fromtimestamp(now) - timedelta(days=2)).isoformat()
    n = 0
    for acc in accs[:MAIL_ACCOUNTS_MAX]:
        name = f"mail:{acc.name}"
        seen = _seen(uid, name)
        try:
            envs = await himalaya.list_envelopes(acc, query=f"after {since}", page_size=MAIL_PAGE)
        except himalaya.MailError as e:
            log.warning("proactive: mailbox %s unreadable (%s)", acc.name, str(e)[:80])
            continue
        keys = [f"{e.id}|{e.date}" for e in envs]
        if seen is None:                      # baseline
            _save_seen(uid, name, list(reversed(keys)))
            continue
        known = set(seen)
        for env, k in zip(reversed(envs), reversed(keys)):
            if k in known:
                continue
            try:
                msg = await himalaya.read_message(acc, env.id)
            except himalaya.MailError:
                continue                       # not marked as seen: retried at the next poll
            h = dict(msg.headers)
            h.setdefault("from", f"{env.from_name} <{env.from_addr}>")
            h.setdefault("subject", env.subject)
            contact = False
            if p.get("funnel_contacts") or (p.get("shadow") or {}).get("mail"):
                from ..mail_rules import addr_of
                from ..tools.mail import _known_sender       # cached 6 h, CRM search by address
                contact = await _known_sender(uid, addr_of(h.get("from") or ""))
            ev, _how = engine.ingest_mail(uid, p, acc.name, env.id, h, msg.body, own, now=now, known=contact)
            if (ev.get("why") or {}).get("storm") == "first" and not ev.get("shadow"):
                await engine.storm_alert(uid, p, now)
            seen.append(k)
            known.add(k)
            n += 1
        _save_seen(uid, name, seen)
    return n


async def poll_documents(uid: str, p: Dict[str, Any], now: Optional[float] = None) -> int:
    """Documents indexed since yesterday from Paperless (the RAG's list, no
    call to Paperless itself)."""
    from .. import brain
    now = time.time() if now is None else now
    since = (date.fromtimestamp(now) - timedelta(days=1)).isoformat()
    try:
        d = await brain.documents_query({"mode": "list", "user_id": uid, "source": "paperless",
                                         "indexed_from": since, "order": "recent", "limit": 30})
    except ApiError as e:
        log.warning("proactive: documents of %s unavailable (%s)", uid, e.code)
        return 0
    docs = [x for x in (d.get("documents") or []) if isinstance(x, dict) and x.get("doc_id")]
    name = "documents:paperless"
    seen = _seen(uid, name)
    ids = [str(x["doc_id"]) for x in docs]
    if seen is None:
        _save_seen(uid, name, list(reversed(ids)))
        return 0
    known = set(seen)
    n = 0
    for doc in reversed(docs):
        if str(doc["doc_id"]) in known:
            continue
        engine.ingest_document(uid, doc, p, now=now)
        seen.append(str(doc["doc_id"]))
        n += 1
    _save_seen(uid, name, seen)
    return n
