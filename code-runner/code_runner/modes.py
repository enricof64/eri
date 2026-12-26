# SPDX-License-Identifier: MPL-2.0
"""The four modes of ERI Code (SPEC §25.22, ticket #42): Classic, Plan,
Semi-auto, Full-auto. One choice, switchable mid-session, instead of the old
`session_mode` (classic/plan/task/auto) × `permission_mode` (ask/auto/plan/
bypass) matrix.

- `classic` — the agent works; risky actions go to the owner's phone (server
  writes and commands, push, merge, network after a private read). Never for
  reads, `git fetch`/`pull`, read-only sandbox commands.
- `plan` — read-only, then an OpenSpec change the owner approves (proposal,
  specs, design, tasks); on approval the runner feeds the tasks one by one,
  verifies and archives. The option «run the tasks one by one» (`plan_tasks`,
  the old Task mode) skips the approval stop and commits after each task.
  Without a git workspace / OpenSpec, Plan is the read-only flavour: explore
  and answer with a plan, nothing is changed.
- `semi_auto` — asks only for the high-impact subset: a push to the default
  branch or a force push, a merge into the default branch, destructive /
  unreadable server commands, `/boot`, protected server paths, data towards
  an unknown host after a private read, ERI Code's own services.
- `full_auto` — asks nothing but data towards an unknown host after a private
  read, and (even for an administrator) a read the secrets denylist protects, data
  leaving or published from the server and a deletion; it has no web or third-party
  MCP tools while the server's tools are on; never stops / recreates / deletes ERI Code's own services (it proposes
  them). Operator opt-in (CODE_PERMISSION_BYPASS), never in a work space or on
  a direct folder; entering it needs one phone approval.

Classic, Semi-auto and Full-auto have the SAME capabilities (server tools on
from the start, network, installs, MCP, push, PR, merge): only the ask list
differs (`asklist.py`). The automatic safety nets run in every mode: a
snapshot of the worktree before a history rewrite, a backup ref + tag before
a force push, `.bak` + same inode for server config files, the audit and the
end-of-run summary of the risky actions (`done.risky`). No time / LLM-call cap
in Semi-auto and Full-auto; N failed tool calls in a row pause the session.

This module is pure (no I/O except reading files given to it): the modes and
their migration, the plan state machine, tasks.md parsing/ticking, the
read-only policy of the planning phases, the agent prompts and the specs
context block.
"""
from __future__ import annotations

import os
import re
from string import Template
from typing import Any, Dict, List, Optional, Tuple

from . import readonly

CODE_MODES = ("classic", "plan", "semi_auto", "full_auto")
DEFAULT_CODE_MODE = "classic"
AUTO_MODES = ("semi_auto", "full_auto")       # no session caps by default, auto approvals
CODE_MODE_LABELS = {"classic": "Classic", "plan": "Plan", "semi_auto": "Semi-auto", "full_auto": "Full-auto"}
# the workflow under Plan (internal): an OpenSpec pipeline, with or without
# the approval stop; `classic` = no pipeline
SESSION_MODES = ("classic", "plan", "task")
DEFAULT_MODE = "classic"
PLANNED = ("plan", "task")          # workflows driven by an OpenSpec change

# ── the pre-#42 values, still accepted by the API (and in old session files) ──
LEGACY_SESSION_MODES = ("classic", "plan", "task", "auto")
LEGACY_PERMISSION_MODES = ("ask", "auto", "plan", "bypass")
PERMISSION_TO_CODE = {"ask": "classic", "auto": "semi_auto", "plan": "plan", "bypass": "full_auto"}
# what an old client reads in `permission_mode`
CODE_TO_PERMISSION = {"classic": "ask", "plan": "plan", "semi_auto": "auto", "full_auto": "bypass"}


def migrate(session_mode: Optional[str], permission_mode: Optional[str]) -> Tuple[str, str]:
    """(code mode, workflow) of an old (session_mode, permission_mode) pair:
    plan/task → Plan (the workflow kept), bypass → Full-auto, auto (either
    axis) → Semi-auto, permission plan → Plan (read-only flavour), else Classic."""
    sm, pm = str(session_mode or ""), str(permission_mode or "")
    if sm in PLANNED:
        return "plan", sm
    if pm == "bypass":
        return "full_auto", "classic"
    if pm == "auto" or (sm == "auto" and pm in ("", "auto")):
        return "semi_auto", "classic"
    if pm == "plan":
        return "plan", "classic"
    return "classic", "classic"


