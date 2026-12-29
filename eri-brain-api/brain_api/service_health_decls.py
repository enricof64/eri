# SPDX-License-Identifier: MPL-2.0
"""Built-in service declarations. To add a service, add ONE `declare(...)` call here (or call `declare` from the module
that owns the feature). External integrations that exist as connectors need no declaration at all.
See docs/operate/service-health.md."""
from .service_health import declare

# ── core ──────────────────────────────────────────────────────────────────────
declare(id="eri-brain-api", label="Brain API", group="core", what="This API (memories, journal, ask)",
        probe="self", always=True, critical=True)
declare(id="postgres", label="Postgres", group="core", what="Database with the vector store",
        probe="postgres", always=True, critical=True)
declare(id="eri-brain-dashboard", label="Dashboard", group="core", what="The web interface (internal address)",
        url_env=("DASHBOARD_URL",), default_url="http://eri-brain-dashboard:8769", always=True)
declare(id="brain-auth", label="Sign-in proxy", group="core", what="Single sign-in in front of the dashboard",
        url_env=("BRAIN_AUTH_URL",), path="/ping")

# ── data ──────────────────────────────────────────────────────────────────────
declare(id="eri-rag-api", label="Document search", group="data", what="Document RAG: retrieval and ranking",
        url_env=("RAG_API_URL",), default_url="http://eri-rag-api:8771", path="/health", always=True, critical=True)
declare(id="reranker", label="Reranker", group="data", what="Cross-encoder that re-orders search results",
        url_env=("RERANK_URL",), default_url="http://reranker:7997", path="/health", always=True)
declare(id="eri-brain-ingest", label="Ingest", group="data", what="Pulls connected sources into the brain",
        probe="ingest", always=True)
declare(id="siyuan", label="SiYuan wiki", group="data", kind="external", what="Legacy wiki source",
        url_env=("SIYUAN_URL",), default_url="http://siyuan:6806", path="/api/system/version", saved="siyuan",
        flag_env=("SIYUAN_TOKEN",))
declare(id="eri-pim", label="Contacts and calendar", group="data", what="Native address book and calendar",
        url_env=("ERI_PIM_URL",), default_url="http://eri-pim:8800", path="/health", flag_env=("ERI_PIM_ENABLED",))

# ── assistant ─────────────────────────────────────────────────────────────────
declare(id="brain-assist", label="Assistant", group="assistant", what="The assistant: tools, voice, API",
        url_env=("ASSIST_URL",), default_url="http://brain-assist:8000", path="/health", always=True, critical=True)
declare(id="llm-backend", label="Language models", group="assistant", what="LLM router / backends",
        url_env=("LLM_BASE_URL", "ERI_STACK_LLM_BASE_URL"), path="/models")
declare(id="embeddings", label="Embeddings", group="assistant", what="Embedding endpoint used by search and ingest",
        url_env=("EMBED_BASE_URL",), path="/models", always=True)
declare(id="voice-stt", label="Speech to text", group="assistant", what="Transcription endpoint",
        url_env=("STT_BASE",))
declare(id="voice-tts", label="Text to speech", group="assistant", what="Speech synthesis endpoint",
        url_env=("TTS_BASE",))
declare(id="eri-search", label="Web search gateway", group="assistant", what="Search gateway for the assistant",
        url_env=("ERI_SEARCH_URL",), path="/health")

# ── communication ─────────────────────────────────────────────────────────────
declare(id="eri-mail", label="Mail core", group="communication", what="Mail client core",
        url_env=("ERI_MAIL_URL",), default_url="http://eri-mail:8799", path="/health", flag_env=("ERI_MAIL_ENABLED",),
        flag_prefixes=("MAIL_", "MICROSOFT_MAIL_"))
declare(id="wa-bridge", label="WhatsApp bridge", group="communication", what="WhatsApp channel sidecar",
        url_env=("WA_BRIDGE_URL",), flag_env=("WHATSAPP_ENABLED",))
declare(id="matrix", label="Matrix homeserver", group="communication", kind="external",
        what="Chat homeserver and its login proxy", url_env=("MATRIX_LOGIN_PROXY_URL",), saved="matrix")
declare(id="livekit", label="Video calls", group="communication", what="Media server for video calls",
        url_env=("LIVEKIT_API_URL", "LIVEKIT_URL"), flag_env=("VIDEO_CALLS_ENABLED",),
        flag_prefixes=("VIDEO_CALLS_",))

# ── files ─────────────────────────────────────────────────────────────────────
declare(id="eri-files", label="Files", group="files", what="Native file store",
        url_env=("SHARE_FILES_URL", "PROJECT_STORAGE_FILES_URL"), path="/health")
declare(id="eri-share", label="Public links", group="files", what="Share gateway for public links",
        url_env=("ERI_SHARE_URL",), path="/health", flag_env=("ERI_FILES_PUBLIC_LINKS",))
declare(id="ocr-proxy", label="OCR", group="files", what="Document text recognition",
        url_env=("OCR_PROXY_URL",), path="/health")

# ── finance ───────────────────────────────────────────────────────────────────
declare(id="finance-agent", label="Finance agent", group="finance", what="Finance tools and read model",
        url_env=("FINANCE_AGENT_URL",), path="/health", flag_env=("FINANCE_NATIVE_ENABLED",),
        flag_prefixes=("FINANCE_", "WF_MCP_"))
declare(id="finance-engine", label="Finance engine", group="finance", what="Portfolio computation engine",
        url_env=("FINANCE_ENGINE_URL",), path="/health")

#: `*_ENABLED` flags in docs/operate that are in-process behaviour switches, not services: nothing separate to probe.
NO_PROBE = {
    "AGENT_LEDGER_ENABLED", "AGENT_LEDGER_AUTO_ENABLED", "AGENT_LEDGER_CLAIMS_ENABLED", "ARCHITECT_ENABLED", "AUTOMATIONS_", "BRAIN_BELIEFS_ENABLED", "BRAIN_INSIGHTS_ENABLED", "BRAIN_REFLECT_ENABLED",
    "FOLLOWUPS_ENABLED", "MCP_ENABLED", "NEEDS_YOU_ENABLED", "OPENUI_ENABLED", "PEOPLE_SUMMARY_ENABLED",
    "PROACTIVE_ENABLED", "SCHEDULES_ENABLED", "SPACES_ENABLED", "URGENT_CALL_ENABLED", "WEATHER_ENABLED",
    "WEBPUSH_ENABLED", "WIKI_ENABLED",
}
