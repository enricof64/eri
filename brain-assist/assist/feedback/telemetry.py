# SPDX-License-Identifier: AGPL-3.0-only
"""Per-step LLM telemetry of recorded turns, aggregated (SPEC §180.8, P0).

Every recorded ERI turn keeps, in its assistant message's internal
`meta.trace` (`trace.capture`), one compact row per LLM step: `ms`,
`first_token_ms`, `prompt_tokens`, `cached_tokens`, `completion_tokens`,
`finish_reason`, the tool names the step asked for; and per turn the model,
the surface (`client`, `/voice` for a spoken turn), the declared tool block
(`tools_offered`, `tools_tokens`) and the tool-pack mode when not off.
Numbers and names only: no question, answer or tool argument.

:func:`summarize` turns such traces into per-surface figures (p50/p90 of the
first step's time to first token, steps per turn, turn time, cache ratio),
the same shape the eval prints for its runs, so the A/B of §180.9 and the
dashboard read one thing. :func:`collect` reads them from the history store.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence

MAX_ROWS = 20000


def _pct(values: Sequence[float], p: float) -> Optional[float]:
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def _ratio(num: float, den: float) -> Optional[float]:
    return round(num / den, 3) if den else None


def _steps(tr: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [s for s in tr.get("llm_steps") or [] if isinstance(s, dict)]


def summarize(traces: Iterable[Dict[str, Any]], key: str = "surface") -> Dict[str, Any]:
    """`{surface: figures}` plus `"all"`. A trace without `llm_steps` (turns
    recorded before P0, or without an LLM call) is skipped."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for tr in traces:
        if not isinstance(tr, dict) or not _steps(tr):
            continue
        g = str(tr.get(key) or "unknown")
        groups.setdefault(g, []).append(tr)
        groups.setdefault("all", []).append(tr)
    return {g: _figures(rows) for g, rows in sorted(groups.items())}


def _figures(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    ttft, n_steps, turn_ms, p1, tools_tok = [], [], [], [], []
    prompt = cached = prompt1 = cached1 = 0
    packs: Dict[str, int] = {}          # SPEC §180.8 (P1): pack loads per source
    use_errs = 0
    for tr in rows:
        for src in (tr.get("packs") or {}).values() if isinstance(tr.get("packs"), dict) else ():
            packs[str(src)] = packs.get(str(src), 0) + 1
        if isinstance(tr.get("use_tool_errors"), int):
            use_errs += tr["use_tool_errors"]
        st = _steps(tr)
        n_steps.append(len(st))
        first = st[0]
        ttft.append(first.get("first_token_ms"))
        p1.append(first.get("prompt_tokens"))
        if tr.get("total_ms") is not None:
            turn_ms.append(tr["total_ms"])
        if tr.get("tools_tokens") is not None:
            tools_tok.append(tr["tools_tokens"])
        for i, s in enumerate(st):
            # a step without `cached_tokens` (a provider that does not say) is not counted
            if s.get("prompt_tokens") is None or s.get("cached_tokens") is None:
                continue
            prompt += int(s["prompt_tokens"])
            cached += int(s["cached_tokens"])
            if i == 0:
                prompt1 += int(s["prompt_tokens"])
                cached1 += int(s["cached_tokens"])
    ver = [tr["verify"] for tr in rows if isinstance(tr.get("verify"), dict)]
    return {"turns": len(rows),
            # SPEC §698: the answer check (shadow or on): how many turns it ran on, flagged, failed
            "verify": ({"checked": len(ver), "flagged": sum(1 for v in ver if v.get("n_issues")),
                        "errors": sum(1 for v in ver if v.get("error")),
                        "kinds": {k: sum(1 for v in ver if k in (v.get("kinds") or ()))
                                  for k in sorted({k for v in ver for k in v.get("kinds") or ()})},
                        # the turns to look at by hand in the history (no issue text is stored)
                        "flagged_turn_ids": [tr.get("turn_id") for tr in rows
                                             if isinstance(tr.get("verify"), dict)
                                             and tr["verify"].get("n_issues") and tr.get("turn_id")][:50],
                        "ms_p50": _pct([v.get("ms") for v in ver], 0.5),
                        "ms_p90": _pct([v.get("ms") for v in ver], 0.9)} if ver else None),
            "ttft_ms_p50": _pct(ttft, 0.5), "ttft_ms_p90": _pct(ttft, 0.9),
            "steps_p50": _pct(n_steps, 0.5), "steps_p90": _pct(n_steps, 0.9),
            "steps_mean": round(sum(n_steps) / len(n_steps), 2) if n_steps else None,
            "turn_ms_p50": _pct(turn_ms, 0.5), "turn_ms_p90": _pct(turn_ms, 0.9),
            "step1_prompt_tokens_p50": _pct(p1, 0.5),
            "tools_tokens_p50": _pct(tools_tok, 0.5),
            "cache_ratio": _ratio(cached, prompt), "step1_cache_ratio": _ratio(cached1, prompt1),
            "pack_loads": packs, "use_tool_errors": use_errs}


def collect(since: float, until: Optional[float] = None, owner: str = "",
            max_rows: int = MAX_ROWS) -> List[Dict[str, Any]]:
    """The traces of assistant messages recorded in [since, until), all
    owners unless `owner` is given; `surface` falls back to the message's
    channel. Never raises: a store problem gives an empty list."""
    from ..history import service as hsvc
    until = time.time() if until is None else until
    q = ("SELECT m.channel, m.meta FROM messages m JOIN conversations c ON c.id = m.conversation_id "
         "WHERE m.role='assistant' AND m.created_at>=? AND m.created_at<? AND m.meta LIKE '%llm_steps%'")
    args: List[Any] = [since, until]
    if owner:
        q += " AND c.owner=?"
        args.append(owner)
    q += " ORDER BY m.created_at DESC LIMIT ?"
    args.append(int(max_rows))
    try:
        rows = hsvc.store().execute(q, tuple(args))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        meta = r.get("meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                continue
        tr = dict((meta or {}).get("trace") or {})
        if not tr:
            continue
        tr.setdefault("surface", r.get("channel") or "unknown")
        out.append(tr)
    return out


def report(days: float = 7.0, owner: str = "") -> Dict[str, Any]:
    now = time.time()
    since = now - max(0.04, min(float(days), 90.0)) * 86400
    traces = collect(since, now, owner)
    return {"since": since, "until": now, "turns": len(traces), "surfaces": summarize(traces)}
