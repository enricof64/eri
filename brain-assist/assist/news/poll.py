# SPDX-License-Identifier: MPL-2.0
"""The `news-poll` job: read the person's FreshRSS, group duplicates, classify.

Per person who turned ERI News on and linked FreshRSS:
1. new items since the cursor (first run: the latest page plus the newest
   unread, at most `NEWS_FIRST_RUN`), older than `NEWS_MAX_AGE_H` dropped;
2. the read state from FreshRSS (`unread_item_ids`): read there = read here;
3. the unclassified items go to the cheap model, oldest first, then each
   joins an existing story or starts one. A run is bounded: at most
   `NEWS_POLL_MAX_ITEMS` (120) items and `NEWS_POLL_BUDGET_S` (120) seconds of
   classification; the rest waits for the next run (`pending` in the result),
   so a job stays well under the host's job timeout.

Sizing for the hourly cron: 120 items are 4-8 hours of a usual inflow
(15-30 per hour), and 120 s plus the last batch stay under the 240 s of
`run-job.sh`.

A FreshRSS failure is recorded on the cursor (`last_error`, shown by
`/v1/news/status`) and does not stop the other people.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

from .. import assistant_identity, brain, llm
from ..errors import ApiError
from . import fever, prefs, rank, store
from .. import instance as _inst

log = logging.getLogger("brain-assist.news")

INTERESTS_QUERY = "interessi, passioni, lavoro, temi seguiti, notizie che interessano"


def _env_i(name: str, default: int) -> int:
    try:
        return int(_inst.getenv(name, "") or default)
    except ValueError:
        return default


_IMG = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["'](https?://[^"'\s>]{1,600})["']""", re.I)


def first_image(html: str) -> Optional[str]:
    """The first http(s) `<img>` of the item's HTML: the widget's thumbnail."""
    m = _IMG.search(html or "")
    return m.group(1).replace("&amp;", "&") if m else None


def _item(raw: Dict[str, Any], feeds: Dict[int, str], read: bool) -> Optional[Dict[str, Any]]:
    from ..tools.web import html_to_text
    try:
        iid = int(raw["id"])
    except (KeyError, TypeError, ValueError):
        return None
    url = str(raw.get("url") or "")
    if not url.startswith(("http://", "https://")):
        url = ""
    html = str(raw.get("html") or "")
    _t, text = html_to_text(html)
    fid = int(raw["feed_id"]) if str(raw.get("feed_id") or "").isdigit() else None
    return {"item_id": iid, "feed_id": fid, "feed": feeds.get(fid, "") if fid is not None else "",
            "title": " ".join(str(raw.get("title") or "").split())[:300],
            "url": url, "url_key": rank.url_key(url), "excerpt": " ".join(text.split())[:600],
            "published": int(raw.get("created_on_time") or 0) or None, "read": read,
            "image": first_image(html)}


async def _context(uid: str) -> Dict[str, Any]:
    """Name, memories about interests and recent feedback (all best effort)."""
    reg = await brain.registry()
    name = ((reg.get("users") or {}).get(uid) or {}).get("display_name") or uid.capitalize()
    try:
        mems = await brain.search_memories(INTERESTS_QUERY, uid, limit=8)
    except ApiError:
        mems = []
    interests = [str(m.get("memory") or m.get("text") or "")[:200] for m in mems if isinstance(m, dict)]
    fb = store.feedback_since(uid, time.time() - 30 * 86400)
    liked = [f"{f['section'] or ''}: {f['title']}" for f in fb if f["action"] == "up"][:12]
    disliked = [f"{f['section'] or ''}: {f['title']}" for f in fb if f["action"] in ("down", "less")][:12]
    return {"name": name, "interests": [i for i in interests if i], "liked": liked, "disliked": disliked}


async def _group(uid: str, items: List[Dict[str, Any]]) -> None:
    """Attach each newly classified item to a recent story or start one."""
    stories = store.recent_stories(uid, time.time() - _env_i("NEWS_DEDUP_HOURS", 48) * 3600)
    vecs = await rank.embed([it["title"] or "" for it in items])
    for it, vec in zip(items, vecs):
        toks = rank.tokens(it.get("title") or "")
        hit = next((s for s in stories
                    if rank.same_story(it.get("url_key") or "", toks, vec, s, rank.url_key(s.get("url") or ""))),
                   None)
        if hit is not None:
            store.attach(uid, it["item_id"], hit["id"])
            store.refresh_story(uid, hit["id"])
            hit["tokens"] = set(hit["tokens"]) | toks
            continue
        sid = store.new_story(uid, it, toks, vec)
        stories.append({"id": sid, "url": it.get("url"), "tokens": toks, "embedding": vec})


def max_items() -> int:
    """Items classified per run and person (`NEWS_CLASSIFY_MAX` is the old name)."""
    return max(1, _env_i("NEWS_POLL_MAX_ITEMS", _env_i("NEWS_CLASSIFY_MAX", 120)))


