# SPDX-License-Identifier: MPL-2.0
"""ERI Chat preferences of a person, shared by the web chat and the app (SPEC §37.3).

Fields (§835 adds `today_widgets`, the widgets of «Oggi»; the language policy adds `content_language`): `show_thinking` (bool, yes), `ironic_tone` (bool, no), `reasoning_default` (bool, yes —
«Pensiero» starts on in new chats, at the model's recommended level — default yes since SPEC §831; a stored choice, yes or no, is kept), `reasoning_level` (str|None, None — default reasoning level,
None means the model's default), `default_model` (str|None, None — default chat model, None means
automatic/server default), `projects_space` (str|None, None — where «Nuovo progetto» creates a
project: `personal`, a work space id, or None = automatic, SPEC §126), `work_mode` (bool, no —
kept for the apps installed before «Modalità Lavoro» was retired, SPEC §834: still accepted and
returned, no current client reads or writes it), `feedback_project`
(str|None, None — the work project where a «Non va» report becomes a ticket, `ws_…/<project id>`,
SPEC §152), `content_language` (it|en|fr|None — the language of what ERI writes FOR the person: notes in
contacts, briefs, digests, notifications, call summaries; not the language they type; `lang.person_language`).
GET returns every field (`pinned_models`: null until the person pins or unpins, SPEC §73.3); PUT accepts any subset, omitted/null leaves it unchanged, empty
string "" clears reasoning_level, default_model, projects_space and feedback_project. The server stores all;
the clients decide how to apply them (`call_greeting` / `call_greeting_phrase`, the opening line of a voice call, are applied by the server itself: `call_greeting.py`). A JSON file in /data, like the notification preferences.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from . import lang, sampling
from . import call_greeting as _greeting
from .auth import Principal, require_principal

log = logging.getLogger("brain-assist.chat_prefs")

DEFAULTS: Dict[str, Any] = {
    "show_thinking": True,
    "ironic_tone": False,
    "reasoning_default": True,     # SPEC §831: a new chat starts reasoning at the model's recommended level (was off)
    "reasoning_level": None,
    "default_model": None,
    "projects_space": None,
    "work_mode": False,
    "board": False,            # SPEC §915: the chat board (cards of a multi-question message) for this person; also needs CHAT_BOARD_ENABLED
    "feedback_project": None,
    "sampling_chat": None,     # SPEC §199: the person's OWN style profile in ERI Chat (None = the owner's setting)
    "sampling_code": None,     # … and in ERI Code (None = preciso)
    "animations": "playful",   # SPEC §312: progress-list animations: playful | calm | off
    "pinned_models": None,     # SPEC §73.3: the person's pinned cloud models, in order; None = never customised
    "content_language": None,  # SPEC §Language policy: language of what ERI WRITES for this person (it|en|fr); None = not chosen yet
    "today_widgets": None,     # SPEC §835: the widgets of «Oggi», enabled and in order; None = the default set
    "call_greeting": "informal",   # the spoken opening of a voice call: formal | informal | playful | off (call_greeting.py)
    "call_greeting_phrase": None,  # the person's own opening phrase (wins over the style when set); None = none
}
MAX_TODAY_WIDGETS_IN = 24
ANIMATIONS = ("playful", "calm", "off")
MAX_PINS = 40
# SPEC §835: the registry of the widgets of «Oggi». The order here is the default order and, for the widgets
# that are off, the order they are offered in. A client shows the ids it supports and ignores the others.
TODAY_WIDGETS = ("kpi", "brief", "agenda", "task", "people", "health", "ingest", "journal", "projects_overview")
TODAY_DEFAULT = ("kpi", "brief", "agenda", "task", "people", "health", "ingest", "journal")   # what Today showed before

_LOCK = asyncio.Lock()


def _path() -> str:
    return os.getenv("CHAT_PREFS_STORE", "/data/chat_prefs.json")


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("chat preferences unreadable: %s", _path())
        return {}


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def clean_pins(ids: Any) -> list:
    """A pin list as stored: strings only, no blanks or repeats, the person's order, at most MAX_PINS."""
    out: list = []
    for i in ids if isinstance(ids, list) else []:
        if isinstance(i, str) and i.strip() and i not in out and len(i) <= 128:
            out.append(i)
    return out[:MAX_PINS]


def reasoning_explicit(user_id: str) -> bool:
    """True when the person saved a `reasoning_default` of their own (yes or no). ERI Code starts a session from a
    reasoning default only then: the new chat default (SPEC §831) is for the chat."""
    raw = (_load().get("users") or {}).get(user_id) or {}
    return isinstance(raw.get("reasoning_default"), bool)


def content_language(user_id: str) -> Optional[str]:
    """The person's stored `content_language`, or None. A lean read (no model lookups): `lang.person_language` uses it."""
    raw = (_load().get("users") or {}).get(user_id) or {}
    v = raw.get("content_language")
    return v if v in lang.SUPPORTED else None


