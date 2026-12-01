# SPDX-License-Identifier: AGPL-3.0-only
"""Hand-off records on tickets (SPEC §427): the pure model.

One *assignment* is one hand-off of a piece of ticket work: who asked
(``requester``), who works (``assignee``), in which ``mode``, where it came from
(``origin``), what came out. Assignments form a tree per ticket (``root_id``,
``parent_id``, ``depth``). Nothing here touches a database: ``mem0-api/tickets.py``
stores and serves, ``brain-assist`` runs. A finished assignment never closes its ticket
(only a person does, SPEC §423).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import spaces as _sp

ID_PREFIX = "as_"

ORIGINS: Tuple[str, ...] = ("person", "routine", "outside")
MODES: Tuple[str, ...] = ("work", "consult", "notify")
STATUSES: Tuple[str, ...] = ("queued", "running", "blocked", "done", "failed", "cancelled")
TERMINAL: Tuple[str, ...] = ("done", "failed", "cancelled")

#: Event kinds written to ``brain_ticket_events`` (the diff carries ids and names only).
EVENT_KINDS: Tuple[str, ...] = ("handoff.created", "handoff.started", "handoff.restarted",
                                "handoff.result", "handoff.failed", "handoff.cancelled",
                                "handoff.blocked")

#: Depth of a root hand-off is 1; a chain is at most MAX_DEPTH deep, a parent has at most MAX_FANOUT children.
DEFAULT_MAX_DEPTH = 3
MAX_FANOUT = 5
MAX_RESTARTS = 1

#: The note a re-run carries (model-facing, English) and the warning of the second cut.
RESTART_NOTE = "check what you already did before repeating any step"
FAIL_WARNING = "interrupted twice by a restart: some steps may have taken effect"

MAX_TEXT = 4000
#: W3's fallback marker of «proposed done» (SPEC §423) on a project without a review status
PROPOSED_LABEL = "proposed-done"


class AssignmentError(ValueError):
    """A hand-off that must be refused: ``code`` is the X-Error-Code."""

    def __init__(self, message: str, code: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.status = status


def new_id(now_ms: Optional[int] = None) -> str:
    return ID_PREFIX + _sp.new_ulid(now_ms)


def is_id(v: Any) -> bool:
    s = str(v or "")
    return s.startswith(ID_PREFIX) and len(s) == len(ID_PREFIX) + 26


def clean_agent(v: Any, field: str = "to") -> str:
    s = str(v or "").strip().lower()
    if not s or len(s) > 80 or not all(c.isalnum() or c in "-_.:" for c in s):
        raise AssignmentError(f"{field}: an agent id", "handoff.bad_agent")
    return s


def clean_text(v: Any, field: str) -> str:
    s = " ".join(str(v or "").split())
    if len(s) > MAX_TEXT:
        raise AssignmentError(f"{field}: at most {MAX_TEXT} characters", "handoff.bad_text")
    return s


def clean_choice(v: Any, allowed: Sequence[str], field: str) -> str:
    s = str(v or "").strip().lower()
    if s not in allowed:
        raise AssignmentError(f"{field}: one of {', '.join(allowed)}", "handoff.bad_" + field)
    return s


# ── the tree ─────────────────────────────────────────────────────────────────

def resolve_origin(requested: Optional[str], parent: Optional[Mapping[str, Any]], actor_is_agent: bool) -> str:
    """A child inherits its parent's origin (a hand-off never launders an outside trigger into a person's
    request). A root: a person's own call is ``person``; an agent may say ``routine`` or ``outside``, never
    ``person`` (it cannot claim a person asked)."""
    if parent is not None:
        return str(parent["origin"])
    want = (requested or "").strip().lower() or ("routine" if actor_is_agent else "person")
    if want not in ORIGINS:
        raise AssignmentError("origin: one of " + ", ".join(ORIGINS), "handoff.bad_origin")
    if actor_is_agent and want == "person":
        raise AssignmentError("an agent cannot claim that a person asked", "handoff.origin_forbidden", 403)
    return want


def check_mode(origin: str, mode: str, outside_work: bool = False) -> None:
    """An outside trigger starts ``notify`` or ``consult`` only, unless the person's own rule says otherwise."""
    if origin == "outside" and mode == "work" and not outside_work:
        raise AssignmentError("a hand-off that started outside (a webhook, a mail) may notify or consult; "
                              "it cannot start work unless the person's rule allows it",
                              "handoff.outside_no_work", 403)


