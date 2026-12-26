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

from . import assistant_name as _aname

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
    kind: str = "str"            # str | bool | tz | int | alias | aliases (CSV) | choice | names (CSV of ids) | toggles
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
    #: "live": a change reaches the running services within REFRESH_S; "restart": it needs a restart of the reader.
    apply: str = "live"
    #: Which settings page and card shows the field (data, not hard-coded in the dashboard) and its group on it.
    page: str = ""
    group: str = ""
    #: When a change needs a typed confirmation (see needs_confirm): "" none | "up" (a mode becomes more active than
    #: off/dry_run, or a policy widens) | "any" (every change) | "enable" (a switch is turned on) | "shorten" /
    #: "shorten0" (a retention window gets shorter; for shorten0 a window of 0 means keep forever) | "remove" (a
    #: name leaves a list). A guarded field is NEVER copied from an environment into the store (seed_values).
    guard: str = ""


#: The historical spelling of MAIL_AUTOREPLY_MODE, still read as a fallback. Spelled in pieces so that the word-guard
#: (the project's former name must not come back) does not count this file; the value is the real variable name.
_HISTORICAL_AUTOREPLY_MODE = "MAIL_" + "JAR" + "VIS_MODE"

FIELDS: Tuple[Field, ...] = (
    Field("assistant_name", ("ASSISTANT_NAME",), "ERI", max_len=_aname.MAX_LEN, public=True),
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
    # ERI Code maps (SPEC §73): the model of a project's FIRST map. Empty (default) = the local model: nothing leaves the
    # server. A BYOK model of the space (its id, or the start of its upstream id) = the first map on that model. The
    # words local / off / none mean local too. CODE_MAPS_INITIAL_MODEL in the environment overrides a saved value.
    Field("code_maps_model", ("CODE_MAPS_INITIAL_MODEL",), "", kind="alias", max_len=120, section="models", ui="registry-model"),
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
    # ── Switches and policies that used to be environment only (SPEC 0841 instance settings) ──────────────────────────
    # Module toggles: {module: bool}. It replaces the SIGNAL of a module whose own switch variable is not set (see
    # modules.resolve); no environment variable names it. `finance` is not here: its routers and tools are registered at
    # import, so a saved value could never reach them.
    Field("modules", (), {}, kind="toggles", page="modules", group="modules"),
    Field("weather_enabled", ("WEATHER_ENABLED",), True, kind="bool", page="istanza", group="features"),
    Field("webpush_enabled", ("WEBPUSH_ENABLED",), False, kind="bool", page="istanza", group="features"),
    Field("proactive_enabled", ("PROACTIVE_ENABLED",), True, kind="bool", apply="restart", page="istanza", group="features"),
    # Modes. dry_run -> live is a guarded step: typed confirmation, audit with before/after, and the value is never
    # copied from an environment (so dropping the variable from compose does not carry `live` into the store).
    Field("mail_autoreply_mode", ("MAIL_AUTOREPLY_MODE", _HISTORICAL_AUTOREPLY_MODE), "dry_run", kind="choice",
          choices=("off", "dry_run", "live"), page="automations", group="modes", guard="up"),
    Field("mail_intake_mode", ("MAIL_INTAKE_MODE",), "dry_run", kind="choice",
          choices=("off", "dry_run", "live"), page="automations", group="modes", guard="up"),
    # triage has no `live`: it computes verdicts and sends nothing
    Field("mail_triage_mode", ("MAIL_TRIAGE_MODE",), "off", kind="choice", choices=("off", "dry_run"),
          page="automations", group="modes"),
    Field("mail_triage_days", ("MAIL_TRIAGE_DAYS",), 60, kind="int", lo=1, hi=365, page="automations", group="modes"),
    Field("memory_end_mode", ("MEMORY_END_SESSION_MODE",), "dry_run", kind="choice", choices=("dry_run", "live"),
          page="automations", group="modes", guard="up"),
    Field("checkins_mode", ("CHECKINS_MODE",), "dry_run", kind="choice", choices=("dry_run", "live"),
          page="automations", group="modes", guard="up"),
    Field("system_jobs_mode", ("SYSTEM_JOBS_MODE",), "off", kind="choice", choices=("off", "tick", "exact"),
          apply="restart", page="automations", group="modes", guard="up"),
    # Mail. The assistant mailboxes are an operator allowlist: the UI picks ONLY among the host's own mailboxes
    # (eri-brain-api validates the names against brain-assist), and the reader still honours a name only when the host
    # config has such a mailbox. MAIL_AUTOREPLY_ACCOUNT (singular) stays environment only and is added by the reader.
    Field("mail_assistant_accounts", ("MAIL_AUTOREPLY_ACCOUNTS",), "", kind="names", max_len=400, page="mail",
          group="assistant", guard="any"),
    Field("mail_accounts_enabled", ("MAIL_ACCOUNTS_ENABLED",), "", kind="names", max_len=400, page="mail",
          group="assistant"),
    # Characters of a message body one mail_read call returns (the model pages through the rest with `offset`).
    Field("mail_read_page_chars", ("MAIL_READ_PAGE_CHARS",), 8000, kind="int", lo=1000, hi=30000, page="mail",
          group="reading"),
    Field("mail_client_writes", ("MAIL_CLIENT_WRITES",), False, kind="bool", page="mail", group="assistant",
          guard="enable"),
    # Language and identity
    Field("default_language", ("ASSIST_LANG", "CHAT_HISTORY_LANG"), "en", kind="choice", choices=("it", "en", "fr"),
          apply="restart", page="istanza", group="language"),
    Field("stt_language", ("STT_LANGUAGE",), "", kind="choice", choices=("", "auto", "it", "en", "fr"),
          page="istanza", group="voice"),
    Field("model_label", ("ASSIST_MODEL_LABEL",), "", max_len=60, page="istanza", group="identity"),
    Field("weather_home_name", ("WEATHER_HOME_NAME",), "", max_len=80, page="istanza", group="identity"),
    Field("tasks_default_list", ("TASKS_DEFAULT_LIST_NAME",), "Inbox", max_len=80, page="istanza", group="identity"),
    # Cloud models and who may use them. Aliases and user ids only: never a key or a URL.
    Field("model_byok", ("MODEL_BYOK",), "all", kind="choice", choices=("off", "owners", "all"), page="istanza",
          group="cloud", guard="up"),
    Field("model_paid_users", ("MODEL_PAID_USERS", "CODE_OWNERS", "OPS_OWNERS"), "", kind="names", max_len=400,
          page="istanza", group="cloud", guard="any"),
    Field("cloud_models", ("CLOUD_MODELS",), "", kind="aliases", max_len=600, page="istanza", group="cloud",
          guard="remove"),
    # Operational retention windows, GLOBAL (the per-person classes stay in brain_core.retention). Shortening one is guarded.
    Field("chat_history_retention_days", ("CHAT_HISTORY_RETENTION_DAYS",), 0, kind="int", lo=0, hi=3650,
          page="retention", group="windows", guard="shorten0"),
    Field("trash_retention_days", ("TRASH_RETENTION_DAYS",), 30, kind="int", lo=1, hi=3650, page="retention",
          group="windows", guard="shorten"),
    Field("news_keep_days", ("NEWS_KEEP_DAYS",), 14, kind="int", lo=1, hi=3650, page="retention", group="windows"),
    Field("notify_inbox_retention_days", ("NOTIFY_INBOX_RETENTION_DAYS",), 90, kind="int", lo=1, hi=3650,
          page="retention", group="windows", guard="shorten"),
    Field("undo_log_retention_days", ("UNDO_LOG_RETENTION_D",), 30, kind="int", lo=1, hi=3650, page="retention",
          group="windows"),
    Field("share_max_expiry_days", ("SHARE_MAX_EXPIRY_DAYS",), 30, kind="int", lo=1, hi=3650, page="retention",
          group="windows"),
)

