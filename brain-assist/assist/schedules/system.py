# SPDX-License-Identifier: MPL-2.0
"""The list of every recurring or proactive job of the system, for ONE person (SPEC §876, design 2026-12-11
unified schedules, phase 1 «See»). Read-only: nothing here runs, edits or sends anything.

Four families, one shape (`item`):

- `system`: jobs the host cron (or an in-process worker) runs for the person: the morning briefing, the ERI News
  edition and poll, birthdays, the weekly self-review. Shown, NOT editable here (`read_only`); `edit` points to the
  settings that already control them. Install-wide jobs (mail auto-reply, retention, backups...) are listed only
  for an administrator (`scope: operator`).
- `schedule`: the person's own scheduled tasks (SPEC §20), including the ones they created in a work space.
- `routine`: routines of work-space projects that the person created (SPEC §106.2).
- `code_schedule`: scheduled ERI Code sessions (SPEC §803), only while `CODE_SCHEDULES` is on.

Isolation: every read is keyed by the person. A routine or task of a work space is listed only for the member
who created it (`run_as`), never for the other members of the space. Nothing of another person's preferences,
state file entries or last-run details reaches the item: the host jobs' last outcome is the job's, not a
person's, and carries status and time only.

The host crontab lives outside this repository, so the cadence of a host job is the DOCUMENTED default
(`cadence_source: documented`); a person's own time and days are read live from their settings.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from ..lang import default_lang, person_language

LIST_ENV = "AUTOMATIONS_LIST_ENABLED"

# The documented host cron of the briefing: every 15 minutes in the hours 6-10, so the last tick is 10:45.
TICK_WINDOW = ("06:00", "10:45")

_T: Dict[str, Dict[str, str]] = {
    "briefing": {"en": "Morning briefing", "it": "Briefing del mattino", "fr": "Briefing du matin"},
    "briefing_d": {"en": "Your agenda summary, sent at the time you chose.",
                   "it": "Il riepilogo della tua agenda, all'ora che hai scelto.",
                   "fr": "Le résumé de votre agenda, à l'heure choisie."},
    "news": {"en": "ERI News edition", "it": "Edizione di ERI News", "fr": "Édition d'ERI News"},
    "news_d": {"en": "The morning and evening newsletter built from your feeds.",
               "it": "La newsletter del mattino e della sera dai tuoi feed.",
               "fr": "La lettre du matin et du soir tirée de vos flux."},
    "news_poll": {"en": "ERI News feed reading", "it": "Lettura dei feed di ERI News",
                  "fr": "Lecture des flux d'ERI News"},
    "news_poll_d": {"en": "Reads and sorts the feeds; sends nothing by itself.",
                    "it": "Legge e ordina i feed; non invia nulla da sola.",
                    "fr": "Lit et trie les flux ; n'envoie rien seule."},
    "birthdays": {"en": "Birthday reminders", "it": "Promemoria dei compleanni", "fr": "Rappels d'anniversaires"},
    "birthdays_d": {"en": "A short message on the day a contact has a birthday.",
                    "it": "Un breve messaggio il giorno del compleanno di un contatto.",
                    "fr": "Un court message le jour de l'anniversaire d'un contact."},
    "review": {"en": "Weekly self-review", "it": "Revisione settimanale", "fr": "Revue hebdomadaire"},
    "review_d": {"en": "How {name} did this week and what to fix.",
                 "it": "Come è andata {name} questa settimana e cosa correggere.",
                 "fr": "Comment {name} s'est comporté cette semaine et quoi corriger."},
    "autoreply": {"en": "Mail auto-reply", "it": "Risposta automatica alla posta", "fr": "Réponse automatique au courrier"},
    "autoreply_d": {"en": "Install-wide: answers mail sent to the assistant mailbox.",
                    "it": "Per l'intera installazione: risponde alla posta della casella dell'assistente.",
                    "fr": "Pour toute l'installation : répond au courrier de la boîte de l'assistant."},
    "monica": {"en": "Matrix to contacts sync", "it": "Sincronizzazione Matrix verso i contatti",
               "fr": "Synchronisation Matrix vers les contacts"},
    "monica_d": {"en": "Install-wide: writes facts from allowed 1:1 chats.",
                 "it": "Per l'intera installazione: scrive fatti dalle chat 1:1 consentite.",
                 "fr": "Pour toute l'installation : écrit des faits depuis les conversations 1:1 autorisées."},
    "retention": {"en": "Data retention", "it": "Conservazione dei dati", "fr": "Conservation des données"},
    "retention_d": {"en": "Install-wide: expires raw call and diary data.",
                    "it": "Per l'intera installazione: fa scadere i dati grezzi di chiamate e diario.",
                    "fr": "Pour toute l'installation : fait expirer les données brutes d'appels et de journal."},
    "backup": {"en": "Agents backup", "it": "Copia di sicurezza degli agenti", "fr": "Sauvegarde des agents"},
    "backup_d": {"en": "Install-wide: copies each person's agents to their own storage.",
                 "it": "Per l'intera installazione: copia gli agenti di ciascuno nel suo spazio.",
                 "fr": "Pour toute l'installation : copie les agents de chacun dans son espace."},
    "routine": {"en": "Routine", "it": "Routine", "fr": "Routine"},
}


def enabled() -> bool:
    return os.getenv("AUTOMATIONS_LIST_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _tx(key: str, lang: str) -> str:
    d = _T[key]
    return d.get(lang) or d["en"]


def _lang(person: str) -> str:
    try:
        v = person_language(person)
    except Exception:  # noqa: BLE001 - a label must never break the list
        v = default_lang()
    return v if v in ("it", "en", "fr") else "en"


def _tz() -> ZoneInfo:
    from . import runner
    try:
        return ZoneInfo(runner.cfg()["tz"])
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _iso(ts: Optional[float], tz: ZoneInfo) -> Optional[str]:
    return datetime.fromtimestamp(ts, tz).isoformat() if ts else None


def _hhmm(s: Any) -> Optional[tuple]:
    try:
        h, m = str(s).split(":")
        if 0 <= int(h) < 24 and 0 <= int(m) < 60:
            return int(h), int(m)
    except ValueError:
        pass
    return None


def next_daily(now: datetime, hhmm: str, days: Optional[List[int]] = None, skip_today: bool = False) -> Optional[float]:
    """The next local `hhmm` strictly after `now` on one of `days` (0 = Monday; None = every day), epoch."""
    hm = _hhmm(hhmm)
    if hm is None:
        return None
    for add in range(0, 8):
        if add == 0 and skip_today:
            continue
        d = (now + timedelta(days=add)).replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
        if d <= now:
            continue
        if days is None or d.weekday() in days:
            return d.timestamp()
    return None


def _item(**kw: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {"scope": "person", "read_only": False, "enabled": None, "cadence": None,
                            "cadence_source": None, "next_run": None, "next_run_local": None,
                            "next_run_precision": None, "last_run_at": None, "last_status": None,
                            "delivery": [], "state": {}, "edit": None, "warnings": []}
    base.update(kw)
    return base


def _category_channels(person: str, category: str) -> List[str]:
    """Where a notification of `category` goes for this person (their Settings > Notifications choice)."""
    from .. import notify
    ch = notify.user_prefs(person)["categories"].get(category, "push")
    return ["push", "whatsapp"] if ch == "both" else [ch]


def _host_last(name: str) -> Dict[str, Any]:
    from .. import jobs
    r = jobs.last_results().get(name) or {}
    # status and time only: the detail text of a host job names the people it served
    return {"last_run_at": r.get("at"), "last_status": r.get("status")}


def _system(name: str, label: str, desc: str, **kw: Any) -> Dict[str, Any]:
    return _item(id=f"system:{name}", kind="system", name=label, description=desc, read_only=True,
                 defined_in={"layer": "host_cron", "job": name, "module": "assist/jobs.py"},
                 executor={"type": "builtin", "name": name, "model_calls": kw.pop("model_calls", 1),
                           "tools": False}, **kw)


def _briefing(person: str, now: datetime, tz: ZoneInfo, lang: str) -> Optional[Dict[str, Any]]:
    from .. import jobs, notify
    from ..agenda import prefs as agenda_prefs
    if person not in jobs.briefing_candidates({}):
        return None
    pr = agenda_prefs.get(person)
    due = notify.user_prefs(person)["briefing_time"]
    st = jobs._load_state()
    iso = now.date().isoformat()
    sent_today = (st.get("briefing_sent") or {}).get(person) == iso
    pending = person in (st.get("briefing_pending") or {})
    nxt = next_daily(now, due, pr["days"], skip_today=sent_today)
    warns = []
    if _hhmm(due) and _hhmm(due) > tuple(int(x) for x in TICK_WINDOW[1].split(":")):
        warns.append("time_after_last_tick")             # G1b: the documented ticks stop at 10:45
    return _system("briefing", _tx("briefing", lang), _tx("briefing_d", lang), enabled=True,
                   cadence="every 15 minutes between 06:00 and 10:45 (host cron); sent once your time has passed",
                   cadence_source="documented", next_run=nxt, next_run_local=_iso(nxt, tz),
                   next_run_precision="tick_15min", delivery=_category_channels(person, "briefing") + ["chat"],
                   state={"time": due, "days": pr["days"], "sections": pr["sections"],
                          "sent_today": sent_today, "pending_retry": pending},
                   edit={"where": "settings", "section": "proattivo", "api": "PUT /v1/agenda/prefs"},
                   warnings=warns, **_host_last("briefing"))


def _news(person: str, now: datetime, tz: ZoneInfo, lang: str) -> List[Dict[str, Any]]:
    from ..news import prefs as news_prefs
    pr = news_prefs.get(person)
    if not pr["enabled"]:
        return []
    st = _state()
    iso = now.date().isoformat()
    eds, nxt = [], []
    for e in pr["editions"]:
        sent = (st.get("news_sent") or {}).get(f"{person}:{e['key']}") == iso
        eds.append({"key": e["key"], "time": e["time"], "enabled": e["enabled"], "sent_today": sent})
        if e["enabled"]:
            n = next_daily(now, e["time"], None, skip_today=sent)
            if n:
                nxt.append(n)
    first = min(nxt) if nxt else None
    edit = {"where": "tab", "tab": "news", "api": "PUT /v1/news/prefs"}
    digest = _system("news-digest", _tx("news", lang), _tx("news_d", lang), enabled=any(e["enabled"] for e in eds),
                     cadence="every 15 minutes (host cron); an edition is sent once its time has passed, up to 3 hours late",
                     cadence_source="documented", next_run=first, next_run_local=_iso(first, tz),
                     next_run_precision="tick_15min", delivery=_category_channels(person, "briefing") + ["chat"],
                     state={"editions": eds, "pending_retry": any(k.startswith(f"{person}:")
                                                                 for k in (st.get("news_pending") or {}))},
                     edit=edit, **_host_last("news-digest"))
    poll = _system("news-poll", _tx("news_poll", lang), _tx("news_poll_d", lang), enabled=True,
                   cadence="hourly at minute 07 (host cron)", cadence_source="documented",
                   delivery=[], edit=edit, model_calls=0, **_host_last("news-poll"))
    return [digest, poll]


def _state() -> Dict[str, Any]:
    from .. import jobs
    return jobs._load_state()


def _birthdays(person: str, lang: str) -> Optional[Dict[str, Any]]:
    from .. import jobs, owner
    if person not in jobs._users({}, "BIRTHDAY_USERS", owner.user_id()):
        return None
    return _system("compleanni", _tx("birthdays", lang), _tx("birthdays_d", lang), enabled=True,
                   cadence="daily at 13:00 (host cron)", cadence_source="documented",
                   delivery=_category_channels(person, "reminder"),
                   state={"recipients": "set by the operator (BIRTHDAY_USERS)"},
                   edit={"where": "operator", "env": "BIRTHDAY_USERS"}, **_host_last("compleanni"))


def _self_review(person: str, tz: ZoneInfo, lang: str) -> Dict[str, Any]:
    from ..speaker import speaker_name
    from ..selfreview import review
    s = review.public_settings(person)
    on = s["mode"] != "off"
    return _system("self-review", _tx("review", lang), _tx("review_d", lang).replace("{name}", speaker_name(person)), enabled=on,
                   cadence="every 15 minutes (host cron); runs once a week at the person's day and time",
                   cadence_source="documented", next_run=s["next"], next_run_local=_iso(s["next"], tz),
                   next_run_precision="tick_15min" if on else None, delivery=["push"],
                   state={"mode": s["mode"], "day": s["day"], "time": s["time"]},
                   edit={"where": "tab", "tab": "self-review", "api": "PUT /v1/self-review/settings"},
                   **_host_last("self-review"))


def _operator(lang: str) -> List[Dict[str, Any]]:
    out = []
    for name, tk, mode_env, cadence, delivery in (
            ("mail-autoreply", "autoreply", "MAIL_AUTOREPLY_MODE", "every 5 minutes (host cron)", ["mail"]),
            ("matrix-monica", "monica", "MATRIX_MONICA_MODE", "daily at 04:15 (host cron)", ["push"]),
            ("retention", "retention", "RETENTION_MODE", "daily at 06:20 (host cron)", []),
            ("agents-backup", "backup", None, "daily at 03:23 (host cron)", [])):
        mode = (os.getenv(mode_env, "").strip().lower() or "dry_run") if mode_env else None
        if name == "mail-autoreply":
            # what the job really runs: the admin-page value, then the legacy-prefixed variable;
            # anything but `live` is a dry run
            from .. import mail_autoreply
            mode = "live" if mail_autoreply.mode() == "live" else "dry_run"
        it = _system(name, _tx(tk, lang), _tx(tk + "_d", lang), scope="operator", enabled=None,
                     cadence=cadence, cadence_source="documented", delivery=delivery,
                     state={"mode": mode} if mode else {},
                     edit={"where": "operator", "env": mode_env} if mode_env else None,
                     model_calls=0 if name in ("retention", "agents-backup") else 1, **_host_last(name))
        out.append(it)
    return out


def system_items(person: str, *, admin: bool = False) -> List[Dict[str, Any]]:
    """The host-cron and worker jobs that concern `person` (plus the install-wide ones for an administrator)."""
    tz = _tz()
    now = datetime.now(tz)
    lang = _lang(person)
    out: List[Dict[str, Any]] = []
    b = _briefing(person, now, tz, lang)
    if b:
        out.append(b)
    out.extend(_news(person, now, tz, lang))
    bd = _birthdays(person, lang)
    if bd:
        out.append(bd)
    out.append(_self_review(person, tz, lang))
    if admin:
        out.extend(_operator(lang))
    return out


# ── the person's own schedulers ─────────────────────────────────────────────

def _executor(agent_id: Optional[str]) -> Dict[str, Any]:
    a = (agent_id or "").strip()
    if not a:
        return {"type": "eri"}
    if a.startswith("crew:"):
        return {"type": "crew", "id": a[5:]}
    return {"type": "agent", "id": a}


def _schedule_item(s: Dict[str, Any], tz: ZoneInfo) -> Dict[str, Any]:
    from . import delivery
    cid = s.get("conversation_id")
    work = bool(s.get("space_id"))
    return _item(id=f"schedule:{s['id']}", kind="schedule", name=s["name"], description=None,
                 defined_in={"layer": "scheduler", "store": "schedules", "id": s["id"]},
                 executor=_executor(s.get("agent_id")), enabled=bool(s.get("enabled")),
                 cadence=s.get("cron"), cadence_source="stored", next_run=s.get("next_run"),
                 next_run_local=_iso(s.get("next_run"), tz),
                 next_run_precision="exact" if s.get("enabled") and s.get("next_run") else None,
                 last_run_at=s.get("last_run_at"), last_status=s.get("last_status"),
                 delivery=delivery.effective(s) if delivery.enabled() else ["chat", "push"],
                 state={"notify": s.get("notify"), **({"space_id": s["space_id"]} if work else {})},
                 edit={"where": "scheduled_tasks", "api": f"/v1/schedules/{s['id']}",
                       "deep_link": f"brain://chat/{cid}" if cid else None})


def _routine_item(s: Dict[str, Any], tz: ZoneInfo) -> Dict[str, Any]:
    tpl = s.get("template") or {}
    return _item(id=f"routine:{s['id']}", kind="routine", name=s["name"], description=None,
                 defined_in={"layer": "scheduler", "store": "schedules", "id": s["id"],
                             "space_id": s.get("space_id"), "project_id": s.get("project_id")},
                 executor={"type": "routine", "agent": tpl.get("agent_id") or None},
                 enabled=bool(s.get("enabled")), cadence=s.get("cron"), cadence_source="stored",
                 next_run=s.get("next_run"), next_run_local=_iso(s.get("next_run"), tz),
                 next_run_precision="exact" if s.get("enabled") and s.get("next_run") else None,
                 last_run_at=s.get("last_run_at"), last_status=s.get("last_status"), delivery=["push"],
                 state={"space_id": s.get("space_id"), "project_id": s.get("project_id")},
                 edit={"where": "work_project_routines",
                       "api": f"/v1/app/spaces/{s.get('space_id')}/projects/{s.get('project_id')}/routines/{s['id']}"})


def user_items(person: str, space_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """The person's scheduled tasks and routines. `space_id`: only that work space's (a work-space principal);
    None: the personal ones plus the ones created in any of their work spaces."""
    from . import store
    tz = _tz()
    out: List[Dict[str, Any]] = []
    if space_id is None:
        for s in store.list_for(person):
            out.append(_schedule_item(s, tz))
    for s in store.member_rows(person, space_id):
        out.append(_routine_item(s, tz) if s.get("kind") == "routine" else _schedule_item(s, tz))
    return out


def code_items(person: str) -> List[Dict[str, Any]]:
    from ..code import scheduled
    if not scheduled.enabled():
        return []
    tz = _tz()
    out = []
    for s in scheduled._rows("SELECT * FROM code_schedules WHERE owner=? AND status!='cancelled' ORDER BY created_at",
                             (person,)):
        out.append(_item(id=f"code:{s['id']}", kind="code_schedule", name=s["name"], description=None,
                         defined_in={"layer": "code_scheduler", "store": "code_schedules", "id": s["id"]},
                         executor={"type": "code_session", "mode": "plan", "model": s.get("model")},
                         enabled=s.get("status") == "active", cadence=s.get("cron"), cadence_source="stored",
                         next_run=s.get("next_run"), next_run_local=_iso(s.get("next_run"), tz),
                         next_run_precision="exact" if s.get("status") == "active" and s.get("next_run") else None,
                         last_run_at=s.get("last_run_at"), last_status=s.get("last_status"), delivery=["push"],
                         state={"status": s.get("status"), "notify": s.get("notify")},
                         edit={"where": "eri_code", "api": f"/v1/code/schedules/{s['id']}"}))
    return out


def catalogue(person: str, *, admin: bool = False, space_id: Optional[str] = None) -> Dict[str, Any]:
    """Everything for `person`. A work-space principal (`space_id`) sees only that space's rows."""
    items: List[Dict[str, Any]] = []
    if space_id is None:
        items.extend(system_items(person, admin=admin))
    items.extend(user_items(person, space_id))
    if space_id is None:
        items.extend(code_items(person))
    counts: Dict[str, int] = {}
    for it in items:
        counts[it["kind"]] = counts.get(it["kind"], 0) + 1
    return {"automations": items, "counts": counts, "timezone": str(_tz()), "generated_at": time.time(),
            "sources": {"host_cron": "documented", "code_schedules": "on" if _code_on() else "off"}}


def _code_on() -> bool:
    from ..code import scheduled
    return scheduled.enabled()
