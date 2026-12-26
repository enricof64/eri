# SPDX-License-Identifier: MPL-2.0
"""The `news-digest` job: ERI News, the morning and evening newsletter.

The host cron runs it every 15 minutes (like the briefing): it sends an
edition to whoever has its time passed today, not yet sent, and not more
than `NEWS_DIGEST_GRACE_H` (3) hours late — a morning edition at 14:00 would
be stale, so it is skipped. Shape of the job (jobs.py): data gathered in code,
ONE model call without tools (the model of the `news_digest` job, SPEC 840; built-in default the base model:
the newsletter is a synthesis across sources), a text built from the data
when the model fails. Not the deep model: with high reasoning it spent the
token budget thinking and left most editions empty (silent fallback).
What goes in, and how it is written: `edition.py`.

The edition is posted as an assistant message of the person's «ERI News»
conversation (`channel_key` `news:digest`) and announced by one push
notification that opens it. A notification no channel delivered is kept and
retried at the next run, without rewriting or re-posting the edition.
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .. import assistant_identity, brain, job_models, jobs, llm, notify
from ..config import settings
from ..errors import ApiError
from ..lang import person_language
from . import audio, edition, prefs, rank, store, stream

log = logging.getLogger("brain-assist.news")

AGENT_NAME = "ERI News"
CHANNEL = "news"
CHANNEL_KEY = "news:digest"
LABEL = {"morning": "mattina", "evening": "sera"}
FRAMING = {"morning": "The morning edition tells what happened overnight and what to expect today.",
           "evening": "The evening edition tells how the day went."}
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def _model() -> str:
    return settings().batch_model.strip()      # built-in default; Settings > Models > Background jobs decides (SPEC 840)


def _key(uid: str, edition: str) -> str:
    return f"{uid}:{edition}"


def pick(uid: str, p: Dict[str, Any], since: float) -> List[Dict[str, Any]]:
    """The edition's stories: visible, not yet in a newsletter, seen since `since`."""
    allv = stream.ranked(uid, p, hours=max(1.0, (time.time() - since) / 3600))
    rows = {r["id"]: r for r in store.stories(uid, since)}
    candidates = [s for s in allv if not s["low"] and s["state"] != "hidden"
                  and s["id"] in rows and not rows[s["id"]].get("digested")]
    prev = store.digested_since(uid, time.time() - 4 * 86400)
    for s in candidates:
        toks = rank.tokens(s["title"])
        s["continuing"] = any(rank.jaccard(toks, d["tokens"]) >= 0.3 for d in prev)
    return edition.select(candidates, p)


def keep_known_links(text: str, allowed: set) -> str:
    """A link the model wrote that is not one of the sources becomes plain text."""
    return _LINK.sub(lambda m: m.group(0) if m.group(2) in allowed else m.group(1), text)


def _short(text: str, n: int) -> str:
    """The notification body: «Il punto» (bullets kept, prose joined)."""
    m = re.search(r"##\s*(?:Il punto|In breve)\s*\n(.*?)(\n##|\Z)", text, re.S)
    body = _LINK.sub(lambda x: x.group(1), m.group(1) if m else text)
    raw = [ln.strip() for ln in re.sub(r"[*_#`>]", "", body).splitlines() if ln.strip(" -•\t")]
    lines = [ln.strip(" -•\t") for ln in raw]
    bullets = all(ln[:1] in "-•" for ln in raw)
    out = "\n".join(f"• {ln}" for ln in lines[:4]) if bullets else " ".join(lines)
    return out[:n] if out else "Le notizie scelte per te sono pronte."


def points(text: str, n: int = 5) -> List[str]:
    """«Il punto» of an edition as plain lines, for the widget's «La mia
    newsletter» (SPEC §177); the first bullets when there is no such block."""
    m = re.search(r"##\s*(?:Il punto|In breve)\s*\n(.*?)(\n##|\Z)", text, re.S)
    body = m.group(1) if m else "\n".join(ln for ln in text.splitlines() if ln.lstrip()[:1] in "-•*")
    body = _LINK.sub(lambda x: x.group(1), body)
    out = []
    for ln in re.sub(r"[*_#`>]", "", body).splitlines():
        ln = ln.strip(" -•\t")
        if ln:
            out.append(ln[:200])
    return out[:n]


