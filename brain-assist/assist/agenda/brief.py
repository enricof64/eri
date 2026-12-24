# SPDX-License-Identifier: MPL-2.0
"""The morning brief's extra sections, its full text and its conversation.

The briefing job (`jobs.py`) gathers the Second Brain's day (`/v1/today`),
weather and sleep as before; this module adds, per user and only for the
sections they keep:

- `work`     — the phone's work-calendar events of today (`phone.py`);
- `dinner`   — tonight's dinner from the user's own Mealie menu (ERI Chef,
               per-person connector, read-only `menu` operation);
- `shopping` — how many items the Mealie shopping list holds (`lista_spesa`);
- `mail`     — important mail since yesterday (only with a mail connector).

Every source is best effort with a short timeout: a missing connector simply
leaves its section out, a failure never blocks the brief.

The full brief is posted, deterministically formatted, as an assistant
message of the user's «ERI Agenda» conversation (`channel_key`
`agenda:brief`, bound to the «ERI Agenda» agent when it exists): the push
notification stays short and opens that conversation, where the user can
reply («spostami la riunione delle 15»).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from . import phone

log = logging.getLogger("brain-assist.agenda")

AGENT_NAME = "ERI Agenda"
CHANNEL = "agenda"
CHANNEL_KEY = "agenda:brief"
_SOURCE_TIMEOUT_S = 10.0


def chef_slug() -> str:
    return (os.getenv("AGENDA_CHEF_SLUG") or "chef").strip() or "chef"


async def principal_for(uid: str) -> Any:
    """The user as a scheduled job acts for them (own scope, re-checked)."""
    from ..auth import Principal, current_scope
    p = Principal(user_id=uid, scopes=(uid,), token_name="job:briefing", declared_scope=uid)
    try:
        return await current_scope(p)
    except Exception:  # noqa: BLE001 - a removed user: their own scope, nothing else
        return p


# ── time formatting ─────────────────────────────────────────────────────────

def _hhmm(s: str, tz: Any) -> str:
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return s
    return (d.replace(tzinfo=tz) if d.tzinfo is None else d.astimezone(tz)).strftime("%H:%M")


def fmt_phone_event(ev: Dict[str, Any], tz: Any) -> str:
    if ev.get("all_day"):
        when = "tutto il giorno"
    else:
        when = _hhmm(ev["start"], tz) + (f"–{_hhmm(ev['end'], tz)}" if ev.get("end") else "")
    loc = f" @ {ev['location']}" if ev.get("location") else ""
    return f"{when} {ev['title']}{loc}"


# ── sources ─────────────────────────────────────────────────────────────────

async def _chef_tool(p: Any, op: str, args: Dict[str, Any]) -> Optional[str]:
    """Text of a read-only ERI Chef operation for this user, None without it."""
    from ..mcp_client import tools_for
    from ..tool_core import ToolContext
    name = f"oapi__{chef_slug()}__{op}"
    tool = next((t for t in tools_for(p, [name]) if t.name == name), None)
    if tool is None:
        return None
    text = await asyncio.wait_for(tool.handler(ToolContext(principal=p), args), timeout=_SOURCE_TIMEOUT_S)
    lines = (text or "").splitlines()
    if lines and lines[0].startswith("[") and "·" in lines[0]:
        return "\n".join(lines[1:]).strip()
    return None                       # «op: error …»: the connector failed


_DINNER = re.compile(r"^\s*-\s*(?:\[[^\]]*\]\s*)?cena:\s*(.+?)\s*(?:\(slug:[^)]*\))?\s*(?:—\s*(.*))?$",
                     re.I | re.M)
_TODO = re.compile(r"(\d+)\s+da prendere")


def parse_dinner(text: str) -> str:
    """«Risotto ai funghi» from the `menu` text; "" when nothing is planned."""
    names = []
    for m in _DINNER.finditer(text or ""):
        nm = m.group(1).strip()
        names.append(nm + (f" ({m.group(2).strip()})" if m.group(2) else ""))
    return ", ".join(names)


def parse_shopping(text: str) -> Optional[int]:
    if "Nessuna lista" in (text or ""):
        return 0
    m = _TODO.search(text or "")
    return int(m.group(1)) if m else None


async def _dinner(p: Any, day: date) -> Optional[str]:
    txt = await _chef_tool(p, "menu", {"dal": day.isoformat(), "al": day.isoformat()})
    return None if txt is None else parse_dinner(txt)


async def _shopping(p: Any) -> Optional[int]:
    txt = await _chef_tool(p, "lista_spesa", {})
    return None if txt is None else parse_shopping(txt)


async def _mail(p: Any, day: date) -> Optional[Dict[str, Any]]:
    """Important mail since yesterday: count and the first subjects."""
    from ..tool_core import REGISTRY, ToolContext, visible
    if "mail_triage" not in REGISTRY or not visible(["mail_triage"], p):
        return None
    from ..tools import mail as m
    accs, err = await m._accounts_for(ToolContext(principal=p), "")
    if err or not accs:
        return None
    rows, _errs = await asyncio.wait_for(m.triage(p.user_id, accs, day - timedelta(days=1), 25),
                                         timeout=30)
    imp = [r for r in rows if r.get("category") == "important"]
    return {"count": len(imp),
            "subjects": [f"{r['env'].sender()[:40]} — «{r['env'].subject[:80]}»" for r in imp[:3]]}


async def _safe(coro: Any, what: str) -> Any:
    try:
        return await coro
    except Exception as e:  # noqa: BLE001 - a section is a plus, never a blocker
        log.info("brief: %s not available (%s)", what, type(e).__name__)
        return None


async def extras(uid: str, now: datetime, sections: List[str], phone_calendar: bool,
                 consume: bool) -> Dict[str, Any]:
    """Facts of the extra sections, keyed as in the brief's facts. A key is
    absent when the user does not want the section or has no such source;
    `agenda_lavoro` is None when the phone sent nothing."""
    out: Dict[str, Any] = {}
    tz, day = now.tzinfo, now.date()
    if "work" in sections and phone_calendar:
        evs = phone.events_for(uid, day, tz, consume=consume)
        out["agenda_lavoro"] = None if evs is None else [fmt_phone_event(e, tz) for e in evs[:15]]
    elif consume:
        phone.forget(uid)             # uploaded but not wanted: dropped all the same
    p = await principal_for(uid)
    jobs: Dict[str, Any] = {}
    if "dinner" in sections:
        jobs["cena_stasera"] = _safe(_dinner(p, day), "dinner")
    if "shopping" in sections:
        jobs["lista_spesa"] = _safe(_shopping(p), "shopping list")
    if "mail" in sections:
        jobs["posta_importante"] = _safe(_mail(p, day), "mail")
        from ..mailclient.ai import brief as mail_ai_brief
        jobs["posta_ai"] = _safe(mail_ai_brief.facts(uid), "mail ai")
    for k, v in zip(jobs, await asyncio.gather(*jobs.values())):
        if v is not None:
            out[k] = v
    return out


# ── full text ───────────────────────────────────────────────────────────────

def render_full(f: Dict[str, Any], title: str) -> str:
    """The brief as posted in the «ERI Agenda» conversation (Markdown, no LLM:
    every line comes from the facts)."""
    out = [f"**{title}**", ""]

    def block(head: str, items: List[str], empty: str) -> None:
        out.append(head)
        out.extend(f"- {x}" for x in (items or [empty]))
        out.append("")

    if "agenda" in f:
        block("📅 **Oggi**", f["agenda"], "Nessun impegno in calendario.")
    if "agenda_lavoro" in f:
        if f["agenda_lavoro"] is None:
            block("💼 **Lavoro** (dal telefono)", [],
                  "Non ricevuto dal telefono stamattina: apri l'app ERI o controlla "  # speaker-name:allow (the app)
                  "Impostazioni → ERI Agenda.")
        else:
            block("💼 **Lavoro** (dal telefono)", f["agenda_lavoro"], "Nessun impegno.")
    if "task_scaduti" in f:
        items = [f"⚠️ {x}" for x in f["task_scaduti"]] + list(f.get("task_in_scadenza_7g") or [])[:5]
        n = f.get("task_aperti")
        block("✅ **Task**" + (f" ({n} aperti)" if n else ""), items, "Niente di scaduto o in scadenza.")
    if f.get("task_assegnati_a_te"):
        block("👥 **Assegnati a te** (liste condivise)", f["task_assegnati_a_te"], "")
    reminders = [f"🎂 {x}" for x in f.get("compleanni_oggi") or []] + list(f.get("promemoria_7g") or [])
    if ("compleanni_oggi" in f or "promemoria_7g" in f) and reminders:
        block("🔔 **Promemoria**", reminders, "")
    if f.get("meteo"):
        out += [f"🌤️ **Meteo**: {f['meteo']}", ""]
    if "cena_stasera" in f:
        out += [f"🍽️ **Cena**: {f['cena_stasera'] or 'niente in menu per stasera'}", ""]
    if "lista_spesa" in f:
        n = f["lista_spesa"]
        out += ["🛒 **Spesa**: " + (f"{n} cose da prendere" if n else "lista vuota"), ""]
    if "posta_importante" in f:
        pm = f["posta_importante"]
        if pm["count"]:
            block(f"✉️ **Posta importante** ({pm['count']})", pm["subjects"], "")
        else:
            out += ["✉️ **Posta**: niente di importante da ieri", ""]
    if f.get("posta_ai"):
        pa = f["posta_ai"]
        out += ["🤖 **Posta, in attesa di te**: " + ", ".join(x for x in (
            f"{pa['needs_reply']} da rispondere" if pa.get("needs_reply") else "",
            f"{pa['extract']} proposte (date, task, impegni)" if pa.get("extract") else "") if x), ""]
    if f.get("sonno"):
        out += [f"😴 **Sonno**: {f['sonno']}", ""]
    if "lavoro_ticket" in f:
        out += [work_block(f["lavoro_ticket"]), ""]
    if f.get("errori_fonti"):
        out += ["_Non raggiungibili: " + ", ".join(f["errori_fonti"]) + "._", ""]
    out.append("_Rispondimi qui per organizzare la giornata, spostare un impegno o aggiungere un task._")
    return "\n".join(out).strip()


def work_block(items: List[str]) -> str:
    """The brief's work block (SPEC §71): posted in the app's conversation
    only, and left out of the model's context of later turns."""
    return "\n".join(["🧩 **Lavoro**"] + [f"- {x}" for x in (items or ["Nessun ticket aperto per te."])])


