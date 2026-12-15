# SPDX-License-Identifier: MPL-2.0
"""Instance settings: what makes one install of Second Brain *that* install.

The assistant's name, the voice and speech-to-text aliases, the default chat
models, the time zone, the words Whisper should expect. Until now each of them
was either an environment variable or — worse — a literal in the source (the
STT prompt named the author's family and home server). Neither can be changed
by the person who runs the install without editing a compose file or the code.

One spec, three layers, resolved per service:

    environment variable  >  value saved from the dashboard  >  built-in default

* The **environment wins**: an operator who pins a value in compose keeps it,
  and an existing deployment behaves exactly as before. The dashboard shows
  such a field as locked and names the variable to remove to manage it there.
* The **saved value** lives in eri-brain-api (`brain_settings`, key `instance`) and
  is edited by admins in Sistema → Istanza.
* The **default** is neutral: nothing here names a person, a host or a domain.

Each service resolves with its OWN environment (brain-assist and eri-brain-api do
not share one), which is why this module is pure: callers pass `env` and the
stored mapping, and get back values plus where each came from.

Who the owner is and who lives in the house are NOT settings: they come from
the user registry (`is_primary`, `is_admin`, `kind='human'`), so the STT
vocabulary picks up a new household member without anyone editing a prompt.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

#: brain_settings key under which eri-brain-api stores the saved values.
STORE_KEY = "instance"

SOURCE_ENV = "env"
SOURCE_STORED = "stored"
SOURCE_DEFAULT = "default"


class InvalidSetting(ValueError):
    """A value that cannot be saved (unknown key, wrong type, too long…)."""

    def __init__(self, key: str, reason: str):
        super().__init__(f"{key}: {reason}")
        self.key = key
        self.reason = reason


@dataclass(frozen=True)
class Field:
    key: str
    #: Environment variables, first set one wins (legacy names after the main).
    env: Tuple[str, ...]
    default: Any
    kind: str = "str"            # str | bool | tz | int | alias | aliases (CSV) | choice
    #: kind "choice": the accepted values
    choices: Tuple[str, ...] = ()
    #: Where the field belongs in the settings UI, and which widget it wants (SPEC 826.6): a thin UI reads these.
    section: str = ""
    ui: str = ""                 # "" = plain input | registry-model (pick from the model registry) | thinking
    max_len: int = 200
    #: kind "int": inclusive bounds of the accepted value
    lo: int = 0
    hi: int = 1_000_000
    #: Readable by any signed-in user (GET /v1/instance); otherwise admin only.
    public: bool = False
    #: An env var set to "" counts as set (explicitly empty), not as absent.
    empty_is_value: bool = False


FIELDS: Tuple[Field, ...] = (
    Field("assistant_name", ("ASSISTANT_NAME",), "ERI", max_len=40, public=True),
    Field("timezone", ("ASSIST_TZ", "TZ"), "UTC", kind="tz", max_len=64, public=True),
    # LiteLLM aliases of the chat models. Not personal, but install-specific:
    # editable so a new install can point them at whatever its gateway serves.
    Field("model_default", ("ASSIST_MODEL", "ERI_STACK_MODEL"), "eri-tastiera", max_len=120, section="models", ui="registry-model"),  # model-name:allow (built-in default VALUE of a setting)
    Field("model_deep", ("ASSIST_MODEL_DEEP", "ERI_STACK_MODEL_DEEP"), "eri-high", max_len=120, section="models", ui="registry-model"),  # model-name:allow (built-in default VALUE of a setting)
    # Model ROLES (SPEC 826.6). A role is what a job needs («background work»), never a model name: the name, its
    # thinking level and whether it runs locally are settings, resolved by brain_core.model_roles. Empty = fall back
    # (batch -> fast -> chat), so an install that sets nothing keeps working with its chat model.
    Field("model_fast", ("FAST_MODEL", "LLM_MODEL_FAST", "ERI_STACK_MODEL_FAST"), "", kind="alias", max_len=120, section="models", ui="registry-model"),
    Field("model_batch", ("BATCH_MODEL",), "", kind="alias", max_len=120, section="models", ui="registry-model"),
    Field("batch_thinking", ("BATCH_THINKING",), "off", kind="choice", choices=("off", "low", "medium", "high", "xhigh"),
          section="models", ui="thinking"),
    Field("batch_local", ("BATCH_MODEL_LOCAL",), True, kind="bool", section="models"),
    # Seconds a call of the batch role may take. A thinking model on a fast job is allowed (it is your choice); it is
    # slower, so raise this.
    Field("batch_timeout_s", ("BATCH_TIMEOUT_S",), 120, kind="int", lo=5, hi=3600, section="models"),
    # PRIVACY POLICY (SPEC 826.7), instance-wide, admin only. local_only (default): jobs that process private content
    # (mail, call transcripts, chats, documents) refuse a role whose model is not local. allow_cloud: they may use it.
    Field("private_data_models", ("PRIVATE_DATA_MODELS",), "local_only", kind="choice",
          choices=("local_only", "allow_cloud"), section="privacy"),
    # Speech. OpenAI-compatible aliases: `whisper-1` / `tts-1` / `alloy` are
    # what any OpenAI-compatible gateway is likely to answer to.
    Field("stt_model", ("STT_MODEL",), "whisper-1", max_len=120),
    # Context sentence for Whisper (Italian turns only). Empty = built from the
    # assistant name and `stt_vocabulary` (see stt_prompt()). Off = `stt_hints` false. STT_PROMPT="" in the environment
    # keeps its historical meaning: no prompt at all.
    Field("stt_prompt", ("STT_PROMPT",), "", max_len=1000, empty_is_value=True),
    Field("stt_hints", ("STT_HINTS",), True, kind="bool"),
    Field("stt_vocabulary", ("STT_VOCABULARY",), "", max_len=500),
    Field("tts_model", ("TTS_MODEL",), "tts-1", max_len=120, public=True),
    Field("tts_voice", ("TTS_VOICE",), "alloy", max_len=120, public=True),
    # Image generation (SPEC §711): images each person may draw per hour. 0 = no limit.
    Field("image_gen_max_per_hour", ("IMAGE_GEN_MAX_PER_HOUR",), 0, kind="int", lo=0, hi=10_000),
    # Image models (SPEC §711/§713): the default LiteLLM alias, the extra aliases a person may pick in
    # the composer and which of them are billed. Aliases only: no key, URL or price is ever stored here.
    Field("image_model", ("IMAGE_MODEL",), "", kind="alias", max_len=120),
    Field("image_models", ("IMAGE_MODELS",), "", kind="aliases", max_len=600),
    Field("image_models_paid", ("IMAGE_MODELS_PAID",), "", kind="aliases", max_len=600),
)

BY_KEY: Dict[str, Field] = {f.key: f for f in FIELDS}
PUBLIC_KEYS: Tuple[str, ...] = tuple(f.key for f in FIELDS if f.public)

_TRUE = ("1", "true", "yes", "on", "si", "sì")
_FALSE = ("0", "false", "no", "off")


def _valid_tz(name: str) -> bool:
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(name)
        return True
    except Exception:  # noqa: BLE001 — ZoneInfoNotFoundError, ValueError, …
        return False


_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")


def _coerce_alias(key: str, token: str) -> str:
    if not _ALIAS_RE.match(token):
        raise InvalidSetting(key, "a model alias is letters, digits and . _ : / @ + - only")
    return token


def coerce(key: str, value: Any) -> Any:
    """Validate and normalise one value for `key`; raises InvalidSetting."""
    f = BY_KEY.get(key)
    if f is None:
        raise InvalidSetting(key, "unknown setting")
    if f.kind == "bool":
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in _TRUE:
            return True
        if s in _FALSE:
            return False
        raise InvalidSetting(key, "expected true/false")
    if f.kind in ("alias", "aliases"):
        if not isinstance(value, str):
            raise InvalidSetting(key, "expected text")
        parts = [x.strip() for x in value.split(",") if x.strip()]
        if f.kind == "alias" and len(parts) > 1:
            raise InvalidSetting(key, "a single alias")
        out = ",".join(dict.fromkeys(_coerce_alias(key, x) for x in parts))
        if len(out) > f.max_len:
            raise InvalidSetting(key, f"longer than {f.max_len} characters")
        return out
    if f.kind == "choice":
        s = str(value).strip().lower()
        if s not in f.choices:
            raise InvalidSetting(key, "one of " + ", ".join(f.choices))
        return s
    if f.kind == "int":
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise InvalidSetting(key, "expected a whole number")
        try:
            n = int(str(value).strip())
        except ValueError:
            raise InvalidSetting(key, "expected a whole number")
        if not f.lo <= n <= f.hi:
            raise InvalidSetting(key, f"must be between {f.lo} and {f.hi}")
        return n
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise InvalidSetting(key, "expected text")
    s = " ".join(str(value).split()) if f.key != "stt_prompt" else str(value).strip()
    if len(s) > f.max_len:
        raise InvalidSetting(key, f"longer than {f.max_len} characters")
    if any(ord(c) < 32 for c in s):
        raise InvalidSetting(key, "control characters are not allowed")
    if f.kind == "tz" and s and not _valid_tz(s):
        raise InvalidSetting(key, "unknown time zone (IANA name, e.g. Europe/Rome)")
    if not s and f.key in ("assistant_name", "timezone", "model_default", "model_deep",
                           "stt_model", "tts_model", "tts_voice"):
        raise InvalidSetting(key, "cannot be empty (clear it to use the default)")
    return s


def env_value(f: Field, env: Mapping[str, str]) -> Tuple[Optional[str], Any]:
    """(variable name, coerced value) of the first env var that sets `f`,
    (None, None) when none does. A value the spec rejects is ignored, as if
    absent, so a typo in compose never takes a service down."""
    for name in f.env:
        if name not in env:
            continue
        raw = env.get(name)
        if raw is None:
            continue
        if raw.strip() == "" and not f.empty_is_value:
            continue
        if raw.strip() == "":
            return name, ""
        try:
            return name, coerce(f.key, raw)
        except InvalidSetting:
            continue
    return None, None


def resolve(stored: Optional[Mapping[str, Any]] = None,
            env: Optional[Mapping[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """Every field with its effective value and where it came from.

    {key: {"value", "source": env|stored|default, "env_var", "stored", "default"}}
    """
    e = os.environ if env is None else env
    st = dict(stored or {})
    out: Dict[str, Dict[str, Any]] = {}
    for f in FIELDS:
        var, ev = env_value(f, e)
        sv = st.get(f.key)
        if sv is not None:
            try:
                sv = coerce(f.key, sv)
            except InvalidSetting:
                sv = None            # a value saved by an older version: ignore it
        if var is not None:
            value, source = ev, SOURCE_ENV
        elif sv is not None:
            value, source = sv, SOURCE_STORED
        else:
            value, source = f.default, SOURCE_DEFAULT
        out[f.key] = {"value": value, "source": source, "env_var": var,
                      "stored": sv, "default": f.default}
    # By-hand install (compose passes only ERI_STACK_MODEL): an empty LLM_MODEL_DEEP means «the same as LLM_MODEL»
    # (.env.example), never the built-in `eri-high`, which a stranger's gateway does not serve.
    md, mm = out["model_deep"], out["model_default"]
    if md["source"] == SOURCE_DEFAULT and mm["env_var"] == "ERI_STACK_MODEL":
        md.update(value=mm["value"], source=SOURCE_ENV, env_var="ERI_STACK_MODEL")
    # STT_PROMPT="" has always meant "no prompt at all": keep that meaning
    # instead of falling through to the automatic sentence.
    p, h = out["stt_prompt"], out["stt_hints"]
    if p["source"] == SOURCE_ENV and p["value"] == "" and h["source"] != SOURCE_ENV:
        h.update(value=False, source=SOURCE_ENV, env_var=p["env_var"])
    return out


def values(stored: Optional[Mapping[str, Any]] = None,
           env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Just the effective values of resolve()."""
    return {k: v["value"] for k, v in resolve(stored, env).items()}