async def compose(uid: str, p: Dict[str, Any], ed: str, now: datetime,
                  since: float) -> Optional[Dict[str, Any]]:
    """The edition's text, None when there is too little news to write one."""
    stories = pick(uid, p, since)
    if len(stories) < int(_env_f("NEWS_DIGEST_MIN", 3)):
        return None
    edition.excerpts(uid, stories)
    reg = await brain.registry()
    name = ((reg.get("users") or {}).get(uid) or {}).get("display_name") or uid.capitalize()
    day = f"{jobs._GIORNI[now.weekday()]} {now.day} {jobs._MESI[now.month - 1]}"
    title = f"ERI News — {LABEL[ed]} di {day}"
    allowed = {x["url"] for s in stories for x in s.get("sources", [])}
    text = None
    spoken = None
    try:
        msgs = edition.messages(stories, name=name, label=LABEL[ed], framing=FRAMING[ed],
                                day_line=f"Oggi è {day} {now.year}.", lang=person_language(uid),
                                assistant=assistant_identity.name_for(uid))
        with llm.background():
            r = await job_models.chat("news_digest", _model(), msgs, 2500)
        text = ((r.get("message") or {}).get("content") or "").strip() or None
        if text is None:
            log.warning("news digest: the model wrote nothing (finish_reason %s), using the curated list",
                        r.get("finish_reason"))
    except ApiError as e:
        log.warning("news digest: model call failed (%s), using the curated list", e.code)
    used_llm = text is not None
    text = (f"# {title}\n\n" + keep_known_links(text, allowed) if text else
            edition.fallback(stories, title, edition.corner_title(
                [s for s in stories if s.get("role") == "corner"])))

    # Spoken script if enabled and LLM wrote the text
    if p.get("edition", {}).get("spoken_script") and used_llm:
        try:
            msgs = edition.spoken_messages(text, person_language(uid))
            with llm.background():
                r = await job_models.chat("news_digest", _model(), msgs, 900)
            spoken = ((r.get("message") or {}).get("content") or "").strip() or None
        except ApiError as e:
            log.info("news digest: no spoken script (%s)", e.code)

    # every merged duplicate counts as sent, or it would come back next time
    ids = [m for s in stories for m in s.get("members") or [s["id"]]]
    return {"title": title, "text": text, "llm": used_llm, "stories": ids,
            "short": _short(text, 300), "spoken": spoken}


async def post(uid: str, title: str, text: str, edition: str, day: str,
               spoken: Optional[str] = None) -> Optional[str]:
    from ..history import service as history
    try:
        st = history.store()
        conv = st.latest_by_key(uid, CHANNEL_KEY)
        if conv is None or conv.get("read_only"):
            conv = st.create_conversation(uid, CHANNEL, title=AGENT_NAME, title_source="user",
                                          channel_key=CHANNEL_KEY, category="chat")
        meta: Dict[str, Any] = {"kind": "news_digest", "edition": edition, "date": day, "title": title}
        if spoken is not None:
            meta["spoken_script"] = spoken
            if audio.enabled():
                meta["spoken_audio"] = True      # the clients may fetch GET /v1/news/spoken/{message_id}
        st.add_message(conv["id"], "assistant", text, conv.get("current_leaf_id"), channel=CHANNEL,
                       meta=meta)
    except Exception:  # noqa: BLE001 - the notification still goes out
        log.exception("news digest: not stored in the conversation of %s", uid)
        return None
    if prefs.get(uid).get("conversation_id") != conv["id"]:
        await prefs.remember_conversation(uid, conv["id"])
    return conv["id"]


async def _deliver(uid: str, edition: str, note: Dict[str, Any]) -> Dict[str, Any]:
    res = await notify.notify(uid, {"title": note["title"], "body": note["body"],
                                    "deep_link": note["deep_link"]},
                              category="briefing", source="job:news",
                              notification_id=note.get("notification_id"))
    async with jobs._LOCK:
        st = jobs._load_state()
        pend = st.setdefault("news_pending", {})
        if res.delivered:
            pend.pop(_key(uid, edition), None)
        else:
            pend[_key(uid, edition)] = {**note, "notification_id": res.notification_id}
        jobs._save_state(st)
    out = {"delivery": res.as_dict(), "delivered": res.delivered}
    if not res.delivered:
        out["why"] = notify.explain(res)
    return out


