# SPDX-License-Identifier: MPL-2.0
"""Check-ins: a scheduled question to ONE person, re-asked until answered.

Generic primitive (first user: ERI Health's therapy reminders, «Hai preso
l'Amoxicillina delle 20:00?»). A check-in belongs to a SERIES (a therapy, a
habit…) and to its OWNER, and is:

    scheduled ──due──▶ waiting ──«sì»──────────▶ answered (yes | no)
        │                │  └─no answer, nudges─▶ … ─▶ missed («non confermata»)
        │                └─«rimanda»──▶ snoozed ──snooze_s──▶ waiting
        └─ cancelled / paused (series) · blocked (no own channel at send time)

Nudges: `nudges` = offsets in seconds AFTER the due time at which the
question is asked again (default 15 and 30 minutes); after the last one the
check-in waits `final_wait_s` and becomes `missed`. «Rimanda» moves the base
time `snooze_s` ahead (at most `max_snoozes` times) and starts the nudges again.

WHO RECEIVES IT — the hard rule (owner decision 2026-10-13): ONLY the owner,
on the owner's OWN channel, and a wrong recipient must be impossible, not
just unlikely:
- there is NO recipient anywhere in the API: not a parameter of the tools,
  not a column of the store. A check-in stores `owner` (a Second Brain user
  id) and nothing else about where it goes;
- the route is resolved AT EVERY SEND (`own_route`) from the operator's
  channel identity map only: the single WhatsApp identity whose `user_id` is
  the owner (role owner/partner, a personal `@s.whatsapp.net` JID, not shared
  with any other identity, not a group, not blocklisted), or the owner's own
  app push registrations. Groups, the couple group, the shared/family
  account, agents, the secretary and anything ambiguous are refused;
- if the map changed and the owner has no valid own channel any more, the
  check-in is NOT sent: it becomes `blocked` and the refusal is logged;
- every send attempt is written to `checkin_sends` (owner, channel, MASKED
  recipient, time, mode, outcome) and to the log, for audit.

`CHECKINS_MODE=dry_run` (default) resolves the route and records what WOULD
be sent (masked recipient) without sending; `live` sends. `GET
/v1/checkins/preview` shows the caller the route their check-ins would take.

Replies: a WhatsApp DM from the owner's own number answering «sì / fatto /
presa», «rimanda» or «no» to a recent question is consumed here
(`inbound_reply`, called by the WhatsApp channel before the model); the app
answers with `POST /v1/checkins/{id}/answer`. Both check the owner.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import apns, brain, notify, push, workers
from .server_texts import t
from .auth import Principal, require_principal
from .errors import ApiError
from . import instance as _inst

log = logging.getLogger("brain-assist.checkins")

OPEN = ("scheduled", "waiting", "snoozed")
FINAL = ("answered", "missed", "cancelled", "blocked")
DEFAULT_NUDGES = (900, 1800)
USER_RX = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


def _cfg() -> Dict[str, Any]:
    e = os.environ

    def num(k: str, d: float) -> float:
        try:
            return float(e.get(k, d))
        except ValueError:
            return d
    return {"mode": "live" if (_inst.getenv("CHECKINS_MODE") or "dry_run").strip().lower() == "live" else "dry_run",
            "tick": max(1.0, num("CHECKINS_TICK_S", 20)),
            "late_grace": num("CHECKINS_LATE_GRACE_S", 3 * 3600),
            "reply_window": num("CHECKINS_REPLY_WINDOW_S", 4 * 3600),
            "final_wait": num("CHECKINS_FINAL_WAIT_S", 900),
            "snooze": num("CHECKINS_SNOOZE_S", 900),
            "max_snoozes": int(num("CHECKINS_MAX_SNOOZES", 3))}


# ── store ────────────────────────────────────────────────────────────────────

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS checkin_series (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
  meta TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'active', channel TEXT NOT NULL DEFAULT 'auto',
  created REAL NOT NULL, updated REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS checkins (
  id TEXT PRIMARY KEY, series_id TEXT NOT NULL, owner TEXT NOT NULL, due_at REAL NOT NULL, base_at REAL NOT NULL,
  text TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at REAL,
  nudges TEXT NOT NULL DEFAULT '[]', snoozes INTEGER NOT NULL DEFAULT 0, last_channel TEXT,
  sent_at REAL, answered_at REAL, answer TEXT, note TEXT, created REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS checkins_due ON checkins (status, next_at)",
    "CREATE INDEX IF NOT EXISTS checkins_owner ON checkins (owner, series_id, due_at)",
    """CREATE TABLE IF NOT EXISTS checkin_sends (
  id INTEGER PRIMARY KEY AUTOINCREMENT, checkin_id TEXT NOT NULL, owner TEXT NOT NULL, channel TEXT,
  recipient TEXT, at REAL NOT NULL, mode TEXT NOT NULL, ok INTEGER NOT NULL, error TEXT)""",
]
_LOCK = threading.Lock()


def path() -> str:
    return os.getenv("CHECKINS_STORE", "/data/checkins.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    for ddl in _SCHEMA:
        c.execute(ddl)
    return c


def _rows(sql: str, args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _db()
        try:
            cur = c.execute(sql, tuple(args))
            out = [dict(r) for r in cur.fetchall()]
            if sql.lstrip().upper().startswith(("UPDATE", "DELETE", "INSERT")):
                return [{"rowcount": cur.rowcount}]
            return out
        finally:
            c.close()


def _decode(r: Dict[str, Any]) -> Dict[str, Any]:
    for k in ("meta", "nudges"):
        if k in r and isinstance(r[k], str):
            try:
                r[k] = json.loads(r[k])
            except ValueError:
                r[k] = {} if k == "meta" else []
    return r


def create_series(owner: str, kind: str, title: str, items: List[Dict[str, Any]],
                  meta: Optional[Dict[str, Any]] = None, channel: str = "auto",
                  nudges: Iterable[int] = DEFAULT_NUDGES) -> Dict[str, Any]:
    """A series and its check-ins (`items`: [{due_at, text}]). The owner is
    the ONLY person who will ever be asked; nothing else is stored."""
    if not USER_RX.match(owner or ""):
        raise ApiError(400, "checkins.owner", "invalid owner")
    if channel not in ("auto", "whatsapp", "push"):
        raise ApiError(400, "checkins.channel", "channel: auto | whatsapp | push")
    nd = sorted({int(x) for x in nudges if 60 <= int(x) <= 4 * 3600})[:5]
    sid, now = uuid.uuid4().hex[:12], time.time()
    _rows("INSERT INTO checkin_series (id, owner, kind, title, meta, status, channel, created, updated) "
          "VALUES (?,?,?,?,?,'active',?,?,?)",
          (sid, owner, kind[:32], title[:200], json.dumps(meta or {}, ensure_ascii=False), channel, now, now))
    for it in items:
        due = float(it["due_at"])
        _rows("INSERT INTO checkins (id, series_id, owner, due_at, base_at, text, status, attempts, next_at, "
              "nudges, created) VALUES (?,?,?,?,?,?,'scheduled',0,?,?,?)",
              (uuid.uuid4().hex[:12], sid, owner, due, due, str(it["text"])[:300], due, json.dumps(nd), now))
    return get_series(owner, sid)  # type: ignore[return-value]


def get_series(owner: str, sid: str) -> Optional[Dict[str, Any]]:
    r = _rows("SELECT * FROM checkin_series WHERE id=? AND owner=?", (sid, owner))
    return _decode(r[0]) if r else None


def list_series(owner: str, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    if kind:
        rows = _rows("SELECT * FROM checkin_series WHERE owner=? AND kind=? ORDER BY created DESC", (owner, kind))
    else:
        rows = _rows("SELECT * FROM checkin_series WHERE owner=? ORDER BY created DESC", (owner,))
    return [_decode(r) for r in rows]


def update_series_meta(owner: str, sid: str, meta: Dict[str, Any]) -> None:
    _rows("UPDATE checkin_series SET meta=?, updated=? WHERE id=? AND owner=?",
          (json.dumps(meta, ensure_ascii=False), time.time(), sid, owner))


def items_of(owner: str, sid: str) -> List[Dict[str, Any]]:
    return [_decode(r) for r in _rows("SELECT * FROM checkins WHERE owner=? AND series_id=? ORDER BY due_at",
                                      (owner, sid))]


def get(owner: str, cid: str) -> Optional[Dict[str, Any]]:
    r = _rows("SELECT * FROM checkins WHERE id=? AND owner=?", (cid, owner))
    return _decode(r[0]) if r else None


def sends(owner: str, limit: int = 50) -> List[Dict[str, Any]]:
    return _rows("SELECT * FROM checkin_sends WHERE owner=? ORDER BY id DESC LIMIT ?", (owner, limit))


def set_series_status(owner: str, sid: str, status: str, now: Optional[float] = None) -> int:
    """cancelled | paused | active. Future check-ins follow; answered/missed stay."""
    now = time.time() if now is None else now
    s = get_series(owner, sid)
    if s is None:
        return 0
    _rows("UPDATE checkin_series SET status=?, updated=? WHERE id=? AND owner=?", (status, now, sid, owner))
    if status == "cancelled":
        r = _rows("UPDATE checkins SET status='cancelled', next_at=NULL WHERE series_id=? AND owner=? AND status IN "
                  "('scheduled','waiting','snoozed')", (sid, owner))
    elif status == "paused":
        r = _rows("UPDATE checkins SET status='paused', next_at=NULL WHERE series_id=? AND owner=? AND status IN "
                  "('scheduled','waiting','snoozed')", (sid, owner))
    else:   # resume: only what is still ahead
        r = _rows("UPDATE checkins SET status='scheduled', attempts=0, base_at=due_at, next_at=due_at "
                  "WHERE series_id=? AND owner=? AND status='paused' AND due_at > ?", (sid, owner, now))
        _rows("UPDATE checkins SET status='cancelled' WHERE series_id=? AND owner=? AND status='paused'",
              (sid, owner))
    return r[0]["rowcount"] if r else 0


# ── the recipient: the owner's own channel, resolved at every send ──────────

@dataclass
class Route:
    channel: str            # whatsapp | push
    target: str             # JID or user id (never stored with the check-in)
    masked: str


class Refused(Exception):
    pass


def mask_jid(jid: str) -> str:
    digits = re.sub(r"\D", "", jid.split("@", 1)[0])
    if len(digits) < 6:
        return "•••"
    return "+" + digits[:2] + "•" * (len(digits) - 4) + digits[-2:]


def _shared_scope() -> str:
    return (os.getenv("BRAIN_SHARED_SCOPE") or "family").strip().lower()


async def _check_person(owner: str) -> None:
    if not USER_RX.match(owner or "") or owner in (_shared_scope(), "secretary"):
        raise Refused(t("ci_not_person"))
    reg = await brain.registry()
    users = reg.get("users") or {}
    if not users:
        raise Refused(t("ci_registry_down"))
    kind = (users.get(owner) or {}).get("kind")
    if kind != "human":
        raise Refused(t("ci_not_human", owner=owner, kind=kind))


def _whatsapp_route(owner: str) -> Route:
    from .channels import identity, whatsapp
    ch = whatsapp.CHANNEL
    if ch is None:
        raise Refused(t("ci_wa_off"))
    w = ch.conf.whatsapp
    mine = [i for i in w.identities if i.user_id == owner]
    if len(mine) != 1:
        raise Refused(t("ci_no_identity" if not mine else "ci_many_identities"))
    me = mine[0]
    if me.role not in ("owner", "partner"):
        raise Refused(t("ci_role", role=me.role))
    phones = sorted({identity.norm_id(x) for x in me.ids if identity.norm_id(x).endswith("@s.whatsapp.net")})
    if len(phones) != 1:
        raise Refused(t("ci_one_number"))
    jid = phones[0]
    others = [i for i in w.identities if i is not me]
    if any(jid in [identity.norm_id(x) for x in i.ids] for i in others):
        raise Refused(t("ci_shared_number"))
    if jid in {g.jid for g in w.groups} or jid in set(w.secretary.blocklist):
        raise Refused(t("ci_blocked"))
    return Route("whatsapp", jid, mask_jid(jid))


async def _push_route(owner: str) -> Route:
    st = push.store()
    async with st.lock:
        regs = [r for r in st.load() if r.get("user_id") == owner]
    ios = apns.device_count(owner)          # iPhone apps (APNs, SPEC §460): 0 while the server has no Apple key
    if not regs and not ios:
        raise Refused("nessuna app registrata per le notifiche")
    n = len({r.get("device_id") for r in regs}) + ios
    return Route("push", owner, f"app di {owner} ({n} dispositiv{'o' if n == 1 else 'i'})")


async def own_route(owner: str, pref: str = "auto") -> Route:
    """The ONLY way a check-in finds where to go. Raises Refused."""
    await _check_person(owner)
    errs = []
    if pref in ("auto", "whatsapp"):
        try:
            r = _whatsapp_route(owner)
            if pref == "whatsapp":
                return r
            from .channels import whatsapp
            st = (whatsapp.CHANNEL.bridge_state or {}).get("state") if whatsapp.CHANNEL else None
            if st in ("connected", None, "unknown"):
                return r
            errs.append(f"WhatsApp non connesso ({st})")
        except Refused as e:
            if pref == "whatsapp":
                raise
            errs.append(f"WhatsApp: {e}")
    try:
        return await _push_route(owner)
    except Refused as e:
        errs.append(f"app: {e}")
    raise Refused("; ".join(errs))


# ── sending ──────────────────────────────────────────────────────────────────

# A word alternative needs the trailing \b; an emoji has no word character
# after it, so it must sit OUTSIDE the \b group.
YES = re.compile(r"^\s*(?:(?:s[iì]|yes|ok|okay|fatto|fatta|presa|preso|l'?ho pres[ao]|presa!)\b|✅|👍|✔️?)", re.I)
SNOOZE = re.compile(r"^\s*(rimanda|dopo|più tardi|piu tardi|snooze|fra poco|tra poco|aspetta|⏰)", re.I)
NO = re.compile(r"^\s*(?:(?:no|non l'?ho pres[ao]|salta|saltata|saltato)\b|❌)", re.I)


def _message(row: Dict[str, Any], attempt: int) -> str:
    base = row["text"]
    return (t("ci_again") + base if attempt > 0 else base) + t("ci_tail")


async def _deliver(route: Route, row: Dict[str, Any], text: str) -> Dict[str, Any]:
    if route.channel == "whatsapp":
        from .channels import whatsapp
        if whatsapp.CHANNEL is None:
            return {"ok": False, "error": "whatsapp channel gone"}
        try:
            mid = await whatsapp.CHANNEL.bridge.send(route.target, text)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": type(e).__name__}
        return {"ok": True, "id": mid}
    payload = {"type": "reminder", "title": "Promemoria", "body": text[:1000],
               "deep_link": f"brain://checkin/{row['id']}",
               "checkin": {"id": row["id"], "actions": [{"id": "yes", "label": "Sì"},
                                                        {"id": "snooze", "label": "Rimanda 15 min"}]}}
    # one exit (SPEC §769): archived in the person's inbox, reaches APNs and Web Push too.
    # No WhatsApp fallback: a check-in on the person's own phone stays there.
    try:
        res = await notify.notify(route.target, payload, channel="push", category="reminder",
                                  source="checkin", app="tasks", fallback=False,
                                  app_fallback=False)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": type(e).__name__}
    sent = res.delivered
    return {"ok": sent, "error": None if sent else "no device reached"}


def _audit(row: Dict[str, Any], route: Optional[Route], mode: str, ok: bool, error: str = "",
           now: Optional[float] = None) -> None:
    _rows("INSERT INTO checkin_sends (checkin_id, owner, channel, recipient, at, mode, ok, error) "
          "VALUES (?,?,?,?,?,?,?,?)",
          (row["id"], row["owner"], route.channel if route else None, route.masked if route else None,
           time.time() if now is None else now, mode, 1 if ok else 0, error[:200] or None))
    log.info("checkin %s owner=%s channel=%s recipient=%s mode=%s ok=%s%s", row["id"], row["owner"],
             route.channel if route else "-", route.masked if route else "-", mode, ok,
             f" error={error}" if error else "")


def _claim(row: Dict[str, Any], now: float) -> bool:
    """Take a due check-in exactly once (conditional update on next_at)."""
    r = _rows("UPDATE checkins SET next_at=? WHERE id=? AND next_at=? AND status IN ('scheduled','waiting','snoozed')",
              (now + 3600, row["id"], row["next_at"]))
    return bool(r and r[0]["rowcount"])


async def _process(row: Dict[str, Any], now: float, cfg: Dict[str, Any]) -> str:
    row = _decode(row)
    offsets = [0] + list(row.get("nudges") or [])
    att = int(row["attempts"])
    if att >= len(offsets):                              # every nudge sent, no answer
        _rows("UPDATE checkins SET status='missed', next_at=NULL, note='non confermata' WHERE id=?", (row["id"],))
        return "missed"
    if row["status"] == "scheduled" and now - row["base_at"] > cfg["late_grace"]:
        _rows("UPDATE checkins SET status='missed', next_at=NULL, note='non inviata (server fermo)' WHERE id=?",
              (row["id"],))
        return "missed"
    series = _rows("SELECT channel, status FROM checkin_series WHERE id=? AND owner=?",
                   (row["series_id"], row["owner"]))
    if not series or series[0]["status"] != "active":
        _rows("UPDATE checkins SET status='cancelled', next_at=NULL WHERE id=?", (row["id"],))
        return "cancelled"
    try:
        route = await own_route(row["owner"], series[0]["channel"])
    except Refused as e:
        _audit(row, None, cfg["mode"], False, f"refused: {e}", now)
        _rows("UPDATE checkins SET status='blocked', next_at=NULL, note=? WHERE id=?",
              (f"non inviata: {e}"[:200], row["id"]))
        return "blocked"
    text = _message(row, att)
    if cfg["mode"] == "live":
        res = await _deliver(route, row, text)
    else:
        res = {"ok": False, "error": "dry_run"}
    _audit(row, route, cfg["mode"], bool(res.get("ok")), str(res.get("error") or ""), now)
    if cfg["mode"] == "live" and not res.get("ok") and route.channel == "whatsapp" and series[0]["channel"] == "auto":
        try:                                   # the owner's OTHER own channel, never anyone else's
            route = await own_route(row["owner"], "push")
            res = await _deliver(route, row, text)
            _audit(row, route, cfg["mode"], bool(res.get("ok")), str(res.get("error") or ""), now)
        except Refused as e:
            _audit(row, None, cfg["mode"], False, f"fallback refused: {e}", now)
    nxt = row["base_at"] + offsets[att + 1] if att + 1 < len(offsets) else \
        row["base_at"] + offsets[-1] + cfg["final_wait"]
    _rows("UPDATE checkins SET status='waiting', attempts=?, next_at=?, last_channel=?, sent_at=? WHERE id=?",
          (att + 1, max(nxt, now + 1), route.channel, now, row["id"]))
    return "sent" if res.get("ok") else ("dry_run" if cfg["mode"] != "live" else "failed")


async def sweep(now: Optional[float] = None) -> Dict[str, int]:
    now = time.time() if now is None else now
    cfg = _cfg()
    out: Dict[str, int] = {}
    due = _rows("SELECT * FROM checkins WHERE status IN ('scheduled','waiting','snoozed') AND next_at <= ? "
                "ORDER BY next_at LIMIT 200", (now,))
    for row in due:
        if not _claim(row, now):
            continue
        try:
            res = await _process(row, now, cfg)
        except Exception:  # noqa: BLE001 - one check-in must not stop the others
            log.exception("checkin %s: elaborazione fallita", row["id"])
            res = "error"
        out[res] = out.get(res, 0) + 1
    return out


# ── answers ──────────────────────────────────────────────────────────────────

def answer(owner: str, cid: str, ans: str, now: Optional[float] = None) -> Dict[str, Any]:
    """yes | no | snooze, by the owner only."""
    now = time.time() if now is None else now
    row = get(owner, cid)
    if row is None:
        raise ApiError(404, "checkins.not_found", "check-in not found")
    if row["status"] not in OPEN and not (row["status"] == "missed" and ans in ("yes", "no")):
        return row
    cfg = _cfg()
    if ans == "snooze":
        if row["snoozes"] >= cfg["max_snoozes"]:
            raise ApiError(409, "checkins.snooze_limit", "too many snoozes")
        base = now + cfg["snooze"]
        _rows("UPDATE checkins SET status='snoozed', attempts=0, base_at=?, next_at=?, snoozes=snoozes+1 "
              "WHERE id=? AND owner=?", (base, base, cid, owner))
    elif ans in ("yes", "no"):
        _rows("UPDATE checkins SET status='answered', answer=?, answered_at=?, next_at=NULL WHERE id=? AND owner=?",
              (ans, now, cid, owner))
    else:
        raise ApiError(400, "checkins.answer", "answer: yes | no | snooze")
    return get(owner, cid)  # type: ignore[return-value]


def latest_open(owner: str, now: Optional[float] = None, window: Optional[float] = None,
                channel: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The question the owner is most likely answering: the most recent
    check-in already asked (waiting/snoozed) within the reply window."""
    now = time.time() if now is None else now
    window = _cfg()["reply_window"] if window is None else window
    q = ("SELECT * FROM checkins WHERE owner=? AND status IN ('waiting','snoozed') AND sent_at >= ?"
         + (" AND last_channel=?" if channel else "") + " ORDER BY sent_at DESC LIMIT 1")
    args = (owner, now - window) + ((channel,) if channel else ())
    r = _rows(q, args)
    return _decode(r[0]) if r else None


