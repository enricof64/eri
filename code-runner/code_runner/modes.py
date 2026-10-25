"""Session modes of ERI Code (SPEC §25.16): classic, plan, task, auto.

- `classic` — today's behaviour: the agent works directly, `ask` actions go to
  the owner's phone.
- `plan` — OpenSpec planning first: the agent explores READ-ONLY and writes an
  OpenSpec change (proposal, specs, design, tasks); the owner reviews it
  (approve / ask for changes / reject); on approval the runner feeds the
  tasks one by one, ticks them off, verifies (check command + `openspec
  validate` + an agent review) and archives the change.
- `task` — the same pipeline without the approval stop: a light proposal +
  tasks.md, then sequential execution with a checkpoint commit after every
  task; the first failure stops the run and asks the owner.
- `auto` — classic, but `ask` actions whose scope is the sandbox/workspace
  are approved by the runner; push/PR/publish, deletes outside the workspace
  and the deny list are unchanged. Hard caps per session (wall time, LLM
  calls, consecutive failed tool calls) stop the run.

This module is pure (no I/O except reading files given to it): mode ranks,
the plan state machine, tasks.md parsing/ticking, the read-only policy of the
planning phases, the agent prompts and the specs context block.
"""
from __future__ import annotations

import os
import re
from string import Template
from typing import Any, Dict, List, Optional, Tuple

from . import readonly

SESSION_MODES = ("classic", "plan", "task", "auto")
DEFAULT_MODE = "classic"
PLANNED = ("plan", "task")          # modes driven by an OpenSpec change
# A session may switch only to a STRICTER mode (more checks before acting).
STRICTNESS = {"auto": 0, "classic": 1, "task": 1, "plan": 2}


def can_switch(old: str, new: str) -> bool:
    return new in STRICTNESS and old in STRICTNESS and STRICTNESS[new] > STRICTNESS[old]


# ── permission modes (SPEC §25.17) ─────────────────────────────────────────
# Orthogonal to the workflow above: they decide which tool calls need the
# owner's tap, and the owner may switch them at any time from the chat
# (effective from the next tool call). The agent cannot: there is no tool.
#   ask    (Chiedi)  every `ask` → phone, except provably read-only commands
#   auto   (Auto)    + workspace-only actions approved by the runner; phone for
#                    external (push, PR, publish, deletes outside the workspace),
#                    destructive git (reset --hard, clean -f, rebase…) and ANY
#                    host write / non-read-only host command
#   plan   (Plan)    read-only: no edits, no writing commands (denied, not asked)
#   bypass (Bypass)  every sandbox `ask` approved by the runner; never with host
#                    tools, never on a direct folder or in a work space, only
#                    when the operator enables it (CODE_PERMISSION_BYPASS)
# The deny list, the loop guard, the Auto caps and the session-level approvals
# (direct start, draft PR, publish) apply in every mode.
PERMISSION_MODES = ("ask", "auto", "plan", "bypass")
AUTO_PERMS = ("auto", "bypass")          # the Auto caps apply
PERM_STRICTNESS = {"bypass": 0, "auto": 1, "ask": 2, "plan": 3}
PERM_LABELS = {"ask": "Ask", "auto": "Auto", "plan": "Plan", "bypass": "Bypass"}
PLAN_PERM_REASON = ("Plan mode: read-only. Explore and propose a plan; the owner switches the mode "
                    "before anything is changed.")
PERM_NOTES = {
    "ask": "[Permission mode: Ask. You may change files in the workspace; actions outside it need the "
           "owner's approval.]",
    "auto": "[Permission mode: Auto. Workspace actions are approved automatically; changes on the server, "
            "pushes and destructive git commands still need the owner's approval.]",
    "plan": "[Permission mode: Plan (read-only). Explore with read-only tools and answer with a concrete "
            "plan: files, changes, commands. Do not edit files or run commands that change anything: they "
            "are refused. The owner switches the mode when the plan is approved.]",
    "bypass": "[Permission mode: Bypass. Actions inside the sandbox are not asked; the deny list still "
              "applies.]",
}


def perm_of(sess: Any) -> str:
    """The effective permission mode of a session (also of a test double).
    `session_mode: auto` (SPEC §25.16) is the older spelling of
    `classic` + permission `auto`."""
    p = str(getattr(sess, "permission_mode", "") or "")
    if p in PERMISSION_MODES:
        return p
    return "auto" if getattr(sess, "session_mode", "") == "auto" else "ask"