async def _yield_to_person(deadline: float) -> bool:
    """Wait (inside the run's time budget) while a person's turn is in flight
    or queued: the classifier is background work and must not start a batch
    on the GPUs then (SPEC §226.1, the same courtesy as proactive ERI's stage 2).
    False = the budget ran out while still busy: leave the rest for the next run.
    `NEWS_YIELD_TO_INTERACTIVE=0` turns the wait off."""
    if _env_i("NEWS_YIELD_TO_INTERACTIVE", 1) <= 0:
        return True
    while llm.interactive_busy():
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(2)
    return True


async def classify_pending(uid: str, p: Dict[str, Any]) -> int:
    """Classify up to `max_items()` items, one batch at a time, and stop
    starting batches once `NEWS_POLL_BUDGET_S` has passed."""
    todo = store.unclassified(uid, max_items())
    if not todo:
        return 0
    ctx = await _context(uid)
    deadline = time.monotonic() + _env_i("NEWS_POLL_BUDGET_S", 120)
    size = rank._batch()
    done = []
    for k in range(0, len(todo), size):
        if k and time.monotonic() >= deadline:
            log.info("news: time budget spent for %s, %d items left for the next run", uid, len(todo) - k)
            break
        if not await _yield_to_person(deadline):
            log.info("news: a person is being answered, %d items left for the next run", len(todo) - k)
            break
        chunk = todo[k:k + size]
        got = await rank.classify(chunk, name=ctx["name"], sections=p["sections"], rules=prefs.model_rules(p),
                                  interests=ctx["interests"], liked=ctx["liked"], disliked=ctx["disliked"],
                                  subtopics=p.get("subtopics"),
                                  assistant=assistant_identity.name_for(uid))
        for it in chunk:
            c = got.get(it["item_id"])
            if c is None:
                continue
            store.set_class(uid, it["item_id"], c["section"], c["score"], c["why"], c["summary"], c["junk"],
                           topic=c.get("topic"))
            done.append({**it, **c})
        if not got:
            break   # the model is failing: the rest at the next run
    await _group(uid, done)
    return len(done)


async def poll_user(uid: str) -> Dict[str, Any]:
    p = prefs.get(uid)
    c = await fever.conf(uid)
    if c is None:
        return {"skipped": "no FreshRSS connector"}
    cur = store.cursor(uid)
    since = int(cur.get("since_id") or 0)
    try:
        feeds = await fever.feeds(c)
        unread = set(await fever.unread_ids(c))
        if since == 0:
            first = (await fever.call(c, "&items")).get("items") or []
            newest = sorted(unread)[-_env_i("NEWS_FIRST_RUN", 200):]
            known = {int(i.get("id") or 0) for i in first if isinstance(i, dict)}
            raw = [i for i in first if isinstance(i, dict)] + \
                await fever.items_by_ids(c, [i for i in newest if i not in known])
        else:
            raw = await fever.items_since(c, since, _env_i("NEWS_POLL_MAX", 500))
    except fever.FeverError as e:
        store.set_cursor(uid, since, str(e)[:200])
        return {"error": str(e)[:200]}
    cutoff = time.time() - _env_i("NEWS_MAX_AGE_H", 36) * 3600
    new = 0
    top = since
    for r in raw:
        it = _item(r, feeds, read=int(r.get("id") or 0) not in unread)
        if it is None:
            continue
        top = max(top, it["item_id"])
        if (it["published"] or time.time()) < cutoff or not it["title"]:
            continue
        if store.add_item(uid, it):
            new += 1
    synced = store.sync_read(uid, unread, 3 * 86400)
    classified = await classify_pending(uid, p)
    store.set_cursor(uid, top, None)
    imgs = await _images(uid)
    return {"new": new, "classified": classified, "pending": store.count_unclassified(uid),
            "read_synced": synced, "images": imgs}


async def _images(uid: str) -> Dict[str, int]:
    """Article images (§100), after classification and the cursor: a
    failure here never costs the run its classification."""
    from . import images
    try:
        return await images.fill_missing(uid)
    except Exception as e:  # noqa: BLE001 — best effort, logged without data
        log.warning("news image: run failed for one person (%s)", type(e).__name__)
        return {"tried": 0, "found": 0}


async def job_news_poll(params: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"status": "ok", "delivered": 0, "users": {}}
    users = params["users"] if isinstance(params.get("users"), list) else prefs.candidates()
    errors = 0
    for uid in users:
        uid = str(uid).strip().lower()
        try:
            r = await poll_user(uid)
        except ApiError as e:
            r = {"error": f"{e.code}: {e.message}"}
        out["users"][uid] = r
        if r.get("error"):
            errors += 1
    store.prune(_env_i("NEWS_KEEP_DAYS", 14) * 86400)
    if errors:
        out["status"] = "error"
    out["detail"] = ", ".join(
        f"{u}: {v.get('error') or v.get('skipped') or str(v.get('new', 0)) + ' nuovi'}"
        for u, v in out["users"].items()) or "nessun destinatario"
    return out
