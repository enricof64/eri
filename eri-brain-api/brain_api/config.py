# SPDX-License-Identifier: MPL-2.0
"""Environment configuration of eri-brain-api: service URLs, owners, connector catalog."""

import os

# Connector catalogue: one file per external service under
# packages/brain_core/connectors/, discovered automatically.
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

# ── Identity: a single source for the defaults ─────────────────────────────
# Before, the author's name was hard-wired about thirty times as a parameter default
# (`user_id: str = DEFAULT_USER`), which made the project unusable
# to anyone else: whoever installed this code found their own data
# under a `user_id` that was not theirs, and there was not a single line to change.
#
# The fallback is neutral ("owner", the same name with which the registry seed
# creates the administrator on a new installation): an existing deployment
# sets BRAIN_DEFAULT_USER to its own primary user.
#
#   BRAIN_DEFAULT_USER  who you are, when the caller does not say.
#   BRAIN_SHARED_SCOPE  the shared container (see packages/brain_core/
#                       scopes/README.md): it is not a person's name, it is the
#                       drawer where data that truly belongs to
#                       several people ends up. Same variable that the registry
#                       seed uses to create that user.
DEFAULT_USER = (os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()
SHARED_SCOPE = (os.getenv("BRAIN_SHARED_SCOPE") or "family").strip().lower()

SIYUAN_URL   = os.getenv("SIYUAN_URL", "http://siyuan:6806")
SIYUAN_TOKEN = os.getenv("SIYUAN_TOKEN", "")
SIYUAN_PROJECTS_NOTEBOOK = os.getenv("SIYUAN_PROJECTS_NOTEBOOK_ID", "")

def _siyuan_headers() -> dict:
    return {"Authorization": f"Token {SIYUAN_TOKEN}"}

# Owner of the SiYuan notebooks NOT mapped in siyuan_notebook_owners:
# the primary user, not the shared scope (audit 2026-10-11, finding 13).
# Same name and same default as eri-brain-ingest.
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
# Same credentials eri-brain-ingest uses for the RAG calendar ingest.
NC_URL  = os.getenv("NEXTCLOUD_URL", "").rstrip("/")
NC_USER = os.getenv("NEXTCLOUD_USER", "")
NC_PASS = os.getenv("NEXTCLOUD_PASSWORD", "")
# Who the NC_* credentials above BELONG to, which are a SINGLE pair for
# the whole service. It is no longer a permission — it is a fallback, exactly like
# MONICA_OWNER and WEALTHFOLIO_OWNER: it names the historical user to whom the
# calendar configured by the compose is attributed, until that user saves one
# of their own in the registry. Same name, same default and same ladder as
# `caldav_creds` in eri-brain-ingest, so the agenda is attributed to the same
# owner by both services (in an existing installation all
# `source='calendar'` chunks are 'family').
#
# Default: the primary user. In the past it was `family`, and all the agendas
# of the admin account were served to every family member (audit,
# finding 9). The truly shared collections are listed in
# CALDAV_FAMILY_CALENDARS (display name or URI segment, comma-separated, empty by
# default): the shared scope reads them from the owner's account, and only those.
# Same variable and same rule as the ingest.
CALDAV_OWNER = (os.getenv("CALDAV_OWNER") or DEFAULT_USER).strip().lower()
CALDAV_FAMILY_CALENDARS = _labels.parse_list(os.getenv("CALDAV_FAMILY_CALENDARS", ""))

# Wealthfolio (personal finance). Like Monica, financial data is
# per-profile: the environment credential belongs to a single user
# (WEALTHFOLIO_OWNER, by default the default user) → only they see the
# finance layer of ask_brain. The password does not live in code: it comes from env
# (when the compose exports it) or from a root-only secrets file
# on the already mounted volume (/data/kuzu → second-brain/kuzu on the host).
WEALTHFOLIO_URL = os.getenv("WEALTHFOLIO_URL", f"http://wealthfolio_{DEFAULT_USER}:8088")
WEALTHFOLIO_OWNER = (os.getenv("WEALTHFOLIO_OWNER") or DEFAULT_USER).strip().lower()
_WF_PASSWORD_FILE = os.getenv("WEALTHFOLIO_PASSWORD_FILE", "/data/kuzu/.wealthfolio-password")

# Name under which the installation presents itself (OpenAPI title, /v1/about, OAuth resource
# of eri-brain-mcp). It used to be hard-wired to the author's server name.
BRAIN_DISPLAY_NAME = (os.getenv("BRAIN_DISPLAY_NAME") or "ERI Brain").strip()

# Source link (courtesy under MPL-2.0, no network obligation): where users of this network service can get the
# corresponding source (a fork that modifies ERI points this at its own copy).
ERI_SOURCE_URL = (os.getenv("ERI_SOURCE_URL") or "https://github.com/enricof64/eri").strip()
