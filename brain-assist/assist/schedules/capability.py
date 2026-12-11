# SPDX-License-Identifier: AGPL-3.0-only
"""Capability classes of a scheduled job (SPEC §880, docs/design/2026-12-11-unified-schedules-v2.md §4.3).

A job carries a class that says what its UNATTENDED runs may do, tied to the autonomy levels of SPEC §264:

| class     | the run may                                                                                  |
|-----------|----------------------------------------------------------------------------------------------|
| `read`    | read-only tools (today's behaviour)                                                          |
| `inbox`   | `read` plus the three inbox tools below: low-risk, reversible, internal, visible to the person |
| `propose` | `read` plus any write, NONE executed: each becomes a proposal / a phone approval (as today)  |

`act` is not a job class: nothing irreversible runs unattended. A job with no class is today's job, whatever its
agent's level says (the class is a ceiling a person can put on a job, never a default that lowers it).

The inbox allowlist is `INBOX_TOOLS`, enforced BY TOOL NAME in the unattended loop (`unattended.run`) before the
tool executes, with a per-run cap each; everything outside it is never offered and, should a caller offer it
anyway, is refused there. The class of a run is read from the STORED job and agent at every run, never from text.

Everything is off unless `SCHEDULES_INBOX=1`: off, a stored class is ignored and the runs are today's.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

FLAG = "SCHEDULES_INBOX"
CLASSES = ("read", "inbox", "propose")
_RANK = {"read": 1, "inbox": 2, "propose": 3, "act": 3}

#: tool name -> (per-run cap, env var that can lower or raise it). The ONLY tools an unattended run may execute
#: besides the read-only ones: a test pins this set.
INBOX_TOOLS: Dict[str, Tuple[int, str]] = {
    "task_add": (5, "SCHEDULES_INBOX_TASKS"),
    "journal_note": (3, "SCHEDULES_INBOX_NOTES"),
    "ticket_open": (2, "SCHEDULES_INBOX_TICKETS"),
}

INBOX_NOTE = (
    "[This task may, on its own, do three small reversible things for the person and nothing else that changes "
    "data: create a task or reminder (task_add, their own default list), write a note in their journal "
    "(journal_note), and open a ticket assigned to an agent that will investigate and propose a strategy "
    "(ticket_open). Do them only when clearly useful, at most a few, and list what you did in your report. "
    "Anything else that would change something (sending mail, paying, editing records, restarting a service, "
    "deleting, sharing, controlling the home) is NOT done: describe it as a suggestion.]")

REFUSED_TEXT = ("{name}: not allowed in an unattended run (a job may only read, create a task, write a journal "
                "note or open a ticket). Nothing was executed. Describe it as a suggestion in your report.")
LIMIT_TEXT = ("{name}: the limit for this run ({cap}) is reached. Nothing was executed; "
              "say in your report what else you would have done.")


def enabled() -> bool:
    return os.getenv(FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def cap_of(name: str) -> int:
    """Per-run cap of one inbox tool (env can change it; 0 turns the tool off)."""
    default, env = INBOX_TOOLS[name]
    try:
        return max(0, int(os.getenv(env, default)))
    except ValueError:
        return default


def valid(value: Any) -> Optional[str]:
    """`value` when it is a class a job may carry, else None."""
    v = str(value or "").strip().lower()
    return v if v in CLASSES else None


# ── which class a run has ──────────────────────────────────────────────────

def effective(job_class: Any, agent_level: Optional[str]) -> Optional[str]:
    """The class of a run: the LOWER of the job's class and its agent's level (SPEC §264).

    None = «no class»: today's behaviour. Plain ERI and an agent at `off` have no level of their own to cap
    with, so the job's class decides (a job never exceeds a real agent, but there is nothing to exceed here).
    An agent at `inbox` is not a class on its own: without a job class its runs are `read`, so the inbox tools
    run only when a job explicitly asks for them."""
    cls = valid(job_class) if enabled() else None
    if cls is None:
        return None
    if agent_level in (None, "off", ""):
        return cls
    rank = min(_RANK[cls], _RANK.get(agent_level, 1))
    return next(c for c in CLASSES if _RANK[c] == rank)


def run_level(job_class: Any, agent_level: Optional[str]) -> Optional[str]:
    """The autonomy level an agent's run is held to (what `runner` calls `level`): the agent's own level, lowered
    by the job's class. None for plain ERI and `off` agents (today's flow: not autonomous). The `inbox` tools
    of such a run are decided by `effective`, not by this level."""
    if agent_level in (None, "off", ""):
        return None
    cls = effective(job_class, agent_level)
    if cls is None:
        return "read" if agent_level == "inbox" else agent_level
    if cls == "propose":
        return agent_level if agent_level in ("propose", "act") else "propose"
    return cls


#: The class in a person's words (the apps show it next to the job). Own dictionary, same language rule as texts.py.
PLAIN = {
    "read": {"en": "reports only", "it": "solo resoconti", "fr": "rapports uniquement"},
    "inbox": {"en": "may create tasks, notes and tickets for you",
              "it": "può creare per te attività, note e ticket",
              "fr": "peut créer pour vous des tâches, des notes et des tickets"},
    "propose": {"en": "may prepare changes you approve",
                "it": "può preparare modifiche che approvi tu",
                "fr": "peut préparer des modifications que vous approuvez"},
}


def plain_words(cls: Optional[str]) -> str:
    """The class in a person's words; a job without a class reads as `read`."""
    from .texts import lang
    d = PLAIN[cls if cls in CLASSES else "read"]
    return d.get(lang(), d["en"])


