# SPDX-License-Identifier: MPL-2.0
"""Configuration from environment variables.

Everything goes through `settings()`, which reads the environment only once: tests
call `reset()` after changing the variables.

Instance settings (assistant name, timezone, models, voice, STT)
follow packages/brain_core/instance.py: environment variable > value saved
by the dashboard (Sistema → Istanza, via assist/instance.py) > neutral default.
"""
from __future__ import annotations

import contextvars
import inspect
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, Optional

from . import instance
from brain_core import assistant_name as assistant_name_mod, compat_env, model_roles

DEFAULT_ASSISTANT_NAME = "ERI"


def agent_user_ids() -> frozenset:
    """The home agent's scope (infrastructure memories, not a person),
    removed from the app's personal views: `BRAIN_AGENT_USER`, the same name that
    eri-brain-api uses to create it (default `assistant`); several ids separated by comma.
    An installation born before the project's rename sets it to its
    historical id, saved in the DB and never renamed."""
    raw = os.getenv("BRAIN_AGENT_USER", "") or "assistant"
    return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _int(v: object, default: int) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    mem0_api: str = "http://eri-brain-api:8050"
    rag_api: str = "http://eri-rag-api:8771"
    brain_rest_token: str = ""
    # Optional read-only service token (docs/dev/service-token-narrowing.md, stage 1): reads use it when set.
    brain_rest_token_ro: str = ""
    # Optional dedicated credential (eri-brain-api registers it as `internal-assist`): the only service credential the core
    # lets read or edit sensitive CRM notes. Unset = those notes stay filtered out.
    brain_rest_token_assist: str = ""
    litellm_base: str = "http://litellm:4000/v1"
    litellm_key: str = ""
    assistant_name: str = "ERI"
    model_default: str = "eri-tastiera"  # model-name:allow (built-in default VALUE of a setting)
    model_deep: str = "eri-high"  # model-name:allow (built-in default VALUE of a setting)
    # The BATCH role (summaries, extraction, triage, titles, news ranking…): resolved from the settings by
    # `brain_core.model_roles` (BATCH_MODEL, else FAST_MODEL, else the chat model); never a literal alias here.
    # `batch_thinking` (off|low|medium|high) is a parameter of the role, not of the name.
    batch_model: str = ""
    batch_thinking: str = "off"
    batch_timeout_s: int = 120
    # SPEC §120: estrai_da_documenti runs on the base (no-think) model by
    # default — one field-extraction call per document part, no reasoning
    # needed. Empty = `model_default`.
    extract_model: str = ""
    # Models the client can explicitly request in the `model` field:
    # `ASSIST_MODELS_ALLOWED` (comma-separated) if set, otherwise the two ERI
    # aliases plus the configured base and deep models.
    models_allowed: tuple = ("eri-tastiera", "eri-high")
    stt_model: str = "whisper-1"
    # Context for Whisper in voice turns and in Italian dictation.
    # Measured on 2026-10-11 (12 sentences, street noise and chatter at 15/5/0 dB):
    # an Italian SENTENCE with the home vocabulary beats both no prompt and the
    # bare list of names (chatter 5 dB WER 7.6% vs 12.1%, street 0 dB 11.4%
    # vs 16.7%). Empty = no prompt. `hotwords` makes it worse (it invents them on
    # noise): do not use them. It is no longer written here: it is composed by
    # brain_core.instance.stt_prompt() from the assistant's name, the
    # instance vocabulary (STT_VOCABULARY / dashboard) and the names of the
    # people in the user registry; STT_PROMPT replaces it entirely.
    stt_prompt: str = ""
    # Direct STT (speaches, OpenAI API) for voice turns and dictation:
    # allows `vad_filter` and `verbose_json` (per-segment probability, to
    # throw away sentences invented on noise). Empty = LiteLLM (`STT_MODEL`).
    # If the direct one fails it falls back to LiteLLM.
    stt_base: str = ""
    stt_direct_model: str = "deepdml/faster-whisper-large-v3-turbo-ct2"
    stt_vad_filter: bool = True
    # Voice check for voice turns (stt_filter): in parallel with
    # transcription, speaches is asked for the voice segments (Silero,
    # /audio/speech/timestamps). Below `stt_min_speech_ms` of voice the turn is
    # empty (a syllable, a bump, a noise: Whisper invents "Grazie." from it);
    # short courtesy phrases with little voice and little confidence are dropped.
    # 0 = off (only the filter on text and probabilities).
    stt_min_speech_ms: int = 250
    # SPEC §91: provisional text while speaking (dictation and pill), one
    # transcription every so many ms of audio received so far. 0 = off (the
    # phone shows the text only at the end, as before).
    stt_partials_ms: int = 1000
    # SPEC §161: transcript taken at the user's first pause (`audio_pause`),
    # reused at `audio_end` when only silence followed; also gives the phone
    # the end-of-utterance hint (`endpoint`). VOICE_EARLY_STT=0 turns it off.
    voice_early_stt: bool = True
    tts_model: str = "tts-1"
    tts_voice: str = "alloy"
    # Base of the TTS API. Empty = LiteLLM. MEASURED on 2026-10-06: LiteLLM
    # buffers all the audio (first byte 2.3-2.8 s for a sentence), whereas
    # pocket-tts-proxy directly sends the first chunk in 0.26 s. For
    # sentence streaming it is better to point pocket-tts-proxy here (TTS_MODEL=tts-1).
    tts_base: str = ""
    # Empty = web search is off (and the web tools are not offered). An
    # explicit URL turns it on: `compose --profile search` ships one
    # (http://searxng:8080). Unset used to mean «http://SearXNG:8080», which
    # offered a tool that failed on every install without that service.
    searxng_url: str = ""
    # SPEC §830.5: which backend answers web_search. Empty = SearXNG when
    # SEARXNG_URL is set, otherwise off. Keys: environment only, never in a repr.
    web_search_provider: str = ""
    # SPEC §931: providers tried in order when the primary gives nothing or fails; cap on their calls per month (0 = none).
    web_search_fallback: str = ""
    web_search_fallback_monthly_cap: int = 0
    web_search_cache_ttl_s: int = 86400   # SPEC §931: default reuse time of an answer; 0 = cache off
    web_search_cache_ttl_news_s: int = 1200      # weather, news, "today"
    web_search_cache_ttl_volatile_s: int = 1800  # prices, scores, traffic, availability
    web_search_cache_ttl_evergreen_s: int = 172800  # how-to, reference, academic
    web_search_cache_max: int = 500
    web_search_chain: str = ""   # SPEC §931: `brave,tavily,exa,searxng`, first = primary; replaces PROVIDER/FALLBACK
    web_search_caps: str = ""   # SPEC §931: `brave:1000,tavily:900`, calls per month per provider
    brave_api_key: str = field(default="", repr=False)
    tavily_api_key: str = field(default="", repr=False)
    exa_api_key: str = field(default="", repr=False)
    # ERI Search gateway (docs/operate/eri-search.md): used only when WEB_SEARCH_PROVIDER=eri-search (or it is named as a fallback).
    # The URL is where it listens; the token is optional (not needed when this container's network is in the gateway's allow-list).
    eri_search_url: str = ""
    eri_search_token: str = field(default="", repr=False)
    # Opens the gateway's admin API for the settings page (an administrator only). Empty = the page has nothing to show.
    eri_search_admin_token: str = field(default="", repr=False)
    # Firecrawl self-hosted: used only for deliberate, multi-source research.
    # Empty disables the expensive extractor while ordinary web_search remains
    # available through SearXNG. Same rule: unset = off.
    firecrawl_url: str = ""
    # Crawl4AI self-hosted: a second, selectable page reader (SPEC §929). It has
    # no search endpoint, so it never replaces the search side. Unset = off.
    crawl4ai_url: str = ""
    crawl4ai_api_token: str = field(default="", repr=False)
    # Crawl4AI `/md` content filter: raw (default, full page markdown) | fit (pruned).
    crawl4ai_filter: str = "raw"
    # Paid scraping API, one link after the self-hosted readers (assist/read_paid.py, SPEC §929).
    # Off unless the key AND the monthly credits are set. Credits renew on `read_paid_renewal_day`.
    read_paid_url: str = "https://api.firecrawl.dev"
    read_paid_key: str = field(default="", repr=False)
    read_paid_credits: int = 0
    read_paid_renewal_day: int = 25
    read_paid_cost: int = 1
    # Which page reader(s) the chain may use: auto | firecrawl | crawl4ai.
    web_reader: str = "auto"
    # Optional Reddit archive reader (SPEC §930): off (default) | arctic_shift. On sends
    # the post id of a Reddit thread being read to a third-party archive.
    reddit_archive: str = "off"
    arctic_shift_url: str = ""
    # Optional add-on (SPEC §101): empty = the Kiwix tools are not registered.
    kiwix_url: str = ""
    # Optional add-on (SPEC §102): empty = the routing tools are not registered.
    valhalla_url: str = ""
    # upstream XYZ vector-tile template proxied at /v1/map/tiles
    map_tiles_url: str = ""
    ha_url: str = ""
    ha_token: str = ""
    timezone: str = "UTC"
    tool_timeout_s: float = 8.0
    # The documents layer of /v1/ask costs 1.4-1.7 s of CPU rerank (measured
    # on 2026-10-06): beyond this budget ask_brain answers with the fast lane
    # (memories + contacts) instead of waiting.
    ask_budget_s: float = 2.5
    # SPEC §163: the wait of the ask_brain TOOL for the full /v1/ask (documents
    # included). The model chose to search, so a few seconds more beat an answer
    # without documents: /v1/ask measured 3.3-6.4 s on 2026-11-06, and at 2.5 s
    # every document question fell back to memories only. Capped below the tool
    # timeout (TOOL_TIMEOUT_S) so the fast-lane fallback still has time.
    ask_tool_budget_s: float = 7.0
    max_steps: int = 5
    session_ttl_s: float = 1800.0
    # Only the stateless OpenAI-compatible endpoint (openai_compat.py) cuts the
    # client's history at this many turns; chat sessions use the budget (§34).
    history_turns: int = 6
    llm_timeout_s: float = 30.0
    # N3: 350 cut a 400-word mail mid-sentence in the very step that has to summarise (no tools, no
    # reasoning); the continuation step (loop.py) is the safety net, this is the first line of defence.
    llm_max_tokens: int = 1024
    # Floor of `max_tokens` on a step that offers tools: a tool call's
    # arguments (a note, a mail, a task list) are model output too, and 350
    # tokens cut them mid-JSON (review 2026-10-13, B1). The final answer of a
    # turn (no tools) keeps LLM_MAX_TOKENS.
    llm_max_tokens_tools: int = 2048
    # Ceiling for the retry after a `finish_reason=length` step (the budget
    # doubles once per truncated step, up to this).
    llm_max_tokens_retry_cap: int = 4096
    # Thinking budget (SPEC §696): a LOCAL model reasoning in a streamed step is closed by llama.cpp
    # after this many tokens and goes on to the answer, in the same request (0 = off).
    thinking_budget_tokens: int = 0
    # Prefetch from the Brain injected into the turn when the router sees a
    # personal question: avoids a tool+LLM round trip for easy questions.
    prefetch: bool = True
    weather_enabled: bool = True
    # SPEC §180.9: lazy-loaded tool packs. `TOOL_PACKS` = off (default) | on;
    # `TOOL_PACKS_USERS` (commas) limits `on` to those users (the owner first);
    # `TOOL_PACKS_MODE` = dispatch (design B) | native (design C, eval arm).
    # Used by `tools/packs.mode_for` (P1-P3).
    tool_packs: str = "off"
    tool_packs_users: tuple = ()
    tool_packs_mode: str = "dispatch"
    # SPEC §180.7, P3: the surfaces whose turns use packs (`chat`, `pill`);
    # `TOOL_PACKS_SURFACES`, default `chat` only: the pill is its own switch.
    tool_packs_surfaces: tuple = ("chat",)
    # SPEC §180.15: where the pinned pack block goes in the user message,
    # `TOOL_PACKS_PLACEMENT` = head (default, §180.5) | tail (experiment).
    tool_packs_placement: str = "head"
    extra: dict = field(default_factory=dict)

    def firecrawl_active(self) -> bool:
        """Firecrawl is configured AND the reader selection lets it run (SPEC §929):
        `WEB_READER=crawl4ai` switches Firecrawl off completely (reading and the
        `/v1/search` fallback) while `FIRECRAWL_URL` stays configured."""
        return bool(self.firecrawl_url) and "firecrawl" in self.page_readers()

    def page_readers(self) -> tuple[str, ...]:
        """Browser-grade page readers the chain may use, in order (SPEC §929).
        `auto` (or any unknown value) = every configured one, Firecrawl first."""
        want = self.web_reader if self.web_reader in ("firecrawl", "crawl4ai") else "auto"
        out = []
        if self.firecrawl_url and want in ("auto", "firecrawl"):
            out.append("firecrawl")
        if self.crawl4ai_url and want in ("auto", "crawl4ai"):
            out.append("crawl4ai")
        return tuple(out)

    @staticmethod
    def from_env() -> "Settings":
        e = os.environ
        inst = instance.resolved(e)
        allowed = tuple(m.strip() for m in e.get("ASSIST_MODELS_ALLOWED", "").split(",") if m.strip())
        if not allowed:
            allowed = tuple(dict.fromkeys(("eri-tastiera", "eri-high",
                                           inst["model_default"], inst["model_deep"])))
        _batch = model_roles.resolve_role("batch", instance.resolved_full(e), e)
        return Settings(
            assistant_name=inst["assistant_name"],
            models_allowed=allowed,
            mem0_api=compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050", environ=e).rstrip("/"),  # compat:old-name
            rag_api=e.get("RAG_API_URL", "http://eri-rag-api:8771").rstrip("/"),
            brain_rest_token=e.get("BRAIN_REST_TOKEN", "").strip(),
            brain_rest_token_ro=e.get("BRAIN_REST_TOKEN_RO", "").strip(),
            brain_rest_token_assist=e.get("BRAIN_REST_TOKEN_ASSIST", "").strip(),
            # THE LLM endpoint: any OpenAI-compatible server (LiteLLM, llama-swap, vLLM, Ollama...). `LLM_BASE_URL` /
            # `LLM_API_KEY` are the neutral names; LITELLM_BASE / LITELLM_KEY keep working
            litellm_base=(e.get("LLM_BASE_URL") or e.get("LITELLM_BASE") or e.get("ERI_STACK_LLM_BASE_URL") or "http://litellm:4000/v1").strip().rstrip("/"),
            litellm_key=(e.get("LLM_API_KEY") or e.get("LITELLM_KEY") or e.get("ERI_STACK_LLM_KEY") or "").strip(),
            model_default=inst["model_default"],
            model_deep=inst["model_deep"],
            batch_model=_batch.name,
            batch_thinking=_batch.thinking,
            batch_timeout_s=int(inst.get("batch_timeout_s") or 120),
            extract_model=e.get("EXTRACT_MODEL", "").strip(),
            stt_model=inst["stt_model"],
            stt_prompt=instance.stt_prompt(inst),
            stt_base=e.get("STT_BASE", "").strip().rstrip("/"),
            stt_direct_model=e.get("STT_DIRECT_MODEL", Settings.stt_direct_model).strip(),
            stt_vad_filter=e.get("STT_VAD_FILTER", "1") not in ("0", "false", "no"),
            stt_min_speech_ms=int(e.get("STT_MIN_SPEECH_MS", str(Settings.stt_min_speech_ms)) or 0),
            stt_partials_ms=max(0, int(_f("STT_PARTIALS_MS", Settings.stt_partials_ms))),
            voice_early_stt=e.get("VOICE_EARLY_STT", "1").strip().lower() not in ("0", "false", "no", "off"),
            tts_model=inst["tts_model"],
            tts_voice=inst["tts_voice"],
            tts_base=e.get("TTS_BASE", "").rstrip("/"),
            searxng_url=(e.get("SEARXNG_URL") or "").strip().rstrip("/"),
            web_search_provider=(e.get("WEB_SEARCH_PROVIDER") or "").strip().lower(),
            web_search_fallback=(e.get("WEB_SEARCH_FALLBACK") or "").strip().lower(),
            web_search_fallback_monthly_cap=max(0, _int(e.get("WEB_SEARCH_FALLBACK_MONTHLY_CAP"), 0)),
            web_search_cache_ttl_s=max(0, _int(e.get("WEB_SEARCH_CACHE_TTL_S"), 86400)),
            web_search_cache_ttl_news_s=max(1, _int(e.get("WEB_SEARCH_CACHE_TTL_NEWS_S"), 1200)),
            web_search_cache_ttl_volatile_s=max(1, _int(e.get("WEB_SEARCH_CACHE_TTL_VOLATILE_S"), 1800)),
            web_search_cache_ttl_evergreen_s=max(1, _int(e.get("WEB_SEARCH_CACHE_TTL_EVERGREEN_S"), 172800)),
            web_search_cache_max=min(5000, max(10, _int(e.get("WEB_SEARCH_CACHE_MAX"), 500))),
            web_search_chain=(e.get("WEB_SEARCH_CHAIN") or "").strip().lower(),
            web_search_caps=(e.get("WEB_SEARCH_CAPS") or "").strip().lower(),
            brave_api_key=(e.get("BRAVE_API_KEY") or "").strip(),
            tavily_api_key=(e.get("TAVILY_API_KEY") or "").strip(),
            exa_api_key=(e.get("EXA_API_KEY") or "").strip(),
            eri_search_url=(e.get("ERI_SEARCH_URL") or "").strip().rstrip("/"),
            eri_search_token=(e.get("ERI_SEARCH_TOKEN") or "").strip(),
            eri_search_admin_token=(e.get("ERI_SEARCH_ADMIN_TOKEN") or "").strip(),
            firecrawl_url=(e.get("FIRECRAWL_URL") or "").strip().rstrip("/"),
            crawl4ai_url=(e.get("CRAWL4AI_URL") or "").strip().rstrip("/"),
            crawl4ai_api_token=(e.get("CRAWL4AI_API_TOKEN") or "").strip(),
            crawl4ai_filter=(e.get("CRAWL4AI_FILTER") or "raw").strip().lower(),
            read_paid_url=(e.get("SEARCH_FIRECRAWL_API_URL") or "https://api.firecrawl.dev").strip().rstrip("/"),
            read_paid_key=(e.get("FIRECRAWL_API_KEY") or "").strip(),
            read_paid_credits=max(0, _int(e.get("SEARCH_FIRECRAWL_MONTHLY_CREDITS"), 0)),
            read_paid_renewal_day=min(31, max(1, _int(e.get("SEARCH_FIRECRAWL_RENEWAL_DAY"), 25))),
            read_paid_cost=max(1, _int(e.get("SEARCH_FIRECRAWL_CREDITS_PER_READ"), 1)),
            web_reader=(e.get("WEB_READER") or "auto").strip().lower(),
            reddit_archive="arctic_shift" if (e.get("REDDIT_ARCHIVE") or "").strip().lower() == "arctic_shift" else "off",
            arctic_shift_url=(e.get("ARCTIC_SHIFT_URL") or "").strip().rstrip("/"),
            kiwix_url=(e.get("KIWIX_URL") or "").strip().rstrip("/"),
            valhalla_url=(e.get("VALHALLA_URL") or "").strip().rstrip("/"),
            map_tiles_url=(e.get("MAP_TILES_URL") or "").strip(),
            ha_url=e.get("HA_URL", "").rstrip("/"),
            ha_token=e.get("HA_TOKEN", "").strip(),
            timezone=inst["timezone"],
            tool_timeout_s=_f("TOOL_TIMEOUT_S", 8.0),
            ask_budget_s=_f("ASK_BUDGET_S", 2.5),
            ask_tool_budget_s=_f("ASK_TOOL_BUDGET_S", 7.0),
            max_steps=int(_f("MAX_STEPS", 5)),
            session_ttl_s=_f("SESSION_TTL_S", 1800),
            history_turns=int(_f("HISTORY_TURNS", 6)),
            llm_timeout_s=_f("LLM_TIMEOUT_S", 30),
            llm_max_tokens=int(_f("LLM_MAX_TOKENS", 1024)),
            llm_max_tokens_tools=int(_f("LLM_MAX_TOKENS_TOOLS", 2048)),
            llm_max_tokens_retry_cap=int(_f("LLM_MAX_TOKENS_RETRY_CAP", 4096)),
            thinking_budget_tokens=max(0, int(_f("THINKING_BUDGET_TOKENS", 0))),
            prefetch=e.get("BRAIN_PREFETCH", "1") not in ("0", "false", "no"),
            weather_enabled=instance.getenv("WEATHER_ENABLED", "1", e) not in ("0", "false", "no"),
            tool_packs="on" if e.get("TOOL_PACKS", "").strip().lower() in ("1", "on", "true", "yes") else "off",
            tool_packs_users=tuple(u.strip().lower() for u in e.get("TOOL_PACKS_USERS", "").split(",")
                                   if u.strip()),
            tool_packs_mode="native" if e.get("TOOL_PACKS_MODE", "").strip().lower() == "native"
            else "dispatch",
            tool_packs_surfaces=tuple(x for x in dict.fromkeys(
                v.strip().lower() for v in (e.get("TOOL_PACKS_SURFACES") or "chat").split(","))
                if x in ("chat", "pill")),
            tool_packs_placement="tail" if e.get("TOOL_PACKS_PLACEMENT", "").strip().lower() == "tail"
            else "head",
        )


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings.from_env()


