# SPDX-License-Identifier: MPL-2.0
"""The trend alerts and the reserve nudges (docs/dev/eri-finance-cashflow.md 6.5, 9.5, slice CF7): WHO is told WHAT and WHEN. Pure: no store, no clock, no network. The caller hands
it the status of each big expense (from `cf_coverage`) and of each reserve behind its plan, the memory of the last run (`alert_state`), the person's settings and the time now;
it answers with the notice to send (one digest) and the rows to keep. Idempotent: the same facts and the same memory send nothing twice.

The rules (9.5, the defaults of `plan_setting`): the first notice when a `short` item is within 180 days, a `watch` item within 90, a final notice at 30 days for any item not
covered, and at 3 days for a `short` one. A notice repeats only when the status worsens, a threshold further on is crossed, or 14 days pass with the item still not covered;
a recovered item sends ONE «back on track», and only if a notice was sent before. A reserve nudge (6.5) is the status `behind` of a reserve whose due date is within
`reserve_lead_days`, in the same pipeline. Quiet hours (default 21:00 to 08:00 local): nothing is sent, the 3-day notice included (it is still on screen as a card), and what is
due waits for the end of the window, where it goes out as ONE digest. At most `alert_daily_cap` notifications a day. A snoozed item is silent until its date. The text carries the
item and the numbers, never the account; it is an estimate and says so."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .store_alert import AlertRow

RANK = {"covered": 0, "watch": 1, "short": 2}


@dataclass(frozen=True)
class Knobs:
    short_days: int = 180
    watch_days: int = 90
    final_days: int = 30
    last_days: int = 3
    repeat_days: int = 14
    daily_cap: int = 2
    reserve_lead_days: int = 60
    quiet_from: str = "21:00"
    quiet_to: str = "08:00"
    tz: Optional[str] = None
    trend: bool = False                 # notify_trend
    reserve: bool = False               # notify_reserve


def knobs_of(s: Any) -> Knobs:
    return Knobs(short_days=s.alert_short_days, watch_days=s.alert_watch_days, final_days=s.alert_final_days, last_days=s.alert_last_days, repeat_days=s.alert_repeat_days,
                 daily_cap=s.alert_daily_cap, reserve_lead_days=s.reserve_lead_days, quiet_from=s.quiet_from, quiet_to=s.quiet_to, tz=s.tz, trend=s.notify_trend,
                 reserve=s.notify_reserve)


def _tz(name: Optional[str]):
    if not name:
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - an unknown zone reads as UTC, never as an error in the nightly pass
        return timezone.utc


def _hhmm(v: str) -> time:
    return time(int(v[:2]), int(v[3:5]))


def local(now: datetime, k: Knobs) -> datetime:
    return (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(_tz(k.tz))


def in_quiet(now: datetime, k: Knobs) -> bool:
    """True inside the quiet window (it may wrap midnight): from `quiet_from` (included) to `quiet_to` (excluded) local time. An empty window (from = to) is never quiet."""
    t, a, b = local(now, k).time(), _hhmm(k.quiet_from), _hhmm(k.quiet_to)
    if a == b:
        return False
    return a <= t < b if a < b else (t >= a or t < b)


def quiet_end(now: datetime, k: Knobs) -> Optional[datetime]:
    """When the quiet window ends (the moment the waiting notices may go), or None outside it."""
    if not in_quiet(now, k):
        return None
    ln = local(now, k)
    end = ln.replace(hour=_hhmm(k.quiet_to).hour, minute=_hhmm(k.quiet_to).minute, second=0, microsecond=0)
    if end <= ln:
        end += timedelta(days=1)
    return end.astimezone(timezone.utc)


def level(status: str, days: int, k: Knobs) -> int:
    """How far on the thresholds of 9.5 a trend item is: 4 = a `short` item within the last days, 3 = not covered within the final days, 2 = `watch` (or worse) within the
    watch days, 1 = `short` within the first days, 0 = nothing to say yet. A date that has passed is nothing to say."""
    if status == "covered" or days < 0:
        return 0
    if status == "short" and days <= k.last_days:
        return 4
    if days <= k.final_days:
        return 3
    if days <= k.watch_days:
        return 2
    if status == "short" and days <= k.short_days:
        return 1
    return 0


def _lvl(it: Mapping[str, Any], k: Knobs) -> int:
    if it["kind"] == "reserve":                                             # 6.5: `behind` and due within the lead time
        return 1 if it["status"] != "covered" and 0 <= it["days"] <= k.reserve_lead_days else 0
    return level(it["status"], it["days"], k)


def _money(c: int) -> str:
    return f"{abs(c) / 100:,.2f}"


def card(item: Mapping[str, Any], lvl: int) -> Dict[str, Any]:
    """One derived card (always shown, notified or not): the item, the status and the numbers, from code and never from a model."""
    if item["kind"] == "reserve":
        text = f"{item['label']} is due on {item['date']} (about {_money(item['high_cents'])}): {_money(item['behind_cents'])} is still to be set aside and the payday runway is short. This is an estimate."
    else:
        gap = item["margin_p50_cents"]
        verb = "may not be covered" if item["status"] == "watch" else "is not covered"
        text = (f"{item['label']} on {item['date']} (up to {_money(item['high_cents'])}) {verb}: projected cash before it is {_money(item['cash_p50_cents'])} "
                f"({'short by ' + _money(gap) if gap < 0 else 'a margin of ' + _money(gap)}). This is an estimate from your usual spending trend.")
    return {"ref": item["ref"], "kind": item["kind"], "label": item["label"], "date": item["date"], "days": item["days"], "status": item["status"], "level": lvl, "text": text}


def notice_body(due: int, back: int) -> str:
    """The text of the pushed digest: counts and words only, never an amount or a label (it reaches a lock screen and a notification relay). The figures stay in the year view."""
    parts: List[str] = []
    if due:
        parts.append(f"{due} planned expense{'s' if due != 1 else ''} may need attention.")
    if back:
        parts.append(f"{back} {'are' if back != 1 else 'is'} back on track.")
    parts.append("Details are in your year view.")
    return " ".join(parts)


def cards(items: Sequence[Mapping[str, Any]], k: Knobs) -> List[Dict[str, Any]]:
    out = [card(it, lv) for it in items for lv in (_lvl(it, k),) if lv]
    out.sort(key=lambda c: (-RANK.get(c["status"], 0), c["days"], c["ref"]))
    return out


def decide(items: Sequence[Mapping[str, Any]], states: Iterable[AlertRow], k: Knobs, now: datetime, today: date) -> Dict[str, Any]:
    """`items`: `{ref, kind: trend|reserve, label, date, days, status: covered|watch|short, margin_p50_cents, cash_p50_cents, high_cents, behind_cents}`.
    Returns `{cards, due, back, send, deferred, updates}`: `cards` the derived cards (always); `due` the notices the rules call for now; `send` the one digest to deliver
    (None when nothing is due, the person has the alerts off, it is quiet, the cap is reached or everything is snoozed); `deferred` why a due digest waits; `updates` the
    rows to keep IF the digest is delivered (the caller stores them only on a delivered notice)."""
    st = {r.item_ref: r for r in states}
    due: List[Dict[str, Any]] = []
    back: List[Dict[str, Any]] = []
    for it in items:
        row = st.get(it["ref"])
        on = k.reserve if it["kind"] == "reserve" else k.trend
        if not on or (row and row.snoozed_until and row.snoozed_until >= today):
            continue
        lvl = _lvl(it, k)
        was = row.last_status if row and row.last_sent_at else "covered"
        if lvl == 0:
            if it["status"] == "covered" and was != "covered":
                back.append(it)                                         # recovered after a notice: ONE «back on track»
            continue
        worse = RANK[it["status"]] > RANK[was]
        further = row is not None and row.last_threshold is not None and lvl > row.last_threshold
        stale = row is not None and row.last_sent_at is not None and (now - row.last_sent_at) >= timedelta(days=k.repeat_days)
        if was == "covered" or worse or further or stale:
            due.append({**it, "level": lvl})
    due.sort(key=lambda d: (-RANK[d["status"]], d["days"], d["ref"]))
    out: Dict[str, Any] = {"cards": cards(items, k), "due": [d["ref"] for d in due], "back": [b["ref"] for b in back], "send": None, "deferred": None, "updates": []}
    if not due and not back:
        return out
    q = quiet_end(now, k)
    if q is not None:
        out["deferred"] = {"reason": "quiet_hours", "until": q.isoformat()}
        return out
    ln = local(now, k)
    sent_today = {r.last_sent_at for r in st.values() if r.last_sent_at and local(r.last_sent_at, k).date() == ln.date()}
    if len(sent_today) >= k.daily_cap:
        out["deferred"] = {"reason": "daily_cap", "until": (ln.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(timezone.utc).isoformat()}
        return out
    out["send"] = {"title": "Cash flow: heads up" if due else "Cash flow: back on track", "body": notice_body(len(due), len(back)), "refs": [d["ref"] for d in due] + [b["ref"] for b in back]}
    ups: List[AlertRow] = []
    for d in due:
        ups.append(replace(st.get(d["ref"]) or AlertRow(d["ref"]), last_status=d["status"], last_sent_at=now, last_margin_cents=d.get("margin_p50_cents"), last_threshold=d["level"]))
    for b in back:
        ups.append(replace(st.get(b["ref"]) or AlertRow(b["ref"]), last_status="covered", last_sent_at=now, last_margin_cents=b.get("margin_p50_cents"), last_threshold=None))
    out["updates"] = ups
    return out


def snooze_row(row: Optional[AlertRow], ref: str, until: Optional[date]) -> AlertRow:
    """The row after a snooze (a date) or after clearing it (None): the notice memory is kept."""
    return replace(row or AlertRow(ref), snoozed_until=until)


async def deliver(store, person: str, items: Sequence[Mapping[str, Any]], k: Knobs, now: datetime, today: date, notifier) -> Dict[str, Any]:
    """One pass for ONE person: decide, send the digest through `notifier(person, title, body) -> bool` (brain-assist's `notify()`), and keep the rows ONLY when it was delivered, so
    an undelivered digest is tried again at the next pass and a delivered one is never repeated. Returns what happened, with no text of the notice."""
    out = decide(items, await store.states(person), k, now, today)
    res: Dict[str, Any] = {"enabled": k.trend or k.reserve, "delivered": False, "items": len(out["due"]), "back_on_track": len(out["back"]), "deferred": out["deferred"], "cards": len(out["cards"])}
    if out["send"] is None:
        return res
    ok = bool(await notifier(person, out["send"]["title"], out["send"]["body"]))
    res["delivered"] = ok
    if ok:
        for row in out["updates"]:
            await store.put(person, row)
    return res
