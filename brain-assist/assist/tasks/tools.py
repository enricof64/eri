# SPDX-License-Identifier: AGPL-3.0-only
"""The assistant's task tools on the TaskBackend (SPEC §36.6).

`task_list`, `task_add`, `task_update` keep their names and registration
(tools/brain_tools.py, tools/agenda.py) and run on the caller's own task
store (CalDAV, or their own Vikunja). A task is named by its `ref` («[a1b2c3]»): the same short handle
the ERI Task app shows and sends («Chiedi a ERI»).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from ..dates import tz as home_tz
from ..errors import ApiError
from . import service, shared
from .model import Task, TaskList, parse_when

PRIO_WORDS = {"alta": 3, "high": 3, "urgente": 3, "media": 2, "medium": 2, "normale": 2,
              "bassa": 1, "low": 1, "nessuna": 0, "none": 0}
# Logged as a failure (`report(err="tasks.not_linked")`, brain_tools.not_linked).
# The text says plainly that nothing was saved: without it the model offered a
# calendar draft instead and asked to confirm a reminder that never existed.
NOT_LINKED = ("No task store is linked for you: nothing was read or saved. Tell the user just "
              "that, with no drafts or confirmation requests: they can link Nextcloud/CalDAV (or "
              "the «Attività» connector) in Impostazioni → Moduli collegati.")


def _prio(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    if isinstance(v, int) and not isinstance(v, bool):
        return max(0, min(3, v))
    return PRIO_WORDS.get(str(v).strip().lower().lstrip("!"))


def _due(args: Dict[str, Any]) -> Optional[str]:
    d = str(args.get("due_date") or "").strip()
    t = str(args.get("time") or "").strip()
    if not d:
        return None
    if "T" in d or not t:
        return d
    return f"{d}T{t[:5]}:00"


def fmt_due(t: Task) -> str:
    if not t.due:
        return ""
    tz = home_tz()
    w = parse_when(t.due, tz)
    if isinstance(w, datetime):
        return f" (scade {w.strftime('%d/%m %H:%M')})"
    return f" (scade {w.strftime('%d/%m')})"


def line(t: Task, list_name: str = "", names: Optional[Dict[str, str]] = None,
         me: str = "") -> str:
    """`names` (user id → display name) only for a shared list: then who
    the task is assigned to, who created / completed it."""
    bits = [f"[{t.ref}] {t.title}{fmt_due(t)}"]
    if names is not None:
        def who(u: str) -> str:
            return "te" if u == me else names.get(u, u)
        if t.assigned_to:
            bits.append(f"→ {who(t.assigned_to)}")
        if t.done and t.completed_by:
            bits.append(f"(completato da {who(t.completed_by)})")
        elif t.done and t.completed_ext:
            bits.append("(completato da un'altra app)")
        elif t.created_by and t.created_by != me:
            bits.append(f"(aggiunto da {who(t.created_by)})")
        elif t.created_ext:
            bits.append("(aggiunto da un'altra app)")
    if t.priority == 3:
        bits.append("!alta")
    if t.labels:
        bits.append(" ".join(f"#{x}" for x in t.labels[:4]))
    if t.rrule:
        bits.append("↻")
    if list_name:
        bits.append(f"· {list_name}")
    if t.parent_uid:
        bits.append("(sottotask)")
    return " ".join(bits)


_ME = ("me", "io", "a me", "mio", "mie", "miei", "mia")


async def _names(ctx: service.Ctx, lists: List[TaskList]) -> Dict[str, Dict[str, str]]:
    """list id → {user id: display name} for the shared lists."""
    out: Dict[str, Dict[str, str]] = {}
    await shared.decorate(ctx, lists)
    for tl in lists:
        if shared.is_shared(tl):
            out[tl.id] = {m["user_id"]: m["display_name"] for m in tl.members if m.get("user_id")}
    return out


async def pick_list(ctx: service.Ctx, lists: List[TaskList], name: str = "",
                    shared_with: str = "") -> Tuple[Optional[TaskList], str]:
    """A list by name («Casa») and/or by who it is shared with («Bob»).
    Returns (list, "") or (None, a sentence for the model)."""
    cands = lists
    if shared_with:
        await shared.decorate(ctx, lists)
        person = await shared.match_person(shared_with)
        if person is None:
            return None, f"Non conosco «{shared_with}» fra le persone di casa."
        cands = [tl for tl in lists if shared.is_shared(tl)
                 and person in shared.active_ids(tl.members)]
        if not cands:
            return None, f"Nessuna lista condivisa con {await shared.display_name(person)}."
        if not name:
            if len(cands) == 1:
                return cands[0], ""
            return None, (f"Liste condivise con {await shared.display_name(person)}: "
                          + ", ".join(tl.name for tl in cands) + ". Quale?")
    n = name
    for pre in ("lista condivisa ", "lista "):
        if service.fold(n).startswith(pre):
            n = n[len(pre):]
    hit = service.match_list(cands, n)
    if hit is None:
        return None, f"Nessuna lista «{name}». Liste: " + ", ".join(tl.name for tl in lists)
    return hit, ""


async def _person_on(ctx: service.Ctx, tl: Optional[TaskList], text: str) -> Tuple[Optional[str], str]:
    """«Bob» / «me» → user id among the members of shared list `tl`."""
    f = service.fold(text)
    if f in _ME:
        return ctx.user_id, ""
    if tl is None or not shared.is_shared(tl):
        return None, "Si può assegnare un task solo in una lista condivisa (dimmi quale)."
    if not tl.members:
        await shared.decorate(ctx, [tl])
    person = await shared.match_person(text, among=shared.active_ids(tl.members))
    if person is None:
        names = ", ".join(m["display_name"] for m in tl.members if m.get("user_id") and not m.get("pending"))
        return None, f"«{text}» non è fra i membri della lista {tl.name} ({names})."
    return person, ""


async def list_text(ctx: service.Ctx, args: Dict[str, Any]) -> str:
    tz = home_tz()
    now = datetime.now(tz)
    lists, tasks = await service.all_tasks(ctx)
    names = {tl.id: tl.name for tl in lists}
    want_list = str(args.get("list") or "").strip()
    shared_with = str(args.get("shared_with") or "").strip()
    if want_list or shared_with:
        hit, err = await pick_list(ctx, lists, want_list, shared_with)
        if hit is None:
            return err
        tasks = [t for t in tasks if t.list_id == hit.id]
    people = await _names(ctx, lists) if any(shared.is_shared(tl) for tl in lists) else {}
    assigned = str(args.get("assigned") or "").strip()
    if assigned:
        if service.fold(assigned) in _ME:
            who = ctx.user_id
        else:
            who = await shared.match_person(assigned)
            if who is None:
                return f"Non conosco «{assigned}» fra le persone di casa."
        tasks = [t for t in tasks if t.assigned_to == who]
    if not args.get("include_done"):
        tasks = [t for t in tasks if not t.done]
    q = service.fold(str(args.get("query") or ""))
    if q:
        tasks = [t for t in tasks if q in service.fold(t.title + " " + t.notes + " " + " ".join(t.labels))]
    when = str(args.get("when") or "").strip().lower()
    if when in ("today", "oggi"):
        tasks = [t for t in tasks if service.is_overdue(t, now, tz)
                 or (service.due_key(t, tz) and service.due_key(t, tz).date() <= now.date())]
    elif when in ("overdue", "scaduti"):
        tasks = [t for t in tasks if service.is_overdue(t, now, tz)]
    elif when in ("week", "settimana"):
        tasks = [t for t in tasks if service.due_key(t, tz)
                 and (service.due_key(t, tz) - now).days < 7]
    from ..tools import report          # late: tools/ imports this module
    report(results=len(tasks))          # the step timeline shows the count (SPEC §23)
    if not tasks:
        return ("Nessun task aperto." if not (q or when or want_list or shared_with or assigned)
                else "Nessun task trovato.")
    far = datetime(9999, 1, 1, tzinfo=tz)
    tasks.sort(key=lambda t: (-t.priority, service.due_key(t, tz) or far, t.title.casefold()))
    show = tasks[:25]
    many = len({t.list_id for t in show}) > 1
    out = [line(t, names.get(t.list_id, "") if many else "", people.get(t.list_id), ctx.user_id)
           for t in show]
    more = f"\n(+{len(tasks) - 25} altri)" if len(tasks) > 25 else ""
    return f"{len(tasks)} task:\n" + "\n".join(out) + more


async def add_text(ctx: service.Ctx, args: Dict[str, Any]) -> str:
    title = str(args.get("title") or "").strip()
    if not title:
        return "Serve un titolo."
    raw: Dict[str, Any] = {"title": title}
    due = _due(args)
    if due:
        raw["due"] = due
    if args.get("description"):
        raw["notes"] = str(args["description"])
    p = _prio(args.get("priority"))
    if p is not None:
        raw["priority"] = p
    if args.get("labels"):
        ls = args["labels"]
        raw["labels"] = ls if isinstance(ls, list) else [x for x in str(ls).replace(",", " ").split()]
    if args.get("repeat"):
        raw["rrule"] = str(args["repeat"])
    if isinstance(args.get("reminder_min"), int) and raw.get("due"):
        raw["reminders"] = [{"before_min": args["reminder_min"]}]
    lists = await ctx.backend.lists()
    list_id = None
    target: Optional[TaskList] = None
    if args.get("list") or args.get("shared_with"):
        target, err = await pick_list(ctx, lists, str(args.get("list") or ""), str(args.get("shared_with") or ""))
        if target is None:
            return err
        list_id = target.id
    if args.get("assign_to"):
        if target is None and service.fold(str(args["assign_to"])) not in _ME:
            # «assegna a Bob» without a list: the one list shared with her
            target, err = await pick_list(ctx, lists, "", str(args["assign_to"]))
            if target is None:
                return err
            list_id = target.id
        who, err = await _person_on(ctx, target, str(args["assign_to"]))
        if who is None:
            return err
        raw["assigned_to"] = who
    if args.get("parent"):
        parent = await service.find_by_ref(ctx, str(args["parent"]))
        if parent is None:
            return f"Task padre {args['parent']} non trovato."
        raw["parent_uid"] = parent.uid
        list_id = list_id or parent.list_id
    if list_id is None:
        list_id = (await service.default_list(ctx, lists)).id
    try:
        t = await service.create(ctx, list_id, raw)
    except ApiError as e:
        return f"Non ho creato il task: {e.message}"
    tl = next((x for x in lists if x.id == t.list_id), None)
    people = (await _names(ctx, [tl])).get(tl.id) if tl is not None and shared.is_shared(tl) else None
    return f"Task creato: {line(t, tl.name if tl else '', people, ctx.user_id)}."


async def update_text(ctx: service.Ctx, args: Dict[str, Any]) -> str:
    ref = str(args.get("id") or "").strip()
    if not ref:
        return "Serve il riferimento del task (quello fra parentesi quadre in task_list)."
    cur = await service.find_by_ref(ctx, ref)
    if cur is None:
        return f"Task {ref} non trovato."
    raw: Dict[str, Any] = {}
    if args.get("title"):
        raw["title"] = str(args["title"]).strip()
    if args.get("done") is not None:
        raw["done"] = bool(args["done"])
    due = _due(args)
    if due:
        raw["due"] = due
    elif args.get("time") and cur.due:
        raw["due"] = f"{cur.due[:10]}T{str(args['time'])[:5]}:00"
    if args.get("clear_due"):
        raw["due"] = None
    p = _prio(args.get("priority"))
    if p is not None:
        raw["priority"] = p
    if args.get("notes") is not None and args.get("notes") != "":
        raw["notes"] = str(args["notes"])
    tl = None
    if args.get("assign_to"):
        a = str(args["assign_to"]).strip()
        if service.fold(a) in ("nessuno", "none", "-", "togli"):
            raw["assigned_to"] = None
        else:
            lists = await ctx.backend.lists()
            tl = next((x for x in lists if x.id == cur.list_id), None)
            who, err = await _person_on(ctx, tl, a)
            if who is None:
                return err
            raw["assigned_to"] = who
    if not raw:
        return "Cosa cambio? done, due_date, time, title, priority, notes o assign_to."
    try:
        t = await service.update(ctx, cur.list_id, cur.id, raw)
    except ApiError as e:
        return f"Non ho aggiornato il task: {e.message}"
    if raw.get("done") and not t.done:
        return f"Fatto: «{t.title}» si ripete, prossima scadenza{fmt_due(t) or ' —'}."
    what = "completato" if t.done else "aggiornato"
    people = None
    if "assigned_to" in raw:
        if tl is None:
            tl = next((x for x in await ctx.backend.lists() if x.id == t.list_id), None)
        if tl is not None and shared.is_shared(tl):
            people = (await _names(ctx, [tl])).get(tl.id)
    return f"Task {what}: {line(t, '', people, ctx.user_id)}."


TASK_LIST_PARAMS: Dict[str, Any] = {"type": "object", "properties": {
    "list": {"type": "string", "description": "list name (optional), shared ones too"},
    "shared_with": {"type": "string",
                    "description": "a household member: the list shared with them («cosa c'è nella "
                                   "lista condivisa con Anna?»)"},
    "assigned": {"type": "string", "description": "«me» = assigned to me, or a person's name"},
    "query": {"type": "string", "description": "words to search (optional)"},
    "when": {"type": "string", "enum": ["today", "overdue", "week", "all"]},
    "include_done": {"type": "boolean"}}}

TASK_ADD_PARAMS: Dict[str, Any] = {"type": "object", "properties": {
    "title": {"type": "string"},
    "due_date": {"type": "string", "description": "YYYY-MM-DD (optional)"},
    "time": {"type": "string", "description": "HH:MM (optional, with due_date)"},
    "list": {"type": "string", "description": "list name, shared ones too, ONLY when the person names "
             "one; omitted = their default list (do not look the lists up first)"},
    "shared_with": {"type": "string", "description": "a person: the list shared with them (optional)"},
    "assign_to": {"type": "string",
                  "description": "assign to a person of a shared list («Anna», «me»)"},
    "priority": {"type": "string", "enum": ["alta", "media", "bassa"]},
    "labels": {"type": "array", "items": {"type": "string"}},
    "repeat": {"type": "string", "description": "RRULE, e.g. FREQ=MONTHLY or FREQ=WEEKLY;BYDAY=MO"},
    "reminder_min": {"type": "integer", "description": "reminder N minutes before the due time"},
    "parent": {"type": "string", "description": "ref of the parent task: creates a subtask"},
    "description": {"type": "string"}},
    "required": ["title"]}

TASK_UPDATE_PARAMS: Dict[str, Any] = {"type": "object", "properties": {
    "id": {"type": "string", "description": "the task's ref, the one in [] in task_list"},
    "done": {"type": "boolean"}, "due_date": {"type": "string"}, "time": {"type": "string"},
    "clear_due": {"type": "boolean"}, "title": {"type": "string"},
    "priority": {"type": "string", "enum": ["alta", "media", "bassa", "nessuna"]},
    "notes": {"type": "string"},
    "assign_to": {"type": "string",
                  "description": "a person of the shared list («Anna», «me»; «nessuno» unassigns)"}},
    "required": ["id"]}