def reset() -> None:
    settings.cache_clear()
    _STT_FOR.clear()


def tool_packs_mode(user_id: str = "") -> str:
    """SPEC §180.9: `off`, `dispatch` or `native` for a turn of `user_id`.
    `on` with `TOOL_PACKS_USERS` set applies to those users only."""
    s = settings()
    if s.tool_packs != "on":
        return "off"
    if s.tool_packs_users and (user_id or "").strip().lower() not in s.tool_packs_users:
        return "off"
    return s.tool_packs_mode


#: The person a request, a turn or a job acts for (lower case user id). Set once where the person is known
#: (`auth.require_principal` for a request; a job sets it with `use_person`), read by whoever words something in the
#: assistant's voice. Empty = nobody in particular: the instance's name applies.
CURRENT_PERSON: "contextvars.ContextVar[str]" = contextvars.ContextVar("assist_current_person", default="")


def use_person(person: Optional[str]):
    """Make `person` the current one; returns the token for `CURRENT_PERSON.reset(token)`."""
    return CURRENT_PERSON.set((person or "").strip().lower())


def _user_assistant_name(person: Optional[str]) -> Optional[str]:
    """The name `person` chose, from the registry cache (eri-brain-api, refreshed by `brain.registry()`), validated
    again on the way out: whatever is stored, only a clean name leaves this function. None = they chose none."""
    who = (person or CURRENT_PERSON.get() or "").strip().lower()
    if not who:
        return None
    from . import brain
    u = (brain._REG.get("users") or {}).get(who) or {}
    return assistant_name_mod.clean_assistant_name(u.get("assistant_name")) if u.get("assistant_name") else None


