# SPDX-License-Identifier: MPL-2.0
"""Environment-driven configuration of the ingest service.

URLs, credentials, limits and the context variables shared by the extractors.
"""

import contextvars
import logging
import os

from brain_core import compat_env
from brain_core.scopes.labels import parse_list

log = logging.getLogger("ingest")

RAG_API         = os.getenv("RAG_API_URL",           "http://eri-rag-api:8771")

ERI_BRAIN_API_URL        = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050") # compat:old-name

# Healthchecks ping URL (pull model: cycle liveness shows up in the 09:00 digest)
HC_PING_URL     = os.getenv("HC_PING_URL",           "")

# OCR via ocr-proxy: single place that owns prompt, bbox/preamble cleanup, temp 0
OCR_PROXY_URL   = os.getenv("OCR_PROXY_URL",         "http://ocr-proxy:8091")

OCR_METADATA = contextvars.ContextVar("ocr_metadata", default={})

# SPEC §156: the pages of the PDF just extracted, [(1-based number, text), …]
# in the order they were joined. Empty for anything that is not a PDF.
PDF_PAGES = contextvars.ContextVar("pdf_pages", default=[])

# SPEC §156: Paperless indexes its own `content`; the pages come from its
# archived PDF, downloaded once per new or changed document. 0 turns it off.
PDF_PAGE_NUMBERS = os.getenv("PDF_PAGE_NUMBERS", "1") not in ("0", "false", "no", "")

PAPERLESS_PDF_MAX_BYTES = int(os.getenv("PAPERLESS_PDF_MAX_MB", "60")) * 1024 * 1024

# Internal service token for the brain REST APIs (REST_AUTH_MODE)
_REST_H = ({"Authorization": f"Bearer {os.getenv('BRAIN_REST_TOKEN', '')}"}
           if os.getenv("BRAIN_REST_TOKEN") else {})

# No built-in endpoint or model: a name that one deployment happens to serve is wrong for every other.
# `require_llm_config()` (called when the service starts) fails with a clear message when they are missing.
LLM_BASE_URL    = os.getenv("LLM_BASE_URL", "").strip()

# The model of every batch/background job is the BATCH ROLE (brain_core.model_roles: BATCH_MODEL, else
# FAST_MODEL, else LLM_MODEL): one setting moves distill, classify and autotag, and no alias is written here.
def _batch_model() -> str:
    try:
        from brain_core import instance as _inst, model_roles as _mr
        return _mr.resolve_role("batch", _inst.resolve({}, os.environ), os.environ).name
    except Exception as e:  # noqa: BLE001 - packages/ not importable (unit tests of one module): the generic setting
        import logging
        logging.getLogger("ingest").warning("batch role not resolved (%s): using LLM_MODEL", e)
        return os.getenv("LLM_MODEL", "")


def assert_private_model(model: str) -> None:
    """The privacy policy (SPEC 826.7) for jobs that read the owner's documents: raises ModelNotAllowed (message names the
    fix) when `model` is not local and PRIVATE_DATA_MODELS is not allow_cloud. Called before every document-reading LLM call."""
    from brain_core import instance as _inst, model_roles as _mr
    env = os.environ
    _mr.assert_model_allowed("batch", "private", _inst.resolve({}, env), env, model=model)


LLM_MODEL       = _batch_model()


def require_llm_config() -> None:
    """Raise a RuntimeError that names the missing setting (LLM_BASE_URL / LLM_MODEL) instead of calling a guessed endpoint."""
    missing = [n for n, v in (("LLM_BASE_URL", LLM_BASE_URL), ("LLM_MODEL", LLM_MODEL)) if not v]
    if missing:
        raise RuntimeError("eri-brain-ingest: " + " and ".join(missing) + " not set: put an OpenAI-compatible endpoint and "
                           "a model name it serves in .env (docs/install/manual-install.md)")

VISION_URL      = os.getenv("VISION_URL", LLM_BASE_URL)

OCR_URL         = os.getenv("OCR_URL",               VISION_URL)

OCR_MODEL       = os.getenv("OCR_MODEL",             LLM_MODEL)

LLM_API_KEY     = os.getenv("LLM_API_KEY",           "dummy")

SPEACHES_URL    = os.getenv("SPEACHES_URL",          "http://lc-speaches:8000")

ASR_MODEL       = os.getenv("ASR_MODEL",             "deepdml/faster-whisper-large-v3-turbo-ct2")

PAPERLESS_URL   = os.getenv("PAPERLESS_URL",          "")

PAPERLESS_TOKEN = os.getenv("PAPERLESS_TOKEN",        "")

NC_URL          = os.getenv("NEXTCLOUD_URL",          "")

