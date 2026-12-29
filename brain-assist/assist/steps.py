# SPDX-License-Identifier: MPL-2.0
"""Step timeline of a turn and the loop guard (SPEC §23).

A turn is a sequence of steps the chat clients show as a condensed timeline:

- `reasoning` — the model thought (`ms`, `text` when the backend streams it);
- `tool`      — one tool call (`name`, `args` summary as in the tool log,
  `status` running|ok|error, `ms`, `results` count, `error`). Tool RESULTS are
  never sent nor stored (same rule as the history: only names and counts) with ONE declared
  exception (SPEC §312): the `display` of a `progress_list` (item labels and statuses a tool
  chose to show the person), sent and stored on the step, never in `timings` or the logs;
- `text`      — interim assistant text written before a tool call (the text
  streamed so far moves from the bubble into the timeline);
- `loop_detected` — the loop guard stopped a repeated tool (`tool`, `count`).
- `task` / `auto_approved` — ERI Code session modes (SPEC §25.16): one OpenSpec task
  (`name` = task id, `text`, `status`) and an action Auto mode approved by itself
  (`readonly: true` = a provably read-only command, «auto (sola lettura)», §27.8).
- `permission_mode` — the owner switched the ERI Code permission mode (`mode`, §25.17).
- `shared_file` — ERI Code's agent handed the user a file with share_file (SPEC §137):
  `name`, `size` (bytes), `mime`, `session` + `file_id` (download at
  `/v1/code/sessions/{session}/shared/{file_id}`), `note`, `text` («name · size»).
  Kept even past MAX_STEPS: the card is how the person gets the file.
- `net_access` — internet allowed for the ERI Code session after a private read
  (`state` on), or revoked (`state` off; SPEC §138).
- `model` — the owner changed the ERI Code model between prompts (`text` = the model's
  name, `mode` = the reasoning option, `name` = the session's id; §125).
- `code_task` — an ERI Code session started from the chat (SPEC §144): `name` = the
  project, `text` = the task, `mode` = the code mode, `state` approval | running | done |
  failed | denied | expired | cancelled, `session` once it exists, `url` = its PR,
  `space` = the project's space; `live: true` on the turn that asked (its state is read
  again from the task when the conversation is loaded). Kept past MAX_STEPS: a card.

A `consult_agent` tool step (SPEC §117) also carries `agent` (the consulted
agent's name) and `sub`: that agent's own tool calls (`name`, `args`,
`status`, `ms`, at most 24), shown collapsed under it, plus `think` (the specialist's own
reasoning text, ≤ 8000 characters) and `at` (when it started, epoch ms) for the consult card,
and, SPEC §154.12, `waiting` (the question the specialist asked back) or `resumed` (a continued session);
when it finished, `answer_head` (the first ≤ 240 characters of its answer, plain text, for the card's preview), and
`why` (`keyword` | `model_choice` | `user_picked`: why this agent was asked, absent when unknown).

Live, every step goes to the client as `{"type": "step", "turn_id", "step"}`;
a step with an `id` already seen replaces it (a tool goes running → ok). The
final list is stored, compact and capped, on the assistant message (`steps`).

The loop guard: the same tool with the same (normalized) arguments 3 times in
one turn (2 for the tools that CREATE something, `PER_TOOL_SAME_ARGS`) — which
also catches an A/B/A/B alternation —, or the same tool 5 times whose last
`STALE_STREAK` calls in a row brought nothing new (arguments already used, or a
successful result already seen), or 5 failures of it in a row, is a loop.
Different arguments that return new data are progress, however many: a stale
result now and then between them does not add up (SPEC §155). The model gets a
note in the tool result; if it calls that tool again the call is not executed
and the model gets one last step WITHOUT tools to answer with what it found
(SPEC §155); only when that step says nothing the turn ends with the honest
message that says what went wrong (SPEC §81: the last result, failed or not,
and a hint for the tool), in the person's language (`user_texts`).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit
from typing import Any, Awaitable, Callable, Dict, List, Optional

from . import toollog, user_texts

# Caps of what is emitted and stored (per step / per turn).
MAX_STEPS = 40
ARGS_CHARS = 160
TEXT_CHARS = 600
# SPEC «turn timeline»: an interim assistant text (written before a tool call) is shown to
# the person as normal message text, so it keeps its line breaks and a longer cap, and has
# its own budget: a long run of tool calls (40 steps) must not push the findings out.
TEXT_STEP_CHARS = 2000
MAX_TEXT_STEPS = 30
REASONING_CHARS = 8000          # SPEC §37.2: the «Ragionamento» block
DETAIL_CHARS = 60               # SPEC §153.2: a tool's own words on its step («parte 2/3»)

REASONING_EVERY_S = 0.15        # coalescing of `reasoning_delta`
PROGRESS_EVERY_S = 0.4          # coalescing of a tool's live `progress_list`

SAME_ARGS_LIMIT = 3
SAME_TOOL_LIMIT = 5
# SPEC §155: consecutive calls of a tool with nothing new (arguments already
# used, or a successful result already seen) that, from SAME_TOOL_LIMIT calls
# on, make a loop. Before, two stale results ANYWHERE in the turn were enough:
# 13 different `ls` of an investigation, two of them printing the same thing,
# stopped a specialist agent that was making progress (2026-11-04).
STALE_STREAK = 3
# Tools whose identical repeat is never useful: a second identical `artifact`
# create is a duplicate, a second identical conversion the same failure.
PER_TOOL_SAME_ARGS = {"artifact": 2, "convert_file": 2, "create_office_file": 2, "send_file": 2}
# SPEC §151: tools that wait by themselves (a long poll) and tell the model not
# to call again: a repeat costs a short instant answer, not a stuck turn, so the
# guard allows many more before it ends the turn.
WAIT_TOOLS = {"background_task_status": 10}
# Actions whose repeats are counted per (arguments, result): reading again after
# a change, or an edit that produced a new version, is not a loop (SPEC §113).
RESULT_KEYED = ("read", "list", "get", "update")
REASON_CHARS = 240

# The Brain's search tools (short names). A model that picked the wrong one tends to
# repeat it (search_documents x21 in the 2026-12-01 eval) instead of using the other:
# the guard judges them together (a cap on the whole family per turn) and judges a
# repeat by the QUERY'S WORDS, not by the exact string ("Alice pizzeria" = "pizzeria alice").
SEARCH_TOOLS = ("search_memories", "search_documents", "ask_brain", "search_knowledge")
SEARCH_OTHER = {"search_memories": "search_documents", "search_documents": "search_memories"}
SEARCH_TURN_CAP = 8
SEARCH_NOTE = ("[System note: you already ran this search ({tool}) in this turn. Use the results above and "
               "answer{other}. If they do not contain the answer, say so plainly. Do not search again.]")
_WORDS = re.compile(r"\w+", re.U)

LOOP_NOTE = ("[System note: you are repeating {tool} without getting anything new. "
             "Stop: answer with what you already have, or ask the user.]")
# read_url is judged apart from the other tools (2026-12-01): reading MANY DIFFERENT
# pages is research, not a loop, so there is no cap on the number of pages.
# Three numbers, all set by env:
#   READ_URL_SAME_LIMIT      the same page (same query, same offset) read this many
#                            times is fine; one more is refused, that page only.
#   READ_URL_FAIL_BUDGET     failed reads (404, timeout, blocked...) in one turn,
#                            whatever the URL; the next read is refused.
#   READ_URL_NOT_FOUND_NUDGE 404s in a row, no web_search between, after which the
#                            model is told to search instead of guessing.
READ_SAME_LIMIT = 3
READ_FAIL_BUDGET = 10
NOT_FOUND_NUDGE = 2
READ_SAME_NOTE = ("Not executed: you already read this page {n} times in this turn. Use what you "
                  "already have from it, or read a different page (a URL from web_search results).")
READ_FAIL_NOTE = ("Not executed: {n} page reads failed in this turn, so read_url is stopped. Use "
                  "web_search, or answer with what you have and say what you could not verify.")
NOT_FOUND_NOTE = ("[System note: read_url answered 404 {n} times: those URLs do not exist. "
                  "Call web_search with a narrower query now and read only a URL from its "
                  "results. Do not try more URL variants.]")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def read_key(args: Optional[Dict[str, Any]]) -> str:
    """The page a read_url call asks for: no fragment, host in lower case, no
    trailing slash, query kept, offset (the chunk of the page) part of the key."""
    a = args or {}
    try:
        u = urlsplit(str(a.get("url") or "").strip())
        url = urlunsplit((u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/"), u.query, ""))
    except ValueError:
        url = str(a.get("url") or "").strip()
    try:
        off = max(0, int(a.get("offset") or 0))
    except (TypeError, ValueError):
        off = 0
    return f"{url}#{off}"


_NOT_FOUND = re.compile(r"HTTP (404|410)\b")
# Phrases of a tool result that speak to the MODEL: cut from the reason the person reads.
_MODEL_TAILS = re.compile(r"\s*(Fix it and call the tool again\.?|Do not call \w+ again.*|"
                          r"The user sees it.*|Do NOT .*|Ask the user .*)$", re.S)


def _reason(result: str) -> str:
    """The first line of a tool result, without our data-block tags and the
    instructions meant for the model, for the person to read."""
    line = next((x.strip() for x in str(result or "").splitlines()
                 if x.strip() and not x.strip().startswith(("<", "[System note", "[Nota di sistema"))), "")
    line = _MODEL_TAILS.sub("", line).strip()
    return _one_line(line, REASON_CHARS)


def loop_end(tool: str, count: int, last_result: str = "", failed: bool = False) -> str:
    """The answer of a turn stopped by the loop guard: what happened, the
    last result and what the person can do (SPEC §81)."""
    short = tool.rsplit("__", 1)[-1]
    parts = [user_texts.t("loop_head", tool=short, n=max(count, 2))]
    reason = _reason(last_result)
    if reason:
        parts.append(user_texts.t("loop_failed" if failed else "loop_done", reason=reason))
    hint = {"artifact": "loop_hint_artifact", "convert_file": "loop_hint_convert",
            "create_office_file": "loop_hint_office"}.get(short,
                                                                                      "loop_hint")
    parts.append(user_texts.t(hint))
    return " ".join(parts)


def _multi_line(s: Any, n: int) -> str:
    """Text with its line breaks (lists, paragraphs) kept: spaces collapsed inside each
    line, at most one blank line in a row, trimmed, capped."""
    lines = [" ".join(x.split()) for x in str(s if s is not None else "").replace("\r", "").split("\n")]
    out: List[str] = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    t = "\n".join(out).strip()
    return t if len(t) <= n else t[:n - 1] + "…"


def _budget(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The steps kept: at most MAX_STEPS of any other kind and MAX_TEXT_STEPS interim
    texts, in order of occurrence."""
    out, other, texts = [], 0, 0
    for s in steps:
        if s.get("kind") == "text":
            if texts >= MAX_TEXT_STEPS:
                continue
            texts += 1
        else:
            if other >= MAX_STEPS:
                continue
            other += 1
        out.append(s)
    return out