def validate_patch(patch: Mapping[str, Any]) -> Dict[str, Any]:
    """Coerce a PATCH body: {key: value | None}. None = forget the saved value."""
    out: Dict[str, Any] = {}
    for k, v in (patch or {}).items():
        if k not in BY_KEY:
            raise InvalidSetting(k, "unknown setting")
        out[k] = None if v is None else coerce(k, v)
    return out


def seed_values(env: Optional[Mapping[str, str]] = None,
                keys: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """Values this service's environment sets, for the one-shot seed.

    Only fields whose variable is actually set: a default is never written, so
    a later change of default still reaches an install that never chose."""
    e = os.environ if env is None else env
    wanted = set(keys) if keys is not None else set(BY_KEY)
    out: Dict[str, Any] = {}
    for f in FIELDS:
        if f.key not in wanted:
            continue
        var, ev = env_value(f, e)
        if var is not None:
            out[f.key] = ev
    return out


# ── Household and STT vocabulary (from the registry, never hard-coded) ──────

def household_names(registry: Mapping[str, Any]) -> List[str]:
    """Display names of the active people of the install, primary first.

    `registry` has the shape of eri-brain-api registry() / brain-assist
    brain.registry(): {"users": {uid: {display_name, kind, active, …}},
    "primary": uid}. Shared scopes and agents are not people."""
    users = (registry or {}).get("users") or {}
    primary = ((registry or {}).get("primary") or "").strip().lower()
    people = []
    for uid, d in users.items():
        if not isinstance(d, Mapping):
            continue
        if (d.get("kind") or "human") != "human" or d.get("active") is False:
            continue
        name = " ".join(str(d.get("display_name") or uid).split())
        if name:
            people.append((0 if uid == primary else 1, name.lower(), name))
    seen, out = set(), []
    for _, _, name in sorted(people):
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def _join_it(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " e " + items[-1]


def stt_prompt(vals: Mapping[str, Any], registry: Optional[Mapping[str, Any]] = None,
               household: Optional[List[str]] = None) -> str:
    """The Whisper context sentence for Italian turns ("" = none).

    Custom text wins; otherwise one Italian sentence with the assistant's name,
    then the configured vocabulary. Measured: a natural sentence
    with the house vocabulary beats both no prompt and a bare list of names
    (WER 7.6% vs 12.1% in 5 dB babble).

    The household's names are NOT added any more (`registry` and `household`
    are accepted and ignored): measured with whisper-gpu (large-v3-turbo,
    several voices), a person's name in the prompt pulls short questions onto
    it — a name that sounds like a common short question makes Whisper write
    the name instead of the question — while «Chiama <nome>.» is heard right
    either way. A name Whisper really
    gets wrong can still go in `stt_vocabulary`.

    Stdlib only, on purpose: brain-assist copies this single file into its
    image (it does not ship the rest of brain_core)."""
    if not vals.get("stt_hints", True):
        return ""
    custom = (vals.get("stt_prompt") or "").strip()
    if custom:
        return custom
    name = (vals.get("assistant_name") or "ERI").strip()
    words = [w.strip() for w in str(vals.get("stt_vocabulary") or "").split(",") if w.strip()]
    out = f"Conversazione in italiano con {name}, l'assistente di casa."
    if words:
        out += f" Si parla di {_join_it(words)}."
    return out