async def edition_for(uid: str, edition: str, now: datetime, dry_run: bool) -> Dict[str, Any]:
    p = prefs.get(uid)
    async with jobs._LOCK:
        last = (jobs._load_state().get("news_last_at") or {}).get(uid)
    since = float(last) if last else time.time() - _env_f("NEWS_DIGEST_WINDOW_H", 14) * 3600
    d = await compose(uid, p, edition, now, since)
    if d is None:
        return {"empty": True}
    if dry_run:
        res = {"dry_run": True, "title": d["title"], "text": d["text"], "llm": d["llm"],
               "stories": len(d["stories"])}
        if d.get("spoken"):
            res["spoken"] = d["spoken"]
        return res
    day = now.date().isoformat()
    cid = await post(uid, d["title"], d["text"], edition, day, d.get("spoken"))
    # SPEC §177: the widget's «La mia newsletter» shows the latest edition
    await prefs.remember_edition(uid, {"date": day, "edition": edition, "title": d["title"],
                                       "points": points(d["text"]), "stories": len(d["stories"]),
                                       "conversation_id": cid})
    store.mark_digested(uid, d["stories"], f"{day}:{edition}")
    async with jobs._LOCK:
        st = jobs._load_state()
        st.setdefault("news_last_at", {})[uid] = time.time()
        jobs._save_state(st)
    note = {"date": day, "title": d["title"], "body": d["short"],
            "deep_link": f"brain://chat/{cid}" if cid else "brain://news", "conversation_id": cid}
    return {"llm": d["llm"], "stories": len(d["stories"]), "conversation_id": cid,
            **await _deliver(uid, edition, note)}


def _due(e: Dict[str, Any], now: datetime) -> bool:
    hh, mm = (int(x) for x in e["time"].split(":"))
    at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return e["enabled"] and at <= now < at + timedelta(hours=_env_f("NEWS_DIGEST_GRACE_H", 3))


async def job_news_digest(params: Dict[str, Any]) -> Dict[str, Any]:
    """`mode`: `scheduled` (default) or `now` (with `edition`, to everyone listed)."""
    now = jobs._now()
    mode = params.get("mode") or "scheduled"
    dry = bool(params.get("dry_run"))
    iso = now.date().isoformat()
    out: Dict[str, Any] = {"status": "ok", "delivered": 0, "users": {}, "mode": mode}
    users = params["users"] if isinstance(params.get("users"), list) else prefs.candidates()
    async with jobs._LOCK:
        st0 = jobs._load_state()
    sent = st0.get("news_sent") or {}
    pending = {k: v for k, v in (st0.get("news_pending") or {}).items()
               if isinstance(v, dict) and v.get("date") == iso}
    errors = undelivered = 0
    for uid in (str(u).strip().lower() for u in users):
        p = prefs.get(uid)
        if mode == "now":
            eds = [params.get("edition") if params.get("edition") in prefs.EDITIONS else "morning"]
        else:
            eds = [e["key"] for e in p["editions"] if _due(e, now) and sent.get(_key(uid, e["key"])) != iso]
        for ed in eds:
            k = _key(uid, ed)
            try:
                if not dry and k in pending:
                    r = {"retry": True, **await _deliver(uid, ed, pending[k])}
                else:
                    r = await edition_for(uid, ed, now, dry)
            except ApiError as e:
                r = {"error": f"{e.code}: {e.message}"}
            out["users"][k] = r
            if r.get("error"):
                errors += 1
                continue
            if r.get("delivered"):
                out["delivered"] += 1
            elif not dry and not r.get("empty"):
                undelivered += 1
            if not dry and (r.get("delivered") or r.get("empty")):
                async with jobs._LOCK:
                    st = jobs._load_state()
                    st.setdefault("news_sent", {})[k] = iso
                    jobs._save_state(st)
    if errors:
        out["status"] = "error"
    elif undelivered:
        out["status"] = "undelivered"
    out["detail"] = ", ".join(
        f"{k}: " + ("inviata" if v.get("delivered") else "niente di nuovo" if v.get("empty")
                    else v.get("error") or ("prova" if v.get("dry_run") else f"non consegnata ({v.get('why')})"))
        for k, v in out["users"].items()) or "nessuna edizione dovuta"
    return out
