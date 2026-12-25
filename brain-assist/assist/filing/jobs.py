# SPDX-License-Identifier: MPL-2.0
"""The filing assistant's jobs, launched by the HOST cron through `assist.jobs` like every other job (SPEC §999.9):

  filing-scan     every ~15 minutes: look at each person's inbox folders and make cards (nothing is moved)
  filing-digest   every ~15 minutes: the one daily line at `digest.time` (18:30), the weekly invitation, the circuit breaker
  filing-audit    once a week, the night before the weekly session: the read-only audit, ONE batch

All three do nothing while `FILING_MODE=off` (the default) or for a person who has not turned the filer on. The digest and the invitation
need `FILING_DIGEST=1` as well: they are the only parts that ring a phone. Shape of an outcome: `{status, delivered, detail}` as every job.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from ..errors import ApiError
from . import audit as A, cards as C, digest as DG, gate as G, proposer as PR, routes as R, store as S, watcher as W
from ..server_texts import t

log = logging.getLogger("brain-assist.filing")


def _local() -> datetime:
    from ..config import settings
    return datetime.now(ZoneInfo(settings().timezone))


def _people(params: Dict[str, Any]) -> List[str]:
    if S.mode() == "off":
        return []
    only = params.get("users")
    return [p for p in S.enabled_people() if not isinstance(only, list) or p in only]


def _lang(person: str) -> str:
    from ..lang import person_language
    return person_language(person)[:2]


async def _context(person: str, with_samples: bool = False):
    allowed = sorted(k for k, v in S.settings_of(person)["spaces"].items() if v.get("allow"))
    port = R._delegated_port(person, allowed)
    store = C.CardStore(log=R._log())
    return port, await PR.load_context(port, person, store.log, with_samples=with_samples), store


async def job_scan(params: Dict[str, Any]) -> Dict[str, Any]:
    seen = cards = filed = 0
    errors: List[str] = []
    for who in _people(params):
        try:
            port, ctx, store = await _context(who, with_samples=True)
            res = await W.scan(port, ctx, store, locale=_lang(who))
        except ApiError as e:
            errors.append(f"{who}:{e.code}")
            continue
        seen += res.seen
        cards += res.cards
        filed += res.filed
        errors += [f"{who}:{x}" for x in res.errors]
    return {"status": "error" if errors and not seen else "ok", "delivered": cards + filed, "detail": f"{seen} seen, {cards} cards, {filed} filed" + (f", errors: {len(errors)}" if errors else "")}


async def run_breaker(person: str, store: C.CardStore, now: float, *, notifier=None, lang: str = "en") -> List[str]:
    """The circuit breaker (SPEC §999.7): a space on auto/silent whose last 7 days had more than 10% undone or moved back goes to `ask`."""
    st = S.settings_of(person)
    bad = [sp for sp in G.auto_spaces(st) if G.tripped(store.log, person, sp, now)]
    changed = await S.force_ask(person, bad, "breaker") if bad else []
    if changed and DG.enabled():
        if notifier is None:
            from .. import notify
            notifier = notify.notify
        await notifier(person, {"title": t("filing_digest_title", lang), "body": t("filing_breaker_body", lang), "deep_link": DG.DEEP_LINK}, "push", category="job",
                       source="job:filing-breaker", fallback=False, dedupe_key=f"filing:breaker:{person}:{_local().strftime('%G-W%V')}")
    return changed


async def job_digest(params: Dict[str, Any]) -> Dict[str, Any]:
    now, local, sent, tripped = time.time(), _local(), 0, 0
    for who in _people(params):
        store = C.CardStore(log=R._log())
        st = S.settings_of(who)
        lang = _lang(who)
        if G.auto_spaces(st):                                           # people who moved a filed document back count against the space (SPEC §999.7)
            try:
                port, _ctx, _st = await _context(who)
                await A.detect_human_moves(port, store, who, now)
            except ApiError:
                pass
        tripped += len(await run_breaker(who, store, now, lang=lang))
        st = S.settings_of(who)
        r = await DG.run(who, st, store, local, now, lang=lang)
        o = await DG.offer_session(who, st, store, local, lang=lang)
        sent += int(r.get("sent", False)) + int(o.get("sent", False))
    return {"status": "ok", "delivered": sent, "detail": f"{sent} sent, {tripped} spaces back to ask"}


async def job_audit(params: Dict[str, Any]) -> Dict[str, Any]:
    stored = 0
    for who in _people(params):
        try:
            port, ctx, store = await _context(who)
        except ApiError:
            continue
        res = await A.run(port, ctx, store, A.week_of(_local()))
        stored += res["stored"]
    return {"status": "ok", "delivered": stored, "detail": f"{stored} findings stored"}