def plan_child(parent: Optional[Mapping[str, Any]], siblings: int, assignee: str, ancestors: Iterable[str] = (),
               max_depth: int = DEFAULT_MAX_DEPTH, requester: str = "") -> Tuple[int, str, Optional[str]]:
    """``(depth, root_id_or_empty, parent_id)`` of a new hand-off, or the refusal. ``root_id`` is empty for a
    root (the new id is its own root). The parent must be live, the caller must be its assignee, the chain
    must not come back to an agent already in it, depth and fan-out are capped."""
    chain = [str(a) for a in ancestors]
    if parent is None:
        return 1, "", None
    if parent["status"] in TERMINAL:
        raise AssignmentError("the parent hand-off is finished", "handoff.parent_closed", 409)
    if requester and parent["assignee"] != requester:
        raise AssignmentError("only the assignee of a hand-off hands it further", "handoff.not_yours", 403)
    depth = int(parent["depth"]) + 1
    if depth > max_depth:
        raise AssignmentError(f"hand-offs go at most {max_depth} levels deep", "handoff.too_deep")
    if siblings >= MAX_FANOUT:
        raise AssignmentError(f"a hand-off has at most {MAX_FANOUT} children", "handoff.too_wide")
    if assignee == parent["assignee"] or assignee in chain:
        raise AssignmentError("that agent is already in this chain", "handoff.cycle")
    return depth, str(parent["root_id"]), str(parent["id"])


def validate_tree(rows: Iterable[Mapping[str, Any]], max_depth: int = DEFAULT_MAX_DEPTH) -> List[str]:
    """Integrity problems of a set of assignments of ONE ticket (empty = sound): every parent exists, same
    root, depth = parent depth + 1, no cycle, caps respected."""
    by = {str(r["id"]): r for r in rows}
    problems: List[str] = []
    kids: Dict[str, int] = {}
    for r in by.values():
        rid, pid = str(r["id"]), r.get("parent_id")
        if pid is None:
            if str(r["root_id"]) != rid or int(r["depth"]) != 1:
                problems.append(f"{rid}: a root must be its own root at depth 1")
            continue
        p = by.get(str(pid))
        if p is None:
            problems.append(f"{rid}: parent {pid} missing")
            continue
        kids[str(pid)] = kids.get(str(pid), 0) + 1
        if str(r["root_id"]) != str(p["root_id"]):
            problems.append(f"{rid}: root differs from its parent's")
        if int(r["depth"]) != int(p["depth"]) + 1:
            problems.append(f"{rid}: depth is not parent depth + 1")
        seen, cur = {rid}, p
        while cur is not None and cur.get("parent_id") is not None:
            nxt = str(cur["id"])
            if nxt in seen:
                problems.append(f"{rid}: cycle")
                break
            seen.add(nxt)
            cur = by.get(str(cur["parent_id"]))
    for rid, n in kids.items():
        if n > MAX_FANOUT:
            problems.append(f"{rid}: {n} children")
    for r in by.values():
        if int(r["depth"]) > max_depth:
            problems.append(f"{r['id']}: deeper than {max_depth}")
    return problems