def classify(text: str) -> Optional[str]:
    """Only a SHORT reply counts («sì», «fatto grazie», «rimanda»): anything
    longer is a message for the model, never swallowed."""
    t = (text or "").strip()
    if not t or len(t) > 40 or len(t.split()) > 4:
        return None
    if NO.match(t):
        return "no"
    if SNOOZE.match(t):
        return "snooze"
    if YES.match(t):
        return "yes"
    return None


async def inbound_reply(owner: str, chat: str, text: str, now: Optional[float] = None,
                        last_reply_at: float = 0.0) -> Optional[str]:
    """A WhatsApp DM. Returns the short acknowledgement when it answered a
    check-in (the model is then NOT called), None otherwise. Only the owner's
    OWN number, in a DM, can answer the owner's check-ins."""
    ans = classify(text)
    if ans is None:
        return None
    row = latest_open(owner, now, channel="whatsapp")
    if row is None:
        return None
    if ans in ("yes", "no") and last_reply_at > float(row.get("sent_at") or 0):
        # ERI said something else in this chat after the check-in: a bare
        # «sì»/«no» answers THAT, not the therapy (it would record a wrong
        # health event and swallow the answer). Explicit «rimanda» still works.
        return None
    try:
        _whatsapp_route(owner)                  # the owner still has a valid own identity
    except Refused:
        return None
    from .channels import identity, whatsapp
    me = next(i for i in whatsapp.CHANNEL.conf.whatsapp.identities if i.user_id == owner)
    c = identity.norm_id(chat)
    if c.endswith("@g.us") or c not in {identity.norm_id(x) for x in me.ids}:
        return None                             # only the owner's own DM (number or LID)
    try:
        answer(owner, row["id"], ans, now)
    except ApiError as e:
        if e.code == "checkins.snooze_limit":
            return t("ci_snooze_limit")
        raise
    return t({"yes": "ci_yes", "no": "ci_no", "snooze": "ci_snooze"}[ans])