def fallback_short(f: Dict[str, Any]) -> str:
    """The notification body when the LLM is down: a few compact lines."""
    lines = []
    if f.get("agenda"):
        lines.append("Agenda: " + "; ".join(f["agenda"][:4]))
    if f.get("agenda_lavoro"):
        lines.append("Lavoro: " + "; ".join(f["agenda_lavoro"][:4]))
    if f.get("task_scaduti"):
        lines.append("Task scaduti: " + "; ".join(f["task_scaduti"][:3]))
    if f.get("task_in_scadenza_7g"):
        lines.append("In scadenza: " + "; ".join(f["task_in_scadenza_7g"][:3]))
    if f.get("task_assegnati_a_te"):
        lines.append("Assegnati a te: " + "; ".join(f["task_assegnati_a_te"][:3]))
    if f.get("compleanni_oggi"):
        lines.append("Compleanni: " + ", ".join(f["compleanni_oggi"]))
    if f.get("meteo"):
        lines.append("Meteo: " + f["meteo"].splitlines()[0][:160])
    if f.get("cena_stasera"):
        lines.append("Cena: " + f["cena_stasera"])
    if f.get("lista_spesa"):
        lines.append(f"Spesa: {f['lista_spesa']} cose da prendere")
    if (f.get("posta_importante") or {}).get("count"):
        lines.append(f"Posta importante: {f['posta_importante']['count']}")
    if f.get("sonno"):
        lines.append("Sonno: " + f["sonno"])
    return "\n".join(lines) or "Niente in agenda oggi."


