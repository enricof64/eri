# SPDX-License-Identifier: AGPL-3.0-only
"""Secretary role tools (P9).

Registered in REGISTRY but OUTSIDE CANONICAL: the app's router never offers them;
only a channel profile that lists them offers them (identity.SECRETARY_TOOLS).

- `leave_message`: the message (with any appointment proposal) goes into
  a local JSONL archive (`SECRETARY_STORE`, default
  `/data/secretary-messages.jsonl`) and to the owner via notify(). The secretary does not
  write to the Brain: strangers must not be able to fill the owner's memory.
- `check_availability`: only busy slots, never titles/places. Offered only if
  `secretary.share_availability` is on (default off).

Outside the secretary, for the owner only (in CANONICAL, with `allow`):
- `whatsapp_trust`: adds/removes/lists the archive's trusted contacts
  (`identity.trusted_store_path`). Offered only if WhatsApp is on.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from .. import brain
from ..config import settings
from ..tools import ServerTool, ToolContext, register

log = logging.getLogger("brain-assist.secretary")
_lock = asyncio.Lock()


def store_path() -> str:
    return os.environ.get("SECRETARY_STORE", "/data/secretary-messages.jsonl")


def _max_bytes() -> int:
    try:
        return max(1024, int(os.environ.get("SECRETARY_STORE_MAX_BYTES", str(2 * 1024 * 1024))))
    except ValueError:
        return 2 * 1024 * 1024


def _generations() -> int:
    try:
        return max(0, int(os.environ.get("SECRETARY_STORE_GENERATIONS", "3")))
    except ValueError:
        return 3


def _max_age_days() -> int:
    try:
        return max(1, int(os.environ.get("SECRETARY_RETENTION_DAYS", "180")))
    except ValueError:
        return 180


def _rotate(path: str) -> None:
    """Size-based rotation: path -> path.1 -> ... -> path.N (the oldest drops);
    rotated files older than the retention age are removed."""
    n = _generations()
    for i in range(n, 0, -1):
        src = path if i == 1 else f"{path}.{i - 1}"
        if os.path.exists(src):
            if i == n and os.path.exists(f"{path}.{i}"):
                os.remove(f"{path}.{i}")
            os.replace(src, f"{path}.{i}")
    if n == 0 and os.path.exists(path):
        os.remove(path)
    cutoff = time.time() - _max_age_days() * 86400
    for i in range(1, n + 1):
        g = f"{path}.{i}"
        try:
            if os.path.getmtime(g) < cutoff:
                os.remove(g)
        except OSError:
            pass


async def _append(rec: Dict[str, Any]) -> None:
    async with _lock:
        path = store_path()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        try:
            if os.path.getsize(path) >= _max_bytes():
                _rotate(path)
        except FileNotFoundError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _tail_lines(path: str, want: int, max_read: int = 4 * 1024 * 1024) -> List[str]:
    """Last `want` lines of a file, newest last, reading at most `max_read` bytes from the end."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - max_read)
            f.seek(start)
            data = f.read()
    except FileNotFoundError:
        return []
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]            # first line may be cut in half
    return [x.decode("utf-8", "replace") for x in lines if x.strip()][-want:]


