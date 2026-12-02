# SPDX-License-Identifier: AGPL-3.0-only
"""The trace of one ERI turn, for «Non va» (SPEC §152).

Two halves:

* :func:`capture` runs when a turn is recorded (``history.service._record``)
  and keeps, on the assistant message's ``meta.trace``, what the step timeline
  does not already hold: each tool result's SIZE (never its text: tool results
  are not stored, SPEC §23), the per-call log entry (source, results, ms, error),
  the LLM steps and the limits the turn hit (loop guard, truncation, retries).
  ``meta.trace`` is internal: ``public_message`` never returns it.
* :func:`build` assembles, when the person taps «Non va», the bounded and
  redacted trace the diagnosis reads: question, answer, steps with their sizes,
  sources, background jobs and their timing against the answer, what came
  later in the chat, and the brain-assist warnings that name this turn.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from . import logring

MAX_TOOLS = 40
QUESTION_CHARS = 2000
ANSWER_CHARS = 4000
REASONING_CHARS = 1500
NOTE_CHARS = 300
JOB_RESULT_CHARS = 1500
LATER_CHARS = 300
LATER_MAX = 5
JOBS_MAX = 8
#: the whole trace, serialized; past it the long texts are cut again
TRACE_CHARS = 24000

# ── redaction ────────────────────────────────────────────────────────────────

_SECRETS = [
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(?:sbmcp|sk|ghp|gho|ghs|ghu|github_pat|glpat|xox[abp])[_-][A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)\b(token|secret|password|passwd|pwd|api[_-]?key|authorization|cookie|session)"
               r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&\"']+)"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),   # JWT
    re.compile(r"\b[A-Fa-f0-9]{40,}\b"),
    re.compile(r"\b[A-Za-z0-9+/]{48,}={0,2}"),
]
_QUERY = re.compile(r"(https?://[^\s?#\"']+)\?[^\s\"']*")
REDACTED = "‹redacted›"


def redact(text: Any) -> str:
    """`text` without anything that looks like a credential, and URLs without
    their query string (it can carry a token)."""
    s = str(text or "")
    s = _QUERY.sub(r"\1?…", s)
    for rx in _SECRETS:
        if rx.groups >= 3:
            s = rx.sub(lambda m: m.group(1) + m.group(2) + REDACTED, s)
        else:
            s = rx.sub(REDACTED, s)
    return s


def _clip(text: Any, n: int) -> str:
    s = redact(text).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _deep_redact(v: Any) -> Any:
    if isinstance(v, str):
        return redact(v)
    if isinstance(v, list):
        return [_deep_redact(x) for x in v]
    if isinstance(v, dict):
        return {k: _deep_redact(x) for k, x in v.items()}
    return v


# ── capture (at record time) ─────────────────────────────────────────────────

#: SPEC §180.8: per-step telemetry kept on the message, first steps only
MAX_LLM_STEPS = 12
_STEP_NUM = ("ms", "first_token_ms", "prompt_tokens", "cached_tokens", "completion_tokens")


def _int(v: Any) -> Optional[int]:
    try:
        return None if v is None else int(round(float(v)))
    except (TypeError, ValueError):
        return None


def llm_steps(llm: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One compact row per LLM step (numbers, finish reason, tool names)."""
    rows = []
    for e in llm[:MAX_LLM_STEPS]:
        d: Dict[str, Any] = {}
        for k in _STEP_NUM:
            n = _int(e.get(k))
            if n is not None:
                d[k] = n
        if e.get("finish_reason"):
            d["finish_reason"] = str(e["finish_reason"])[:20]
        # SPEC §690: optional, absent in traces recorded before. Hashes and a level word only.
        if e.get("prefix_fp"):
            d["prefix_fp"] = str(e["prefix_fp"])[:60]
        if e.get("reasoning"):
            d["reasoning"] = str(e["reasoning"])[:20]
        if e.get("tools"):
            d["tools"] = [str(t)[:80] for t in e["tools"]][:8]
        rows.append(d)
    return rows


