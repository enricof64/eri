"""Configurazione da variabili d'ambiente.

Tutto passa da `settings()`, che legge l'ambiente una volta sola: i test
chiamano `reset()` dopo aver cambiato le variabili.

Le impostazioni d'istanza (nome dell'assistente, fuso, modelli, voce, STT)
seguono packages/brain_core/instance.py: variabile d'ambiente > valore salvato
dalla dashboard (Sistema → Istanza, via assist/instance.py) > default neutro.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

from . import instance


def agent_user_ids() -> frozenset:
    """Lo scope dell'agente di casa (memorie infrastrutturali, non una persona),
    tolto dalle viste personali dell'app: `BRAIN_AGENT_USER`, lo stesso nome che
    mem0-api usa per crearlo (default `assistant`); piu' id separati da virgola.
    Un impianto nato prima del cambio di nome del progetto lo imposta al suo id
    storico, salvato nel DB e mai rinominato."""
    raw = os.getenv("BRAIN_AGENT_USER", "") or "assistant"
    return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    mem0_api: str = "http://mem0-api:8050"
    rag_api: str = "http://eri-rag-api:8771"
    brain_rest_token: str = ""
    litellm_base: str = "http://litellm:4000/v1"
    litellm_key: str = ""
    assistant_name: str = "ERI"
    model_default: str = "eri-tastiera"
    model_deep: str = "eri-high"
    # SPEC §120: estrai_da_documenti runs on the base (no-think) model by
    # default — one field-extraction call per document part, no reasoning
    # needed. Empty = `model_default`.
    extract_model: str = ""
    # Modelli che il client puo' chiedere esplicitamente nel campo `model`:
    # `ASSIST_MODELS_ALLOWED` (virgole) se impostata, altrimenti i due alias
    # ERI piu' il modello base e quello profondo configurati.
    models_allowed: tuple = ("eri-tastiera", "eri-high")
    stt_model: str = "whisper-1"
    # Contesto per Whisper nei turni a voce e nella dettatura in italiano.
    # Misurato il 2026-10-11 (12 frasi, rumore di strada e brusio a 15/5/0 dB):
    # una FRASE italiana col vocabolario di casa batte sia nessun prompt sia la
    # sola lista di nomi (WER brusio 5 dB 7,6% contro 12,1%, strada 0 dB 11,4%
    # contro 16,7%). Vuoto = nessun prompt. `hotwords` peggiora (le inventa sul
    # rumore): non usarle. Non e' piu' scritta qui: la compone
    # brain_core.instance.stt_prompt() dal nome dell'assistente, dal
    # vocabolario dell'istanza (STT_VOCABULARY / dashboard) e dai nomi delle
    # persone nel registro utenti; STT_PROMPT la sostituisce per intero.
    stt_prompt: str = ""
    # STT diretto (speaches, API OpenAI) per i turni a voce e la dettatura:
    # permette `vad_filter` e `verbose_json` (probabilita' per segmento, per
    # buttare le frasi inventate sul rumore). Vuoto = LiteLLM (`STT_MODEL`).
    # Se il diretto fallisce si ripiega su LiteLLM.
    stt_base: str = ""
    stt_direct_model: str = "deepdml/faster-whisper-large-v3-turbo-ct2"
    stt_vad_filter: bool = True
    # Prova di voce per i turni a voce (stt_filter): in parallelo alla
    # trascrizione si chiedono a speaches i tratti di voce (Silero,
    # /audio/speech/timestamps). Sotto `stt_min_speech_ms` di voce il turno e'
    # vuoto (una sillaba, un colpo, un verso: Whisper ci inventa "Grazie.");
    # le frasi brevi di cortesia con poca voce e poca sicurezza vanno via.
    # 0 = spento (solo il filtro sul testo e sulle probabilita').
    stt_min_speech_ms: int = 250
    # SPEC §91: testo provvisorio mentre si parla (dettatura e pillola), una
    # trascrizione ogni tanti ms dell'audio arrivato finora. 0 = spento (il
    # telefono mostra il testo solo alla fine, come prima).
    stt_partials_ms: int = 1000
    # SPEC §161: transcript taken at the user's first pause (`audio_pause`),
    # reused at `audio_end` when only silence followed; also gives the phone
    # the end-of-utterance hint (`endpoint`). VOICE_EARLY_STT=0 turns it off.
    voice_early_stt: bool = True
    tts_model: str = "tts-1"
    tts_voice: str = "alloy"
    # Base dell'API TTS. Vuota = LiteLLM. MISURATO il 2026-10-06: LiteLLM
    # bufferizza tutto l'audio (primo byte 2,3-2,8 s per una frase), mentre
    # pocket-tts-proxy diretto manda il primo pezzo in 0,26 s. Per lo
    # streaming a frasi conviene puntare qui pocket-tts-proxy (TTS_MODEL=tts-1).
    tts_base: str = ""
    # Empty = web search is off (and the web tools are not offered). An
    # explicit URL turns it on: `compose --profile search` ships one
    # (http://searxng:8080). Unset used to mean «http://SearXNG:8080», which
    # offered a tool that failed on every install without that service.
    searxng_url: str = ""
    # Firecrawl self-hosted: used only for deliberate, multi-source research.
    # Empty disables the expensive extractor while ordinary web_search remains
    # available through SearXNG. Same rule: unset = off.
    firecrawl_url: str = ""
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
    # Il layer documenti di /v1/ask costa 1,4-1,7 s di rerank su CPU (misurato
    # il 2026-10-06): oltre questo budget ask_brain risponde con la corsia
    # veloce (memorie + contatti) invece di aspettare.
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
    llm_max_tokens: int = 350
    # Floor of `max_tokens` on a step that offers tools: a tool call's
    # arguments (a note, a mail, a task list) are model output too, and 350
    # tokens cut them mid-JSON (review 2026-10-13, B1). The final answer of a
    # turn (no tools) keeps LLM_MAX_TOKENS.
    llm_max_tokens_tools: int = 1024
    # Ceiling for the retry after a `finish_reason=length` step (the budget
    # doubles once per truncated step, up to this).
    llm_max_tokens_retry_cap: int = 4096
    # Prefetch dal Brain iniettato nel turno quando il router vede una domanda
    # personale: evita un giro strumento+LLM per le domande facili.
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

    @staticmethod
    def from_env() -> "Settings":
        e = os.environ
        inst = instance.resolved(e)
        allowed = tuple(m.strip() for m in e.get("ASSIST_MODELS_ALLOWED", "").split(",") if m.strip())
        if not allowed:
            allowed = tuple(dict.fromkeys(("eri-tastiera", "eri-high",
                                           inst["model_default"], inst["model_deep"])))
        return Settings(
            assistant_name=inst["assistant_name"],
            models_allowed=allowed,
            mem0_api=e.get("MEM0_API", "http://mem0-api:8050").rstrip("/"),
            rag_api=e.get("RAG_API_URL", "http://eri-rag-api:8771").rstrip("/"),
            brain_rest_token=e.get("BRAIN_REST_TOKEN", "").strip(),
            litellm_base=e.get("LITELLM_BASE", "http://litellm:4000/v1").rstrip("/"),
            litellm_key=e.get("LITELLM_KEY", "").strip(),
            model_default=inst["model_default"],
            model_deep=inst["model_deep"],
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
            firecrawl_url=(e.get("FIRECRAWL_URL") or "").strip().rstrip("/"),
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
            llm_max_tokens=int(_f("LLM_MAX_TOKENS", 350)),
            llm_max_tokens_tools=int(_f("LLM_MAX_TOKENS_TOOLS", 1024)),
            llm_max_tokens_retry_cap=int(_f("LLM_MAX_TOKENS_RETRY_CAP", 4096)),
            prefetch=e.get("BRAIN_PREFETCH", "1") not in ("0", "false", "no"),
            weather_enabled=e.get("WEATHER_ENABLED", "1") not in ("0", "false", "no"),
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


def tool_packs_mode(user_id: str = "") -> str:
    """SPEC §180.9: `off`, `dispatch` or `native` for a turn of `user_id`.
    `on` with `TOOL_PACKS_USERS` set applies to those users only."""
    s = settings()
    if s.tool_packs != "on":
        return "off"
    if s.tool_packs_users and (user_id or "").strip().lower() not in s.tool_packs_users:
        return "off"
    return s.tool_packs_mode


def assistant_name() -> str:
    """Name the assistant uses for itself and the apps show (SPEC 1.2)."""
    return (settings().assistant_name or "ERI").strip()[:40] or "ERI"