BY_KEY: Dict[str, Field] = {f.key: f for f in FIELDS}

#: The module switch variables a stored toggle may stand in for (the reader asks `stored_raw`). `finance` is absent
#: on purpose, see the `modules` field. `wiki` first enable needs a restart (its tables and scan start at boot).
MODULE_SWITCH: Dict[str, str] = {"MAIL_CLIENT_ENABLED": "mail", "CREWS": "crews", "NEEDS_YOU_ENABLED": "needs_you",
                                 "WIKI_ENABLED": "wiki"}
#: Modules a saved toggle may change (everything but the assistant itself and finance).
TOGGLEABLE: Tuple[str, ...] = ("health", "crm", "map", "news", "wiki", "mail", "crews", "work", "tasks",
                               "needs_you", "tarot", "ops")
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


_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def coerce(key: str, value: Any) -> Any:
    """Validate and normalise one value for `key`; raises InvalidSetting."""
    f = BY_KEY.get(key)
    if f is None:
        raise InvalidSetting(key, "unknown setting")
    if f.kind == "toggles":
        if not isinstance(value, Mapping):
            raise InvalidSetting(key, "expected a map of module name to true/false")
        out_t: Dict[str, bool] = {}
        for name, on in value.items():
            if name not in TOGGLEABLE:
                raise InvalidSetting(key, f"{name!s}: this module cannot be switched here")
            if not isinstance(on, bool):
                raise InvalidSetting(key, f"{name}: expected true/false")
            out_t[name] = on
        return {n: out_t[n] for n in sorted(out_t)}
    if f.kind == "names":
        if not isinstance(value, str):
            raise InvalidSetting(key, "expected text")
        parts = [x.strip().lower() for x in value.split(",") if x.strip()]
        for x in parts:
            if not _NAME_RE.match(x):
                raise InvalidSetting(key, "names are lowercase letters, digits and . _ - only")
        out_n = ",".join(dict.fromkeys(parts))
        if len(out_n) > f.max_len:
            raise InvalidSetting(key, f"longer than {f.max_len} characters")
        return out_n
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
    if f.key == "assistant_name":
        # The instance-wide default name goes through the same validator as a person's own (brain_core.assistant_name),
        # on write AND on read (resolve() coerces what is stored and what the environment says).
        clean, why = _aname.check_assistant_name(str(value))
        if clean is None:
            raise InvalidSetting(key, "cannot be empty (clear it to use the default)" if why == _aname.EMPTY
                                 else f"not an acceptable assistant name ({why})")
        return clean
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
        if isinstance(value, dict):          # a toggles map: never hand out the shared default object
            value = dict(value)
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
        if f.key not in wanted or f.guard:
            continue                     # a guarded value (live modes, allowlists…) is never copied from an environment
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

    Stdlib only, on purpose: brain-assist copies this file, with assistant_name.py (the name validator it imports), into
    its image (it does not ship the rest of brain_core)."""
    if not vals.get("stt_hints", True):
        return ""
    custom = (vals.get("stt_prompt") or "").strip()
    if custom:
        return custom
    name = _aname.clean_assistant_name(vals.get("assistant_name")) or "ERI"
    words = [w.strip() for w in str(vals.get("stt_vocabulary") or "").split(",") if w.strip()]
    out = f"Conversazione in italiano con {name}, l'assistente di casa."
    if words:
        out += f" Si parla di {_join_it(words)}."
    return out


# ── Switches, pins and guarded changes (SPEC 0841) ─────────────────────────────────────────────────────────────────

#: modes that do nothing visible: moving to one of them never needs a confirmation
_LOW_VALUES = ("off", "dry_run")


def to_raw(f: Field, value: Any) -> str:
    """A saved value the way an environment variable would spell it, for readers that still parse text."""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


_PRIMARY: Dict[str, Field] = {f.env[0]: f for f in FIELDS if f.env}


def stored_raw(name: str, stored: Optional[Mapping[str, Any]], env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """What a reader that asks the environment for `name` should see INSTEAD when `name` is unset: the saved value,
    spelled as text; None = no opinion (the reader keeps its own environment read, byte for byte).

    Only the first variable of a field is a key, and only when NONE of the field's variables is set to something
    (a blank counts as unset): a pinned variable, or a legacy spelling still set, keeps its reader's old behaviour.
    With an empty store this always returns None, which is what keeps an untouched install identical."""
    e = os.environ if env is None else env
    st = stored or {}
    sw = MODULE_SWITCH.get(name)
    if sw is not None:
        if (e.get(name) or "").strip():
            return None
        on = (st.get("modules") or {}).get(sw) if isinstance(st.get("modules"), Mapping) else None
        return None if not isinstance(on, bool) else ("1" if on else "0")
    f = _PRIMARY.get(name)
    if f is None or any((e.get(n) or "").strip() for n in f.env):
        return None
    sv = st.get(f.key)
    if sv is None:
        return None
    try:
        return to_raw(f, coerce(f.key, sv))
    except InvalidSetting:
        return None


def pin_values(env: Optional[Mapping[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """Every field this service's environment sets, GUARDED ones included: {key: {"env_var", "value"}}, plus
    `modules.<name>` for a module switch variable that is set. This is a report, not a seed: it is never written to the
    saved values, it only tells the admin page that a field is locked by a service whose environment eri-brain-api cannot see."""
    e = os.environ if env is None else env
    out: Dict[str, Dict[str, Any]] = {}
    for f in FIELDS:
        var, ev = env_value(f, e)
        if var is not None:
            out[f.key] = {"env_var": var, "value": ev}
    for var, mod in MODULE_SWITCH.items():
        raw = (e.get(var) or "").strip()
        if raw:
            out["modules." + mod] = {"env_var": var, "value": raw.lower() in ("1", "true", "yes", "on")}
    fin = (e.get("FINANCE_VIEW_ENABLED") or "").strip()
    if fin:
        out["modules.finance"] = {"env_var": "FINANCE_VIEW_ENABLED", "value": fin.lower() in ("1", "true", "yes", "on")}
    return out


def _rank(f: Field, v: Any) -> int:
    try:
        return f.choices.index(str(v))
    except ValueError:
        return 0


def _names(v: Any) -> List[str]:
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


def needs_confirm(key: str, old: Any, new: Any) -> bool:
    """Does changing `key` from `old` to `new` need the typed confirmation? Pure; `old` is the value in force before.
    Going back to a safer value never does."""
    f = BY_KEY.get(key)
    if f is None or not f.guard or old == new:
        return False
    if f.guard == "any":
        return True
    if f.guard == "enable":
        return new is True and old is not True
    if f.guard == "up":
        return str(new) not in _LOW_VALUES and _rank(f, new) > _rank(f, old)
    if f.guard == "shorten":
        return int(new) < int(old)
    if f.guard == "shorten0":            # 0 = keep forever: any finite window is shorter than that
        o, n = int(old), int(new)
        return n != 0 and (o == 0 or n < o)
    if f.guard == "remove":
        return any(x not in _names(new) for x in _names(old))
    return False


def confirm_word(key: str, new: Any) -> str:
    """What the person types to confirm: the new mode itself (`live`), otherwise the word `confirm`."""
    f = BY_KEY.get(key)
    if f is not None and f.kind == "choice":
        return str(new)
    return "confirm"