def _one_line(s: Any, n: int) -> str:
    t = " ".join(str(s if s is not None else "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def args_summary(name: str, args: Optional[Dict[str, Any]]) -> str:
    """The call's arguments as the tool log summarizes them: never a secret,
    a blob or a message body, URLs without their query string."""
    return toollog.summarize_args(name, args)


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return " ".join(v.split()).lower()
    if isinstance(v, dict):
        return {str(k): _norm(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def args_key(args: Optional[Dict[str, Any]]) -> str:
    """Normalized arguments: key order, case and whitespace do not count."""
    return json.dumps(_norm(args or {}), sort_keys=True, ensure_ascii=False)


def search_key(args: Optional[Dict[str, Any]]) -> str:
    """A search call's identity: the SET of words of its query (order, case, punctuation
    and `limit` do not count), plus its other filters (source, user...)."""
    a = dict(args or {})
    words = sorted(set(_WORDS.findall(str(a.pop("query", "") or "").lower())))
    a.pop("limit", None)
    return json.dumps({"q": words, "rest": _norm(a)}, sort_keys=True, ensure_ascii=False)


def loop_note(tool: str) -> str:
    """The note appended to the result of a call the guard flagged."""
    short = tool.rsplit("__", 1)[-1]
    if short in SEARCH_TOOLS:
        other = SEARCH_OTHER.get(short)
        return SEARCH_NOTE.format(tool=short, other=f" (or try {other} ONCE if the question is about the "
                                  f"other kind of data)" if other else "")
    return LOOP_NOTE.format(tool=tool)


def _digest(s: str) -> str:
    return hashlib.sha1(" ".join(str(s).split()).encode()).hexdigest()[:12]


@dataclass
class LoopGuard:
    same_args: int = SAME_ARGS_LIMIT
    same_tool: int = SAME_TOOL_LIMIT
    calls: Dict[str, int] = field(default_factory=dict)
    by_args: Dict[str, int] = field(default_factory=dict)
    seen: Dict[str, set] = field(default_factory=dict)
    flagged: Dict[str, int] = field(default_factory=dict)   # tool -> count when flagged
    last: Dict[str, Any] = field(default_factory=dict)      # tool -> (result, failed)
    stale_hits: Dict[str, int] = field(default_factory=dict)  # tool -> successful results already seen
    fails: Dict[str, int] = field(default_factory=dict)       # tool -> consecutive failures
    streak: Dict[str, int] = field(default_factory=dict)      # tool -> consecutive calls with nothing new
    not_found: int = 0          # read_url 404s since the last web_search
    read_same: int = field(default_factory=lambda: _env_int("READ_URL_SAME_LIMIT", READ_SAME_LIMIT))
    read_fails: int = field(default_factory=lambda: _env_int("READ_URL_FAIL_BUDGET", READ_FAIL_BUDGET))
    nf_nudge: int = field(default_factory=lambda: _env_int("READ_URL_NOT_FOUND_NUDGE", NOT_FOUND_NUDGE))
    page_reads: Dict[str, int] = field(default_factory=dict)
    failed_reads: int = 0
    warned: set = field(default_factory=set)
    searches: int = 0           # calls of the Brain's search tools in this turn, all of them
    search_cap: int = field(default_factory=lambda: _env_int("SEARCH_TURN_CAP", SEARCH_TURN_CAP))
    nudge: str = ""             # a message for the model, set by observe, taken by take_nudge

    def refuse(self, name: str, args: Optional[Dict[str, Any]]):
        """A read_url call that must not run: (message for the model, reason, count)
        or None. Reason `same_page` blocks that page only, `read_errors` every read."""
        if name.rsplit("__", 1)[-1] != "read_url":
            return None
        if self.failed_reads >= self.read_fails:
            return READ_FAIL_NOTE.format(n=self.failed_reads), "read_errors", self.failed_reads
        k = read_key(args)
        if self.page_reads.get(k, 0) >= self.read_same:
            return READ_SAME_NOTE.format(n=self.page_reads[k]), "same_page", self.page_reads[k]
        return None

    def first_warning(self, name: str, args: Optional[Dict[str, Any]], reason: str) -> bool:
        """True once per (reason, page): the person is shown one warning, not one per refusal."""
        key = reason if reason == "read_errors" else reason + read_key(args)
        if key in self.warned:
            return False
        self.warned.add(key)
        return True

    def take_nudge(self) -> str:
        n, self.nudge = self.nudge, ""
        return n

    def blocked(self, name: str) -> bool:
        """The tool was flagged as looping in this turn: do not run it again. Once the search
        family is over its cap, none of its tools runs again."""
        if name.rsplit("__", 1)[-1] in SEARCH_TOOLS and self.searches >= self.search_cap:
            return True
        return name in self.flagged

    def end_text(self, name: str) -> str:
        """The person-facing answer when `name` is stopped (SPEC §81)."""
        result, failed = self.last.get(name, ("", False))
        return loop_end(name, max(self.flagged.get(name, 0), self.calls.get(name, 0)) + 1,
                        result, failed)

    def observe(self, name: str, args: Optional[Dict[str, Any]], result: str,
                failed: bool = False) -> Optional[int]:
        """Record an executed call; the repeat count when it makes a loop (once per tool)."""
        n = self.calls[name] = self.calls.get(name, 0) + 1
        short_name = name.rsplit("__", 1)[-1]
        if short_name in ("web_search", "public_web_search"):
            self.not_found = 0
            self.fails["read_url"] = 0         # a new search is a new approach
        elif short_name == "read_url":
            k = read_key(args)
            self.page_reads[k] = self.page_reads.get(k, 0) + 1
            if failed:
                self.failed_reads += 1
            if failed and _NOT_FOUND.search(result or ""):
                self.not_found += 1
                if self.not_found >= self.nf_nudge:
                    self.nudge = NOT_FOUND_NOTE.format(n=self.not_found)
            else:
                self.not_found = 0
        action = str((args or {}).get("action") or "").lower()
        is_search = short_name in SEARCH_TOOLS
        k = name + "\x00" + (search_key(args) if is_search else args_key(args))
        if is_search:
            self.searches += 1
        if action in RESULT_KEYED:
            # SPEC §113: a re-read whose RESULT differs (the content changed in
            # between) or an edit that made a new version is progress: only the
            # same arguments with the same result count as a repeat.
            k += "\x00" + _digest(result)
        same = self.by_args[k] = self.by_args.get(k, 0) + 1
        # A failure's text is the same for different arguments («HTTP 404»), so it
        # is not "a result already seen": reading ten different files, two of them
        # missing, is progress, not a loop (2026-10-28). Failures count apart.
        d = _digest(result)
        known = self.seen.setdefault(name, set())
        stale = (not failed) and d in known
        known.add(d)
        if stale:
            self.stale_hits[name] = self.stale_hits.get(name, 0) + 1
        # nothing new: the same call again, or a result already seen
        self.streak[name] = self.streak.get(name, 0) + 1 if (same > 1 or stale) else 0
        self.fails[name] = self.fails.get(name, 0) + 1 if failed else 0
        self.last[name] = (result, failed)
        if name in self.flagged:
            return None
        if short_name == "read_url":
            # judged by refuse(): no cap on different pages, no generic loop rules
            if self.failed_reads == self.read_fails and failed:
                self.nudge = READ_FAIL_NOTE.format(n=self.failed_reads)
            return None
        # The stricter limit is for calls that CREATE something (a second identical
        # create is a duplicate). Reading the same artifact twice to check it is
        # normal and must not block the update that follows (2026-10-28).
        strict = action not in ("read", "list", "get")
        short = name.rsplit("__", 1)[-1]
        limit = min(self.same_args, PER_TOOL_SAME_ARGS.get(short, self.same_args)
                    if strict else self.same_args)
        same_tool = self.same_tool
        if short in WAIT_TOOLS:
            limit = same_tool = WAIT_TOOLS[short]
        if same >= limit:
            self.flagged[name] = same
            return same
        if is_search and self.searches >= self.search_cap:
            self.flagged[name] = n
            return n
        if n >= same_tool and self.streak[name] >= min(STALE_STREAK, same_tool):
            self.flagged[name] = n
            return n
        if self.fails.get(name, 0) >= self.same_tool:
            self.flagged[name] = n      # five failures in a row, whatever the arguments
            return n
        return None


Emit = Optional[Callable[[Dict[str, Any]], Awaitable[None]]]


@dataclass
class StepLog:
    """The steps of one turn, emitted live and kept for the history."""
    turn_id: str = ""
    emit: Emit = None
    steps: List[Dict[str, Any]] = field(default_factory=list)
    # SPEC §37.2: reasoning text not yet sent (`reasoning_delta`, coalesced)
    _pending: Dict[str, str] = field(default_factory=dict)
    _sent_at: float = 0.0
    _prog_at: Dict[str, float] = field(default_factory=dict)

    async def put(self, step: Dict[str, Any]) -> None:
        sid = step.get("id")
        i = next((j for j, s in enumerate(self.steps) if sid and s.get("id") == sid), -1)
        if i >= 0:
            self.steps[i] = step
        elif step.get("kind") == "text":
            if sum(1 for x in self.steps if x.get("kind") == "text") >= MAX_TEXT_STEPS:
                return
            self.steps.append(step)
        elif sum(1 for x in self.steps if x.get("kind") != "text") < MAX_STEPS:
            self.steps.append(step)
        else:
            return
        if self.emit is not None:
            try:
                await self.emit({"type": "step", "turn_id": self.turn_id, "step": step})
            except Exception:  # noqa: BLE001 — the timeline never fails a turn
                pass

    async def reasoning(self, sid: str, ms: Optional[float], text: str = "",
                        running: bool = False) -> None:
        st: Dict[str, Any] = {"id": sid, "kind": "reasoning",
                              "status": "running" if running else "ok"}
        if ms is not None:
            st["ms"] = round(ms)
        if text.strip():
            st["text"] = text.strip()[:REASONING_CHARS]
        await self.put(st)

    async def reasoning_delta(self, sid: str, delta: str) -> None:
        """A piece of the thought while the model thinks (SPEC §37.2): added to
        the running step (so a later `attach` replays it) and sent as
        `reasoning_delta`, at most every REASONING_EVERY_S."""
        if not delta:
            return
        st = next((s for s in self.steps if s.get("id") == sid), None)
        if st is not None:
            cur = st.get("text") or ""
            if len(cur) < REASONING_CHARS:
                st["text"] = (cur + delta)[:REASONING_CHARS]
        self._pending[sid] = self._pending.get(sid, "") + delta
        if time.monotonic() - self._sent_at >= REASONING_EVERY_S:
            await self.reasoning_flush(sid)

    async def reasoning_flush(self, sid: str) -> None:
        d = self._pending.pop(sid, "")
        self._sent_at = time.monotonic()
        if not d or self.emit is None:
            return
        try:
            await self.emit({"type": "reasoning_delta", "turn_id": self.turn_id, "id": sid,
                             "delta": d})
        except Exception:  # noqa: BLE001 — the timeline never fails a turn
            pass

    async def text(self, sid: str, text: str) -> None:
        if text.strip():
            # `phase: "interim"` is set by POSITION (a tool call follows in the same turn), never
            # by what the text says; `seg` = its index among the turn's interim texts
            seg = sum(1 for x in self.steps if x.get("kind") == "text" and x.get("id") != sid)
            await self.put({"id": sid, "kind": "text", "text": _multi_line(text, TEXT_STEP_CHARS),
                            "phase": "interim", "seg": seg})

    async def tool_start(self, cid: str, name: str, args: Optional[Dict[str, Any]]) -> None:
        await self.put({"id": cid, "kind": "tool", "name": name,
                        "args": args_summary(name, args), "status": "running"})

    async def tool_progress(self, cid: str, display: Any) -> None:
        """SPEC «turn timeline»: a live `progress_list` of a running tool. Same `step` event
        (replaces the step by id), coalesced to one every PROGRESS_EVERY_S; the last display is
        what `stored()` keeps, so a reload shows the final state."""
        from . import approval_batch
        d = approval_batch.clean_progress(display)
        st = next((x for x in self.steps if x.get("id") == cid and x.get("kind") == "tool"), None)
        if d is None or st is None:
            return
        st = {**st, "display": d}
        self.steps[next(i for i, x in enumerate(self.steps) if x is not None and x.get("id") == cid)] = st
        now = time.monotonic()
        if now - self._prog_at.get(cid, 0.0) < PROGRESS_EVERY_S:
            return
        self._prog_at[cid] = now
        if self.emit is not None:
            try:
                await self.emit({"type": "step", "turn_id": self.turn_id, "step": dict(st)})
            except Exception:  # noqa: BLE001 — the timeline never fails a turn
                pass

    async def tool_end(self, cid: str, name: str, args: Optional[Dict[str, Any]], ok: bool,
                       ms: Optional[float], results: Optional[int] = None,
                       error: Optional[str] = None, detail: Optional[str] = None,
                       display: Any = None) -> None:
        st: Dict[str, Any] = {"id": cid, "kind": "tool", "name": name,
                              "args": args_summary(name, args), "status": "ok" if ok else "error"}
        if detail:
            st["detail"] = _one_line(detail, DETAIL_CHARS)
        if ms is not None:
            st["ms"] = round(ms)
        if isinstance(results, int):
            st["results"] = results
        if not ok and error:
            st["error"] = _one_line(error, 120)
        # SPEC §117: a consult's agent and its nested calls stay on the step
        prev = next((x for x in self.steps if cid and x.get("id") == cid), None)
        for k in ("agent", "sub", "think", "at", "waiting", "resumed", "session", "answer_head", "why"):
            if prev is not None and prev.get(k):
                st[k] = prev[k]
        from . import approval_batch
        disp = approval_batch.clean_progress(display) or (prev or {}).get("display")
        if disp:
            st["display"] = disp          # the FINAL state is always sent (never throttled)
        await self.put(st)

    async def loop(self, name: str, count: int, reason: str = "") -> None:
        """`reason` (read_url only): `same_page` | `read_errors`, so the app says why."""
        st: Dict[str, Any] = {"id": f"loop-{name}" + (f"-{reason}" if reason else ""),
                              "kind": "loop_detected", "tool": name, "count": count}
        if reason:
            st["reason"] = reason
        await self.put(st)

    def stored(self) -> List[Dict[str, Any]]:
        """What goes on the assistant message: finished steps only (a tool
        still `running` when the turn ended is stored as an error)."""
        out = []
        for s in _budget(self.steps):
            s = dict(s)
            if s.get("status") == "running":
                s["status"] = "ok" if s.get("kind") == "reasoning" else "error"
            out.append(s)
        return out


def sanitize(steps: Any) -> List[Dict[str, Any]]:
    """Steps from a client or an old row, re-capped (defensive, never raises)."""
    if not isinstance(steps, list):
        return []
    keep = ("id", "kind", "name", "args", "results", "status", "ms", "error", "text", "tool", "count",
            "reason", "before", "after", "error_code", "readonly", "note", "mode", "state", "detail", "phase", "seg")
    caps = {"args": ARGS_CHARS, "error": 120, "text": REASONING_CHARS, "detail": DETAIL_CHARS}
    out = []
    shared = 0
    for s in steps[:MAX_STEPS * 4]:
        if not isinstance(s, dict):
            continue
        if s.get("kind") == "shared_file":
            # SPEC §137: the download card survives the cap (at most SHARED_MAX)
            d = _shared_step(s)
            if d and shared < SHARED_MAX:
                shared += 1
                out.append(d)
            continue
        if s.get("kind") == "code_task":
            # SPEC §144: the session card survives the cap too (same budget)
            d = code_task_step(s)
            if d and shared < SHARED_MAX:
                shared += 1
                out.append(d)
            continue
        n_text = sum(1 for x in out if x.get("kind") == "text")
        if s.get("kind") == "text":
            if n_text >= MAX_TEXT_STEPS:
                continue
        elif len(out) - shared - n_text >= MAX_STEPS:
            continue
        if s.get("kind") not in (
                "reasoning", "tool", "text", "loop_detected", "task", "auto_approved", "compaction",
                "permission_mode", "model", "net_access"):
            continue
        d = {k: s[k] for k in keep if s.get(k) is not None}
        for k, n in caps.items():
            if isinstance(d.get(k), str):
                d[k] = d[k][:n]
        if s.get("kind") == "text":
            d["phase"] = "interim"
            if not isinstance(d.get("seg"), int) or isinstance(d.get("seg"), bool):
                d["seg"] = n_text
        if s.get("kind") == "tool":
            from . import approval_batch
            disp = approval_batch.clean_progress(s.get("display"))
            if disp:
                d["display"] = disp
            # SPEC §117: the consulted agent and its own tool calls (no results)
            if isinstance(s.get("agent"), str) and s["agent"].strip():
                d["agent"] = s["agent"][:80]
            sub = _sub(s.get("sub"))
            if sub:
                d["sub"] = sub
            # the specialist's reasoning and start time (consult card panel); text only, bounded
            if isinstance(s.get("think"), str) and s["think"].strip():
                d["think"] = s["think"][:REASONING_CHARS]
            if isinstance(s.get("at"), int) and not isinstance(s.get("at"), bool) and s["at"] > 0:
                d["at"] = s["at"]
            # SPEC §154.12: the specialist asked a question back (the card shows «Waiting for your answer»), or
            # this consult continues an open session (the card shows «Continued»)
            if isinstance(s.get("waiting"), str) and s["waiting"].strip():
                d["waiting"] = " ".join(s["waiting"].split())[:400]
            if s.get("resumed") is True:
                d["resumed"] = True
            # the result preview (the first lines of the finished answer) and why this agent was asked: plain text,
            # bounded; `why` only a known value (the card never shows a reason the server did not name)
            if isinstance(s.get("answer_head"), str) and s["answer_head"].strip():
                d["answer_head"] = " ".join(s["answer_head"].split())[:300]
            if s.get("why") in ("keyword", "model_choice", "user_picked"):
                d["why"] = s["why"]
            # SPEC §154.13: the specialist session this step belongs to, for the traces
            if isinstance(s.get("session"), str) and s["session"].startswith("cs_"):
                d["session"] = s["session"][:40]
        out.append(d)
    return out


SHARED_MAX = 20
_HEX12 = re.compile(r"^[0-9a-f]{12}$")
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _shared_step(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A «File condiviso» card (SPEC §137), or None when it is malformed."""
    fid = str(s.get("file_id") or "")
    if not _HEX12.match(fid) or not isinstance(s.get("name"), str):
        return None
    d: Dict[str, Any] = {"id": str(s.get("id") or f"share-{fid}")[:80], "kind": "shared_file",
                         "name": s["name"][:120], "file_id": fid, "status": "ok"}
    if isinstance(s.get("session"), str) and _SESSION_ID.match(s["session"]):
        d["session"] = s["session"]
    if isinstance(s.get("size"), int) and not isinstance(s.get("size"), bool) and s["size"] >= 0:
        d["size"] = s["size"]
    for k, n in (("mime", 100), ("note", 300), ("text", 200)):
        if isinstance(s.get(k), str) and s[k]:
            d[k] = s[k][:n]
    return d


CODE_TASK_STATES = ("approval", "running", "done", "failed", "denied", "expired", "cancelled")
_TASK_ID = re.compile(r"^[0-9a-f]{12}$")


def code_task_step(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A «Sessione ERI Code» card (SPEC §144), or None when it is malformed."""
    tid = str(s.get("task_id") or "")
    if not _TASK_ID.match(tid) or s.get("state") not in CODE_TASK_STATES:
        return None
    d: Dict[str, Any] = {"id": f"codetask-{tid}", "kind": "code_task", "task_id": tid,
                         "state": s["state"], "status": "ok"}
    for k, n in (("name", 120), ("text", 300), ("mode", 20), ("space", 80)):
        if isinstance(s.get(k), str) and s[k]:
            d[k] = s[k][:n]
    if isinstance(s.get("session"), str) and _SESSION_ID.match(s["session"]):
        d["session"] = s["session"]
    url = s.get("url")
    if isinstance(url, str) and url.startswith("https://") and len(url) <= 300 and not any(c.isspace() for c in url):
        d["url"] = url
    if s.get("live") is True:
        d["live"] = True
    return d


SUB_MAX = 24


def _sub(raw: Any) -> List[Dict[str, Any]]:
    """Nested tool calls of a consult step: names, arguments summary, status."""
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw[-SUB_MAX:]:
        if not isinstance(x, dict) or not isinstance(x.get("name"), str):
            continue
        d = {k: x[k] for k in ("id", "name", "args", "status", "ms", "results", "error")
             if x.get(k) is not None}
        for k, n in (("id", 80), ("name", 100), ("args", ARGS_CHARS), ("error", 120)):
            if isinstance(d.get(k), str):
                d[k] = d[k][:n]
        out.append(d)
    return out