# ── plan state machine ──────────────────────────────────────────────────────

PLAN_STATES = ("exploring", "proposed", "revising", "approved", "applying", "blocked",
               "verifying", "archived", "failed", "rejected")
# state -> states it may move to. `exploring -> exploring` etc. = a retry
# after an interrupted/failed run of the same phase.
TRANSITIONS: Dict[Optional[str], Tuple[str, ...]] = {
    None: ("exploring",),
    "exploring": ("exploring", "proposed", "applying"),
    "proposed": ("revising", "approved", "rejected"),
    "revising": ("revising", "proposed"),
    "approved": ("applying",),
    "applying": ("applying", "blocked", "verifying"),
    "blocked": ("applying",),
    "verifying": ("verifying", "archived", "failed"),
    "failed": ("applying",),
    "archived": ("exploring",),
    "rejected": ("exploring",),
}
# states in which the agent may only read (+ write the plan files)
READONLY_STATES = ("exploring", "revising", "proposed")
TERMINAL_STATES = ("archived", "rejected")


class PlanError(RuntimeError):
    """An invalid plan transition or review (HTTP 409)."""


def transition(plan: Dict[str, Any], new: str) -> None:
    old = plan.get("state")
    if new not in TRANSITIONS.get(old, ()):
        raise PlanError(f"plan cannot go from {old or 'nothing'} to {new}")
    plan["state"] = new
    hist = plan.setdefault("history", [])
    hist.append(new)
    del hist[:-30]


# ── change id ───────────────────────────────────────────────────────────────

CHANGE_RX = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def change_id(title: str, taken: List[str]) -> str:
    """A kebab-case change name from the session title, unique among `taken`
    (active and archived changes)."""
    base = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:40].strip("-") or "change"
    if not base[0].isalnum():
        base = "c-" + base
    used = set(taken)
    cand, n = base, 2
    while cand in used or any(t.endswith("-" + cand) for t in used):
        cand = f"{base}-{n}"
        n += 1
    return cand


# ── tasks.md ────────────────────────────────────────────────────────────────

TASK_RX = re.compile(r"^(\s*)[-*]\s+\[([^\]]*)\]\s*(.*?)\s*$")
TASK_NUM_RX = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.*)$")
FOLLOW_UP_RX = re.compile(r"^#{1,6}\s+workflow follow-up\s*$", re.I)


def parse_tasks(text: str) -> List[Dict[str, Any]]:
    """Tracked tasks of a tasks.md (OpenSpec rules: a box holding only `x`,
    any case/spacing, is done; any other marker is not; lines without a box
    are not tracked; nothing under `## Workflow follow-up`)."""
    out: List[Dict[str, Any]] = []
    section = ""
    skip = False
    for i, line in enumerate((text or "").splitlines()):
        if line.lstrip().startswith("#"):
            skip = bool(FOLLOW_UP_RX.match(line.strip()))
            section = line.strip().lstrip("#").strip()
            continue
        if skip:
            continue
        m = TASK_RX.match(line)
        if not m:
            continue
        body = m.group(3)
        nm = TASK_NUM_RX.match(body)
        tid = nm.group(1) if nm else str(len(out) + 1)
        out.append({"id": tid, "text": (nm.group(2) if nm else body)[:300], "done": m.group(2).strip().lower() == "x",
                    "section": section[:120], "line": i})
    return out


def mark_done(text: str, line_no: int) -> str:
    """tasks.md with the checkbox on line `line_no` ticked."""
    lines = (text or "").split("\n")
    if 0 <= line_no < len(lines):
        lines[line_no] = re.sub(r"\[[^\]]*\]", "[x]", lines[line_no], count=1)
    return "\n".join(lines)


def progress(tasks: List[Dict[str, Any]]) -> Dict[str, int]:
    return {"done": sum(1 for t in tasks if t["done"]), "total": len(tasks)}


# ── read-only policy of the planning phases ────────────────────────────────

READONLY_REASON = ("Plan mode: read-only until the owner approves the plan. You may only read the project "
                   "and write the plan files under openspec/changes/{change}/.")
def readonly_command(cmd: str) -> bool:
    """True when every part of a shell command only reads (the sandbox flavour
    of `readonly.classify`: deny by default — a command substitution, a
    redirection to a file, an unknown program or a writing flag makes it
    False)."""
    return readonly.classify(cmd).readonly