def list_messages(limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    """Newest first, paginated; reads only the tail of the current and rotated files."""
    limit, offset = max(1, int(limit)), max(0, int(offset))
    need = limit + offset
    path = store_path()
    rows: List[Dict[str, Any]] = []
    for i in range(0, _generations() + 1):
        if len(rows) >= need:
            break
        for line in reversed(_tail_lines(path if i == 0 else f"{path}.{i}", need - len(rows))):
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows[offset:offset + limit]


def _clip(s: Any, n: int) -> str:
    s = str(s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


async def record_external(channel: str, sender_domain: str, name: str, text: str, kind: str = "") -> None:
    """Archive a message from an outside sender received on another channel (e-mail) in the SAME secretary store as WhatsApp's
    `leave_message`. No notification here: the caller already notifies the owner. Never the address, only the domain."""
    await _append({"ts": int(time.time()), "channel": _clip(channel, 20), "chat": "", "sender": _clip(sender_domain, 80),
                   "declared_name": _clip(name, 80), "message": _clip(text, 1500), "proposed_time": "", "callback": "",
                   "kind": _clip(kind, 20), "delivered": 1})


async def _leave_message(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from . import identity
    from .. import notify as notify_mod
    text = _clip(args.get("message"), 1500)
    if not text:
        return "Message text missing: ask what they want."
    ch = ctx.channel or {}
    conf = identity.config()
    # Trusted contact: use the name the owner gave them.
    name = ch.get("sender_name") if ch.get("trusted") else (args.get("from_name") or ch.get("push_name"))
    rec = {"ts": int(time.time()), "channel": ch.get("channel", "?"), "chat": ch.get("chat", ""),
           "sender": ch.get("sender", ""), "declared_name": _clip(name, 80),
           "message": text, "proposed_time": _clip(args.get("proposed_time"), 120),
           "callback": _clip(args.get("callback"), 120)}
    who = rec["declared_name"] or rec["sender"].split("@")[0] or "sconosciuto"
    body = text + (f"\nProposta: {rec['proposed_time']}" if rec["proposed_time"] else "") + \
        (f"\nRecapito: {rec['callback']}" if rec["callback"] else "") + \
        f"\n({rec['channel']} {rec['sender'].split('@')[0]})"
    res = await notify_mod.notify(conf.owner_user_id, {"title": _clip(f"Messaggio da {who}", 120),
                                                       "body": body}, category="message",
                                  source="secretary")
    rec["delivered"] = res.delivered_count
    await _append(rec)
    if not rec["delivered"]:
        log.error("secretary: message saved but NOT notified to %s", conf.owner_user_id)
    # The caller doesn't need to know how internal delivery went.
    return "Message recorded: it will be passed on."


register(ServerTool(
    "leave_message",
    "Record a message for the owner and notify them. Use it when you know who is writing and what they want. "
    "If they propose a time, put it in proposed_time (never confirm it).",
    {"type": "object", "properties": {
        "message": {"type": "string", "description": "accurate summary: who is it, what do they ask"},
        "from_name": {"type": "string", "description": "name declared by the sender"},
        "proposed_time": {"type": "string", "description": "proposed date/time, if any"},
        "callback": {"type": "string", "description": "how to contact them back, if they provide it"}},
     "required": ["message"]},
    _leave_message, idempotency="key", idem_fields=("from_name", "callback")))


async def _check_availability(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from . import identity
    conf = identity.config()
    if not conf.whatsapp.secretary.share_availability:
        return "Availability not shared: tell them and offer to leave a message."
    tz = ZoneInfo(settings().timezone)
    try:
        day = datetime.fromisoformat((args.get("date") or "")[:10]).date()
    except ValueError:
        day = datetime.now(tz).date()
    end = day + timedelta(days=1)
    d = await brain.calendar_events(conf.owner_user_id, day.isoformat(), end.isoformat())
    busy = []
    for ev in d.get("events") or []:
        s, e = str(ev.get("start") or ""), str(ev.get("end") or "")
        if ev.get("all_day") or len(s) == 10:
            busy.append("busy all day")
            continue
        try:
            a = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(tz)
            b = datetime.fromisoformat(e.replace("Z", "+00:00")).astimezone(tz) if e else a + timedelta(hours=1)
            busy.append(f"busy {a:%H:%M}-{b:%H:%M}")
        except ValueError:
            continue
    # Only times: titles, locations and attendees never leave here.
    if not busy:
        return f"{day.isoformat()}: no calendar commitments."
    return f"{day.isoformat()}: " + "; ".join(sorted(set(busy)))


register(ServerTool(
    "check_availability",
    "Owner's busy times on a day (YYYY-MM-DD). Returns only times, never contents.",
    {"type": "object", "properties": {"date": {"type": "string"}}, "required": ["date"]},
    _check_availability, idempotency="natural"))


# ── trusted contacts (owner only) ────────────────────────────────────────────

def _trust_visible(p) -> bool:
    from . import identity
    c = identity.config()
    return bool(c.whatsapp.enabled) and p.user_id == c.owner_user_id


def _show(jid: str) -> str:
    user, _, server = jid.partition("@")
    return f"+{user}" if server == "s.whatsapp.net" else jid


async def _whatsapp_trust(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from . import identity
    conf = identity.config()
    if not _trust_visible(ctx.principal):          # defense in depth
        return "Non disponibile."
    w = conf.whatsapp
    action = str(args.get("action") or "").strip().lower()
    async with _lock:
        rows = identity.load_trusted_store()
        if action == "list":
            out = [f"{t.name} ({', '.join(_show(x) for x in t.ids)}, from config)"
                   for t in w.secretary.trusted]
            out += [f"{r.get('name') or '?'} ({_show(r['id'])})" for r in rows]
            return ("Contatti fidati: " + "; ".join(out) + ".") if out else "Nessun contatto fidato."
        jid = identity.norm_id(str(args.get("number") or ""))
        if not jid:
            return "Manca il numero (es. +39 333 1234567)."
        if action == "add":
            name = _clip(args.get("name"), 60)
            if not name:
                return "Manca il nome con cui riconoscerlo."
            if any(jid in i.ids for i in w.identities):
                return f"{_show(jid)} è già un'identità configurata: non serve."
            rows = [r for r in rows if r["id"] != jid]
            rows.append({"name": name, "id": jid, "added_at": int(time.time())})
            identity.save_trusted_store(rows)
            note = " (ma è nella lista nera: resta bloccato)" if jid in w.secretary.blocklist else ""
            return f"Fatto: {name} ({_show(jid)}) è tra i contatti fidati{note}."
        if action == "remove":
            kept = [r for r in rows if r["id"] != jid]
            if len(kept) == len(rows):
                if any(jid in t.ids for t in w.secretary.trusted):
                    return f"{_show(jid)} è fidato da configurazione: va tolto dal file channels.json."
                return f"{_show(jid)} non è tra i contatti fidati."
            identity.save_trusted_store(kept)
            return f"Fatto: {_show(jid)} non è più tra i contatti fidati."
    return "Azione non valida: add, remove o list."


register(ServerTool(
    "whatsapp_trust",
    "WhatsApp secretary trusted contacts: members have higher message limits and are called by name, but stay external "
    "(no access to your data). action: add (number, name), remove (number), list.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["add", "remove", "list"]},
        "number": {"type": "string", "description": "WhatsApp number, e.g. +39 333 1234567"},
        "name": {"type": "string", "description": "contact name (for add)"}},
     "required": ["action"]},
    _whatsapp_trust, allow=_trust_visible, ability="trusted contacts of the WhatsApp secretary", idempotency="natural"))
