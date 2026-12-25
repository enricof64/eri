# SPDX-License-Identifier: MPL-2.0
"""Shared constants, error types and small text/outcome helpers of the code sessions."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Dict, Optional

if TYPE_CHECKING:  # annotation only: session_model imports this module
    from .session_model import Session


log = logging.getLogger("code-runner.sessions")

ACTIVE = ("queued", "running", "waiting_approval")
TERMINAL_CHARS = 2000
ARGS_CHARS = 160
TEXT_CHARS = 600
PLAN_PREFIX = ("[Planning phase] Read what you need, then reply with a short numbered plan "
               "(at most 8 steps) for the task below. Do NOT modify any file yet.\n\nTask:\n")
EXECUTE_TEXT = "Now carry out the plan above. Run the relevant tests before you finish."
CONTEXT_HEAD = ("[Project context from earlier work — background only, may be outdated; the files in "
                "/work are the truth]\n")
CONTEXT_TAIL = "\n[End of project context]\n\nTask:\n"
# outcome -> error code shown by the clients (SPEC §25.14); `error` is decided case by case
OUTCOME_CODES = {"timeout": "budget.wall", "budget": "budget.calls", "stall": "stall", "loop": "loop",
                 "interrupted": "runner.restart", "cap": "auto.cap", "paused": "auto.paused_failures",
                 "approval_limit": "approvals.limit"}
PLAN_TASKS_SHOWN = 200
# SPEC §27.9: after this many refusals the agent may not ask for server access again
HOST_ENABLE_MAX_DENIALS = 2
# Pi's defaults (docs/compaction.md): auto-compaction once the context exceeds
# window - reserveTokens; the window is the model's `context_window` minus the
# safety margin (engine.effective_window, SPEC §141), as written into models.json
# (engine.PiEngine.config_files, same default)
DEFAULT_CONTEXT_WINDOW = 122880
PI_RESERVE_TOKENS = 16384


# SPEC §203: the crash offer (an approval of this tool name; brain-assist picks the model and answers with
# NO_ADVISOR_MODEL when the person has none)
ADVISOR_OFFER_TOOL = "advisor_crash"
NO_ADVISOR_MODEL = "no_advisor_model"
ADVISOR_OFFER_TEXT = ("Turn on a paid API advisor for this session? The conversation context (messages, tool "
                      "output, file excerpts) is sent OUT of the server to that provider and billed by it. "
                      "It applies from the next message.")
ADVISOR_RESUME_TEXT = ("[harness] The person turned the advisor on. Call the `advisor` tool with "
                       "stage='recovery' now and pass `question` with what blocks you, then follow its advice.")


def advisor_of(sess: "Session") -> Optional[Dict[str, Any]]:
    """The session's advisor config (SPEC §193), or None: `{enabled, model, spec, max_uses}` with a usable spec."""
    a = sess.meta.get("advisor") if isinstance(sess.meta, dict) else None
    if not isinstance(a, dict) or not a.get("enabled"):
        return None
    spec = a.get("spec")
    if not isinstance(spec, dict) or not spec.get("id") or spec.get("id") != a.get("model"):
        return None
    return a
# Pi's `compact` errors (rpc response `error`) -> error code for the clients
COMPACT_ERRORS = (("already compacted", "compact.already"), ("nothing to compact", "compact.empty"),
                  ("context size", "compact.context"), ("exceeds the available context", "compact.context"))
# SPEC §141: the model's context is full (the request is larger than it, or the
# server's shared KV cache is full) -> a clear code and what to do
CONTEXT_EXCEEDED = re.compile(r"context size has been exceeded|exceeds the available context size|"
                              r"maximum context length|context.?window.?exceeded|context_length_exceeded", re.I)
CONTEXT_HINT = ("Il contesto del modello è pieno: compatta la sessione («Compatta ora») "
                "o aprine una nuova. / The model's context is full: compact the session or start a new one.")


MODEL_ERROR_CODES = ("model.error", "context.exceeded")


def no_answer_reason(outcome: str, error: Optional[str], error_code: Optional[str],
                     compaction_error: Optional[str], by_user: bool = False) -> Dict[str, Any]:
    """SPEC §146: why a run ended without a new assistant answer, as
    `done.no_answer` {reason, error?}: compaction | context | stopped |
    <outcome> (timeout, stall, loop, …) | error | empty."""
    if by_user:
        return {"reason": "stopped"}
    if compaction_error:
        return {"reason": "compaction", "error": compaction_error}
    if error_code == "context.exceeded" or CONTEXT_EXCEEDED.search(error or ""):
        return {"reason": "context", **({"error": _clip(error, 300)} if error else {})}
    if outcome not in ("ok", "error"):
        return {"reason": outcome, **({"error": _clip(error, 300)} if error else {})}
    if error:
        return {"reason": "error", "error": _clip(error, 300)}
    return {"reason": "empty"}