def capture(timings: Dict[str, Any], turn_messages: List[dict], turn_id: str = "") -> Dict[str, Any]:
    """`meta.trace` of an assistant message: compact, never raises."""
    try:
        return _capture(timings or {}, turn_messages or [], turn_id)
    except Exception:  # noqa: BLE001 — the history never fails a turn
        return {}


def _verify_row(v: Dict[str, Any]) -> Dict[str, Any]:
    """The answer check of a turn (SPEC §162.4, §698): mode, outcome, cost in numbers, the NUMBER of
    issues and their kinds from a closed set. Never the text of an issue: it quotes the person's documents."""
    from .. import verify
    d: Dict[str, Any] = {"mode": str(v.get("mode") or "")[:10]}
    if "ok" in v:
        d["ok"] = bool(v["ok"])
    if v.get("error"):
        d["error"] = str(v["error"])[:40]
    for k in ("ms", "input_chars", "prompt_tokens", "completion_tokens", "cached_tokens"):
        n = _int(v.get(k))
        if n is not None:
            d[k] = n
    issues = [str(i) for i in (v.get("issues") or [])[:3]]
    if issues:
        d["n_issues"] = len(issues)
        d["kinds"] = sorted({verify.kind_of(i) for i in issues})
    return d


def _capture(timings: Dict[str, Any], turn_messages: List[dict], turn_id: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if turn_id:
        out["turn_id"] = str(turn_id)[:80]
    sizes = []
    for m in turn_messages:
        if m.get("role") == "tool":
            c = m.get("content")
            n = len(c) if isinstance(c, str) else len(json.dumps(c, ensure_ascii=False, default=str))
            sizes.append([str(m.get("tool_call_id") or "")[:80], n])
    if sizes:
        out["sizes"] = sizes[:MAX_TOOLS]
    calls = []
    for e in (timings.get("tools") or [])[:MAX_TOOLS]:
        if not isinstance(e, dict):
            continue
        d = {k: e[k] for k in ("tool", "source", "results", "ms", "ok", "err", "prefetch", "via")
             if e.get(k) is not None}
        if "err" in d:
            d["err"] = str(d["err"])[:80]
        calls.append(d)
    if calls:
        out["calls"] = calls
    llm = [e for e in timings.get("llm") or [] if isinstance(e, dict)]
    if llm:
        out["llm"] = {"steps": len(llm), "ms": round(sum(float(e.get("ms") or 0) for e in llm)),
                      "prompt_tokens": max((int(e.get("prompt_tokens") or 0) for e in llm), default=0),
                      "completion_tokens": sum(int(e.get("completion_tokens") or 0) for e in llm)}
        out["llm_steps"] = llm_steps(llm)
    for k in ("model", "surface", "tools_offered", "tools_tokens", "tool_packs", "pack_profile", "packs", "packs_fallback", "agent",
              "use_tool_errors", "use_tool_autoloads"):
        if timings.get(k) not in (None, "", {}):     # SPEC §180.8: numbers and names only
            out[k] = timings[k]
    limits: Dict[str, Any] = {}
    for k in ("loop_stopped", "loops", "truncated", "length_retry", "context_retry",
              "context_condensing", "summary_step", "resumed", "thinking_budget"):
        if timings.get(k) not in (None, False, [], {}):
            limits[k] = timings[k]
    if timings.get("text_tool_calls"):
        limits["text_tool_calls"] = len(timings["text_tool_calls"])
    if limits:
        out["limits"] = limits
    v = timings.get("verify")
    if isinstance(v, dict):         # SPEC §698: what the answer check (shadow or on) found
        out["verify"] = _verify_row(v)
    if timings.get("total") is not None:
        out["total_ms"] = timings["total"]
    # SPEC §224: the phases a voice turn already measured (numbers only)
    phases = {k: v for k in ("stt", "stt_early", "route", "prefetch", "llm_first_token")
              if isinstance(v := timings.get(k), (int, float)) and not isinstance(v, bool)}
    if phases:
        out["phases"] = phases
    return out


# ── build (when «Non va» is tapped) ──────────────────────────────────────────

def _steps(steps: List[Dict[str, Any]], sizes: List[List[Any]]) -> tuple:
    left = [list(s) for s in sizes if isinstance(s, (list, tuple)) and len(s) == 2]
    tools: List[Dict[str, Any]] = []
    reasoning: List[str] = []
    loops: List[Dict[str, Any]] = []
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        kind = s.get("kind")
        if kind == "tool" and len(tools) < MAX_TOOLS:
            d: Dict[str, Any] = {"n": len(tools) + 1, "tool": s.get("name"),
                                 "args": _clip(s.get("args") or "", 160),
                                 "status": s.get("status"), "ms": s.get("ms"),
                                 "results": s.get("results")}
            if s.get("error"):
                d["error"] = _clip(s["error"], 120)
            if s.get("agent"):
                d["agent"] = _clip(s["agent"], 80)
            sid = str(s.get("id") or "")
            hit = next((x for x in left if x[0] and sid.endswith("-" + x[0])), None)
            if hit is not None:
                d["result_chars"] = hit[1]
                left.remove(hit)
            tools.append({k: v for k, v in d.items() if v not in (None, "")})
        elif kind == "reasoning" and s.get("text"):
            reasoning.append(str(s["text"]))
        elif kind == "loop_detected":
            loops.append({"tool": s.get("tool"), "count": s.get("count")})
    return tools, _clip("\n".join(reasoning), REASONING_CHARS), loops


def _sources(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for s in (meta.get("sources") or [])[:12]:
        if isinstance(s, dict):
            out.append({k: _clip(s[k], 160) for k in ("n", "kind", "title", "domain", "source")
                        if s.get(k) not in (None, "")})
    for c in (meta.get("citations") or [])[:8]:
        if isinstance(c, dict):
            out.append({"kind": "project_file", "title": _clip(c.get("title") or c.get("path") or "", 160)})
    return out


def _rel(t: Any, t0: float) -> Optional[float]:
    try:
        return round(float(t) - t0, 1)
    except (TypeError, ValueError):
        return None


def _jobs(cid: str, owner: str, asked: float, answered: float) -> List[Dict[str, Any]]:
    """Background jobs of the conversation that this turn started or that
    ran while it did, with times relative to the question (s)."""
    from .. import bgtasks
    try:
        rows = bgtasks._exec(
            "SELECT * FROM bg_tasks WHERE conversation_id=? AND user_id=? AND created<=? "
            "AND (finished IS NULL OR finished>=?) ORDER BY created LIMIT ?",
            (cid, owner, answered + 5, asked - 1, JOBS_MAX * 3))
    except Exception:  # noqa: BLE001 — a trace without jobs is still a trace
        return []
    goals: Dict[str, int] = {}
    for r in rows:
        k = " ".join(str(r.get("goal") or "").lower().split())
        goals[k] = goals.get(k, 0) + 1
    out = []
    for r in rows[:JOBS_MAX]:
        d: Dict[str, Any] = {
            "id": r.get("id"), "origin": r.get("origin") or "assist", "status": r.get("status"),
            "goal": _clip(r.get("goal") or "", 200),
            "created_s": _rel(r.get("created"), asked), "finished_s": _rel(r.get("finished"), asked),
            "followup": r.get("followup"), "steps": r.get("steps"),
        }
        if r.get("finished") is not None:
            d["finished_vs_answer_s"] = _rel(r.get("finished"), answered)
        if r.get("error"):
            d["error"] = _clip(r["error"], 200)
        if r.get("result"):
            d["result_chars"] = len(r["result"])
            d["result_head"] = _clip(r["result"], JOB_RESULT_CHARS)
        same = goals.get(" ".join(str(r.get("goal") or "").lower().split()), 0)
        if same > 1:
            d["same_goal_jobs"] = same
        out.append({k: v for k, v in d.items() if v not in (None, "")})
    return out


def _later(st: Any, cid: str, after_seq: int, asked: float) -> List[Dict[str, Any]]:
    """What the chat received after the answer (a follow-through, the next
    question): shows a job result that arrived, or one never used."""
    try:
        rows = st.messages_in_range(cid, after_seq + 1, after_seq + LATER_MAX)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for m in rows[:LATER_MAX]:
        meta = m.get("meta") or {}
        out.append({"role": m.get("role"), "kind": meta.get("kind") or "message",
                    "at_s": _rel(m.get("created_at"), asked),
                    "text": _clip(m.get("content") or "", LATER_CHARS)})
    return out


def build(st: Any, conv: Dict[str, Any], msg: Dict[str, Any], note: str = "") -> Dict[str, Any]:
    """The trace of the turn that produced assistant message `msg`."""
    meta = msg.get("meta") or {}
    user = st.get_message(msg.get("parent_id") or "") if msg.get("parent_id") else None
    if user is not None and user.get("role") != "user":
        user = None
    answered = float(msg.get("created_at") or 0)
    asked = float((user or {}).get("created_at") or answered)
    tr = meta.get("trace") or {}
    tools, reasoning, loops = _steps(meta.get("steps") or [], tr.get("sizes") or [])
    if not tools and tr.get("calls"):
        # an old turn, or a client without steps: the log entries alone
        tools = [{"n": i + 1, **{k: v for k, v in c.items()}} for i, c in enumerate(tr["calls"])]
    else:
        calls = [c for c in tr.get("calls") or [] if not c.get("prefetch")]
        for t, c in zip(tools, calls):
            if c.get("tool") == t.get("tool") and c.get("source"):
                t["source"] = c["source"]
        pre = [c for c in tr.get("calls") or [] if c.get("prefetch")]
        if pre:
            tools = [{"n": 0, "prefetch": True, **c} for c in pre] + tools
    turn_id = str(tr.get("turn_id") or (user or {}).get("meta", {}).get("turn_id") or "")
    jobs = _jobs(conv["id"], conv["owner"], asked, answered)
    out: Dict[str, Any] = {
        "conversation_id": conv["id"], "message_id": msg["id"], "turn_id": turn_id or None,
        "channel": msg.get("channel"), "model": msg.get("model"),
        "user_note": _clip(note, NOTE_CHARS),
        "question": _clip((user or {}).get("content") or "", QUESTION_CHARS),
        "question_input": ((user or {}).get("meta") or {}).get("input") or "text",
        "answer": _clip(msg.get("content") or "", ANSWER_CHARS),
        "answer_after_s": round(answered - asked, 1),
        "timings": meta.get("timings"),
        "llm": tr.get("llm"),
        "llm_steps": tr.get("llm_steps"),
        "limits": tr.get("limits"),
        "loop_guard": loops or None,
        "tools": tools,
        "reasoning_head": reasoning or None,
        "sources": _sources(meta),
        "asked_user": bool(meta.get("ask")),
        "background_jobs": jobs,
        "later_in_chat": _later(st, conv["id"], int(msg.get("seq") or 0), asked),
        "warnings": logring.matching([x for x in (turn_id, conv["id"], *[j.get("id") for j in jobs]) if x],
                                     asked - 5, answered + 3600),
    }
    out = {k: v for k, v in out.items() if v not in (None, "", [], {})}
    return _bound(_deep_redact(out))


def _bound(tr: Dict[str, Any]) -> Dict[str, Any]:
    """At most TRACE_CHARS once serialized: the long texts are cut first."""
    for key, n in (("reasoning_head", 400), ("answer", 1500), ("question", 800), ("later_in_chat", 0),
                   ("warnings", 0), ("background_jobs", 0), ("tools", 0)):
        if len(json.dumps(tr, ensure_ascii=False, default=str)) <= TRACE_CHARS:
            break
        if key not in tr:
            continue
        if isinstance(tr[key], str):
            tr[key] = tr[key][:n] + "…"
        elif key == "background_jobs":
            for j in tr[key]:
                if "result_head" in j:
                    j["result_head"] = j["result_head"][:300] + "…"
        elif isinstance(tr[key], list):
            tr[key] = tr[key][: max(1, len(tr[key]) // 2)]
    return tr