def plan_writable(path: str, change: str, workspace: str = "/work") -> bool:
    """The only files a planning phase may write: the change's own folder."""
    root = f"{workspace}/openspec/changes/{change}"
    p = os.path.normpath(path if path.startswith("/") else os.path.join(workspace, path))
    return bool(change) and (p == root or p.startswith(root + "/"))


GRAPH_READONLY = ("graph_query", "graph_explain", "graph_affected", "graph_path", "graph_report",
                  "graph_repos", "coding_sessions", "graph_architecture")


def plan_decide(tool: str, args: Dict[str, Any], change: str) -> Tuple[bool, str]:
    """(allowed, reason) in a read-only planning phase."""
    reason = READONLY_REASON.format(change=change or "<change>")
    if tool in ("read", "grep", "find", "ls"):
        return True, ""
    if tool in GRAPH_READONLY:            # code graph / coding journal: read-only (SPEC §28.4)
        return True, ""
    if tool in ("write", "edit"):
        p = str(args.get("path") or args.get("file_path") or "")
        return (True, "") if p and plan_writable(p, change) else (False, reason)
    if tool == "bash":
        return (True, "") if readonly_command(str(args.get("command") or "")) else (False, reason)
    return False, reason


# ── prompts ─────────────────────────────────────────────────────────────────

def _prompts_dir() -> str:
    """The mode prompts live in the layer shared with the `eri` CLI
    (`eri-pi/core/prompts`, ADR 0006). The image copies them next to this
    module; a checkout of the repository reads them in place."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.environ.get("CODE_PROMPTS_DIR", ""), os.path.join(here, "prompts"),
              os.path.join(os.path.dirname(os.path.dirname(here)), "eri-pi", "core", "prompts")):
        if d and os.path.isdir(d):
            return d
    raise FileNotFoundError("ERI Code mode prompts not found (eri-pi/core/prompts)")


_PROMPTS_DIR = _prompts_dir()
_CACHE: Dict[str, Template] = {}


def prompt(name: str, **kw: Any) -> str:
    if name not in _CACHE:
        with open(os.path.join(_PROMPTS_DIR, f"{name}.md"), encoding="utf-8") as f:
            _CACHE[name] = Template(f.read())
    return _CACHE[name].safe_substitute(**{k: ("" if v is None else str(v)) for k, v in kw.items()}).strip()


MODE_LABELS = {"plan": "Plan mode", "task": "Task mode", "classic": "Classic mode", "auto": "Auto mode"}


def blocked_reason(text: str) -> Optional[str]:
    """The agent's `BLOCKED: …` answer to a task, or None."""
    first = (text or "").strip().splitlines()[:1]
    if first and re.match(r"^\W{0,3}blocked\b\s*:?", first[0], re.I):
        return re.sub(r"^\W{0,3}blocked\b\s*:?\s*", "", first[0], flags=re.I)[:300] or "blocked"
    return None


def verify_verdict(text: str) -> Optional[bool]:
    """True = PASS, False = CRITICAL, None = no verdict line."""
    for line in (text or "").strip().splitlines()[:5]:
        m = re.search(r"VERDICT\s*:\s*\**\s*(PASS|CRITICAL)", line, re.I)
        if m:
            return m.group(1).upper() == "PASS"
    return None


# ── existing specs as context (every mode) ──────────────────────────────────

REQ_RX = re.compile(r"^###\s+Requirement:\s*(.+?)\s*$", re.M)


def specs_context(ws_path: str, max_chars: int = 2500) -> Tuple[str, int]:
    """A compact index of the project's OpenSpec specs (capability +
    requirement titles), for the first prompt of a session in any mode.
    ('', 0) when the project has no `openspec/specs`."""
    base = os.path.join(ws_path, "openspec", "specs")
    if not os.path.isdir(base):
        return "", 0
    rows: List[str] = []
    n = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        if "spec.md" not in filenames:
            continue
        cap = os.path.relpath(dirpath, base)
        try:
            with open(os.path.join(dirpath, "spec.md"), encoding="utf-8", errors="replace") as f:
                reqs = REQ_RX.findall(f.read(200_000))
        except OSError:
            continue
        n += 1
        rows.append(f"- {cap}: " + ("; ".join(r[:80] for r in reqs[:8]) + ("; …" if len(reqs) > 8 else "")
                                    if reqs else "(no requirements)"))
    if not rows:
        return "", 0
    head = ("[OpenSpec specs of this project — the current behaviour contract; read "
            "openspec/specs/<capability>/spec.md before changing a capability]\n")
    body = "\n".join(rows)
    if len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0] + "\n- …"
    return head + body + "\n", n