# ── worker ───────────────────────────────────────────────────────────────────

_LOOP: Optional[asyncio.Task] = None


async def _loop() -> None:
    while True:
        workers.beat("checkins")
        try:
            await sweep()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("checkins: sweep failed")
        await asyncio.sleep(_cfg()["tick"])


def start_worker() -> None:
    """Started in the lifespan (`CHECKINS_WORKER=0` turns it off; tests call sweep)."""
    global _LOOP
    if os.getenv("CHECKINS_WORKER", "1") in ("0", "false", "no"):
        return
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("checkins", _loop, stale_after=_cfg()["tick"] * 3 + 300,
                                  critical=True)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None


# ── REST (the caller's own check-ins only) ───────────────────────────────────

router = APIRouter()


class AnswerIn(BaseModel):
    answer: str = Field(..., description="yes | no | snooze")


@router.get("/v1/checkins/preview")
async def preview(channel: str = "auto", p: Principal = Depends(require_principal)):
    """Where the caller's check-ins would go NOW (masked), and the mode.
    The dry run before enabling `live`."""
    try:
        r = await own_route(p.user_id, channel if channel in ("auto", "whatsapp", "push") else "auto")
        return {"user_id": p.user_id, "mode": _cfg()["mode"], "channel": r.channel, "recipient": r.masked}
    except Refused as e:
        return {"user_id": p.user_id, "mode": _cfg()["mode"], "channel": None, "refused": str(e)}


@router.get("/v1/checkins")
async def list_mine(series_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    ss = [s for s in list_series(p.user_id) if not series_id or s["id"] == series_id]
    return {"series": [dict(s, checkins=items_of(p.user_id, s["id"])) for s in ss],
            "sends": sends(p.user_id, 30)}


@router.get("/v1/checkins/{cid}")
async def one_route(cid: str, p: Principal = Depends(require_principal)):
    """One of the caller's check-ins (SPEC §792): the card ERI Task opens when its notification is tapped."""
    row = get(p.user_id, cid)
    if row is None:
        raise ApiError(404, "checkins.not_found", "check-in not found")
    return row


@router.post("/v1/checkins/{cid}/answer")
async def answer_route(cid: str, body: AnswerIn, p: Principal = Depends(require_principal)):
    return answer(p.user_id, cid, body.answer.strip().lower())
