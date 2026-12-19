# SPDX-License-Identifier: MPL-2.0
"""`location` tool: «dove sono?», «dov'e' Bob adesso?».

The logic (consent, credentials, Dawarich, Photon) lives in `assist/location.py`;
here only who asks, about whom, and the text for the model.

Who asks:
- app / WhatsApp DM (`owner`, `partner`): the token's user;
- couple group (`couple_group`): the sender recognised from the channel's
  identities (`channel.sender_user`); if it is not known who writes, «io» is not
  resolved and every person counts as «another»;
- secretary: NEVER (it is not offered to it, and if it came anyway it is refused).

One's own position needs no consent; someone else's does, always,
even for the administrator: consent to the current position, separate consent
for the history (`at`/`day`), and the asker must be a member of a group
that the other person shares with (`location.access_denied`). In a conversation
of a shared account the asker is whoever writes (`principal.speaker`).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

from .. import brain, dates
from .. import here as here_mod
from .. import location as loc
from ..errors import ApiError
from ..tool_core import HERE_HINT, ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.tools")

SELF_WORDS = {"", "io", "me", "mi", "mio", "mia", "self", "myself", "moi", "je"}


async def _humans() -> Dict[str, str]:
    """user_id -> display name, people only (no groups or agents)."""
    reg = await brain.registry()
    return {u: (d.get("display_name") or u.capitalize())
            for u, d in (reg.get("users") or {}).items()
            if d.get("kind", "human") == "human" and d.get("active", True) is not False}


def caller(ctx: ToolContext, humans: Dict[str, str]) -> Tuple[str, str]:
    """(user asking or '', role). '' = who is unknown (group with
    unknown sender, shared group token)."""
    ch = ctx.channel or {}
    role = ch.get("role") or "app"
    if role == "couple_group":
        u = (ch.get("sender_user") or "").strip().lower()
        return (u if u in humans else ""), role
    u = ctx.principal.speaker or ctx.principal.user_id
    return (u if u in humans else ""), role


def resolve_person(raw: str, me: str, humans: Dict[str, str]) -> Optional[str]:
    s = (raw or "").strip().lower()
    s = re.sub(r"^(?:dov'?e'?|di|la|il)\s+", "", s).strip(" ?.!")
    if s in SELF_WORDS:
        return me or None
    if s in humans:
        return s
    for u, name in humans.items():
        n = name.strip().lower()
        if s == n or s == n.split()[0]:
            return u
    return None


def _parse_day(raw: str, now: datetime) -> Optional[Tuple[datetime, str]]:
    s = (raw or "").strip().lower()
    if not s:
        return None
    d = now.date()
    if s in ("oggi", "today"):
        return datetime(d.year, d.month, d.day, tzinfo=now.tzinfo), "today"
    if s in ("ieri", "yesterday"):
        y = d - timedelta(days=1)
        return datetime(y.year, y.month, y.day, tzinfo=now.tzinfo), "yesterday"
    try:
        x = datetime.fromisoformat(s[:10]).date()
    except ValueError:
        raise ApiError(422, "location.day", "day: use today, yesterday or YYYY-MM-DD")
    return datetime(x.year, x.month, x.day, tzinfo=now.tzinfo), dates.giorno(x, now, year=True)


def _parse_at(raw: str, day: Optional[datetime], now: datetime) -> Optional[datetime]:
    s = (raw or "").strip().lower().replace(".", ":")
    if not s:
        return None
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", s)
    if not m:
        try:
            t = datetime.fromisoformat(s)
            return t if t.tzinfo else t.replace(tzinfo=now.tzinfo)
        except ValueError:
            raise ApiError(422, "location.at", "at: use HH:MM")
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise ApiError(422, "location.at", "at: invalid time")
    base = day or now
    t = base.replace(hour=h, minute=mi, second=0, microsecond=0)
    if day is None and t > now:
        t -= timedelta(days=1)   # "at 11pm" asked at 1am = yesterday evening
    return t


async def _place(p: Dict[str, Any]) -> str:
    """Place name: Dawarich's, else Photon's (Dawarich geocodes asynchronously
    and the last point often doesn't have a name yet)."""
    place = loc.place_of(p)
    c = loc._coords(p)
    if not place and c:
        place = await loc.reverse_geocode(c[0], c[1])
    return place


async def _location(ctx: ToolContext, args: Dict[str, Any]) -> str:
    ch = ctx.channel or {}
    if ch.get("role") == "secretary" or ctx.principal.user_id == "secretary":
        report(err="secretary")
        return "Tool not available."
    humans = await _humans()
    me, role = caller(ctx, humans)
    target = resolve_person(args.get("person") or "", me, humans)
    if target is None:
        if not (args.get("person") or "").strip() or (args.get("person") or "").strip().lower() in SELF_WORDS:
            return "I don't know who is writing: ask me for position by indicating the name."
        names = ", ".join(humans.values())
        return f"I can tell the position of: {names}."
    name = humans.get(target, target.capitalize())
    other = target != me
    who_asks = humans.get(me, "") if me else (ch.get("push_name") or "someone in group")
    channel = ch.get("channel") or "app"

    history = bool((args.get("day") or "").strip() or (args.get("at") or "").strip())
    why = await loc.access_denied(me, target, history) if other else None
    if why:
        loc.log_lookup(me, target, why, role=role, channel=channel, requester_name=who_asks)
        report(source="consent", results=0)
        if why == "denied_history":
            return (f"{name} shares only current position, not history (where and when). "
                    "Can enable it only from app, in their profile.")
        if why == "denied_audience":
            return f"I cannot tell {name}'s position to who is writing."
        return (f"{name} does not share position with family. Can enable it only "
                "from app, in their profile (Profili → Condividi la mia posizione con la famiglia).")

    # SPEC §40: «where am I?» = the phone's live position first (own position
    # only; another person's always goes through consent and Dawarich).
    phone_note = ""
    if not other and not history and me:
        h = await here_mod.here(ctx, phone_only=True)   # may raise WaitingForPhone
        if h is not None:
            report(source="phone", results=1)
            place = await loc.reverse_geocode(h.lat, h.lon)
            acc = f" Accuracy ~{int(round(h.accuracy_m))} m." if h.accuracy_m else ""
            where = place or f"unnamed place (coordinates {h.lat:.3f}, {h.lon:.3f})"
            return f"{name}: position from phone, {loc.ago(h.age_s)} — {where}.{acc}"
        if ctx.here.get("error"):
            phone_note = f" (Phone: {ctx.here['error']}.)"
    try:
        conf = await loc.dawarich_conf(target)
    except ApiError as e:
        report(err=f"registry:{e.code}")
        return "Unable to read Brain connections now. Try again shortly."
    if conf is None:
        if other:
            loc.log_lookup(me, target, "no_connector", role=role, channel=channel, requester_name=who_asks)
        report(source="dawarich", results=0)
        if not other:
            return ("You haven't connected Dawarich yet: dashboard → Impostazioni → I miei collegamenti → "
                    "Dawarich (URL and API key of your account)." + phone_note)
        return f"{name} hasn't connected Dawarich yet."

    tz = loc.tz()
    now_ts = time.time()
    now = datetime.fromtimestamp(now_ts, tz)
    day = _parse_day(args.get("day") or "", now)
    at = _parse_at(args.get("at") or "", day[0] if day else None, now)
    report(source="dawarich")
    try:
        if at is not None:
            pts = await loc.points_between(conf, at - timedelta(hours=3), at + timedelta(minutes=30), 3)
            p = loc.pick_at(pts, at)
            report(results=len(pts))
            place = await _place(p) if p else ""
            text = loc.describe_at(p, place, name, at, now_ts, tz)
        elif day is not None:
            start = day[0]
            end = min(start + timedelta(days=1), now)
            pts = await loc.points_between(conf, start, end)
            text = loc.describe_day(pts, name, day[1], tz)
            report(results=len(pts))
        else:
            pts = await loc.latest_points(conf, 2)
            report(results=len(pts))
            if not pts:
                text = f"{name}: no GPS points recorded on Dawarich."
            else:
                place = await _place(pts[0])
                text = loc.describe_latest(pts, name, place, now_ts, tz)
    except ApiError as e:
        report(err=e.code)
        if other:
            loc.log_lookup(me, target, f"error:{e.code}", role=role, channel=channel, requester_name=who_asks)
        return f"Unable to read {name}'s position: {e.message}."

    if phone_note and text:
        text += phone_note
    if other:
        loc.log_lookup(me, target, "shown", role=role, channel=channel, requester_name=who_asks)
        label = who_asks if channel == "app" or role != "couple_group" else f"{who_asks} (gruppo famiglia)"

        async def _bg():
            try:
                await loc.notify_located(target, label, me or "group")
            except Exception:  # noqa: BLE001 — in background: si logga
                log.exception("notifica di posizione a %s fallita", target)
        ctx.background.append(asyncio.create_task(_bg()))
    return text


register(ServerTool(
    "location",
    "Position of a family member, with age of data: for the writer first phone in real-time, then last GPS point (Dawarich). person: empty or 'io' = who is writing, otherwise the name (e.g. anna). "
    "Optional: at='HH:MM' (where they were at that time), day='today'|'yesterday'|YYYY-MM-DD (the day's stops).",
    {"type": "object", "properties": {
        "person": {"type": "string"},
        "at": {"type": "string"},
        "day": {"type": "string"}}},
    _location, source="dawarich",
    ability="where family members are", hint=HERE_HINT, idempotency="natural"))