NC_USER         = os.getenv("NEXTCLOUD_USER",         "")

NC_PASS         = os.getenv("NEXTCLOUD_PASSWORD",     "")

NC_PATH         = os.getenv("NEXTCLOUD_INGEST_PATH",  "/")

AFFINE_TOKEN    = os.getenv("AFFINE_TOKEN",           "")

AFFINE_WS       = os.getenv("AFFINE_WORKSPACE_ID",    "")

AFFINE_MCP_URL  = os.getenv("AFFINE_MCP_URL",         "")

AFFINE_URL      = os.getenv("AFFINE_URL",             "")

HINOTES_URL     = os.getenv("HINOTES_URL",            "")

HINOTES_EMAIL   = os.getenv("HINOTES_EMAIL",          "")

HINOTES_PASSWORD= os.getenv("HINOTES_PASSWORD",       "")

# Fallback owner for the sources: the installation's primary user
# (BRAIN_DEFAULT_USER), or "owner" when unset. Never a hard-coded name in the source.
_DEFAULT_OWNER  = (os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()

HINOTES_OWNER   = (os.getenv("HINOTES_OWNER") or _DEFAULT_OWNER).strip().lower()

SIYUAN_URL      = os.getenv("SIYUAN_URL",             "")

SIYUAN_TOKEN    = os.getenv("SIYUAN_TOKEN",           "")

# Owner of an UNMAPPED SiYuan notebook. The primary user, not the shared scope:
# a notebook nobody mapped is private until an admin maps it to `family` in the
# dashboard (audit 2026-10-11, finding 13 — it used to default to `family`).
SIYUAN_OWNER    = (os.getenv("SIYUAN_OWNER") or os.getenv("INGEST_USER") or _DEFAULT_OWNER).strip().lower()


def siyuan_ingest_on() -> bool:
    """`INGEST_SIYUAN` (default on). `off` once the pages live in the native wiki, whose pages reach the RAG as
    source `wiki` through eri-brain-api: the siyuan job is then skipped entirely (status `retired`) and, above all, never
    runs its stale-document purge. Read at call time. Unset it to roll back."""
    return os.getenv("INGEST_SIYUAN", "on").strip().lower() not in ("off", "0", "false", "no")


MONICA_URL      = os.getenv("MONICA_URL",             "")

MONICA_TOKEN    = os.getenv("MONICA_TOKEN",           "")

MONICA_OWNER    = (os.getenv("MONICA_OWNER") or _DEFAULT_OWNER).strip().lower()

# Time-anchored personal context sources (place / photos / health / calendar).
DAWARICH_URL    = os.getenv("DAWARICH_URL",           "")   # http://192.0.2.10:3750 (plain http)

DAWARICH_TOKEN  = os.getenv("DAWARICH_TOKEN",         "")   # API key from Dawarich UI

DAWARICH_OWNER  = (os.getenv("DAWARICH_OWNER") or _DEFAULT_OWNER).strip().lower()

DAWARICH_DAYS   = int(os.getenv("DAWARICH_DAYS",      "60"))

# Dawarich forces APPLICATION_PROTOCOL=https + Rails host-authorization: we hit
# plain http but must spoof the allowed Host and mark the proxy scheme as https.
DAWARICH_HOST   = os.getenv("DAWARICH_HOST",          "")

IMMICH_URL      = os.getenv("IMMICH_URL",             "")   # http://192.0.2.10:2283

_IMMICH_SELF_NAMES = {n.strip().lower() for n in
                      os.getenv("IMMICH_SELF_NAMES", "").split(",") if n.strip()}

IMMICH_TOKEN    = os.getenv("IMMICH_API_KEY",         "")

IMMICH_OWNER    = (os.getenv("IMMICH_OWNER") or _DEFAULT_OWNER).strip().lower()

IMMICH_DAYS     = int(os.getenv("IMMICH_DAYS",        "45"))

WEARABLES_URL   = os.getenv("WEARABLES_URL",          "")   # http://192.0.2.10:8010

WEARABLES_TOKEN = os.getenv("WEARABLES_TOKEN",        "")   # API key (Authorization: Bearer)

WEARABLES_USER_ID = os.getenv("WEARABLES_USER_ID",   "")   # open-wearables user id

WEARABLES_OWNER = (os.getenv("WEARABLES_OWNER") or _DEFAULT_OWNER).strip().lower()

WEARABLES_DAYS  = int(os.getenv("WEARABLES_DAYS",     "21"))

# Whose calendar the legacy NEXTCLOUD_* credentials are. The primary user, not
# `family` (audit 2026-10-11, finding 9: all the events of the admin account
# were served to every family member). Collections that really are shared are
# listed in CALDAV_FAMILY_CALENDARS (display name or URI segment, comma
# separated, empty by default) and only those are indexed as BRAIN_SHARED_SCOPE.
CALDAV_OWNER    = (os.getenv("CALDAV_OWNER") or os.getenv("INGEST_USER") or _DEFAULT_OWNER).strip().lower()

CALDAV_FAMILY_CALENDARS = parse_list(os.getenv("CALDAV_FAMILY_CALENDARS", ""))

CALDAV_DAYS_BACK= int(os.getenv("CALDAV_DAYS_BACK",   "45"))

# 400, not 90. Recurrences are expanded (see ingest_calendar), so a yearly
# recurrence enters the RAG only if one of its occurrences falls inside the
# window: with 90 days a March birthday would be missing from June to December.
# 366 guarantees at least one occurrence for every FREQ=YEARLY even in leap
# years; the extra 34 days are margin, since the cycle runs once a day and must
# survive a few failed nights in a row.
# Cost measured on a real calendar with about ten collections:
# fwd=90 -> 73 occurrences, fwd=180 -> 111, fwd=366 -> 177, fwd=400 -> 185,
# fwd=730 -> 311. The REPORT call stays at 0.7 s in every case: the cost is the
# number of embedded documents, not the request.
CALDAV_DAYS_FWD = int(os.getenv("CALDAV_DAYS_FORWARD","400"))

DIGEST_DAYS     = int(os.getenv("DIGEST_DAYS",        "60"))

# Daily sources are mutable mainly near the present. Do a rolling window each
# cycle and reconcile full history periodically.
INCREMENTAL_SYNC_DAYS = int(os.getenv("INCREMENTAL_SYNC_DAYS", "7"))

FULL_RESCAN_DAYS = int(os.getenv("FULL_RESCAN_DAYS", "7"))

INGEST_USER     = (os.getenv("INGEST_USER") or _DEFAULT_OWNER).strip().lower()

MARKDOWN_DIR    = os.getenv("MARKDOWN_DIR", "/data/markdown")

RAG_PIPELINE_VERSION = os.getenv("RAG_PIPELINE_VERSION", "v1")

PLACEHOLDERS    = {"changeme", ""}

#: Below how many characters a text is not a document. ONE threshold, in ONE place,
#: because until 2026-09-03 there were three on the same path and they disagreed:
#: `ingest_calendar` accepted from 20, `write_markdown` wrote from 40, `rag_ingest`
#: indexed from 40.
#:
#: The result is not what it looks like. An event between 20 and 39 characters was
#: not "re-embedded every night": it did not enter the RAG **at all**, because
#: `rag_ingest` returned False before queueing it and nobody checks that False.
#: It did end up in `live_ids`, though, so it did not show up as missing either.
#: Every night the same event was recomputed, proposed again and discarded again.
#: Fixing only `write_markdown` would not have closed the loop: `md_exists` would
#: have become true, but `is_known_unchanged` would not, because the document is
#: not in the RAG. The real gatekeeper was `rag_ingest`.
#:
#: On a typical calendar a sizeable share of the occurrences sits between 20 and
#: 39 characters (none below 20), while the minimum length of `source='calendar'`
#: documents in the RAG was 41: they were not wasted duplicates, they were
#: absent. For example "Event: SEMINARIO / Date: 2026-01-10" (33 characters), a
#: birthday or "Alice Ferie" — exactly the questions one asks of a calendar.
#:
#: Why 20 and not 40. Raising the calendar to 40 would have aligned the
#: thresholds by silently throwing those events away, which is the defect, not
#: the cure. An event is a structured record: "Event: Riunione / Date: 2026-01-12"
#: is 32 characters and a complete document. The 40 in `rag_ingest` existed to
#: discard failed text extractions (empty PDFs, mute OCR), but that defence does
#: not go away: siyuan, monica and hinotes already have a LOCAL `< 40` before
#: calling, and nextcloud drops files under 500 bytes. Lowering the shared floor
#: loosens none of those paths.
#:
#: Rule that follows: a connector may be stricter than this, never more
#: permissive. Whoever accepts below this threshold produces documents that vanish.
MIN_DOC_CHARS   = 20

MAX_CHARS       = 60000

# Cap on ONE ingest request. A longer document is neither truncated nor
# discarded: it is split into parts that remain the same document (same doc_id,
# fields part_index/part_total). The value is not arbitrary: eri-rag-api's
# Pydantic model rejects anything above 2M characters with a 422, and
# `_rag_post` times out at 180 s while embedding costs ~38 s per 2M characters —
# 400k leaves a factor of 5 on the first limit and ~20 on the second, and above
# all makes each part a small job that can be retried on its own, instead of a
# single 20 MB block that either goes through whole or is lost whole.
RAG_PART_MAX_CHARS = int(os.getenv("RAG_PART_MAX_CHARS", "400000"))

# Weekly memory distillation never truncates a document: a candidate larger than
# this safety ceiling is deferred/skipped rather than inventing facts from a prefix.
DISTILL_FULL_DOC_MAX_CHARS = int(os.getenv("DISTILL_FULL_DOC_MAX_CHARS", "350000"))

DISTILL_VERSION = os.getenv("DISTILL_VERSION", "v6.1-doc-gate")

# Distillation: model and per-run document cap.
# The model of the distillation is chosen in Settings > Models > Background jobs (SPEC 840), no longer by an
# environment variable. Whole-document fact extraction performs much better on a small MoE (gemma-4-26B-A4B: 3.6s
# against 10.9s per document), but that one sits in an exclusive llama-swap group and UNLOADS the everyday model for
# the whole pass: pick it for this job in a dedicated window, not as the default.
# DISTILL_MAX_DOCS lets you pilot a few documents and inspect the yield before
# letting the whole queue run. 0 = no limit.
DISTILL_MODEL = LLM_MODEL    # the built-in default: the model of this job is set in Settings > Models > Background jobs (SPEC 840)

DISTILL_MAX_DOCS = int(os.getenv("DISTILL_MAX_DOCS", "0"))

# Document classifier that runs BEFORE the extraction (SPEC: memories from documents).
#   on      classify, and only `extract` documents reach the extractor (the others are completed with no fact)
#   shadow  classify and store the verdict, extract exactly as before (to measure on real traffic first)
#   off     no classifier
# `propose` documents are not extracted in this mode until the proposals table exists: they complete with no fact.
DISTILL_CLASSIFY = os.getenv("DISTILL_CLASSIFY", "on").strip().lower()
DISTILL_CLASSIFY_MODEL = os.getenv("DISTILL_CLASSIFY_MODEL", "") or DISTILL_MODEL
# Extraction version. v6 (default) = per-fact subject / speech act / verbatim evidence + the admission gate (admit.py) and the
# memory_proposals table; it needs DISTILL_CLASSIFY=on and migrations 0020 + 0021 applied. v5 = the previous prompt and gate.
DISTILL_EXTRACT = os.getenv("DISTILL_EXTRACT", "v6").strip().lower()
# Documents kept out of the distiller only (they stay in the RAG): comma separated, case-insensitive substrings of the
# document path (Nextcloud). The Nextcloud tag `nodistill` does the same from the client (INGEST_NODISTILL_TAGS).
DISTILL_EXCLUDE_PATHS = tuple(p.strip().lower() for p in os.getenv("DISTILL_EXCLUDE_PATHS", "").split(",") if p.strip())
# extra first names/aliases of the folder owner, comma separated (the user id is always included)
DISTILL_OWNER_ALIASES = os.getenv("DISTILL_OWNER_ALIASES", "")

# ── Owner routing: which user a document belongs to ────────────────────────
# Nextcloud: by top-level folder. Paperless: by tag name. AFFiNE: by workspace.
# Unmatched documents default to INGEST_USER (the primary user).
NC_USER_RULES       = os.getenv("NC_USER_RULES", "family=Family,Famiglia,Shared")   # e.g. "alice=Alice;family=Family"

PAPERLESS_TAG_USERS = os.getenv("PAPERLESS_TAG_USERS", "family=family,famiglia")   # e.g. "alice=alice;family=family"

# Format: user=value1,value2 — the same as the two lines above and as
# .env.example, because all three go through `_parse_rules`. The example that
# used to be here was inverted (`workspace=user`): anyone copying it would have
# got a map that never matches, and every AFFiNE document would have silently
# ended up with the default user. See test_ingest.py,
# `test_le_tre_regole_hanno_lo_stesso_formato`.
AFFINE_WS_OWNERS    = os.getenv("AFFINE_WS_OWNERS", "")   # e.g. "alice=<workspace-id>;family=<workspace-id>"

SHARED_SCOPE = os.getenv("BRAIN_SHARED_SCOPE", "family")

# TLS towards Paperless / Nextcloud / HiNotes (code review 2026-10-23): verified
# by default. INGEST_TLS_VERIFY=0 turns it off (a self-signed certificate on a
# trusted LAN); a file path uses that CA bundle instead of the system one.
def _tls_verify(raw: str):
    v = (raw or "").strip()
    if v.lower() in ("0", "false", "no", "off"):
        return False
    if v.lower() in ("", "1", "true", "yes", "on"):
        return True
    return v

TLS_VERIFY = _tls_verify(os.getenv("INGEST_TLS_VERIFY", ""))
