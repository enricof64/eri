"""Environment configuration of mem0-api: service URLs, owners, connector catalog."""

import os

# Catalogo dei connettori: un file per servizio esterno sotto
# packages/brain_core/connectors/, scoperti automaticamente.
from brain_core.connectors import registry as conn_catalog
# Chi possiede cosa (calendario, taccuini SiYuan, Wealthfolio): stesse regole
# dell'ingest, vedi brain_core/scopes/labels.py (audit multi-utente 2026-10-11).
from brain_core.scopes import labels as _labels

# Embeddings moved off Ollama onto LiteLLM -> llama-swap (OpenAI-compatible).
# The old num_gpu=0 / keep_alive=-1 shim that lived here is gone with it: those
# were Ollama-specific knobs to keep bge-m3 pinned on CPU so it wouldn't fight
# vLLM for VRAM. llama-swap solves that structurally instead — bge-m3 loads on
# the GPU on demand and unloads itself after 30s, and LiteLLM falls back to a
# persistent CPU copy when the GPU is busy.
#
# Vectors are unchanged (cosine 1.00000 against the previous ollama output),
# so the existing pgvector corpus stays valid.
EMBED_BASE_URL = os.getenv("EMBED_BASE_URL", "http://litellm:4000/v1")
EMBED_API_KEY  = os.getenv("EMBED_API_KEY", "none")

RAG_API = os.getenv("RAG_API_URL", "http://eri-rag-api:8771")
# Internal service token for the brain REST APIs (REST_AUTH_MODE)
_REST_H = ({"Authorization": f"Bearer {os.getenv('BRAIN_REST_TOKEN', '')}"}
           if os.getenv("BRAIN_REST_TOKEN") else {})

# ── Identità: una sola sorgente per i default ───────────────────────────────
# Prima il nome dell'autore era cablato una trentina di volte come default di
# parametro (`user_id: str = DEFAULT_USER`), il che rendeva il progetto inservibile
# a chiunque altro: chi installava questo codice si ritrovava i propri dati
# sotto un `user_id` che non era il suo, e non c'era una sola riga da cambiare.
#
# Il ripiego e' neutro ("owner", lo stesso nome con cui il seed del registro
# crea l'amministratore su un'installazione nuova): un deployment esistente
# imposta BRAIN_DEFAULT_USER al proprio utente primario.
#
#   BRAIN_DEFAULT_USER  chi sei tu, quando il chiamante non lo dice.
#   BRAIN_SHARED_SCOPE  il contenitore condiviso (vedi packages/brain_core/
#                       scopes/README.md): non è il nome di una persona, è il
#                       cassetto in cui finiscono i dati che appartengono
#                       davvero a più persone. Stessa variabile che il seed del
#                       registro usa per creare quell'utente.
DEFAULT_USER = (os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()
SHARED_SCOPE = (os.getenv("BRAIN_SHARED_SCOPE") or "family").strip().lower()

SIYUAN_URL   = os.getenv("SIYUAN_URL", "http://siyuan:6806")
SIYUAN_TOKEN = os.getenv("SIYUAN_TOKEN", "")
SIYUAN_PROJECTS_NOTEBOOK = os.getenv("SIYUAN_PROJECTS_NOTEBOOK_ID", "")

def _siyuan_headers() -> dict:
    return {"Authorization": f"Token {SIYUAN_TOKEN}"}

# Proprietario dei taccuini SiYuan NON mappati in siyuan_notebook_owners:
# l'utente primario, non lo scope condiviso (audit 2026-10-11, finding 13).
# Stesso nome e stesso default di mem0-ingest.
SIYUAN_OWNER = (os.getenv("SIYUAN_OWNER") or DEFAULT_USER).strip().lower()

MONICA_URL   = os.getenv("MONICA_URL", "http://monica:80")
MONICA_TOKEN = os.getenv("MONICA_TOKEN", "")

# Monica accounts are per-person: each profile only sees its own CRM. Tokens
# come from the user registry (brain_user_services), env vars as legacy fallback.
# MONICA_TOKEN belongs to MONICA_OWNER; anybody else brings their own as
# MONICA_TOKEN_<USER> — the same shape _dawarich_all_tokens() already used, and
# a generalisation of the hardcoded second person that used to live here.
MONICA_OWNER = (os.getenv("MONICA_OWNER") or DEFAULT_USER).strip().lower()

DAWARICH_URL   = os.getenv("DAWARICH_URL", "")
DAWARICH_TOKEN = os.getenv("DAWARICH_TOKEN", "")
DAWARICH_OWNER = (os.getenv("DAWARICH_OWNER") or DEFAULT_USER).strip().lower()
DAWARICH_HOST  = os.getenv("DAWARICH_HOST", "")

# Nextcloud CalDAV (calendar read/write for the dashboard command center).
# Same credentials mem0-ingest uses for the RAG calendar ingest.
NC_URL  = os.getenv("NEXTCLOUD_URL", "").rstrip("/")
NC_USER = os.getenv("NEXTCLOUD_USER", "")
NC_PASS = os.getenv("NEXTCLOUD_PASSWORD", "")
# A chi APPARTENGONO le credenziali NC_* qui sopra, che sono UNA sola coppia per
# tutto il servizio. Non è più un permesso — è un ripiego, esattamente come
# MONICA_OWNER e WEALTHFOLIO_OWNER: nomina l'utente storico a cui attribuire il
# calendario configurato dal compose, finché quell'utente non ne salva uno
# proprio nel registro. Stesso nome, stesso default e stessa scaletta di
# `caldav_creds` in mem0-ingest, così l'agenda è attribuita allo stesso
# proprietario da entrambi i servizi (in un'installazione esistente tutti i
# chunk `source='calendar'` sono di 'family').
#
# Default: l'utente primario. In passato era `family`, e tutte le agende
# dell'account admin erano servite a ogni membro della famiglia (audit,
# finding 9). Le collezioni davvero condivise si elencano in
# CALDAV_FAMILY_CALENDARS (nome visualizzato o segmento URI, separati da
# virgola, vuoto per default): lo scope condiviso le legge dall'account del
# proprietario, e solo quelle. Stessa variabile e stessa regola dell'ingest.
CALDAV_OWNER = (os.getenv("CALDAV_OWNER") or DEFAULT_USER).strip().lower()
CALDAV_FAMILY_CALENDARS = _labels.parse_list(os.getenv("CALDAV_FAMILY_CALENDARS", ""))

# Wealthfolio (finanze personali). Come Monica, i dati finanziari sono
# per-profilo: la credenziale d'ambiente appartiene a un solo utente
# (WEALTHFOLIO_OWNER, per default l'utente predefinito) → solo lui vede il
# layer finance di ask_brain. La password non vive nel codice: arriva da env
# (quando il compose la esporterà) oppure da un file di segreti root-only
# sul volume già montato (/data/kuzu → second-brain/kuzu sul host).
WEALTHFOLIO_URL = os.getenv("WEALTHFOLIO_URL", f"http://wealthfolio_{DEFAULT_USER}:8088")
WEALTHFOLIO_OWNER = (os.getenv("WEALTHFOLIO_OWNER") or DEFAULT_USER).strip().lower()
_WF_PASSWORD_FILE = os.getenv("WEALTHFOLIO_PASSWORD_FILE", "/data/kuzu/.wealthfolio-password")

# Nome con cui l'impianto si presenta (titolo OpenAPI, /v1/about, risorsa
# OAuth di mem0-mcp). Era cablato sul nome del server dell'autore.
BRAIN_DISPLAY_NAME = (os.getenv("BRAIN_DISPLAY_NAME") or "ERI Brain").strip()
