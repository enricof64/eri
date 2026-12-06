# SPDX-License-Identifier: AGPL-3.0-only
"""Our own trace id, W3C trace-context shaped, propagated through a turn.

One `trace_id` (32 hex) per turn; every unit of work below it (a tool call, a background
job, a consult sub-turn) gets its own `span_id` (16 hex) whose `parent_id` is the span that
started it. No dependency, no exporter: the ids land in the tool log (`toollog`), in
`bg_tasks.meta` and in the `traceparent` header sent to LiteLLM, so one turn can be followed
across the pieces that already exist. An OTLP export may be built on top later.

PRIVACY: this module only ever holds random ids. Never put a prompt, an argument or a
result in a span.
"""
from __future__ import annotations

import contextvars
import re
import secrets
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Span:
    trace_id: str
    span_id: str
    parent_id: str = ""


CURRENT: contextvars.ContextVar[Optional[Span]] = contextvars.ContextVar("eri_trace", default=None)

_TRACE_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_RE = re.compile(r"^[0-9a-f]{16}$")
_TP_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


def valid_trace_id(v: object) -> bool:
    return isinstance(v, str) and bool(_TRACE_RE.match(v)) and v != "0" * 32


def current() -> Optional[Span]:
    return CURRENT.get()


def trace_id() -> str:
    s = CURRENT.get()
    return s.trace_id if s else ""


def span_id() -> str:
    s = CURRENT.get()
    return s.span_id if s else ""


def begin(inherit: bool = False, trace: str = "") -> contextvars.Token:
    """Open a span and make it current; returns the token for `end`.

    `inherit`: continue the current trace (a sub-turn, a tool call) with a child span.
    `trace`: continue this stored trace id (a background job resumed from its row).
    Otherwise a fresh trace starts."""
    cur = CURRENT.get()
    if trace and valid_trace_id(trace):
        sp = Span(trace, new_span_id(), cur.span_id if cur and cur.trace_id == trace else "")
    elif inherit and cur is not None:
        sp = Span(cur.trace_id, new_span_id(), cur.span_id)
    else:
        sp = Span(new_trace_id(), new_span_id())
    return CURRENT.set(sp)


def end(token: contextvars.Token) -> None:
    try:
        CURRENT.reset(token)
    except (ValueError, RuntimeError):       # a token from another context: nothing to restore
        CURRENT.set(None)


def traceparent(sp: Optional[Span] = None) -> str:
    """`traceparent` header value for the span (default: the current one), or ''."""
    sp = sp or CURRENT.get()
    return f"00-{sp.trace_id}-{sp.span_id}-01" if sp else ""


def parse_traceparent(v: object) -> Optional[Span]:
    m = _TP_RE.match(v) if isinstance(v, str) else None
    return Span(m.group(1), m.group(2)) if m and valid_trace_id(m.group(1)) else None


def headers() -> dict:
    tp = traceparent()
    return {"traceparent": tp} if tp else {}
