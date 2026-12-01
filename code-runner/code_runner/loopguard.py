# SPDX-License-Identifier: AGPL-3.0-only
"""Loop guard for Code sessions.

In chat (SPEC §23.2) three identical tool calls are a loop. In code that rule
misfires: `pytest` is legitimately repeated after every edit (P0: up to 5x).
Here a repetition counts only when the WORKSPACE has not changed in between:
the key is (tool, normalized args, workspace fingerprint).

- 3rd identical call on an unchanged tree: the call is blocked with a note to
  the model (its output would be identical anyway);
- 4th: blocked and the prompt is terminated (`loop_detected`).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

NOTE_AT = 3
STOP_AT = 4

NOTE = ("[System note: you already ran this exact {tool} call {n} times and the workspace has not "
        "changed since. Its output would be identical. Do something different, or stop and report.]")


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return " ".join(v.split())
    if isinstance(v, dict):
        return {str(k): _norm(x) for k, x in v.items() if k not in ("timeout",)}
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


@dataclass
class LoopGuard:
    note_at: int = NOTE_AT
    stop_at: int = STOP_AT
    counts: Dict[str, int] = field(default_factory=dict)

    def key(self, tool: str, args: Optional[Dict[str, Any]], tree: str) -> str:
        return tool + "\0" + json.dumps(_norm(args or {}), sort_keys=True) + "\0" + tree

    def check(self, tool: str, args: Optional[Dict[str, Any]], tree: str) -> Dict[str, Any]:
        """Record a call about to run; `{action: allow|note|stop, count, reason?}`."""
        k = self.key(tool, args, tree)
        n = self.counts[k] = self.counts.get(k, 0) + 1
        if n >= self.stop_at:
            return {"action": "stop", "count": n, "reason": NOTE.format(tool=tool, n=n - 1)}
        if n >= self.note_at:
            return {"action": "note", "count": n, "reason": NOTE.format(tool=tool, n=n - 1)}
        return {"action": "allow", "count": n}

    def reset(self) -> None:
        self.counts.clear()