NO_ANSWER_WHY = {
    "compaction": "compattazione del contesto fallita",
    "context": "contesto pieno",
    "stopped": "interrotto da te",
    "timeout": "tempo massimo raggiunto",
    "budget": "limite di chiamate raggiunto",
    "stall": "il modello si è bloccato",
    "loop": "ciclo ripetuto interrotto",
    "approval_limit": "limite di approvazioni raggiunto: sessione in pausa",
    "aborted": "interrotto",
    "interrupted": "il runner è ripartito",
    "cap": "limite dell'autonomia raggiunto",
    "paused": "troppi errori, autonomia in pausa",
    "error": "errore",
    "empty": "nessun testo nella risposta",
}


def no_answer_text(why: Dict[str, Any]) -> str:
    """The `done.text` of a run without a new answer: what happened, in words."""
    reason = why.get("reason") or "empty"
    text = "Il modello non ha risposto: " + NO_ANSWER_WHY.get(reason, reason)
    if why.get("error"):
        text += f" ({why['error']})"
    return text + "."


def model_error(err: str) -> tuple:
    """(error text, error code) of a model error for the clients."""
    if CONTEXT_EXCEEDED.search(err or ""):
        return _clip(f"{CONTEXT_HINT} ({err})", 300), "context.exceeded"
    return _clip(err, 300), "model.error"


class ModeError(ValueError):
    """A request the session's mode does not allow (`code` for the clients)."""

    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.status = status


class FullAccessDenied(PermissionError):
    """Full access credentials cannot be handed to a different principal (SPEC §83.3)."""
    pass


def _clip(s: Any, n: int) -> str:
    t = " ".join(str(s if s is not None else "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def summarize_args(tool: str, args: Optional[Dict[str, Any]]) -> str:
    """Never file contents: a command, a path, a pattern."""
    a = args or {}
    if tool in ("bash", "host_exec"):
        return _clip(a.get("command"), ARGS_CHARS)
    if tool in ("grep", "find"):
        return _clip(" ".join(str(a.get(k)) for k in ("pattern", "path") if a.get(k)), ARGS_CHARS)
    return _clip(a.get("path") or a.get("file_path") or "", ARGS_CHARS)


FULL_COMMAND_CHARS = 4000
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def full_command(tool: str, args: Optional[Dict[str, Any]]) -> str:
    """The text of an approval CARD for a command: the WHOLE command (up to FULL_COMMAND_CHARS, newlines kept), with control and
    invisible characters made visible (`\\x1b`), so nothing can hide behind a clip or a terminal trick. Other tools keep the
    short summary. The tail of a long command is exactly where a payload would sit."""
    a = args or {}
    if tool not in ("bash", "host_exec"):
        return summarize_args(tool, a)
    text = str(a.get("command") or "")
    text = _CTRL.sub(lambda m: f"\\u{ord(m.group()):04x}", text).strip()
    if len(text) > FULL_COMMAND_CHARS:
        text = text[:FULL_COMMAND_CHARS] + f"\n... ({len(text) - FULL_COMMAND_CHARS} more characters not shown / caratteri non mostrati: refuse if you cannot read it all / rifiuta se non riesci a leggerlo tutto)"
    return text


_CLEANUP_PROGS = {"rm", "rmdir", "unlink", "shred"}


def _is_cleanup(command: str) -> bool:
    """The command may delete: any word that names rm/rmdir/unlink/shred (by its base name, quotes removed) or `-delete`, in any
    spelling the tokenizer accepts; a command the tokenizer cannot read counts as one (fail closed)."""
    import posixpath

    from . import readonly
    try:
        parts = readonly.tokenize(str(command or ""), collect_writes=True, status_ok=True)
    except readonly.Unsafe:
        return True
    inside = re.compile(r"(?:^|[\s;&|(`'\"/])(?:rm|rmdir|unlink|shred)(?:\s|$)|(?:^|\s)-delete\b")      # a shell body is ONE word: look in it
    return any(posixpath.basename(w.text) in _CLEANUP_PROGS or w.text == "-delete" or inside.search(w.text)
               for sp in parts for w in sp.words)


def event_args(tool: str, args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The arguments of a tool call as the session's EVENTS, activity and stored state may carry them: a host command that may
    delete (`rm`, `find -delete`, in any spelling the tokenizer reads, or one it cannot read) shows no operands (a file name may be
    personal or secret, and a cleanup inside the session worktree is approved with no one asked). The tool gets the real arguments."""
    a = dict(args or {})
    if tool == "host_exec" and _is_cleanup(str(a.get("command") or "")):
        a["command"] = "a cleanup command (operands not shown)"
    return a


def compact_error_code(err: str, aborted: bool = False) -> str:
    if aborted:
        return "compact.aborted"
    low = (err or "").lower()
    for needle, code in COMPACT_ERRORS:
        if needle in low:
            return code
    return "compact.failed"


def rel_work(p: str) -> str:
    p = str(p or "")
    if p.startswith("/work/"):
        return p[len("/work/"):]
    return p.lstrip("./") if not p.startswith("/") else p


# SPEC §779 (F3): what a headless board child is told when it asks for something that needs a yes
KID_REFUSAL = ("this is a headless sub-agent of a board card: what would need a yes is refused. "
               "Do not retry it; say in your answer what was not possible.")
