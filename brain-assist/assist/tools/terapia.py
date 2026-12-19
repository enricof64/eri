# SPDX-License-Identifier: MPL-2.0
"""Therapy plans from a prescription (ERI Health, 2026-10-13):
`terapia_pianifica`, `aderenza_terapia`, `terapia_annulla`.

The model reads the prescription (photo) or the person's words («devo
prendere X per 3 giorni, 2 volte al giorno») and passes the STRUCTURED plan:
medicine, dose, times, duration, instructions. It never invents a dose: an
unclear prescription goes in `dubbi` and the tool refuses to plan until it is
clarified. Two steps like `calendar_add`: the first call returns the plan as
a table and a DRAFT (Yes/No card in the app); only a later turn whose user
message is an explicit «sì» creates, for the CALLER only:
1. check-ins (assist/checkins.py) at every dose, re-asked until answered —
   on the caller's OWN channel, resolved at every send; there is no
   recipient parameter anywhere;
2. one event per dose in the caller's own calendar (with an alarm), when the
   plan has at most `MAX_EVENTS` doses;
3. one task for the therapy, in the caller's own task store (SPEC §36),
   when they have one linked.

Discretion: the lock screen shows only «💊 Amoxicillina 1 cp — ore 20:00»,
never a diagnosis; with `nascondi_nome` only «💊 Promemoria terapia delle
20:00». Not offered to the default ERI turn (outside CANONICAL): only agents
that list the tools (ERI Health) get them.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from datetime import time as clock
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .. import brain, checkins, idempotency
from ..config import settings
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report
from .agenda import _draft, _take

KIND = "terapia"
MAX_DAYS = 90
MAX_DOSES = 200
MAX_EVENTS = 60
DEFAULT_TIMES = {1: ["08:00"], 2: ["08:00", "20:00"], 3: ["08:00", "14:00", "20:00"],
                 4: ["08:00", "12:00", "16:00", "20:00"]}
HHMM = re.compile(r"^([01]?\d|2[0-3])[:.h]([0-5]\d)$")


def _tz() -> ZoneInfo:
    return ZoneInfo(settings().timezone)


def _times(args: Dict[str, Any]) -> Tuple[Optional[List[str]], str]:
    raw = args.get("orari") or []
    if isinstance(raw, str):
        raw = [x for x in re.split(r"[,;\s]+", raw) if x]
    out = []
    for t in raw:
        m = HHMM.match(str(t).strip())
        if not m:
            return None, f"orario non valido: «{t}» (usa HH:MM)"
        out.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    if not out:
        try:
            n = int(args.get("volte_al_giorno") or 0)
        except (TypeError, ValueError):
            n = 0
        if n not in DEFAULT_TIMES:
            return None, "servono gli orari (es. ['08:00','20:00']) o volte_al_giorno da 1 a 4"
        out = list(DEFAULT_TIMES[n])
    out = sorted(set(out))
    if len(out) > 8:
        return None, "al massimo 8 orari al giorno"
    return out, ""


def build_plan(args: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """The structured plan, or {"error": ...}. Pure: no I/O."""
    farmaco = str(args.get("farmaco") or "").strip()[:80]
    dose = str(args.get("dose") or "").strip()[:60]
    dubbi = str(args.get("dubbi") or "").strip()
    if dubbi:
        return {"error": f"Prima di pianificare va chiarito: {dubbi[:300]}. Chiedilo all'utente (o al medico/"
                         "farmacista): non si indovina una dose."}
    if not farmaco or not dose:
        return {"error": "servono farmaco e dose (es. 'Amoxicillina 1 g', '1 compressa')"}
    times, err = _times(args)
    if times is None:
        return {"error": err}
    tz = now.tzinfo
    start_d = now.date()
    start_raw = str(args.get("inizio") or "").strip()
    if start_raw:
        try:
            start_d = date.fromisoformat(start_raw[:10])
        except ValueError:
            return {"error": "inizio: YYYY-MM-DD"}
    giorni = args.get("giorni")
    fino = str(args.get("fino_al") or "").strip()
    try:
        if giorni is not None and str(giorni) != "":
            n_days = int(giorni)
        elif fino:
            n_days = (date.fromisoformat(fino[:10]) - start_d).days + 1
        else:
            return {"error": "serve la durata: giorni (es. 3) o fino_al (YYYY-MM-DD)"}
    except (TypeError, ValueError):
        return {"error": "durata non valida"}
    if not 1 <= n_days <= MAX_DAYS:
        return {"error": f"durata da 1 a {MAX_DAYS} giorni (terapie più lunghe: pianificale a blocchi)"}
    total = n_days * len(times)
    if total > MAX_DOSES:
        return {"error": f"troppe dosi ({total}): al massimo {MAX_DOSES} per piano"}
    # exactly giorni × orari doses, from the first slot not yet past
    doses: List[datetime] = []
    d = start_d
    while len(doses) < total and (d - start_d).days < n_days + 2:
        for t in times:
            hh, mm = map(int, t.split(":"))
            at = datetime.combine(d, clock(hh, mm), tzinfo=tz)
            if at >= now - timedelta(minutes=5) and len(doses) < total:
                doses.append(at)
        d += timedelta(days=1)
    return {"farmaco": farmaco, "dose": dose, "orari": times, "giorni": n_days,
            "istruzioni": str(args.get("istruzioni") or "").strip()[:200],
            "nascondi_nome": bool(args.get("nascondi_nome")),
            "canale": str(args.get("canale") or "auto").strip().lower(),
            "solleciti": [int(x) for x in (args.get("solleciti_min") or [15, 30]) if str(x).isdigit()][:4],
            "calendario": args.get("calendario", True) is not False,
            "task": args.get("task", True) is not False,
            "dosi": [x.isoformat() for x in doses]}


def dose_text(plan: Dict[str, Any], at: datetime) -> str:
    """What the lock screen shows: drug and time, never a diagnosis."""
    if plan.get("nascondi_nome"):
        return f"💊 Promemoria terapia delle {at:%H:%M}"
    extra = f" ({plan['istruzioni']})" if plan.get("istruzioni") else ""
    return f"💊 {plan['farmaco']} {plan['dose']} — ore {at:%H:%M}{extra}. L'hai presa?"


def plan_table(plan: Dict[str, Any]) -> str:
    ds = [datetime.fromisoformat(x) for x in plan["dosi"]]
    first, last = ds[0], ds[-1]
    lines = ["| Farmaco | Dose | Orari | Durata | Istruzioni |", "|---|---|---|---|---|",
             f"| {plan['farmaco']} | {plan['dose']} | {', '.join(plan['orari'])} | {plan['giorni']} giorni "
             f"({len(ds)} dosi) | {plan['istruzioni'] or '—'} |",
             f"\nPrima dose: {first:%d/%m %H:%M}, ultima: {last:%d/%m %H:%M}."]
    return "\n".join(lines)


# ── terapia_pianifica ───────────────────────────────────────────────────────

async def _pianifica(ctx: ToolContext, args: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    if args.get("confirm_id"):
        d = _take(ctx, "terapia_pianifica", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        return await _create(ctx, d.fields)
    plan = build_plan(args, datetime.now(_tz()))
    if plan.get("error"):
        return plan["error"]
    if not plan["dosi"]:
        return "Nessuna dose nel futuro con questi orari: controlla la data di inizio."
    if plan["canale"] not in ("auto", "whatsapp", "push"):
        return "canale: auto | whatsapp | push"
    try:
        route = await checkins.own_route(user, plan["canale"])
    except checkins.Refused as e:
        return ("Non posso impostare i messaggi di controllo: non risulta un TUO canale verificato "
                f"({e}). Serve il tuo numero WhatsApp collegato a ERI o l'app con le notifiche attive. "
                "Non li mando mai ad altri numeri o gruppi.")
    where = "WhatsApp (" + route.masked + ")" if route.channel == "whatsapp" else route.masked
    extra = []
    if plan["calendario"] and len(plan["dosi"]) > MAX_EVENTS:
        extra.append(f"più di {MAX_EVENTS} dosi: niente eventi in calendario, solo i promemoria")
    text = (f"Terapia {plan['farmaco']} {plan['dose']}, {len(plan['dosi'])} dosi; promemoria su {where}"
            + (", eventi in calendario" if plan["calendario"] and len(plan["dosi"]) <= MAX_EVENTS else "")
            + (", un task" if plan["task"] else ""))
    head = plan_table(plan) + "\n" + ("\n".join(f"Nota: {x}" for x in extra) + "\n" if extra else "")
    return head + "\n" + _draft(ctx, "terapia_pianifica", plan, text)


async def _create(ctx: ToolContext, plan: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    try:
        await checkins.own_route(user, plan["canale"])        # re-checked at confirmation
    except checkins.Refused as e:
        return f"Non creata: nessun tuo canale verificato ({e})."
    ds = [datetime.fromisoformat(x) for x in plan["dosi"]]
    items = [{"due_at": at.timestamp(), "text": dose_text(plan, at)} for at in ds]
    nudges = [m * 60 for m in plan.get("solleciti") or [15, 30]]
    meta = {k: plan[k] for k in ("farmaco", "dose", "orari", "giorni", "istruzioni", "nascondi_nome")}
    meta.update(inizio=plan["dosi"][0], fine=plan["dosi"][-1], eventi=[], task_id=None)
    s = checkins.create_series(user, KIND, f"{plan['farmaco']} {plan['dose']}", items, meta,
                               channel=plan["canale"], nudges=nudges)
    notes = []
    if plan.get("calendario") and len(ds) <= MAX_EVENTS:
        title = "💊 Terapia" if plan.get("nascondi_nome") else f"💊 {plan['farmaco']} {plan['dose']}"
        ok = 0
        for at in ds:
            try:
                ev = await brain.calendar_create(user, {
                    "summary": title, "start": at.isoformat(timespec="minutes"),
                    "end": (at + timedelta(minutes=10)).isoformat(timespec="minutes"),
                    "description": plan.get("istruzioni") or "", "alarm_minutes": 0})
                meta["eventi"].append([ev.get("uid"), at.isoformat()])
                ok += 1
            except ApiError as e:
                notes.append(f"calendario: {e.code}")
                break
        notes.append(f"{ok} eventi in calendario" if ok else "calendario non disponibile")
    if plan.get("task"):
        # the person's own task store (SPEC §36); before 2026-10-13 this went
        # to the install's legacy Vikunja account
        from ..tasks import service as task_service
        try:
            t = await task_service.create_for(
                user,
                ("💊 Terapia" if plan.get("nascondi_nome") else f"💊 {plan['farmaco']} {plan['dose']}")
                + f" fino al {ds[-1]:%d/%m}",
                due=ds[-1].isoformat(timespec="seconds"),
                notes=f"Orari: {', '.join(plan['orari'])}. {plan.get('istruzioni') or ''}".strip())
            meta["task_id"] = t.ref
            notes.append("task creato")
        except ApiError as e:
            notes.append("task: nessun archivio dei task collegato" if e.code == "tasks.not_configured"
                         else f"task non creato ({e.code})")
    checkins.update_series_meta(user, s["id"], meta)
    report(source="checkins", results=len(items))
    return (f"Terapia impostata (id {s['id']}): {len(items)} promemoria con richiesta di conferma, "
            f"solo a te. " + "; ".join(notes) + ".\n" + plan_table(plan))


register(ServerTool(
    "terapia_pianifica",
    "Turn a prescription into a plan: a reminder asking for confirmation at each dose (ONLY to the "
    "user, on their channel), calendar events and a task. Two steps: the first call shows the plan and "
    "prepares a draft; after the user's «sì» call again with confirm_id. Never invent doses: if the "
    "prescription is unclear put the doubt in 'dubbi'. orari HH:MM or volte_al_giorno; giorni or fino_al.",
    {"type": "object", "properties": {
        "farmaco": {"type": "string", "description": "name as on the prescription"},
        "dose": {"type": "string", "description": "e.g. '1 compressa da 1 g'"},
        "orari": {"type": "array", "items": {"type": "string"}, "description": "e.g. ['08:00','20:00']"},
        "volte_al_giorno": {"type": "integer"},
        "giorni": {"type": "integer"}, "fino_al": {"type": "string"},
        "inizio": {"type": "string", "description": "YYYY-MM-DD, default today"},
        "istruzioni": {"type": "string", "description": "e.g. 'a stomaco pieno'"},
        "dubbi": {"type": "string", "description": "what is unclear in the prescription"},
        "canale": {"type": "string", "enum": ["auto", "whatsapp", "push"]},
        "nascondi_nome": {"type": "boolean", "description": "reminders without the medicine name"},
        "solleciti_min": {"type": "array", "items": {"type": "integer"},
                          "description": "minutes after the dose to ask again (default [15, 30])"},
        "calendario": {"type": "boolean"}, "task": {"type": "boolean"},
        "confirm_id": {"type": "string"}}},
    _pianifica, source="checkins", ability="therapy reminders and adherence", idempotency="key", idem_fields=("farmaco",), idem_when=idempotency.unconfirmed))


# ── aderenza_terapia ────────────────────────────────────────────────────────

STATO = {"answered": "", "missed": "❌ non confermata", "cancelled": "annullata", "blocked": "⚠ non inviata",
         "scheduled": "in programma", "waiting": "in attesa di risposta", "snoozed": "rimandata",
         "paused": "in pausa"}


def _find(user: str, ref: str) -> List[Dict[str, Any]]:
    ss = checkins.list_series(user, KIND)
    ref = (ref or "").strip().lower()
    if not ref:
        return ss
    return [s for s in ss if s["id"] == ref or ref in (s["title"] or "").lower()]


async def _aderenza(ctx: ToolContext, args: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    tz = _tz()
    if str(args.get("segna") or "").strip().lower() in ("presa", "si", "sì", "yes"):
        now = datetime.now(tz).timestamp()
        cands = [c for s in _find(user, str(args.get("terapia") or "")) for c in checkins.items_of(user, s["id"])
                 if c["status"] in checkins.OPEN and c["due_at"] <= now + 3600]
        if not cands:
            return "Nessuna dose in attesa da segnare."
        c = max(cands, key=lambda x: x["due_at"])
        checkins.answer(user, c["id"], "yes")
        return f"Segnata come presa la dose delle {datetime.fromtimestamp(c['due_at'], tz):%d/%m %H:%M}."
    ss = _find(user, str(args.get("terapia") or ""))
    if not ss:
        return "Nessuna terapia impostata."
    out = []
    for s in ss[:5]:
        items = checkins.items_of(user, s["id"])
        taken = sum(1 for c in items if c["status"] == "answered" and c["answer"] == "yes")
        no = sum(1 for c in items if c["status"] == "answered" and c["answer"] == "no")
        missed = sum(1 for c in items if c["status"] == "missed")
        blocked = sum(1 for c in items if c["status"] == "blocked")
        future = sum(1 for c in items if c["status"] in ("scheduled", "paused"))
        done = taken + no + missed + blocked
        pct = f"{taken / done * 100:.0f}%" if done else "—"
        out.append(f"## {s['title']} (id {s['id']}, {s['status']})\nPrese {taken}, saltate {no}, non confermate "
                   f"{missed}, non inviate {blocked}, ancora da fare {future}. Aderenza: {pct}.")
        if len(ss) == 1 or args.get("terapia"):
            rows = ["| Dose | Esito |", "|---|---|"]
            for c in [c for c in items if c["status"] not in ("scheduled", "paused")][-14:]:
                when = datetime.fromtimestamp(c["due_at"], tz)
                res = ("✅ presa" if c.get("answer") == "yes" else "⏭ saltata") if c["status"] == "answered" \
                    else STATO.get(c["status"], c["status"])
                rows.append(f"| {when:%d/%m %H:%M} | {res} |")
            if len(rows) > 2:
                out.append("\n".join(rows))
    return "\n\n".join(out)


register(ServerTool(
    "aderenza_terapia",
    "The therapies set and their adherence (doses taken, skipped, unconfirmed). With segna='presa' marks "
    "the last pending dose as taken (when the user says «l'ho presa»). terapia: id or name, optional.",
    {"type": "object", "properties": {"terapia": {"type": "string"},
                                      "segna": {"type": "string", "enum": ["presa"]}}},
    _aderenza, source="checkins", idempotency="natural"))


# ── terapia_annulla ─────────────────────────────────────────────────────────

async def _annulla(ctx: ToolContext, args: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    azione = str(args.get("azione") or "annulla").strip().lower()
    ss = _find(user, str(args.get("terapia") or ""))
    ss = [s for s in ss if s["status"] in (("paused",) if azione == "riprendi" else ("active", "paused"))]
    if not ss:
        return "Nessuna terapia corrispondente."
    if len(ss) > 1:
        return "Più terapie corrispondono: indica l'id. " + ", ".join(f"{s['title']} ({s['id']})" for s in ss)
    s = ss[0]
    status = {"annulla": "cancelled", "pausa": "paused", "riprendi": "active"}.get(azione)
    if status is None:
        return "azione: annulla | pausa | riprendi"
    n = checkins.set_series_status(user, s["id"], status)
    note = ""
    if status == "cancelled":
        now = datetime.now(_tz())
        gone = 0
        for ev in (s.get("meta") or {}).get("eventi") or []:
            uid, at = (ev + [None, None])[:2] if isinstance(ev, list) else (ev, None)
            if not uid or (at and datetime.fromisoformat(at) <= now):
                continue
            try:
                await brain.calendar_delete(user, uid)
                gone += 1
            except ApiError:
                continue          # keep going: the reminders are what matters
        note = f" Eventi futuri tolti dal calendario: {gone}." if gone else ""
    verb = {"cancelled": "annullata", "paused": "in pausa", "active": "ripresa"}[status]
    return f"Terapia «{s['title']}» {verb}: {n} promemoria aggiornati.{note}"


register(ServerTool(
    "terapia_annulla",
    "Cancel, pause or resume a therapy (its future reminders; cancelling also removes its future "
    "calendar events). terapia: id or name.",
    {"type": "object", "properties": {"terapia": {"type": "string"},
                                      "azione": {"type": "string", "enum": ["annulla", "pausa", "riprendi"]}}},
    _annulla, source="checkins", idempotency="natural"))