def assistant_name(person: Optional[str] = None) -> str:
    """Name the assistant uses for itself and the apps show: the person's own, else the instance setting, else ERI.
    `person` defaults to the current one (`CURRENT_PERSON`). Always a validated name, never raw text."""
    own = _user_assistant_name(person)
    if own:
        return own
    return assistant_name_mod.clean_assistant_name(settings().assistant_name) or DEFAULT_ASSISTANT_NAME


def assistant_name_source(person: Optional[str] = None) -> str:
    """Where `assistant_name(person)` comes from: 'user' | 'instance' (an admin or the environment chose it) | 'default'."""
    if _user_assistant_name(person):
        return "user"
    full = instance.resolved_full().get("assistant_name") or {}
    if full.get("source") == "default" or not assistant_name_mod.clean_assistant_name(settings().assistant_name):
        return "default"
    return "instance"


def stt_prompt_for(person: Optional[str] = None) -> str:
    """The STT context sentence for `person`'s turns: the instance sentence with THEIR assistant name in it.

    The person's own name for the assistant (the per-person setting, resolved by `assistant_name(person)` once that
    exists; until then the instance name) goes into the vocabulary hint so Whisper hears "Nova" and not "nova" or "no
    va". A custom `STT_PROMPT` / `stt_prompt` stays verbatim and `stt_hints` off stays off (both are decided by
    `instance.stt_prompt`, the same function that builds the instance sentence). Without a person, or when the person's
    name is the instance's, it IS the instance sentence (byte for byte)."""
    s = settings()
    if not person or not s.stt_prompt:
        return s.stt_prompt
    if not inspect.signature(assistant_name).parameters:  # the per-person name is not in this build yet
        return s.stt_prompt
    raw = assistant_name(person)  # type: ignore[call-arg]
    name = " ".join(str(raw or "").split())[:40]
    if not name or name.casefold() == (s.assistant_name or DEFAULT_ASSISTANT_NAME).casefold():
        return s.stt_prompt
    key = (id(s), name)
    hit = _STT_FOR.get(key)
    if hit is None:
        vals = dict(instance.resolved(os.environ))
        vals["assistant_name"] = name
        hit = _STT_FOR[key] = instance.stt_prompt(vals)
    return hit


_STT_FOR: Dict[Any, str] = {}
