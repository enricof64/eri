# SPDX-License-Identifier: MPL-2.0
"""The ONE model catalog of the pickers (ERI Chat, ERI Code, QuERI read the same thing).

`GET /v1/models/registry?use=chat|code` (and `GET /v1/code/models`, which is the same call) answer with the SAME
structure for every surface: the same row schema (name, tag data, price, description, reasoning options,
style stops, `code_roles`, availability) and the same top-level keys. What differs between ERI Chat and ERI Code
is not a second implementation but data the client reads from the `surface` block:

* which sliders the picker shows (`sliders.reasoning`, `sliders.style`);
* whether the picker has a «default model» row that means «no model picked» (`default_row`: Chat sends no `model`
  and the server answers with its default; a Code session always names its executor, so there it is false);
* whether the person's pinned cloud models decide the «Cloud API» group (`pins`);
* whether the phone's own on-device model is a choice (`on_device`): it runs without the server's tools, so it is
  never a Code executor;
* the roles the surface fills (`roles`: ERI Code's `executor` / `planner`; none for Chat).

A model is on a surface when it declares the capability (`uses`, `code_roles`); the owner's per-surface switches
(Settings, «Local models») are the one explicit way to hide a capable model. The keys of the surface are additive:
older clients ignore them and read the rows exactly as before."""
from __future__ import annotations

from typing import Any, Dict, List

from . import attachments, model_registry, model_sampling
from .config import settings

SURFACES: Dict[str, Dict[str, Any]] = {
    "chat": {"name": "chat", "sliders": {"reasoning": True, "style": True}, "default_row": True, "pins": True,
             "on_device": True, "roles": []},
    # ERI Code: the Style slider is a chat-answer setting (sampling profile of the conversation), a session's
    # sampling comes from the owner's «ERI Code» profile; no on-device model: the phone has none of the server's tools
    "code": {"name": "code", "sliders": {"reasoning": True, "style": False}, "default_row": False, "pins": True,
             "on_device": False, "roles": list(model_registry.CODE_ROLES)},
}


def surface(use: str) -> Dict[str, Any]:
    """A copy of the declaration of `use` (a client may not mutate the shared one)."""
    s = SURFACES.get(use) or SURFACES["chat"]
    return {**s, "sliders": dict(s["sliders"]), "roles": list(s["roles"])}


def response(use: str, rows: List[Dict[str, Any]], reg: model_registry.Registry, space_scoped: bool = False) -> Dict[str, Any]:
    """The catalog answer: the same keys for every surface."""
    out: Dict[str, Any] = {"use": use, "results": rows, "defaults": reg.defaults, "surface": surface(use),
                           "space_scoped": space_scoped}
    # the model that answers when no `model` is sent, with the Style slider's stops (§25.4.1, §842)
    out["auto"] = {**model_registry.caps(model_registry.auto_thinking(reg)),
                   **model_sampling.wire(settings().model_default, reg)}
    out["default_model"] = model_registry.default_row(reg)
    # the attachment limits of a turn, so the clients check before they copy or send (SPEC §839.5)
    out["attachments"] = {"max_files": attachments.max_count(), "max_bytes": attachments.max_bytes()}
    return out