def clean_widgets(ids: Any) -> list:
    """A widget list as stored: known ids only (unknown ones are ignored, so a newer client never breaks an older
    server), no repeats, the person's order. [] is valid: «show none»."""
    out: list = []
    for i in ids if isinstance(ids, list) else []:
        if isinstance(i, str) and i in TODAY_WIDGETS and i not in out:
            out.append(i)
    return out


def get(user_id: str) -> Dict[str, Any]:
    """The effective preferences (defaults + the person's choices)."""
    raw = (_load().get("users") or {}).get(user_id) or {}
    out = dict(DEFAULTS)
    if isinstance(raw.get("show_thinking"), bool):
        out["show_thinking"] = raw["show_thinking"]
    if isinstance(raw.get("ironic_tone"), bool):
        out["ironic_tone"] = raw["ironic_tone"]
    if isinstance(raw.get("reasoning_default"), bool):
        out["reasoning_default"] = raw["reasoning_default"]
    if isinstance(raw.get("reasoning_level"), str) and raw["reasoning_level"]:
        out["reasoning_level"] = raw["reasoning_level"]
    if isinstance(raw.get("default_model"), str) and raw["default_model"]:
        out["default_model"] = raw["default_model"]
    if isinstance(raw.get("work_mode"), bool):
        out["work_mode"] = raw["work_mode"]
    if isinstance(raw.get("board"), bool):
        out["board"] = raw["board"]
    if isinstance(raw.get("projects_space"), str) and raw["projects_space"]:
        out["projects_space"] = raw["projects_space"]
    if isinstance(raw.get("feedback_project"), str) and raw["feedback_project"]:
        out["feedback_project"] = raw["feedback_project"]
    for k in ("sampling_chat", "sampling_code"):
        if sampling.valid(raw.get(k)):
            out[k] = raw[k]
    if isinstance(raw.get("pinned_models"), list):
        out["pinned_models"] = clean_pins(raw["pinned_models"])
    if raw.get("content_language") in lang.SUPPORTED:
        out["content_language"] = raw["content_language"]
    if isinstance(raw.get("today_widgets"), list):
        out["today_widgets"] = clean_widgets(raw["today_widgets"])
    if raw.get("animations") in ANIMATIONS:
        out["animations"] = raw["animations"]
    if raw.get("call_greeting") in _greeting.STYLES:
        out["call_greeting"] = raw["call_greeting"]
    if _greeting.clean_phrase(raw.get("call_greeting_phrase")):
        out["call_greeting_phrase"] = _greeting.clean_phrase(raw["call_greeting_phrase"])
    if not out.get("default_model"):
        # the owner's default model for ERI Chat (Settings, «Local models»), when this person may use it
        from . import local_models, model_registry
        d = local_models.default_for("chat")
        if d and model_registry.chat_model_ok(user_id, d):
            out["default_model"] = d
    return out


async def put(
    user_id: str,
    show_thinking: Optional[bool] = None,
    ironic_tone: Optional[bool] = None,
    reasoning_default: Optional[bool] = None,
    reasoning_level: Optional[str] = None,
    default_model: Optional[str] = None,
    projects_space: Optional[str] = None,
    work_mode: Optional[bool] = None,
    feedback_project: Optional[str] = None,
    sampling_chat: Optional[str] = None,
    sampling_code: Optional[str] = None,
    animations: Optional[str] = None,
    pinned_models: Optional[list] = None,
    content_language: Optional[str] = None,
    today_widgets: Optional[list] = None,
    reset_today_widgets: bool = False,
    board: Optional[bool] = None,
    call_greeting: Optional[str] = None,
    call_greeting_phrase: Optional[str] = None,
) -> Dict[str, Any]:
    async with _LOCK:
        data = _load()
        users = data.setdefault("users", {})
        mine = users.setdefault(user_id, {})
        if show_thinking is not None:
            mine["show_thinking"] = bool(show_thinking)
        if ironic_tone is not None:
            mine["ironic_tone"] = bool(ironic_tone)
        if reasoning_default is not None:
            mine["reasoning_default"] = bool(reasoning_default)
        if reasoning_level is not None:
            if reasoning_level == "":
                mine.pop("reasoning_level", None)
            else:
                mine["reasoning_level"] = reasoning_level
        if default_model is not None:
            if default_model == "":
                mine.pop("default_model", None)
            else:
                mine["default_model"] = default_model
        if work_mode is not None:
            mine["work_mode"] = bool(work_mode)
        if board is not None:
            mine["board"] = bool(board)
        if projects_space is not None:
            if projects_space == "":
                mine.pop("projects_space", None)
            else:
                mine["projects_space"] = projects_space
        if feedback_project is not None:
            if feedback_project == "":
                mine.pop("feedback_project", None)
            else:
                mine["feedback_project"] = feedback_project
        for k, v in (("sampling_chat", sampling_chat), ("sampling_code", sampling_code)):
            if v is not None:
                if v == "":
                    mine.pop(k, None)
                else:
                    mine[k] = v
        if animations is not None:
            if animations == "":
                mine.pop("animations", None)
            else:
                mine["animations"] = animations
        if content_language is not None:
            if content_language == "":
                mine.pop("content_language", None)
            else:
                code = lang.normalize(content_language)
                if code is None:
                    raise ValueError(f"unsupported content_language {content_language!r}")
                mine["content_language"] = code
        if call_greeting is not None:
            if call_greeting == "":
                mine.pop("call_greeting", None)
            else:
                style = _greeting.normalize_style(call_greeting)
                if style is None:
                    raise ValueError(f"unsupported call_greeting {call_greeting!r}")
                mine["call_greeting"] = style
        if call_greeting_phrase is not None:     # "" clears it
            phrase = _greeting.clean_phrase(call_greeting_phrase)
            if phrase:
                mine["call_greeting_phrase"] = phrase
            else:
                mine.pop("call_greeting_phrase", None)
        if pinned_models is not None:           # [] = «no pins» on purpose; never customised = the key is absent
            mine["pinned_models"] = clean_pins(pinned_models)
        if reset_today_widgets:                  # back to the default set (the key is removed)
            mine.pop("today_widgets", None)
        elif today_widgets is not None:         # [] = «no widgets» on purpose
            mine["today_widgets"] = clean_widgets(today_widgets)
        _save(data)
    return get(user_id)


