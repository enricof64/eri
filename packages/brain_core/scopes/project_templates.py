# SPDX-License-Identifier: MPL-2.0
"""Project faces and declarative templates (design 2026-12-05-business-projects, phase 1).

A project is not ONE kind of thing: it can be a code base, a business plan and a
launch event at once. So there is no single ``kind`` column. A project has a SET of
**faces**; each face contributes a declarative template (Home sections, starter
documents, goals, milestones, routines, suggested links) and a few capability
flags. Faces compose: the plan of ``{code, business_plan, launch}`` is the ordered
union of the three, de-duplicated by key.

Pure library, like the rest of ``brain_core.scopes``: no database, no clock (the
anchor date is passed in), no network. Applying a plan to the database is the job
of eri-brain-api; ``unapplied`` makes that idempotent (a template is applied once per
project, tracked in ``brain_project_template_runs``).

Text fields are *English defaults* with a stable ``key``; clients translate by key.
Nothing here names a real person or organisation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

#: Faces a project may carry, in canonical order (this order drives the Home).
FACES: Tuple[str, ...] = ("code", "product", "business_plan", "client", "research",
                          "launch", "comms", "event")
#: A project with no face is a general project: base sections only.
MAX_FACES = len(FACES)

#: Sections every project has (SPEC §104-§106 hub); faces add to them.
BASE_SECTIONS: Tuple[str, ...] = ("overview", "activity", "docs", "memory", "chats")
#: The same limit as ``brain_project_goals`` (at most 5 goals per project).
MAX_GOALS = 5
MAX_PINS = 8


class FaceError(ValueError):
    """An invalid face set. ``code`` maps to ``project.bad_face`` (422) in eri-brain-api."""

    code = "project.bad_face"


@dataclass(frozen=True)
class DocSeed:
    key: str          # stable id of the seed inside its template
    title: str        # English default; clients translate by ``tpl.<face>.doc.<key>``
    body: str = ""    # outline only: headings the person fills in
    pin: bool = False  # becomes a pinned key document (PR 2)


@dataclass(frozen=True)
class GoalSeed:
    key: str
    title: str


@dataclass(frozen=True)
class MilestoneSeed:
    key: str
    title: str
    offset_days: int  # relative to the anchor date given to ``compose``


@dataclass(frozen=True)
class RoutineSeed:
    key: str
    title: str
    cron: str         # 5-field, evaluated by the scheduler, never by this module


@dataclass(frozen=True)
class Template:
    face: str
    sections: Tuple[str, ...] = ()
    docs: Tuple[DocSeed, ...] = ()
    goals: Tuple[GoalSeed, ...] = ()
    milestones: Tuple[MilestoneSeed, ...] = ()
    routines: Tuple[RoutineSeed, ...] = ()
    #: link kinds worth suggesting in an empty state (never created automatically)
    suggested_links: Tuple[str, ...] = ()
    capabilities: Tuple[str, ...] = ()


def _outline(*headings: str) -> str:
    return "\n\n".join(f"## {h}\n" for h in headings)


TEMPLATES: Dict[str, Template] = {
    "code": Template(
        face="code",
        sections=("tickets", "code", "architecture", "decisions"),
        suggested_links=("repo", "tracker"),
    ),
    "product": Template(
        face="product",
        sections=("pinned", "milestones", "decisions", "tasks"),
        docs=(DocSeed("brief", "Product brief",
                      _outline("Problem", "Audience", "Scope", "Non-goals"), pin=True),
              DocSeed("roadmap", "Roadmap", _outline("Now", "Next", "Later"), pin=True)),
        goals=(GoalSeed("outcome", "Product outcome"),),
        milestones=(MilestoneSeed("alpha", "Alpha", 30), MilestoneSeed("beta", "Beta", 75)),
        capabilities=("pinned", "milestones"),
    ),
    "business_plan": Template(
        face="business_plan",
        sections=("pinned", "files", "kpi", "decisions"),
        docs=(DocSeed("plan", "Business plan",
                      _outline("Summary", "Market", "Offer", "Go-to-market", "Finances", "Risks"),
                      pin=True),
              DocSeed("assumptions", "Key assumptions", _outline("Assumption", "Evidence", "Test"))),
        goals=(GoalSeed("revenue", "Revenue target"),),
        routines=(RoutineSeed("plan_review", "Monthly plan review", "0 9 1 * *"),),
        suggested_links=("drive_folder", "nextcloud_folder", "url"),
        capabilities=("pinned", "files", "kpi"),
    ),
    "client": Template(
        face="client",
        sections=("pinned", "people", "meetings", "files"),
        docs=(DocSeed("brief", "Client brief", _outline("Context", "Needs", "Deliverables", "Terms"),
                      pin=True),),
        milestones=(MilestoneSeed("kickoff", "Kickoff", 7), MilestoneSeed("delivery", "Delivery", 60)),
        routines=(RoutineSeed("weekly_checkin", "Weekly client check-in", "0 9 * * 1"),),
        suggested_links=("crm_contact", "drive_folder", "calendar"),
        capabilities=("pinned", "people", "milestones", "files"),
    ),
    "research": Template(
        face="research",
        sections=("pinned", "files", "decisions"),
        docs=(DocSeed("question", "Research question",
                      _outline("Question", "Method", "Sources"), pin=True),
              DocSeed("findings", "Findings log", _outline("Finding", "Evidence", "Confidence"))),
        suggested_links=("url", "rag_tag", "drive_folder"),
        capabilities=("pinned", "files"),
    ),
    "launch": Template(
        face="launch",
        sections=("pinned", "milestones", "launch_checklist", "people"),
        docs=(DocSeed("gtm", "Go-to-market plan",
                      _outline("Positioning", "Audience", "Channels", "Pricing", "Success metric"),
                      pin=True),
              DocSeed("messaging", "Messaging", _outline("One-liner", "Key claims", "Proof points")),
              DocSeed("checklist", "Launch checklist",
                      _outline("T-30 days", "T-7 days", "Launch day", "T+7 days")),
              DocSeed("retro", "Launch retrospective", _outline("What worked", "What did not", "Next"))),
        goals=(GoalSeed("launch_goal", "Launch goal"), GoalSeed("key_metric", "Key metric")),
        milestones=(MilestoneSeed("kickoff", "Kickoff", 0), MilestoneSeed("beta", "Beta", 30),
                    MilestoneSeed("launch", "Launch", 60), MilestoneSeed("retro", "Retrospective", 90)),
        routines=(RoutineSeed("weekly_review", "Weekly launch review", "0 9 * * 1"),),
        suggested_links=("calendar", "crm_contact", "url"),
        capabilities=("pinned", "milestones", "launch_checklist", "people"),
    ),
    "comms": Template(
        face="comms",
        sections=("editorial_calendar", "drafts", "social_stats"),
        docs=(DocSeed("voice", "Voice and audience notes",
                      _outline("Tone", "Audience per channel", "Do and don't")),),
        routines=(RoutineSeed("stats_digest", "Weekly post statistics digest", "0 8 * * 1"),),
        suggested_links=("url",),
        capabilities=("editorial_calendar", "drafts", "social_stats"),
    ),
    "event": Template(
        face="event",
        sections=("pinned", "milestones", "people", "meetings"),
        docs=(DocSeed("run_sheet", "Run sheet", _outline("Before", "On the day", "After"), pin=True),),
        milestones=(MilestoneSeed("save_the_date", "Save the date", 0),
                    MilestoneSeed("event", "Event day", 45)),
        suggested_links=("calendar", "crm_contact", "drive_folder"),
        capabilities=("pinned", "milestones", "people"),
    ),
}

#: Every capability a face can switch on (a client treats an absent flag as "show all").
ALL_CAPABILITIES: Tuple[str, ...] = tuple(sorted({c for t in TEMPLATES.values()
                                                  for c in t.capabilities}))


def normalize_faces(faces: Optional[Iterable[Any]]) -> Tuple[str, ...]:
    """Validate a face set and return it in canonical order, de-duplicated.

    ``None`` or empty is valid (a general project). Unknown names raise ``FaceError``:
    a typo must not silently create a face nobody renders."""
    seen = set()
    for f in faces or ():
        n = str(f or "").strip().lower()
        if n not in TEMPLATES:
            raise FaceError(f"face must be one of {', '.join(FACES)}")
        seen.add(n)
    return tuple(f for f in FACES if f in seen)


@dataclass(frozen=True)
class Plan:
    """The composition of one or more templates, ready to be applied."""
    faces: Tuple[str, ...]
    sections: Tuple[str, ...]
    docs: Tuple[DocSeed, ...]
    goals: Tuple[GoalSeed, ...]
    milestones: Tuple[Tuple[MilestoneSeed, Optional[date]], ...]
    routines: Tuple[RoutineSeed, ...]
    suggested_links: Tuple[str, ...]
    capabilities: Tuple[str, ...]


def _union(items: Iterable[Any], key=lambda x: x) -> List[Any]:
    out, seen = [], set()
    for it in items:
        k = key(it)
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out


def compose(faces: Optional[Iterable[Any]], anchor: Optional[date] = None) -> Plan:
    """Ordered union of the templates of ``faces`` (canonical face order).

    Base sections come first, then each face's, de-duplicated. Seeds are
    de-duplicated by ``key`` across faces (the first face wins), so a project that is
    both ``product`` and ``launch`` gets one ``brief``, not two. Goals are capped at
    ``MAX_GOALS``. Milestone dates are ``anchor + offset_days`` (None without anchor)."""
    fs = normalize_faces(faces)
    ts = [TEMPLATES[f] for f in fs]
    goals = _union((g for t in ts for g in t.goals), key=lambda g: g.key)[:MAX_GOALS]
    ms = _union((m for t in ts for m in t.milestones), key=lambda m: m.key)
    return Plan(
        faces=fs,
        sections=tuple(_union(list(BASE_SECTIONS) + [s for t in ts for s in t.sections])),
        docs=tuple(_union((d for t in ts for d in t.docs), key=lambda d: d.key)),
        goals=tuple(goals),
        milestones=tuple((m, anchor + timedelta(days=m.offset_days) if anchor else None)
                         for m in ms),
        routines=tuple(_union((r for t in ts for r in t.routines), key=lambda r: r.key)),
        suggested_links=tuple(_union(s for t in ts for s in t.suggested_links)),
        capabilities=tuple(sorted(_union(c for t in ts for c in t.capabilities))),
    )


def unapplied(faces: Optional[Iterable[Any]], applied: Optional[Iterable[str]]) -> Tuple[str, ...]:
    """Faces whose template has not yet been applied to this project.

    ``applied`` is the set of face names recorded in ``brain_project_template_runs``.
    Applying is once per face: adding a face later applies only that face's template,
    and re-submitting the same set applies nothing (idempotent)."""
    done = {str(a) for a in (applied or ())}
    return tuple(f for f in normalize_faces(faces) if f not in done)


def face_capabilities(faces: Optional[Iterable[Any]]) -> Dict[str, bool]:
    """Capability flags the faces switch on, as ``{name: True/False}`` for every known
    capability. Additive to ``spaces.project_capabilities`` (which derives code/tickets
    from links): a face never removes a capability a link already grants."""
    on = set(compose(faces).capabilities)
    return {c: c in on for c in ALL_CAPABILITIES}


def face_of_legacy(links: Optional[Iterable[Mapping[str, Any]]]) -> Tuple[str, ...]:
    """Faces implied by existing links, for projects created before faces existed:
    a linked code base means the ``code`` face. Never written to the database; used so
    old projects render like new ones without a backfill."""
    kinds = {str((lk or {}).get("kind") or "") for lk in (links or [])}
    return ("code",) if kinds & {"repo", "code_path", "graph_repo"} else ()
