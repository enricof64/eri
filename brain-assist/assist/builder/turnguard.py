# SPDX-License-Identifier: AGPL-3.0-only
"""The one place a turn of a builder agent is checked and its text cleaned (SPEC §814.2-3).

Called from `orchestration/turn.py` as soon as the turn's agent is known and BEFORE the message reaches the
conversation history, the title, the end-of-conversation memory or the model:

* an agent that holds builder tools (the Architect) is refused (403 `builder.surface`) unless the caller is the owner
  on the web or desktop login and the profile is switched on: an app client never reaches the model with it, even by
  naming the agent id directly;
* credential-looking text in the message is moved to the vault and replaced by `{{secret:name}}`.

Any other agent: the text is returned untouched.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

from ..errors import ApiError
from . import capture, gate, profiles


def profile_of(agent: Any) -> str:
    return profiles.profile_of_tools(getattr(agent, "tools", None)) if agent is not None else ""


def check(p: Any, agent: Any, text: str) -> Tuple[str, Optional[str]]:
    """`(text to use, text to show the client in place of what it sent or None when unchanged)`."""
    name = profile_of(agent)
    if not name:
        return text, None
    prof = profiles.require(name)
    if not gate.flag(prof.flag):
        raise ApiError(403, "builder.off", "this builder is switched off on this server")
    if not gate.is_owner(p):
        raise ApiError(403, "builder.owner_only", "ERI Architect is only for the owner of this installation")
    if not gate.surface_ok(p):
        raise ApiError(403, "builder.surface", gate.SURFACE_MESSAGE)
    clean, names = capture.intercept(p.user_id, text)
    return clean, (clean if clean != text else None)
