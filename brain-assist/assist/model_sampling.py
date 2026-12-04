# SPDX-License-Identifier: AGPL-3.0-only
"""The temperature of a model and the «Style» slider of the chat (SPEC §842).

The default temperature is a SETTING OF THE MODEL, edited in Settings > Models > «Sampling», not a number in the
orchestrator. Each model has a sampling record:

    vendor_recommended  {thinking, nothink} or null   information only, shown next to ours
    default_thinking    our temperature when the model reasons
    default_nothink     our temperature when it does not
    min, max            the slider never leaves this range (local models: 0.2 to 1.2)
    adjustable          the person may move the temperature with the Style slider
    adjustable_thinking the same while reasoning is on (an API model may fix it then: Anthropic extended thinking)

The server sends the temperature EXPLICITLY on every chat request (`llm._payload`); the `--temp` of the backend is
only a fallback for callers that go around brain-assist.

The Style slider has five stops relative to the model's default. A client sends only the stop id (-2..+2); this
module owns the step and maps it to a temperature, clamped to min/max. Clients never see a temperature.

An id the server does not know (a stale value, junk) is stop 0, as for the reasoning levels: never an error.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

#: the stops of the slider, in display order, and the temperature each one moves from the default
STOPS = (-2, -1, 0, 1, 2)
STEP = 0.2
_LABELS: Dict[int, Dict[str, str]] = {
    -2: {"en": "Precise", "it": "Preciso", "fr": "Précis"},
    -1: {"en": "Sober", "it": "Sobrio", "fr": "Sobre"},
    0: {"en": "Neutral", "it": "Neutro", "fr": "Neutre"},
    1: {"en": "Creative", "it": "Creativo", "fr": "Créatif"},
    2: {"en": "Very creative", "it": "Molto creativo", "fr": "Très créatif"},
}

#: OUR defaults of a local model (the owner edits them per model). Qwen3.8 ThinkingCap: 0.8 thinking, 0.6 not.
LOCAL_DEFAULT: Dict[str, Any] = {"default_thinking": 0.8, "default_nothink": 0.6, "min": 0.2, "max": 1.2,
                                 "adjustable": True, "adjustable_thinking": True}
#: what the model's vendor recommends (information only), by model family: (pattern on the model id, thinking, nothink)
VENDOR_FAMILIES = (
    (re.compile(r"qwen[-_.]?4", re.I), 1.0, 0.7),
    (re.compile(r"qwen[-_.]?3[-_.]?8|thinkingcap", re.I), 1.0, 0.7),
)
#: API providers: the range the provider accepts, and whether the temperature still counts while reasoning is on.
#: A kind that is not here is NOT adjustable (we do not know what it accepts). (min, max, adjustable_thinking, vendor default)
CLOUD_RULES: Dict[str, tuple] = {
    "openai": (0.0, 2.0, False, 1.0),        # a reasoning model (o-series, gpt-5) ignores it: see `_cloud_record`
    "anthropic": (0.0, 1.0, False, 1.0),     # extended thinking forces 1.0
    "gemini": (0.0, 2.0, True, 1.0),
    "mistral": (0.0, 1.5, True, 0.7),
    "deepseek": (0.0, 2.0, False, 1.0),      # the reasoner ignores it
    "xai": (0.0, 2.0, False, 1.0),
}
#: our default on an API model: what a chat request always carried (editable per model)
CLOUD_DEFAULT = 0.4
FIELDS = ("default_thinking", "default_nothink", "min", "max", "adjustable")


def stop(style: Any) -> int:
    """The stop a client sent: an int in -2..2, anything else (None, junk, out of range) is 0."""
    if isinstance(style, bool):
        return 0
    try:
        n = int(str(style).strip().lstrip("+"))
    except (TypeError, ValueError):
        return 0
    return n if n in STOPS else 0


def options() -> List[Dict[str, Any]]:
    """The slider as the server describes it: `[{id, label: {lang: text}, default: bool}]` in display order."""
    return [{"id": s, "label": dict(_LABELS[s]), "default": s == 0} for s in STOPS]


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _vendor(model_id: str) -> Optional[Dict[str, float]]:
    for rx, think, plain in VENDOR_FAMILIES:
        if rx.search(model_id or ""):
            return {"thinking": think, "nothink": plain}
    return None


def _local_record(model_id: str) -> Dict[str, Any]:
    rec = dict(LOCAL_DEFAULT)
    rec["vendor_recommended"] = _vendor(model_id)
    stored: Dict[str, Any] = {}
    try:
        from . import local_models
        row = local_models.stored(model_id) or {}
        stored = dict(row.get("sampling_model") or {})
        if not stored:         # the temperature the owner once saved on the model (the older per-model sampling)
            old = row.get("sampling") or {}
            for mode, key in (("think", "default_thinking"), ("plain", "default_nothink")):
                t = _num((old.get(mode) or {}).get("temperature"))
                if t is not None:
                    stored[key] = t
    except Exception:  # noqa: BLE001 - an unreadable store: our defaults
        stored = {}
    rec.update({k: v for k, v in stored.items() if k in FIELDS})
    rec["adjustable_thinking"] = bool(rec["adjustable"])
    rec["stored"] = bool(stored)
    return rec


def _cloud_record(model: Any, stored: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """An API model: adjustable only when the provider lets a request set the temperature."""
    kind = str(getattr(model, "vendor", "") or "").lower()
    th = getattr(model, "thinking", None) or {}
    rule = CLOUD_RULES.get(kind)
    if rule is None:
        # a provider this table does not know: we do not know what it accepts, so the slider is hidden, but the request
        # keeps the temperature it always carried (`fixed_*` False: nothing says the provider ignores it)
        rec = {"default_thinking": CLOUD_DEFAULT, "default_nothink": CLOUD_DEFAULT, "min": 0.0, "max": 1.0,
               "adjustable": False, "adjustable_thinking": False, "vendor_recommended": None,
               "fixed_plain": False, "fixed_thinking": False}
    else:
        lo, hi, think_ok, vendor_default = rule
        # a model that always reasons and a provider that ignores the temperature there: nothing to adjust
        always = bool(th.get("always_on"))
        ok = not (always and not think_ok)
        # `fixed_*`: the provider ignores or fixes the temperature in that mode, so NONE is sent (Anthropic extended
        # thinking, o-series, gpt-5, the DeepSeek reasoner)
        rec = {"default_thinking": CLOUD_DEFAULT, "default_nothink": CLOUD_DEFAULT, "min": lo, "max": hi,
               "fixed_plain": not ok, "fixed_thinking": not think_ok,
               "adjustable": ok, "adjustable_thinking": ok and think_ok,
               "vendor_recommended": {"thinking": vendor_default, "nothink": vendor_default}}
        rec["default_thinking"] = min(max(CLOUD_DEFAULT, lo), hi)
        rec["default_nothink"] = rec["default_thinking"]
        for k, v in (stored or {}).items():
            if k in ("default_thinking", "default_nothink") and _num(v) is not None:
                rec[k] = min(max(float(v), lo), hi)
            elif k == "adjustable" and isinstance(v, bool) and ok:
                rec["adjustable"] = v
                rec["adjustable_thinking"] = v and think_ok
    rec["stored"] = bool(stored)
    return rec


def record(model_id: Optional[str], reg: Any = None) -> Dict[str, Any]:
    """The sampling record of `model_id` (None / an alias the registry does not know = a local model)."""
    from . import model_registry
    mid = model_id or ""
    try:
        reg = reg or model_registry.load()
        m = reg.models.get(mid)
    except Exception:  # noqa: BLE001 - an unreadable registry: a local model
        m = None
    if m is not None and m.paid:
        return _clean_record(_cloud_record(m, getattr(m, "sampling", None) or None))
    return _clean_record(_local_record(mid))


def _clean_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    lo = _num(rec.get("min"))
    hi = _num(rec.get("max"))
    lo = 0.0 if lo is None else max(0.0, lo)
    hi = lo if hi is None else max(lo, hi)
    out = dict(rec)
    out["min"], out["max"] = round(lo, 2), round(hi, 2)
    for k in ("default_thinking", "default_nothink"):
        v = _num(rec.get(k))
        out[k] = round(min(max(lo if v is None else v, lo), hi), 2)
    return out


def adjustable(rec: Dict[str, Any], thinking: bool) -> bool:
    return bool(rec.get("adjustable_thinking" if thinking else "adjustable"))


def temperature(model_id: Optional[str], thinking: bool, style: Any = None, base: Optional[float] = None,
                reg: Any = None) -> Optional[float]:
    """The temperature a chat request carries, or None = send none (an API model that ignores it).

    `base` replaces the model's default when something explicit already chose it (a person's own style profile,
    SPEC §199): the stop then moves from that value. A model that is not adjustable here ignores the stop."""
    rec = record(model_id, reg)
    if not adjustable(rec, thinking):
        if rec.get("fixed_thinking" if thinking else "fixed_plain"):
            return None        # the provider ignores or fixes it (reasoning-only model, extended thinking): send none
        base = None            # not adjustable: the model's own default, whatever the stop says
        style = 0
    t = rec["default_thinking" if thinking else "default_nothink"] if base is None else float(base)
    t += STEP * stop(style)
    return round(min(max(t, rec["min"]), rec["max"]), 2)


def wire(model_id: Optional[str], reg: Any = None) -> Dict[str, Any]:
    """What the model list tells a CLIENT (no temperature in it): whether the slider shows, with reasoning off and on,
    and its stops. Added to every chat row of `GET /v1/models/registry` (and to `auto` / `default_model`)."""
    rec = record(model_id, reg)
    on = bool(rec["adjustable"] or rec["adjustable_thinking"])
    return {"style_adjustable": bool(rec["adjustable"]), "style_adjustable_thinking": bool(rec["adjustable_thinking"]),
            "style_options": options() if on else []}


def settings_view(model_id: Optional[str], reg: Any = None) -> Dict[str, Any]:
    """The record for the owner's page (Settings > Models > Sampling): ours, the vendor's, the range, `stored` = edited."""
    rec = record(model_id, reg)
    return {k: rec.get(k) for k in ("vendor_recommended", "default_thinking", "default_nothink", "min", "max",
                                    "adjustable", "adjustable_thinking", "stored")}


def clean_patch(values: Any, hard_lo: float = 0.0, hard_hi: float = 2.0) -> Dict[str, Any]:
    """The owner's edit: only known fields, numbers inside [hard_lo, hard_hi]; `default_*` inside min..max.
    Raises ValueError (a message for the page)."""
    if not isinstance(values, dict):
        raise ValueError("sampling must be an object")
    out: Dict[str, Any] = {}
    for k, v in values.items():
        if k not in FIELDS:
            raise ValueError(f"unknown sampling field {k!r} (one of {', '.join(FIELDS)})")
        if v is None or v == "":
            continue
        if k == "adjustable":
            if not isinstance(v, bool):
                raise ValueError("adjustable must be true or false")
            out[k] = v
            continue
        n = _num(v)
        if n is None:
            raise ValueError(f"{k} must be a number")
        out[k] = round(min(max(n, hard_lo), hard_hi), 2)
    lo, hi = out.get("min"), out.get("max")
    if lo is not None and hi is not None and lo > hi:
        raise ValueError("min must not be above max")
    return out


def vendor_values(model_id: Optional[str], reg: Any = None) -> Optional[Dict[str, float]]:
    """What «reset to vendor» writes (default_thinking / default_nothink), or None when the vendor has no figure."""
    v = record(model_id, reg).get("vendor_recommended")
    if not v:
        return None
    return {"default_thinking": float(v["thinking"]), "default_nothink": float(v["nothink"])}
