"""Strumenti del ruolo segretario (P9).

Registrati in REGISTRY ma FUORI da CANONICAL: il router dell'app non li offre
mai; li offre solo un profilo di canale che li elenca (identity.SECRETARY_TOOLS).

- `leave_message`: il messaggio (con eventuale proposta di appuntamento) va in
  un archivio locale JSONL (`SECRETARY_STORE`, default
  `/data/secretary-messages.jsonl`) e al proprietario via notify(). Il segretario non
  scrive nel Brain: gli estranei non devono poter riempire la memoria del proprietario.
- `check_availability`: solo fasce occupate, mai titoli/luoghi. Offerto solo se
  `secretary.share_availability` e' acceso (default spento).

Fuori dal segretario, solo per il proprietario (in CANONICAL, con `allow`):
- `whatsapp_trust`: aggiunge/toglie/elenca i contatti fidati dell'archivio
  (`identity.trusted_store_path`). Offerto solo se WhatsApp e' acceso.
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


async def _append(rec: Dict[str, Any]) -> None:
    async with _lock:
        path = store_path()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def list_messages(limit: int = 50) -> List[Dict[str, Any]]:
    try:
        with open(store_path(), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
    except FileNotFoundError:
        return []
    return list(reversed(rows))[:limit]


def _clip(s: Any, n: int) -> str:
    s = str(s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


async def _leave_message(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from . import identity
    from .. import notify as notify_mod
    text = _clip(args.get("message"), 1500)
    if not text:
        return "Manca il testo del messaggio: chiedi cosa desidera."
    ch = ctx.channel or {}
    conf = identity.config()
    # Contatto fidato: vale il nome che gli ha dato il proprietario.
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
        log.error("segretario: messaggio salvato ma NON notificato a %s", conf.owner_user_id)
    # All'interlocutore non serve sapere come e' andata la consegna interna.
    return "Messaggio registrato: verrà riferito."


register(ServerTool(
    "leave_message",
    "Registra un messaggio per il proprietario e lo avvisa. Usalo quando sai chi scrive e cosa "
    "desidera. Se propone un appuntamento, mettilo in proposed_time (non confermarlo mai).",
    {"type": "object", "properties": {
        "message": {"type": "string", "description": "riassunto fedele: chi è, cosa chiede"},
        "from_name": {"type": "string", "description": "nome dichiarato da chi scrive"},
        "proposed_time": {"type": "string", "description": "data/ora proposte, se ci sono"},
        "callback": {"type": "string", "description": "come ricontattarlo, se lo indica"}},
     "required": ["message"]},
    _leave_message))


async def _check_availability(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from . import identity
    conf = identity.config()
    if not conf.whatsapp.secretary.share_availability:
        return "Disponibilità non condivisa: dillo e offri di lasciare un messaggio."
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
            busy.append("impegnato tutto il giorno")
            continue
        try:
            a = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(tz)
            b = datetime.fromisoformat(e.replace("Z", "+00:00")).astimezone(tz) if e else a + timedelta(hours=1)
            busy.append(f"occupato {a:%H:%M}-{b:%H:%M}")
        except ValueError:
            continue
    # Solo fasce: titoli, luoghi e partecipanti non escono mai da qui.
    if not busy:
        return f"{day.isoformat()}: nessun impegno in calendario."
    return f"{day.isoformat()}: " + "; ".join(sorted(set(busy)))


register(ServerTool(
    "check_availability",
    "Fasce occupate del proprietario in un giorno (YYYY-MM-DD). Restituisce solo orari, mai i contenuti.",
    {"type": "object", "properties": {"date": {"type": "string"}}, "required": ["date"]},
    _check_availability))


# ── contatti fidati (solo il proprietario) ──────────────────────────────────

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
    if not _trust_visible(ctx.principal):          # difesa in profondita'
        return "Non disponibile."
    w = conf.whatsapp
    action = str(args.get("action") or "").strip().lower()
    async with _lock:
        rows = identity.load_trusted_store()
        if action == "list":
            out = [f"{t.name} ({', '.join(_show(x) for x in t.ids)}, da configurazione)"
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
    "Contatti fidati del segretario WhatsApp: chi ne fa parte ha limiti di messaggi più alti e viene "
    "chiamato per nome, ma resta un esterno (nessun accesso ai tuoi dati). action: add (number, name), "
    "remove (number), list.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["add", "remove", "list"]},
        "number": {"type": "string", "description": "numero WhatsApp, es. +39 333 1234567"},
        "name": {"type": "string", "description": "nome del contatto (per add)"}},
     "required": ["action"]},
    _whatsapp_trust, allow=_trust_visible))
