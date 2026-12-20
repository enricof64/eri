# SPDX-License-Identifier: MPL-2.0
"""What the owner does: profile, hours, booking types, invites, holds, decisions. One implementation, two front doors
(`routes.py` for the web UI and the apps, `tools/booking.py` for the agent), so «what is valid» and «what is allowed» cannot
drift between them. Every function takes the OWNER explicitly (a person id) and touches only that owner's rows.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .. import mailboxes
from ..agenda import availability as av
from ..config import settings as app_settings
from ..errors import ApiError
from . import busy, rules, service, settings, store

UTC = timezone.utc
MAX_TYPES, MAX_SCHEDULES, MAX_OVERRIDES, MAX_INVITES = 20, 10, 400, 200
DEFAULT_WEEKLY = {d: [("09:00", "17:00")] for d in rules.DAYS[:5]}


def _row(r: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    return dict(r) if r is not None else None


# ── profile ─────────────────────────────────────────────────────────────────

def profile_view(owner: str) -> Optional[Dict[str, Any]]:
    p = service.profile_of(owner)
    if p is None:
        return None
    d = dict(p)
    d["enabled"] = bool(d["enabled"])
    d["url"] = f"{settings.public_base_url()}/b/{p['handle']}" if settings.public_base_url() else ""
    return d


async def _check_write_calendar(owner: str, cal_owner: str, cal_name: str) -> None:
    try:
        cals = await busy.calendars(owner)
    except busy.Unavailable:
        raise ApiError(503, "booking.unavailable", "the calendars cannot be read right now") from None
    hit = next((c for c in cals if c["name"] == cal_name and (not cal_owner or str(c.get("owner") or "").lower() == cal_owner)), None)
    if hit is None:
        raise rules.bad("write_calendar", "no such calendar")
    if hit.get("writable") is False:
        raise rules.bad("write_calendar", "that calendar is read-only")


async def put_profile(owner: str, data: Dict[str, Any]) -> Dict[str, Any]:
    cur = service.profile_of(owner)
    handle = rules.handle(data["handle"]) if data.get("handle") else (cur["handle"] if cur else None)
    if handle is None:
        raise rules.bad("handle", "required")
    taken = store.one("SELECT owner FROM profile WHERE handle=? AND owner<>?", (handle, owner))
    if taken is not None:
        raise ApiError(409, "booking.handle_taken", "that handle is taken")
    wc = data.get("write_calendar") if "write_calendar" in data else None
    cal_owner = cur["write_cal_owner"] if cur else ""
    cal_name = cur["write_cal_name"] if cur else ""
    if isinstance(wc, dict):
        cal_owner = rules.text(wc.get("owner"), "write_calendar", 64).lower()
        cal_name = rules.text(wc.get("name"), "write_calendar", 120)
    enabled = bool(data["enabled"]) if "enabled" in data else bool(cur["enabled"]) if cur else False
    if enabled:
        if not cal_name:
            raise rules.bad("write_calendar", "required before the page can be enabled")
        await _check_write_calendar(owner, cal_owner, cal_name)
    display = rules.text(data.get("display_name", cur["display_name"] if cur else ""), "display_name", 80)
    pii = data.get("pii_days", cur["pii_days"] if cur else None)
    pii = None if pii in (None, "") else rules.integer(pii, "pii_days", 0, 3650)
    mp = data.get("max_pending", cur["max_pending"] if cur else None)
    mp = None if mp in (None, "") else rules.integer(mp, "max_pending", 1, 200)
    with store.tx() as c:
        if cur is None:
            c.execute("INSERT INTO profile(owner, handle, display_name, enabled, write_cal_owner, write_cal_name, pii_days, max_pending, created)"
                      " VALUES(?,?,?,?,?,?,?,?,?)", (owner, handle, display, int(enabled), cal_owner, cal_name, pii, mp, store.now()))
        else:
            c.execute("UPDATE profile SET handle=?, display_name=?, enabled=?, write_cal_owner=?, write_cal_name=?, pii_days=?, max_pending=? "
                      "WHERE owner=?", (handle, display, int(enabled), cal_owner, cal_name, pii, mp, owner))
    store.audit(owner, "", "profile_saved")
    return profile_view(owner) or {}


# ── schedules ───────────────────────────────────────────────────────────────

def schedule_view(r: sqlite3.Row) -> Dict[str, Any]:
    ov = [{"day": o["day"], "kind": o["kind"], "windows": store.loads(o["windows"], [])}
          for o in store.rows("SELECT day, kind, windows FROM schedule_override WHERE schedule_id=? ORDER BY day", (r["id"],))]
    return {"id": r["id"], "name": r["name"], "tz": r["tz"], "weekly": store.loads(r["weekly"], {}), "overrides": ov}


def list_schedules(owner: str) -> List[Dict[str, Any]]:
    return [schedule_view(r) for r in store.rows("SELECT * FROM schedule WHERE owner=? ORDER BY created", (owner,))]


def put_schedule(owner: str, schedule_id: Optional[str], data: Dict[str, Any]) -> Dict[str, Any]:
    cur = service.schedule_of(owner, schedule_id) if schedule_id else None
    if schedule_id and cur is None:
        raise service.NOT_FOUND()
    name = rules.text(data.get("name", cur["name"] if cur else "Working hours"), "name", 60, required=True)
    zone = rules.tz(data.get("tz", cur["tz"] if cur else app_settings().timezone))
    weekly = rules.weekly(data["weekly"]) if "weekly" in data else (store.loads(cur["weekly"], {}) if cur else
                                                                    {k: list(v) for k, v in DEFAULT_WEEKLY.items()})
    if cur is None:
        if store.one("SELECT COUNT(*) AS n FROM schedule WHERE owner=?", (owner,))["n"] >= MAX_SCHEDULES:
            raise ApiError(409, "booking.limit", f"at most {MAX_SCHEDULES} schedules")
        schedule_id = store.new_id("sc_")
        store.run("INSERT INTO schedule(id, owner, name, tz, weekly, created) VALUES(?,?,?,?,?,?)",
                  (schedule_id, owner, name, zone, store.json_dumps(weekly), store.now()))
    else:
        store.run("UPDATE schedule SET name=?, tz=?, weekly=? WHERE id=? AND owner=?", (name, zone, store.json_dumps(weekly), schedule_id, owner))
    return schedule_view(service.schedule_of(owner, schedule_id))


def delete_schedule(owner: str, schedule_id: str) -> None:
    if service.schedule_of(owner, schedule_id) is None:
        raise service.NOT_FOUND()
    if store.one("SELECT 1 FROM event_type WHERE owner=? AND schedule_id=?", (owner, schedule_id)):
        raise ApiError(409, "booking.in_use", "a booking type still uses this schedule")
    store.run("DELETE FROM schedule_override WHERE schedule_id=? AND owner=?", (schedule_id, owner))
    store.run("DELETE FROM schedule WHERE id=? AND owner=?", (schedule_id, owner))


def put_override(owner: str, schedule_id: str, day: Any, kind: str, wins: Any) -> Dict[str, Any]:
    if service.schedule_of(owner, schedule_id) is None:
        raise service.NOT_FOUND()
    d = rules.day(day)
    if kind not in ("replace", "extra"):
        raise rules.bad("kind", "replace or extra")
    w = rules.windows(wins, "windows")
    if kind == "extra" and not w:
        raise rules.bad("windows", "an extra window needs at least one window")
    if store.one("SELECT COUNT(*) AS n FROM schedule_override WHERE owner=?", (owner,))["n"] >= MAX_OVERRIDES:
        raise ApiError(409, "booking.limit", f"at most {MAX_OVERRIDES} date overrides")
    store.run("INSERT INTO schedule_override(owner, schedule_id, day, kind, windows) VALUES(?,?,?,?,?) "
              "ON CONFLICT(schedule_id, day, kind) DO UPDATE SET windows=excluded.windows",
              (owner, schedule_id, d.isoformat(), kind, store.json_dumps(w)))
    return schedule_view(service.schedule_of(owner, schedule_id))


def delete_override(owner: str, schedule_id: str, day: Any, kind: str) -> Dict[str, Any]:
    if service.schedule_of(owner, schedule_id) is None:
        raise service.NOT_FOUND()
    store.run("DELETE FROM schedule_override WHERE owner=? AND schedule_id=? AND day=? AND kind=?",
              (owner, schedule_id, rules.day(day).isoformat(), kind))
    return schedule_view(service.schedule_of(owner, schedule_id))


# ── booking types ───────────────────────────────────────────────────────────

def type_view(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    d["active"] = bool(d["active"])
    d["include_shared"] = bool(d["include_shared"])
    d["questions"] = store.loads(d["questions"], [])
    d["busy_calendars"] = store.loads(d.pop("busy_json"), None)
    d["write_calendar"] = ({"owner": d["write_cal_owner"], "name": d["write_cal_name"]} if d["write_cal_name"] else None)
    d["email_enabled"] = bool(d["sender_account"])
    p = service.profile_of(r["owner"])
    d["url"] = f"{settings.public_base_url()}/b/{p['handle']}/{r['slug']}" if p is not None and settings.public_base_url() else ""
    return d


def list_types(owner: str) -> List[Dict[str, Any]]:
    return [type_view(r) for r in store.rows("SELECT * FROM event_type WHERE owner=? ORDER BY created", (owner,))]


def _slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30]
    return s if len(s) >= 3 and s not in rules.RESERVED else f"meet-{secrets.token_hex(3)}"


async def _check_sender(owner: str, account: str) -> str:
    """A mailbox the owner already linked, able to send (not a read-only Gmail connection), and theirs."""
    account = (account or "").strip()
    if not account:
        return ""
    boxes = await mailboxes.for_user(owner, twins=True)
    if not any(a.name == account and a.source != "google" and (not a.owner or a.owner.strip().lower() == owner) for a in boxes):
        raise rules.bad("sender_account", "not one of your linked mailboxes that can send")
    return account


async def _type_fields(owner: str, data: Dict[str, Any], cur: Optional[sqlite3.Row]) -> Dict[str, Any]:
    g = lambda k, d=None: data[k] if k in data else (cur[k] if cur is not None and k in cur.keys() else d)     # noqa: E731
    title = rules.text(g("title"), "title", 80, required=True)
    visibility = g("visibility", "public")
    if visibility not in ("public", "secret"):
        raise rules.bad("visibility", "public or secret")
    mode = g("confirm_mode", "manual")
    if mode not in ("auto", "manual"):
        raise rules.bad("confirm_mode", "auto or manual")
    tm = g("title_mode", "named")
    if tm not in ("named", "generic"):
        raise rules.bad("title_mode", "named or generic")
    if cur is None or "slug" in data:
        raw = data.get("slug")
        sl = rules.slug(raw) if raw else (secrets.token_hex(8) if visibility == "secret" else _slugify(title))
    else:
        sl = cur["slug"]
    sched = g("schedule_id")
    if sched:
        if service.schedule_of(owner, sched) is None:
            raise rules.bad("schedule_id", "no such schedule")
    else:
        existing = store.one("SELECT id FROM schedule WHERE owner=? ORDER BY created LIMIT 1", (owner,))
        sched = existing["id"] if existing else put_schedule(owner, None, {})["id"]
    out = {
        "title": title, "slug": sl, "description": rules.text(g("description", ""), "description", 1000, multiline=True),
        "duration_min": rules.integer(g("duration_min"), "duration_min", 5, 480, 30),
        "schedule_id": sched, "visibility": visibility, "active": 1 if g("active", True) else 0,
        "buffer_before": rules.integer(g("buffer_before"), "buffer_before", 0, 240, 0),
        "buffer_after": rules.integer(g("buffer_after"), "buffer_after", 0, 240, 0),
        "min_notice_min": rules.integer(g("min_notice_min"), "min_notice_min", 0, 60 * 24 * 60, 240),
        "horizon_days": rules.integer(g("horizon_days"), "horizon_days", 1, 180, 30),
        "step_min": rules.integer(g("step_min"), "step_min", 5, 480, 30),
        "max_per_day": (None if g("max_per_day") in (None, "", 0) else rules.integer(g("max_per_day"), "max_per_day", 1, 50)),
        "confirm_mode": mode, "location_text": rules.text(g("location_text", ""), "location_text", 200),
        "questions": store.json_dumps(rules.questions(data["questions"] if "questions" in data
                                                      else (store.loads(cur["questions"], []) if cur is not None else []))),
        "include_shared": 1 if g("include_shared", False) else 0, "title_mode": tm,
    }
    if "busy_calendars" in data:
        bc = rules.calendars(data["busy_calendars"], "busy_calendars")
        out["busy_json"] = None if bc is None else store.json_dumps(bc)
    elif cur is None:
        out["busy_json"] = None
    if "write_calendar" in data:
        wc = data["write_calendar"]
        if wc:
            co, cn = rules.text(wc.get("owner"), "write_calendar", 64).lower(), rules.text(wc.get("name"), "write_calendar", 120, required=True)
            await _check_write_calendar(owner, co, cn)
            out["write_cal_owner"], out["write_cal_name"] = co, cn
        else:
            out["write_cal_owner"], out["write_cal_name"] = "", ""
    if "sender_account" in data:
        out["sender_account"] = await _check_sender(owner, data.get("sender_account") or "")
    if out["duration_min"] > 480:
        raise rules.bad("duration_min", "at most 480")
    return out


async def create_type(owner: str, data: Dict[str, Any]) -> Dict[str, Any]:
    if store.one("SELECT COUNT(*) AS n FROM event_type WHERE owner=?", (owner,))["n"] >= MAX_TYPES:
        raise ApiError(409, "booking.limit", f"at most {MAX_TYPES} booking types")
    f = await _type_fields(owner, data, None)
    tid = store.new_id("ty_")
    cols = {"id": tid, "owner": owner, "created": store.now(), **f}
    try:
        store.run(f"INSERT INTO event_type({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", list(cols.values()))
    except sqlite3.IntegrityError:
        raise ApiError(409, "booking.slug_taken", "you already have a type with that slug") from None
    store.audit(owner, "", "type_created")
    return type_view(service.type_of(owner, tid))


async def update_type(owner: str, type_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    cur = service.type_of(owner, type_id)
    if cur is None:
        raise service.NOT_FOUND()
    f = await _type_fields(owner, data, cur)
    sets = ", ".join(f"{k}=?" for k in f)
    try:
        store.run(f"UPDATE event_type SET {sets} WHERE id=? AND owner=?", [*f.values(), type_id, owner])
    except sqlite3.IntegrityError:
        raise ApiError(409, "booking.slug_taken", "you already have a type with that slug") from None
    store.audit(owner, "", "type_updated")
    return type_view(service.type_of(owner, type_id))


def delete_type(owner: str, type_id: str) -> None:
    """Deactivate if it has bookings (their history stays), delete otherwise."""
    if service.type_of(owner, type_id) is None:
        raise service.NOT_FOUND()
    if store.one("SELECT 1 FROM booking WHERE owner=? AND event_type_id=?", (owner, type_id)):
        store.run("UPDATE event_type SET active=0 WHERE id=? AND owner=?", (type_id, owner))
    else:
        store.run("DELETE FROM invite WHERE owner=? AND event_type_id=?", (owner, type_id))
        store.run("DELETE FROM event_type WHERE id=? AND owner=?", (type_id, owner))
    store.audit(owner, "", "type_deleted")


# ── invites ─────────────────────────────────────────────────────────────────

def create_invite(owner: str, type_id: str, label: str = "", days_valid: int = 7, max_uses: int = 1) -> Dict[str, Any]:
    et = service.type_of(owner, type_id)
    if et is None:
        raise service.NOT_FOUND()
    if store.one("SELECT COUNT(*) AS n FROM invite WHERE owner=? AND event_type_id=?", (owner, type_id))["n"] >= MAX_INVITES:
        raise ApiError(409, "booking.limit", f"at most {MAX_INVITES} invites per type")
    token = store.new_token()
    iid = store.new_id("iv_")
    exp = store.now() + rules.integer(days_valid, "days_valid", 1, 365, 7) * 86400
    store.run("INSERT INTO invite(id, owner, event_type_id, token_hash, label, expires_utc, max_uses, uses, created) VALUES(?,?,?,?,?,?,?,0,?)",
              (iid, owner, type_id, store.hash_token(token), rules.text(label, "label", 80), exp,
               rules.integer(max_uses, "max_uses", 1, 100, 1), store.now()))
    base = settings.public_base_url()
    store.audit(owner, "", "invite_created")
    return {"id": iid, "type_id": type_id, "token": token, "expires_utc": exp, "url": f"{base}/b/i/{token}" if base else f"/b/i/{token}"}


def list_invites(owner: str) -> List[Dict[str, Any]]:
    return [{"id": r["id"], "type_id": r["event_type_id"], "label": r["label"], "expires_utc": r["expires_utc"],
             "max_uses": r["max_uses"], "uses": r["uses"]} for r in store.rows("SELECT * FROM invite WHERE owner=? ORDER BY created DESC", (owner,))]


def delete_invite(owner: str, invite_id: str) -> None:
    if not store.run("DELETE FROM invite WHERE owner=? AND id=?", (owner, invite_id)):
        raise service.NOT_FOUND()


# ── bookings, holds ─────────────────────────────────────────────────────────

def booking_view(b: sqlite3.Row, et: Optional[sqlite3.Row] = None) -> Dict[str, Any]:
    et = et or service.type_of(b["owner"], b["event_type_id"])
    return {"id": b["id"], "type_id": b["event_type_id"], "type": et["title"] if et is not None else "", "status": b["status"],
            "start_utc": b["start_utc"], "end_utc": b["end_utc"], "visitor_name": b["visitor_name"], "visitor_email": b["visitor_email"],
            "visitor_note": b["visitor_note"], "answers": store.loads(b["answers"], {}), "visitor_tz": b["visitor_tz"],
            "created": b["created"], "decided": b["decided"], "cancel_reason": b["cancel_reason"]}


def list_bookings(owner: str, status: str = "", from_utc: Optional[int] = None, limit: int = 100) -> List[Dict[str, Any]]:
    q, args = "SELECT * FROM booking WHERE owner=?", [owner]
    if status:
        if status not in ("pending", "confirmed", "declined", "cancelled", "failed", "expired", "confirming", "upcoming"):
            raise rules.bad("status", "unknown status")
        if status == "upcoming":
            q += " AND status IN ('pending','confirmed') AND end_utc >= ?"
            args.append(store.now())
        else:
            q += " AND status=?"
            args.append(status)
    if from_utc is not None:
        q += " AND start_utc >= ?"
        args.append(int(from_utc))
    q += " ORDER BY start_utc LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    return [booking_view(b) for b in store.rows(q, args)]


def add_hold(owner: str, start: datetime, end: datetime, note: str = "") -> Dict[str, Any]:
    if start.tzinfo is None or end.tzinfo is None or end <= start or end - start > timedelta(days=31):
        raise rules.bad("hold", "start and end with a zone, end after start, at most 31 days")
    hid = store.new_id("hd_")
    store.run("INSERT INTO hold(id, owner, start_utc, end_utc, note, created) VALUES(?,?,?,?,?,?)",
              (hid, owner, int(start.timestamp()), int(end.timestamp()), rules.text(note, "note", 80), store.now()))
    return {"id": hid, "start_utc": int(start.timestamp()), "end_utc": int(end.timestamp())}


def list_holds(owner: str) -> List[Dict[str, Any]]:
    return [dict(r) for r in store.rows("SELECT id, start_utc, end_utc, note FROM hold WHERE owner=? AND end_utc >= ? ORDER BY start_utc",
                                        (owner, store.now()))]


def delete_hold(owner: str, hold_id: str) -> None:
    if not store.run("DELETE FROM hold WHERE owner=? AND id=?", (owner, hold_id)):
        raise service.NOT_FOUND()


async def forget_email(owner: str, email: str) -> int:
    """The owner erases every booking of one visitor address (a GDPR request): cancelled if live, then purged."""
    mail = rules.email(email)
    n = 0
    for b in store.rows("SELECT * FROM booking WHERE owner=? AND lower(visitor_email)=?", (owner, mail.lower())):
        if b["status"] in ("pending", "confirmed"):
            await service.cancel(owner, b["id"], "", by="owner")
            b = store.one("SELECT * FROM booking WHERE id=?", (b["id"],))
        await service.purge_booking(b)
        n += 1
    return n


# ── what the UI offers to pick from ─────────────────────────────────────────

async def options(owner: str) -> Dict[str, Any]:
    try:
        cals = await busy.calendars(owner)
    except busy.Unavailable:
        cals = []
    ticked = busy.default_set(cals, owner, False)
    out_cals = [{"owner": str(c.get("owner") or "").lower(), "name": c["name"], "writable": c.get("writable"),
                 "read_only_reason": c.get("read_only_reason") or "",
                 "default_busy": (str(c.get("owner") or "").lower(), c["name"]) in ticked} for c in cals]
    boxes = [{"name": a.name, "email": a.email, "label": a.label or a.email}
             for a in await mailboxes.for_user(owner, twins=True) if a.source != "google" and a.email and (not a.owner or a.owner.strip().lower() == owner)]
    return {"calendars": out_cals, "mailboxes": boxes, "public_base_url": settings.public_base_url(),
            "pow": settings.pow_enabled(), "mail_enabled": settings.mail_enabled(), "timezone": app_settings().timezone,
            "pii_days": settings.pii_days()}