def nest(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The flat rows as a forest (``children`` lists), roots first, each level oldest first."""
    nodes = {str(r["id"]): {**dict(r), "children": []} for r in rows}
    roots: List[Dict[str, Any]] = []
    for r in rows:
        n = nodes[str(r["id"])]
        p = nodes.get(str(r.get("parent_id") or ""))
        (p["children"] if p is not None else roots).append(n)
    return roots


def ancestors(rows: Iterable[Mapping[str, Any]], parent_id: Optional[str]) -> List[Dict[str, Any]]:
    """The chain from `parent_id` up to its root (cycle-safe)."""
    by = {str(r["id"]): r for r in rows}
    out: List[Dict[str, Any]] = []
    cur, seen = by.get(str(parent_id or "")), set()
    while cur is not None and str(cur["id"]) not in seen:
        seen.add(str(cur["id"]))
        out.append(dict(cur))
        cur = by.get(str(cur.get("parent_id") or ""))
    return out


# ── status ───────────────────────────────────────────────────────────────────

#: What the assignee may report. ``queued`` is only entered by creation and by the restart rule.
_MOVES: Dict[str, Tuple[str, ...]] = {
    "queued": ("running", "cancelled"),
    "running": ("done", "failed", "blocked", "cancelled"),
    "blocked": ("running", "failed", "cancelled"),
}


def check_move(cur: str, new: str) -> None:
    if new not in STATUSES or new not in _MOVES.get(cur, ()):
        raise AssignmentError(f"a hand-off cannot go from {cur} to {new}", "handoff.bad_move", 409)


def event_kind(new: str) -> str:
    return {"running": "handoff.started", "done": "handoff.result", "failed": "handoff.failed",
            "cancelled": "handoff.cancelled", "blocked": "handoff.blocked"}[new]


def restart_decision(status: str, restarts: int) -> str:
    """What a restart does to a run it cut: ``rerun`` (once, with RESTART_NOTE), ``fail`` (the second cut:
    never a third try) or ``ignore`` (it was not running)."""
    if status != "running":
        return "ignore"
    return "rerun" if int(restarts) < MAX_RESTARTS else "fail"


# ── authorization ────────────────────────────────────────────────────────────

def agent_of(via: str) -> str:
    """The agent behind an actor's ``via`` (``mcp:<token>``, ``eri:<agent>``); '' for a person's own client."""
    v = (via or "").strip().lower()
    for pre in ("mcp:", "eri:"):
        if v.startswith(pre) and len(v) > len(pre):
            return v[len(pre):]
    return ""


def may_report(via: str, assignment: Mapping[str, Any]) -> bool:
    """An agent updates its OWN assignment, nobody else's."""
    a = agent_of(via)
    return bool(a) and a == str(assignment["assignee"]).lower()


def may_cancel(user_id: str, via: str, assignment: Mapping[str, Any], manager: bool) -> bool:
    """The assignee, or — as a person — the requester or a space manager."""
    if may_report(via, assignment):
        return True
    if agent_of(via):
        return False
    return manager or str(assignment["requester"]).lower() == str(user_id).lower()


# ── the board ────────────────────────────────────────────────────────────────

BOARD_COLUMNS: Tuple[str, ...] = ("todo", "in_progress", "in_review", "blocked", "done")


def column(a: Mapping[str, Any], ticket_category: Optional[str], proposed_done: bool = False) -> Optional[str]:
    """The board column of an assignment. ``done`` only when the ticket is really closed (a person did it, §423);
    a finished assignment on an open ticket waits «in review»; a cancelled one is not on the board."""
    st = a["status"]
    if st == "cancelled":
        return None
    if st in ("blocked", "failed"):
        return "blocked"
    if st == "queued":
        return "todo"
    if st == "running":
        return "in_review" if (ticket_category == "review" or proposed_done) else "in_progress"
    return "done" if ticket_category in ("done", "cancelled") else "in_review"


def board(rows: Sequence[Mapping[str, Any]], categories: Mapping[str, Optional[str]],
          proposed: Optional[Mapping[str, bool]] = None) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {c: [] for c in BOARD_COLUMNS}
    for a in rows:
        c = column(a, categories.get(str(a["ticket_id"])), bool((proposed or {}).get(str(a["ticket_id"]))))
        if c:
            out[c].append(dict(a))
    return out
