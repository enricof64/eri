# SPDX-License-Identifier: AGPL-3.0-only
"""Per-person settings of proactive ERI (SPEC §164.5), block `proactive` of
the notification preferences file (`notify.user_section`, same lock and
atomic write as ERI Agenda's and ERI News').

Defaults are cheap on purpose: every source OFF except infra alerts, so a
deploy changes nothing noisy until the owner turns a source on.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .. import notify
from ..errors import ApiError

BLOCK = "proactive"
SOURCES = ("infra", "mail", "documents", "calendar", "messages")
DEFAULT_SOURCES = {"infra": True, "mail": False, "documents": False, "calendar": False,
                   "messages": False}

DEFAULTS: Dict[str, Any] = {
    "enabled": True,              # master switch of the person's proactive ERI
    "budget_hour": 4,             # LLM calls per hour (every source together)
    "budget_day": 12,             # LLM calls per day
    "batch_minutes": 120,         # mail/documents wait this long, then ONE call per batch
    "quiet_start": "22:30",       # quiet hours: only critical infra pushes
    "quiet_end": "07:30",
    "digest_enabled": True,
    "digest_time": "18:30",
    "vip_senders": [],            # addresses or @domains: always triaged, sooner
    "deny_senders": [],           # addresses or @domains: dropped by a rule
    "important_keywords": [],     # words in a subject that make a mail worth a look
    "infra_benign": [],           # text of an alert known to be harmless -> digest
    "infra_critical": [],         # text of an alert that pierces quiet hours
    "infra_agent": "",            # specialist agent to consult (empty = read-only checks + one call)
    "doc_deadline_days": 30,      # a deadline closer than this is pushed, later ones go to the digest
    "infra_daily_dedup": False,   # a failure that returns every day: «giorno N», one diagnosis, no new call (§226.2)
    "funnel_contacts": False,     # a mail from a contact is never dropped (§226.5)
    "promotion": False,           # urgent automated/human mail is promoted out of the digest (§226.8)
    "urgent_mail_wakes": False,   # an urgent mail may push during quiet hours
    "sensitive_senders": [],      # addresses or @domains of banks, airlines, clinics...: may be promoted to urgent
    "digest_senders": [],         # addresses or @domains whose mail goes to the digest (an accepted suggestion, §226.13)
    "why_in_push": False,         # add the «perché» line to the mail pushes (§226.12)
    "t_promote": 0.75,            # score for urgent; written only by `python -m assist.proactive.golden --apply` (§226.14)
    "messages_groups": False,     # the calendar card also reads group chats (SPEC §362)
    "messages_cards": False,      # the other cards too: task, important date... (SPEC §362.7); needs the `messages` source
    "messages_excluded_rooms": [],  # opaque room ids the person excluded (case kept, never lower-cased)
    "t_batch": 0.5,               # score for digest -> batch
}
BOOLS = ("enabled", "digest_enabled", "infra_daily_dedup", "funnel_contacts", "promotion", "urgent_mail_wakes",
         "why_in_push", "messages_groups", "messages_cards")
THRESHOLDS = ("t_promote", "t_batch")
# Sources that can be run in SHADOW MODE (§226.6): polled and classified, an audit
# row written, nothing else (no model call, no notification, no proposal).
SHADOW_SOURCES = ("mail", "documents")
LIMITS = {"budget_hour": (0, 30), "budget_day": (0, 200), "batch_minutes": (10, 240),
          "doc_deadline_days": (1, 365)}
LISTS = ("vip_senders", "deny_senders", "important_keywords", "infra_benign", "infra_critical",
         "sensitive_senders", "digest_senders")
LIST_MAX, ITEM_MAX = 50, 120
ROOM_MAX, ROOMS_MAX = 200, 300
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _clean_list(v: Any, field: str) -> List[str]:
    if isinstance(v, str):
        v = re.split(r"[\n,;]", v)
    if not isinstance(v, list):
        raise ApiError(422, "proactive.list", f"{field}: a list of strings")
    out: List[str] = []
    for x in v:
        s = " ".join(str(x or "").split()).strip().lower()[:ITEM_MAX]
        if s and s not in out:
            out.append(s)
    return out[:LIST_MAX]


def get(user_id: str) -> Dict[str, Any]:
    raw = notify.user_section(user_id, BLOCK)
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    src = dict(DEFAULT_SOURCES)
    for k, v in (raw.get("sources") or {}).items():
        if k in SOURCES and isinstance(v, bool):
            src[k] = v
    out["sources"] = src
    out["shadow"] = {s: bool((raw.get("shadow") or {}).get(s)) is True for s in SHADOW_SOURCES}
    for k, v in raw.items():
        if k not in DEFAULTS:
            continue
        if k in LIMITS and isinstance(v, int) and not isinstance(v, bool):
            lo, hi = LIMITS[k]
            out[k] = max(lo, min(hi, v))
        elif k in LISTS and isinstance(v, list):
            out[k] = [str(x) for x in v][:LIST_MAX]
        elif k in ("quiet_start", "quiet_end", "digest_time") and isinstance(v, str) and _HHMM.match(v):
            out[k] = v
        elif k in BOOLS and isinstance(v, bool):
            out[k] = v
        elif k == "messages_excluded_rooms" and isinstance(v, list):
            out[k] = [str(x)[:ROOM_MAX] for x in v if isinstance(x, str)][:ROOMS_MAX]
        elif k == "infra_agent" and isinstance(v, str):
            out[k] = v[:80]
        elif k in THRESHOLDS and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1:
            out[k] = float(v)
    return out


def source_on(p: Dict[str, Any], source: str) -> bool:
    return bool(p.get("enabled")) and bool((p.get("sources") or {}).get(source))


def shadow_on(p: Dict[str, Any], source: str) -> bool:
    """Shadow is additive (SPEC §226.6): the source is classified and logged; if its
    live switch is also on, the live path runs unchanged. Alone, it never acts."""
    return bool(p.get("enabled")) and bool((p.get("shadow") or {}).get(source))


def polled(p: Dict[str, Any], source: str) -> bool:
    return source_on(p, source) or shadow_on(p, source)


async def put(user_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    block: Dict[str, Any] = {}
    for k, v in (fields or {}).items():
        if v is None:
            continue
        if k == "sources":
            if not isinstance(v, dict) or any(s not in SOURCES or not isinstance(b, bool) for s, b in v.items()):
                raise ApiError(422, "proactive.sources", f"sources: {{name: bool}} with names {', '.join(SOURCES)}")
            block["sources"] = {**get(user_id)["sources"], **v}
        elif k == "shadow":
            if not isinstance(v, dict) or any(s not in SHADOW_SOURCES or not isinstance(b, bool) for s, b in v.items()):
                raise ApiError(422, "proactive.shadow", f"shadow: {{name: bool}} with names {', '.join(SHADOW_SOURCES)}")
            block["shadow"] = {**get(user_id)["shadow"], **v}
        elif k in LIMITS:
            lo, hi = LIMITS[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise ApiError(422, f"proactive.{k}", f"{k}: an integer between {lo} and {hi}")
            block[k] = v
        elif k in LISTS:
            block[k] = _clean_list(v, k)
        elif k in ("quiet_start", "quiet_end", "digest_time"):
            if not isinstance(v, str) or not _HHMM.match(v):
                raise ApiError(422, f"proactive.{k}", f"{k} must be HH:MM")
            block[k] = v
        elif k in BOOLS:
            if not isinstance(v, bool):
                raise ApiError(422, f"proactive.{k}", f"{k} must be true or false")
            block[k] = v
        elif k == "messages_excluded_rooms":
            if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
                raise ApiError(422, "proactive.list", "messages_excluded_rooms: a list of strings")
            block[k] = list(dict.fromkeys(x.strip()[:ROOM_MAX] for x in v if x.strip()))[:ROOMS_MAX]
        elif k == "infra_agent":
            block[k] = " ".join(str(v).split())[:80]
        else:
            raise ApiError(422, "proactive.unknown", f"unknown setting '{str(k)[:40]}'")
    if block.get("budget_day") is not None or block.get("budget_hour") is not None:
        cur = get(user_id)
        hour = block.get("budget_hour", cur["budget_hour"])
        day = block.get("budget_day", cur["budget_day"])
        if day and hour > day:
            raise ApiError(422, "proactive.budget", "budget_hour cannot exceed budget_day")
    if block:
        await notify.set_user_section(user_id, BLOCK, block)
    return get(user_id)


def users() -> List[str]:
    """People with a `proactive` block (the owner is added by the worker for infra)."""
    return [u for u in notify.users_with_prefs() if notify.user_section(u, BLOCK)]
