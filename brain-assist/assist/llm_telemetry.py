# SPDX-License-Identifier: MPL-2.0
"""Per-call context telemetry: the SIZE of what each LLM call carried, never its content.

`LLM_CONTEXT_TELEMETRY=1` (off by default) makes the agentic loop describe each model call as one row of numbers: the
size of the system message, the tool schemas, the conversation and the share of it that is tool results, the tokens in and
out, the cache-hit ratio, the model alias, the lane (chat / consult / crew), the agent and project slug and the duration.
Nothing else: no prompt, no answer, no tool argument, no tool output, no message text and no per-message id ever reaches a
row, a metric, a log line or an exception message. Sizes are character counts (`len` of the text parts; image parts count 0).

Cost: counting walks the messages once; the aggregate update is a dict increment under a lock; the SQLite row is queued
to a daemon thread that writes batches (a failure there is logged at debug and dropped). `record` never raises, so a
broken telemetry can never break a model call. Off, nothing is built, nothing is written.

Prometheus labels are bounded: lane (3), model alias, and agent/project slugs limited to the first `MAX_SLUGS` distinct
values per process (the rest is `other`).
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

log = logging.getLogger("brain-assist.llm_telemetry")

MAX_SLUGS = 20
RETENTION_DAYS = 30
BATCH = 50
FLUSH_S = 5.0
LANES = ("chat", "consult", "crew")
_SLUG = re.compile(r"[^a-z0-9._-]+")

_SCHEMA = """CREATE TABLE IF NOT EXISTS llm_context_calls (
  ts REAL NOT NULL, lane TEXT, model TEXT, agent TEXT, project TEXT, step INTEGER,
  system_chars INTEGER, tools_chars INTEGER, tools_n INTEGER, messages_chars INTEGER, messages_n INTEGER,
  tool_result_chars INTEGER, tool_result_n INTEGER, tokens_in INTEGER, tokens_out INTEGER, tokens_cached INTEGER,
  cache_ratio REAL, ms INTEGER)"""
_COLS = ("ts", "lane", "model", "agent", "project", "step", "system_chars", "tools_chars", "tools_n", "messages_chars",
         "messages_n", "tool_result_chars", "tool_result_n", "tokens_in", "tokens_out", "tokens_cached", "cache_ratio", "ms")


def enabled() -> bool:
    return (os.getenv("LLM_CONTEXT_TELEMETRY", "0") or "0").strip().lower() in ("1", "true", "yes", "on")


def _path() -> str:
    return os.getenv("LLM_CONTEXT_TELEMETRY_DB") or os.path.join(os.getenv("DATA_DIR", "/data") or "/data",
                                                                   "llm-context.sqlite")


def slug(raw: Any) -> str:
    """A short lowercase label: letters, digits, `._-` only (so an id or a name can never smuggle text in)."""
    return _SLUG.sub("-", str(raw or "").strip().lower())[:40].strip("-")


def _text_chars(content: Any) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(p["text"]) for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
    return 0


def measure(messages: Sequence[dict], tools: Optional[Sequence[dict]]) -> Dict[str, int]:
    """Sizes only. `messages_*` is everything after the system message; `tool_result_*` is the `tool` role subset of it."""
    system = msgs = tr_c = tr_n = n = 0
    for i, m in enumerate(messages or []):
        if not isinstance(m, dict):
            continue
        c = _text_chars(m.get("content"))
        if m.get("tool_calls"):
            c += sum(len(str((t.get("function") or {}).get("arguments") or "")) for t in m["tool_calls"]
                     if isinstance(t, dict))
        if m.get("role") == "system" and i == 0:
            system = c
            continue
        n += 1
        msgs += c
        if m.get("role") == "tool":
            tr_n += 1
            tr_c += c
    tools_c = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) if tools else 0
    return {"system_chars": system, "tools_chars": tools_c, "tools_n": len(tools or []), "messages_chars": msgs,
            "messages_n": n, "tool_result_chars": tr_c, "tool_result_n": tr_n}


class _Aggregates:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.sums: Dict[tuple, Dict[str, float]] = {}
        self.slugs: Dict[str, set] = {"agent": set(), "project": set()}

    def bounded(self, kind: str, value: str) -> str:
        if not value:
            return "none"
        s = self.slugs[kind]
        if value in s:
            return value
        if len(s) < MAX_SLUGS:
            s.add(value)
            return value
        return "other"

    def add(self, row: Dict[str, Any]) -> None:
        with self.lock:
            key = (row["lane"], row["model"], self.bounded("agent", row["agent"]), self.bounded("project", row["project"]))
            a = self.sums.setdefault(key, {k: 0.0 for k in _SUM_KEYS})
            a["calls"] += 1
            for k in _SUM_KEYS[1:]:
                a[k] += row.get(k) or 0

    def snapshot(self) -> Dict[tuple, Dict[str, float]]:
        with self.lock:
            return {k: dict(v) for k, v in self.sums.items()}


_SUM_KEYS = ("calls", "system_chars", "tools_chars", "messages_chars", "tool_result_chars", "tokens_in", "tokens_out",
             "tokens_cached", "ms")
AGG = _Aggregates()
_Q: "queue.SimpleQueue[Optional[Dict[str, Any]]]" = queue.SimpleQueue()
_THREAD: Dict[str, Any] = {"t": None}
_START = threading.Lock()


def lane_of(turn_id: str, channel: Optional[dict]) -> str:
    if str(turn_id or "").startswith("crew"):
        return "crew"
    return "consult" if (channel or {}).get("consult") else "chat"


def record(messages: Sequence[dict], tools: Optional[Sequence[dict]], *, model: str, lane: str, agent: Any = "",
           project: Any = "", step: int = 0, usage: Optional[dict] = None, ms: Any = None) -> None:
    """Never raises. Called after a model call with what it sent and what it cost."""
    if not enabled():
        return
    try:
        u = usage or {}
        tin, tout = u.get("prompt_tokens"), u.get("completion_tokens")
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
        row: Dict[str, Any] = {
            "ts": time.time(), "lane": lane if lane in LANES else "chat", "model": slug(model) or "unknown",
            "agent": slug(agent), "project": slug(project), "step": int(step or 0), **measure(messages, tools),
            "tokens_in": int(tin or 0), "tokens_out": int(tout or 0), "tokens_cached": int(cached or 0),
            "cache_ratio": round(cached / tin, 4) if cached is not None and tin else None, "ms": int(ms or 0)}
        AGG.add(row)
        _ensure_thread()
        _Q.put(row)
    except Exception:  # noqa: BLE001
        log.debug("llm context telemetry failed", exc_info=True)


def _ensure_thread() -> None:
    if _THREAD["t"] is not None and _THREAD["t"].is_alive():
        return
    with _START:
        if _THREAD["t"] is None or not _THREAD["t"].is_alive():
            t = threading.Thread(target=_writer, name="llm-context-telemetry", daemon=True)
            _THREAD["t"] = t
            t.start()


def _flush(db: sqlite3.Connection, rows: List[Dict[str, Any]]) -> None:
    db.executemany(f"INSERT INTO llm_context_calls ({','.join(_COLS)}) VALUES ({','.join('?' * len(_COLS))})",
                   [tuple(r.get(c) for c in _COLS) for r in rows])
    db.execute("DELETE FROM llm_context_calls WHERE ts < ?", (time.time() - RETENTION_DAYS * 86400,))
    db.commit()


def _writer() -> None:
    db: Optional[sqlite3.Connection] = None
    rows: List[Dict[str, Any]] = []
    deadline = time.monotonic() + FLUSH_S
    while True:
        try:
            item = _Q.get(timeout=max(0.1, deadline - time.monotonic()))
            if item is None:
                break
            rows.append(item)
        except queue.Empty:
            pass
        if rows and (len(rows) >= BATCH or time.monotonic() >= deadline):
            try:
                if db is None:
                    db = sqlite3.connect(_path(), timeout=5)
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute(_SCHEMA)
                _flush(db, rows)
            except Exception:  # noqa: BLE001 - a lost batch is acceptable, a broken call is not
                log.debug("llm context telemetry write failed", exc_info=True)
                db = None
            rows = []
        if time.monotonic() >= deadline:
            deadline = time.monotonic() + FLUSH_S
    if db is not None:
        db.close()


def metrics() -> List[tuple]:
    """Prometheus samples for `/metrics`; empty unless the flag is on. Counters of sizes and tokens, bounded labels."""
    if not enabled():
        return []
    snap = AGG.snapshot()
    out: List[tuple] = []
    helps = {"calls": "model calls", "system_chars": "characters of the system message",
             "tools_chars": "characters of the tool schemas", "messages_chars": "characters of the conversation messages",
             "tool_result_chars": "characters of the tool results inside the conversation",
             "tokens_in": "prompt tokens", "tokens_out": "completion tokens", "tokens_cached": "prompt tokens served from the cache",
             "ms": "milliseconds spent in model calls"}
    for k in _SUM_KEYS:
        out.append((f"assist_llm_ctx_{k}_total", "counter", f"LLM_CONTEXT_TELEMETRY: {helps[k]} (sizes and counts only)",
                    [({"lane": a, "model": b, "agent": c, "project": d}, v[k]) for (a, b, c, d), v in sorted(snap.items())]))
    return out


def reset() -> None:
    """Tests only."""
    AGG.reset()