def code_mode_of(sess: Any) -> str:
    """The mode of a session (also of a test double with only the old fields)."""
    m = str(getattr(sess, "code_mode", "") or "")
    if m in CODE_MODES:
        return m
    return migrate(getattr(sess, "session_mode", ""), getattr(sess, "permission_mode", ""))[0]


# ── the approvals regime the policy applies (internal) ─────────────────────
# ask        Classic, and Plan while the OpenSpec pipeline applies its tasks
# plan       Plan without a pipeline: read-only (edits/commands denied)
# auto       Semi-auto
# full_auto  Full-auto
PERMISSION_MODES = ("ask", "auto", "plan", "full_auto")
AUTO_PERMS = ("auto", "full_auto")          # the session counters (and caps, when set) apply
PERM_LABELS = {"ask": "Classic", "auto": "Semi-auto", "plan": "Plan", "full_auto": "Full-auto"}
PLAN_PERM_REASON = ("Plan mode: read-only. Explore and propose a plan; the owner switches the mode "
                    "before anything is changed.")
PERM_NOTES = {
    "ask": "[Mode: Classic. You may change files in the workspace; actions outside it need the "
           "owner's approval.]",
    "auto": "[Mode: Semi-auto. Reading, searching and inspecting never needs approval, and neither does work that can be "
            "undone inside your own worktree (edits, tests, builds, local git, removing files there: a snapshot is taken "
            "first). It asks for what is serious or cannot be taken back: a push to the default branch, a force push, a "
            "merge into the default branch, deleting or moving things outside your worktree, restarting or removing "
            "services, databases, /boot, secrets files, sending data out (a POST, scp, a publish, a request to an unknown "
            "host, a global install), and writes to personal data. Prefer a plain read command to a clever one: a "
            "SQLite database is opened as file:/abs/path?mode=ro with uri=True (or `sqlite3 -readonly`).]",
    "plan": "[Mode: Plan (read-only). Explore with read-only tools and answer with a concrete "
            "plan: files, changes, commands. Do not edit files or run commands that change anything: they "
            "are refused. The owner switches the mode when the plan is approved.]",
    "full_auto": "[Mode: Full-auto. Work to the end without waiting for the owner: ordinary work needs no approval "
                 "(snapshots, backups and the audit are automatic); reading protected files, sending or publishing data "
                 "from the server and deleting still ask. Never stop, recreate or delete the "
                 "services ERI Code runs on: propose that to the owner. The deny list still applies.]",
}


def perm_of(sess: Any) -> str:
    """The approvals regime of a session: Plan is read-only unless its OpenSpec
    pipeline drives it (the pipeline keeps its own read-only phases)."""
    m = code_mode_of(sess)
    if m == "plan":
        return "ask" if getattr(sess, "session_mode", "") in PLANNED else "plan"
    return {"classic": "ask", "semi_auto": "auto", "full_auto": "full_auto"}[m]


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
                  "graph_repos", "coding_sessions", "graph_architecture", "docs_search", "docs_read", "docs_open")


def plan_decide(tool: str, args: Dict[str, Any], change: str) -> Tuple[bool, str]:
    """(allowed, reason) in a read-only planning phase."""
    reason = READONLY_REASON.format(change=change or "<change>")
    if tool in ("read", "grep", "find", "ls"):
        return True, ""
    if tool in GRAPH_READONLY:            # code graph / coding journal: read-only (SPEC §28.4)
        return True, ""
    if tool == "share_file":              # a copy of a /work file for the user (SPEC §137)
        return True, ""
    if tool in ("project_artifacts", "read_artifact"):   # the project's artifacts, read-only (SPEC §145)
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
    (`apps/eri-cli/core/prompts`, ADR 0006). The image copies them next to this
    module; a checkout of the repository reads them in place."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.environ.get("CODE_PROMPTS_DIR", ""), os.path.join(here, "prompts"),
              os.path.join(os.path.dirname(os.path.dirname(here)), "apps", "eri-cli", "core", "prompts")):
        if d and os.path.isdir(d):
            return d
    raise FileNotFoundError("ERI Code mode prompts not found (apps/eri-cli/core/prompts)")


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
