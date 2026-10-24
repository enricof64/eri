"""Work in the personal brief and in ERI Task, opt-in (SPEC §71, design
work-phase2 §10).

Both read ``GET /v1/internal/me/work`` AS the person at the moment they are
built: their current memberships decide (a person removed from a space gets
nothing from it, the same morning). Nothing is stored: not in personal memory,
not in a later turn's context (the brief marks its work block to be left out),
not on WhatsApp (the notification text is built without it).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional

from ..errors import ApiError
from ..tickets import client as tickets_client

log = logging.getLogger("brain-assist.agenda.work")

MAX_LINES = 5
_SPACE_RE = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")


def clean_spaces(v: Any) -> List[str]:
    """`work_in_brief_spaces` / ERI Task's `spaces`: work-space ids (empty = all)."""
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > 50 or not all(isinstance(x, str) and _SPACE_RE.fullmatch(x)
                                                        for x in v):
        raise ApiError(422, "agenda.work_spaces", "spaces: a list of work-space ids (ws_…)")
    return list(dict.fromkeys(v))


async def my_work(uid: str, spaces: Iterable[str] = ()) -> Optional[List[Dict[str, Any]]]:
    """The person's work per space (only `spaces` when given), or None when
    there is no work to ask about (spaces off, mem0-api unreachable)."""
    try:
        d = await tickets_client.call("GET", "/me/work", as_user=uid, via="eri", timeout=10.0)
    except ApiError as e:
        log.info("work for %s: %s", uid, e.code)
        return None
    want = set(spaces or ())
    return [s for s in d.get("spaces") or [] if not want or (s.get("space") or {}).get("id") in want]


def _title(t: Dict[str, Any]) -> str:
    """A ticket title as DATA: one line, bounded, quoted (never an instruction
    to anyone; external ones say so)."""
    s = " ".join(str(t.get("title") or "").split())[:100]
    return f"«{s}»" + (" (esterno)" if t.get("trust") == "external" else "")


def lines(work: List[Dict[str, Any]], max_lines: int = MAX_LINES) -> List[str]:
    """«Lavoro: 3 ticket assegnati a te (1 urgente)…», then keys + titles:
    due soon first, then assigned, then waiting in review; at most
    `max_lines` lines in all."""
    out: List[str] = []
    items: List[str] = []
    for s in work:
        c = s.get("counts") or {}
        if not (c.get("assigned") or c.get("in_review")):
            continue
        name = (s.get("space") or {}).get("name") or "Lavoro"
        head = f"{name}: {c.get('assigned', 0)} ticket assegnati a te"
        extra = []
        if c.get("urgent"):
            extra.append(f"{c['urgent']} urgenti" if c["urgent"] > 1 else "1 urgente")
        if c.get("due_soon"):
            extra.append(f"{c['due_soon']} in scadenza")
        if c.get("in_review"):
            extra.append(f"{c['in_review']} in revisione da te segnalati")
        out.append(head + (f" ({', '.join(extra)})" if extra else ""))
        seen = set()
        for kind, label in (("due_soon", "scade {due}"), ("assigned", ""), ("in_review", "in revisione")):
            for t in s.get(kind) or []:
                if t.get("id") in seen:
                    continue
                seen.add(t.get("id"))
                tail = label.format(due=t.get("due") or "") if label else ""
                items.append(f"{t.get('key')} {_title(t)}" + (f" — {tail}" if tail else ""))
    room = max(0, max_lines - len(out))
    return (out + items[:room])[:max_lines] if out else []


def task_items(work: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """ERI Task's read-only «Lavoro: assegnati a me» list: open tickets
    assigned to the person, due first; tap → the ticket in the app."""
    out: List[Dict[str, Any]] = []
    for s in work:
        sp = s.get("space") or {}
        due_ids = {t.get("id") for t in s.get("due_soon") or []}
        for t in s.get("assigned") or []:
            out.append({"id": t.get("id"), "key": t.get("key"), "title": t.get("title"),
                        "status": t.get("status"), "status_category": t.get("status_category"),
                        "priority": t.get("priority"), "due": t.get("due"), "trust": t.get("trust"),
                        "due_soon": t.get("id") in due_ids, "project": t.get("project"),
                        "space": {"id": sp.get("id"), "name": sp.get("name")},
                        "deep_link": f"brain://work/{sp.get('id')}/tickets/{t.get('id')}"})
    out.sort(key=lambda x: (x["due"] is None, str(x["due"] or ""), x["priority"] != "urgent", x["key"] or ""))
    return out