# ── conversation ────────────────────────────────────────────────────────────

async def agent_id_for(uid: str) -> Optional[str]:
    """The «ERI Agenda» agent this user may use (own, shared or public)."""
    try:
        from ..agents import service as agents
        from ..history import service as history
        acc = await history.access(await principal_for(uid))
        for a in agents.store().list(list(acc.owners), include_public=True, viewer=acc.user_id):
            if a.get("name") == AGENT_NAME and agents.can_use(a, acc):
                return a["id"]
    except Exception:  # noqa: BLE001 - without the agent the conversation is plain ERI
        log.info("brief: agent lookup failed for %s", uid)
    return None


async def post(uid: str, title: str, text: str, day: date,
               context_omit: Optional[List[str]] = None) -> Optional[str]:
    """Append the brief to the user's «ERI Agenda» conversation (created on
    first use). Returns its id, None if the history is unavailable."""
    from ..history import service as history
    from . import prefs
    try:
        st = history.store()
        conv = st.latest_by_key(uid, CHANNEL_KEY)
        aid = await agent_id_for(uid)
        if conv is None or conv.get("read_only"):
            conv = st.create_conversation(uid, CHANNEL, title=AGENT_NAME, title_source="user",
                                          channel_key=CHANNEL_KEY, category="chat",
                                          meta={"agent_id": aid} if aid else {})
        elif aid and not (conv.get("meta") or {}).get("agent_id"):
            # the agent was registered after the conversation was created
            st.update_conversation(conv["id"], {"meta": {**(conv.get("meta") or {}), "agent_id": aid}})
        meta: Dict[str, Any] = {"kind": "agenda_brief", "date": day.isoformat(), "title": title}
        if context_omit:
            meta["context_omit"] = list(context_omit)       # SPEC §71: work never feeds a later turn
        st.add_message(conv["id"], "assistant", text, conv.get("current_leaf_id"), channel=CHANNEL,
                       meta=meta)
    except Exception:  # noqa: BLE001 - the notification still goes out
        log.exception("brief: not stored in the conversation of %s", uid)
        return None
    if prefs.get(uid).get("conversation_id") != conv["id"]:
        await prefs.remember_conversation(uid, conv["id"])
    return conv["id"]
