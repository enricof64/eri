"""Busy offer: the local model's lane is full, offer the person an API model.

When both local slots (`LLM_MAX_CONCURRENT`) are taken and a person's chat call
has waited `LLM_BUSY_OFFER_S` (30 s) for its turn, `llm._admit` raises
`llm.busy_offer`. The orchestrator ends the turn with a two-option question card
(`ask_user` machinery). The answer comes back as the next turn:

* «use the API model»  -> the ORIGINAL question is asked again on the fallback model;
* «wait for the local model» -> the original question again, with no further offer.

Nothing leaves the server without the person's click: the card is the consent.

Config (all optional; unset `BUSY_FALLBACK_MODEL` = feature off):
  BUSY_FALLBACK_MODEL   registry id of the API model (e.g. `deepseek-flash`)
  BUSY_FALLBACK_USERS   LEGACY: people who may be offered it even if they are not in
                        MODEL_PAID_USERS (the click is their consent; the
                        provider's monthly budget still applies). Not needed for a
                        model shared with the person (SPEC §200): sharing is the permission.
  LLM_BUSY_OFFER_S      seconds of queue before the offer (default 30)
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

PREFIX = "ask_busy_"
LABEL_API = "Usa il modello API"
LABEL_WAIT = "Aspetto il modello locale"
TITLE = "Modello occupato"


def fallback_model() -> str:
    return os.getenv("BUSY_FALLBACK_MODEL", "").strip()


def _users() -> Tuple[str, ...]:
    return tuple(u.strip().lower() for u in os.getenv("BUSY_FALLBACK_USERS", "").split(",") if u.strip())


def permitted(person: str, scope: Optional[str]) -> bool:
    """May this person be put on the fallback model? (the permission half, re-checked on the answer turn)"""
    mid = fallback_model()
    if not mid:
        return False
    from . import model_registry
    # SPEC §200: a model its administrator shared with this person needs no env list (and its per-person
    # budget applies at the call: `paid_models.ensure_budget`)
    if model_registry.chat_model_ok(person, mid, scope):
        return True
    if (person or "").lower() in _users():
        try:
            reg = model_registry.load()
        except model_registry.RegistryError:
            return False
        m = reg.models.get(mid)
        return bool(m and m.enabled and "chat" in m.uses and model_registry.available(m, reg, "chat")[0])
    return model_registry.chat_model_ok(person, mid, scope)


def eligible(person: str, scope: Optional[str], client_has_cards: bool, current_model: str) -> bool:
    """May this turn be offered the fallback? A client that renders cards, a local model in use, a permitted person."""
    mid = fallback_model()
    if not mid or not client_has_cards or current_model == mid:
        return False
    from . import model_registry
    if model_registry.is_paid(current_model):
        return False                       # already on an API model: nothing to offer
    if not permitted(person, scope):
        return False
    # SPEC §200: a person who used up their share (or the key its budget) is not invited to a click that fails
    from . import paid_models
    from .errors import ApiError
    try:
        paid_models.ensure_budget(mid, person)
    except ApiError:
        return False
    return True


def can_second_opinion(person: str, scope: Optional[str]) -> bool:
    """Does this person have an API model for the chat's «Secondo parere»? (gates the hint to the model)"""
    from . import model_registry
    try:
        reg = model_registry.load()
    except model_registry.RegistryError:
        return False
    return any(m.paid and model_registry.chat_model_ok(person, m.id, scope) for m in reg.models.values())


# Cards this process issued: ask_id -> (person, expiry). A client cannot make up a busy answer: the id
# must be one we issued, to this person, and it is spent by the first answer. Lost on restart: an old
# card then answers as plain text on the local model (the safe side).
_ISSUED: Dict[str, Tuple[str, float]] = {}
_TTL_S = 3600.0


def claim(ask_id: str, person: str) -> bool:
    now = time.time()
    for k in [k for k, (_p, exp) in _ISSUED.items() if exp < now]:
        _ISSUED.pop(k, None)
    got = _ISSUED.pop(ask_id, None)
    return bool(got and got[0] == person)


def card(person: str) -> Dict[str, Any]:
    """The question card shown instead of an answer (remembered for `person`: see `claim`)."""
    cid = PREFIX + uuid.uuid4().hex[:10]
    _ISSUED[cid] = (person, time.time() + _TTL_S)
    return {"id": cid,
            "questions": [{"title": TITLE,
                           "question": "Il modello locale è occupato da più di 30 secondi. "
                                       "Passo a un modello API per questa domanda?",
                           "options": [{"label": LABEL_API,
                                        "description": "Risposta subito; la conversazione e il contesto del turno escono dal server verso il provider."},
                                       {"label": LABEL_WAIT,
                                        "description": "Resto in coda, nulla lascia il server."}],
                           "allow_other": False, "multi": False}]}


def text() -> str:
    return "Il modello locale è occupato: scegli se passare a un modello API o aspettare."


def is_answer(answer: Optional[Dict[str, Any]]) -> bool:
    return bool(answer) and str(answer.get("ask_id") or "").startswith(PREFIX)


def resolve(answer: Dict[str, Any], history: List[dict]) -> Tuple[Optional[str], bool]:
    """(original question, use_fallback) from the answer and the history; the
    question is None when it cannot be found (the plain answer text goes on)."""
    picked = [x for a in answer.get("answers") or [] for x in a.get("selected") or []]
    use_api = LABEL_API in picked and not answer.get("cancelled")
    for m in reversed(history or []):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
        c = (c or "").strip()
        if c:
            return c, use_api
    return None, use_api