router = APIRouter(prefix="/v1/app/chat")


class PrefsIn(BaseModel):
    show_thinking: Optional[bool] = None
    ironic_tone: Optional[bool] = None
    reasoning_default: Optional[bool] = None
    reasoning_level: Optional[str] = Field(None, max_length=32, pattern=r"^[a-z0-9_-]*$")
    default_model: Optional[str] = Field(None, max_length=128, pattern=r"^[A-Za-z0-9._:/@-]*$")
    projects_space: Optional[str] = Field(None, max_length=40, pattern=r"^(|personal|ws_[0-9A-HJKMNP-TV-Z]{26})$")
    work_mode: Optional[bool] = None
    # SPEC §152: `ws_…/<project id>`; eri-brain-api decides at ticket time whether the person may write there
    feedback_project: Optional[str] = Field(None, max_length=120,
                                            pattern=r"^(|ws_[0-9A-HJKMNP-TV-Z]{26}/[A-Za-z0-9_.:-]{1,80})$")
    sampling_chat: Optional[str] = Field(None, max_length=20, pattern=r"^(|preciso|bilanciato|creativo)$")
    sampling_code: Optional[str] = Field(None, max_length=20, pattern=r"^(|preciso|bilanciato|creativo)$")
    animations: Optional[str] = Field(None, max_length=10, pattern=r"^(|playful|calm|off)$")
    pinned_models: Optional[List[str]] = Field(None, max_length=MAX_PINS)
    # language ERI writes in for this person; a BCP-47-ish tag («fr», «fr-FR», «fr_CA»), «» clears; unsupported -> 422
    content_language: Optional[str] = Field(None, max_length=12, pattern=r"^([A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?)?$")
    # SPEC §835: unknown ids are dropped, not refused; the length bound is on the raw list
    today_widgets: Optional[List[Annotated[str, StringConstraints(max_length=40)]]] = Field(None, max_length=MAX_TODAY_WIDGETS_IN)
    reset_today_widgets: bool = False
    # the spoken opening of a voice call (SPEC §37.3 addendum, docs/brain-assist/call-greeting.md); "" clears
    call_greeting: Optional[str] = Field(None, max_length=10, pattern=r"^(|formal|informal|playful|off)$")
    call_greeting_phrase: Optional[str] = Field(None, max_length=200)
    board: Optional[bool] = None      # SPEC §915: the chat board for this person (needs CHAT_BOARD_ENABLED too)


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return get(p.user_id)


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    if req.content_language and lang.normalize(req.content_language) is None:
        raise HTTPException(422, f"content_language must be one of {', '.join(lang.SUPPORTED)}")
    return await put(
        p.user_id,
        req.show_thinking,
        req.ironic_tone,
        req.reasoning_default,
        req.reasoning_level,
        req.default_model,
        req.projects_space,
        req.work_mode,
        req.feedback_project,
        req.sampling_chat,
        req.sampling_code,
        req.animations,
        req.pinned_models,
        req.content_language,
        req.today_widgets,
        req.reset_today_widgets,
        board=req.board,
        call_greeting=req.call_greeting,
        call_greeting_phrase=req.call_greeting_phrase,
    )


@router.get("/sampling")
async def get_sampling(p: Principal = Depends(require_principal)):
    """The sampling profiles of the local model with their values (SPEC §199), for the settings page."""
    return sampling.choices()
