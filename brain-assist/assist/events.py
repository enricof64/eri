# SPDX-License-Identifier: AGPL-3.0-only
"""The turn's stream events: one declared schema, plus the additive `v` and `seq` fields.

Every message a turn sends to its client goes through `TurnRun.emit` (turns.py) as a plain
dict `{"type": ..., ...}`. This module documents those types in ONE place and gives two tools:

- `stamp(obj, seq)`: adds `v` (the schema version, `VERSION`) and `seq` (a number that grows by
  one per event of a turn, from 1) to the dict. Both are ADDITIVE: no existing field changes or
  moves. A client that ignores unknown fields (Android/iOS `BrainJson`, the dashboard's
  `TurnState.apply`) is not affected; `seq` lets a client notice a gap or a duplicate after a
  reconnect. An event replayed on `attach` keeps the `seq` it had when first sent.
- `validate(ev)`: the list of problems of an event (empty = fine). It never raises and it is
  NOT called on the hot path: tests and a debug log use it, so a malformed event never fails a turn.

An event sent straight on the connection (`Conn.send`: the `ready` handshake, a `pong`, the reply
to a cancel) is not part of a turn's sequence and carries no `seq`.

`SCHEMA` maps a type to its fields: `required` always there, `optional` sometimes there;
`open: True` lets other fields appear (`done` grows with each feature: cards, citations...).
A new event type or field is added HERE first: `tests/test_events_contract.py` scans the call sites
and fails on a type or field this file does not know.
"""
from __future__ import annotations

from typing import Any, Dict, List

VERSION = 1
STAMP_KEYS = ("v", "seq")


def _s(required=(), optional=(), open=False) -> Dict[str, Any]:  # noqa: A002
    return {"required": frozenset(required), "optional": frozenset(optional), "open": open}


# Types a turn streams (through `TurnRun.emit`).
SCHEMA: Dict[str, Dict[str, Any]] = {
    "turn_started": _s(("turn_id", "conversation_id")),
    "status": _s(("text",), ("turn_id",)),
    "text_delta": _s(("delta",), ("turn_id",)),
    "text_done": _s(("text",), ("turn_id",)),
    "reasoning_delta": _s(("delta",), ("turn_id", "id")),
    "step": _s(("step",), ("turn_id", "replay")),
    "artifact": _s(("artifact",), ("turn_id",)),
    "context_condensed": _s((), ("turn_id", "conversation_id", "dropped_turns", "reason", "summary_chars")),
    "user_text_redacted": _s(("text",), ("turn_id",)),
    "device_action": _s(("id", "name"), ("turn_id", "args", "risk", "idem_key", "expires_in_s", "confirm_text",
                                          "replay"), open=True),
    "transcript": _s(("text",), ("turn_id", "final")),
    "endpoint": _s((), ("turn_id", "complete", "stt_ms")),
    "audio_start": _s((), ("turn_id", "sample_rate")),
    "audio_end": _s((), ("turn_id",)),
    "ack_hint": _s((), ("turn_id", "tool", "after_ms")),
    "timer": _s(("timer",), ("turn_id",)),
    "approval_request": _s(("approval",), ("conversation_id", "replay")),
    "approval_update": _s(("approval",), ("conversation_id",)),
    "browser": _s((), ("conversation_id", "session", "title", "url")),
    "turn_state": _s(("status",), ("turn_id", "conversation_id", "text", "status_text", "user_text", "started_at",
                                    "awaiting_device", "age_ms", "error"), open=True),
    "error": _s(("code",), ("turn_id", "message")),
    # a turn ends with `done`: it carries what the turn produced, so it stays open
    "done": _s((), ("turn_id", "conversation_id", "message_id", "expect_followup", "timings", "cancelled", "empty",
                    "confirm", "artifacts", "citations", "sources", "ask", "mail_card", "secret_card", "timers",
                    "context"), open=True),
}

# Messages that are NOT part of a turn's sequence (connection level or another channel).
CONNECTION_LEVEL = frozenset({"ready", "pong", "welcome", "cancel", "session_ended"})


def stamp(obj: Dict[str, Any], seq: int) -> Dict[str, Any]:
    """Add `v` and `seq` in place (never overwrites a field the event already has) and return `obj`."""
    obj.setdefault("v", VERSION)
    obj.setdefault("seq", seq)
    return obj


def validate(ev: Any) -> List[str]:
    """Problems of one event against `SCHEMA`; never raises."""
    if not isinstance(ev, dict):
        return ["not a dict"]
    t = ev.get("type")
    if not isinstance(t, str) or not t:
        return ["missing type"]
    spec = SCHEMA.get(t)
    if spec is None:
        return [] if t in CONNECTION_LEVEL else [f"{t}: unknown event type"]
    out: List[str] = []
    for k in sorted(spec["required"] - ev.keys()):
        out.append(f"{t}: missing field {k}")
    if not spec["open"]:
        known = spec["required"] | spec["optional"] | {"type", *STAMP_KEYS}
        for k in sorted(set(ev) - known):
            out.append(f"{t}: unknown field {k}")
    if "seq" in ev and (not isinstance(ev["seq"], int) or isinstance(ev["seq"], bool) or ev["seq"] < 1):
        out.append(f"{t}: seq must be a positive integer")
    if "v" in ev and ev["v"] != VERSION:
        out.append(f"{t}: unsupported v {ev['v']!r}")
    return out