# ── the run's guard ────────────────────────────────────────────────────────

class Inbox:
    """What one `inbox` run may do: admits each call BY NAME, counts them against the caps (at admission, so the
    calls of one step cannot overshoot together), rewrites the arguments that must be pinned, and keeps the
    record that goes to the run history (`schedule_runs.actions`)."""

    SUMMARY_CHARS = 100
    RESULT_CHARS = 160

    def __init__(self, job_id: str, job_name: str, person: str, run_id: str = ""):
        self.job_id, self.job_name, self.person, self.run_id = job_id, job_name, person, run_id
        self.count: Dict[str, int] = {}
        self.actions: List[Dict[str, Any]] = []
        self._open: Dict[str, Dict[str, Any]] = {}

    # -- admission --

    def admit(self, ctx: Any, name: str, raw_args: str) -> Tuple[Optional[str], Optional[str]]:
        """(arguments to run with, None) or (None, the text the model gets instead). The tool does not run on a
        refusal."""
        if name not in INBOX_TOOLS:
            if self._read_only(ctx, name):
                return raw_args, None
            return None, REFUSED_TEXT.format(name=name)
        cap = cap_of(name)
        if self.count.get(name, 0) >= cap:
            return None, LIMIT_TEXT.format(name=name, cap=cap)
        try:
            args = json.loads(raw_args or "{}")
        except ValueError:
            args = None
        if not isinstance(args, dict):
            return None, f"{name}: the arguments are not a JSON object. Nothing was executed."
        err = getattr(self, "_pin_" + name)(args)
        if err:
            return None, err
        self.count[name] = self.count.get(name, 0) + 1
        return json.dumps(args, ensure_ascii=False), None

    @staticmethod
    def _read_only(ctx: Any, name: str) -> bool:
        """Anything that is not an inbox tool must be a read-only one: a built-in the undo log classifies as
        `none`, or an external (MCP) tool, which its own gate turns into a proposal or a phone approval."""
        if name in (getattr(ctx, "extra_tools", None) or {}):
            return True
        from .. import undo_log
        rev = undo_log.REVERSIBILITY.get(name)
        return rev is not None and rev.cls == undo_log.NONE

    def _secret(self, *texts: str) -> Optional[str]:
        from ..tickets import report
        if any(report.has_secret(x) for x in texts if x):
            return ("Refused: the text contains a secret or credential-looking string, nothing was executed. "
                    "Describe it without the value.")
        return None

    def _pin_task_add(self, a: Dict[str, Any]) -> Optional[str]:
        # their own default list only: a shared list, an assignee or a parent task could reach other people
        for k in ("list", "shared_with", "assign_to", "parent"):
            if a.get(k):
                return (f"task_add: «{k}» is not allowed in an unattended run (the task goes in the person's own "
                        "default list). Nothing was executed; call again without it.")
        if not str(a.get("title") or "").strip():
            return "task_add: a title is required. Nothing was executed."
        bad = self._secret(str(a.get("title") or ""), str(a.get("description") or ""))
        if bad:
            return bad
        labels = a.get("labels")
        labels = list(labels) if isinstance(labels, list) else [x for x in str(labels or "").replace(",", " ").split()]
        a["labels"] = [str(x) for x in labels][:8] + [f"job-{re.sub(r'[^A-Za-z0-9_-]', '', self.job_id)[:24]}"]
        return None

    def _pin_journal_note(self, a: Dict[str, Any]) -> Optional[str]:
        uid = str(a.pop("user_id", "") or "").strip()
        if uid and uid != self.person:
            return "journal_note: an unattended run writes only in the person's own journal. Nothing was executed."
        text = str(a.get("text") or "").strip()
        if not text:
            return "journal_note: text is required. Nothing was executed."
        bad = self._secret(text)
        if bad:
            return bad
        a["text"] = f"[{self.job_name[:60]}] {text[:2000]}"
        return None

    def _pin_ticket_open(self, a: Dict[str, Any]) -> Optional[str]:
        # the rest (project the person can edit, duplicates, daily cap, secrets) is the tool's own
        return None

    # -- the record --

    def begin(self, call_id: str, name: str, raw_args: str) -> None:
        try:
            a = json.loads(raw_args or "{}")
        except ValueError:
            a = {}
        what = str(a.get("title") or a.get("text") or "") if isinstance(a, dict) else ""
        from ..tickets import report
        self._open[call_id] = {"tool": name, "summary": report.mask_personal(" ".join(what.split()))[:self.SUMMARY_CHARS]}

    def done(self, call_id: str, text: str, ok: bool) -> None:
        row = self._open.pop(call_id, None)
        if row is not None:
            from ..tickets import report
            self.actions.append({**row, "ok": bool(ok), "result": report.mask_personal(" ".join(str(text).split()))[:self.RESULT_CHARS]})

    def refused(self, name: str, text: str) -> None:
        self.actions.append({"tool": name, "summary": "", "ok": False, "refused": True,
                             "result": " ".join(text.split())[:self.RESULT_CHARS]})

    def dump(self) -> Optional[str]:
        return json.dumps(self.actions, ensure_ascii=False) if self.actions else None
