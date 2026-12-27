#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Entry point of the ingest service (``python ingest.py``).

The implementation lives in the ``ingest_core`` package, one module per
responsibility (configuration, text helpers, Markdown mirror, state, RAG
client, distillation, extractors, one module per source, the nightly cycle and
the scheduler). This file only re-exports their names, so that code which does
``import ingest`` (the backfill scripts, the tests) keeps working, and starts
the scheduler when run as a script.
"""
# ruff: noqa: F401
import asyncio

from ingest_core import config

from ingest_core.config import (
    AFFINE_MCP_URL, AFFINE_WS_OWNERS, ASR_MODEL, CALDAV_DAYS_BACK, CALDAV_DAYS_FWD,
    CALDAV_FAMILY_CALENDARS, CALDAV_OWNER, DAWARICH_DAYS, DAWARICH_HOST, DAWARICH_OWNER,
    DAWARICH_TOKEN, DAWARICH_URL, DIGEST_DAYS, DISTILL_FULL_DOC_MAX_CHARS, DISTILL_MAX_DOCS,
    DISTILL_MODEL, DISTILL_VERSION, FULL_RESCAN_DAYS, HC_PING_URL, HINOTES_EMAIL, HINOTES_OWNER,
    HINOTES_PASSWORD, HINOTES_URL, IMMICH_DAYS, IMMICH_OWNER, IMMICH_TOKEN, IMMICH_URL,
    INCREMENTAL_SYNC_DAYS, INGEST_USER, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, MARKDOWN_DIR,
    MAX_CHARS, ERI_BRAIN_API_URL, MIN_DOC_CHARS, MONICA_OWNER, MONICA_TOKEN, MONICA_URL, NC_USER_RULES,
    OCR_METADATA, OCR_MODEL, OCR_PROXY_URL, OCR_URL, PAPERLESS_PDF_MAX_BYTES, PAPERLESS_TAG_USERS,
    PDF_PAGES, PDF_PAGE_NUMBERS, PLACEHOLDERS, RAG_API, RAG_PART_MAX_CHARS, RAG_PIPELINE_VERSION,
    SHARED_SCOPE, SIYUAN_OWNER, SPEACHES_URL, TLS_VERIFY, VISION_URL, WEARABLES_DAYS,
    WEARABLES_OWNER, WEARABLES_TOKEN, WEARABLES_URL, WEARABLES_USER_ID, _DEFAULT_OWNER,
    _IMMICH_SELF_NAMES, _REST_H, _tls_verify,
)
from ingest_core.text import (
    _JSONB_HOSTILE_RE, _doc_date, _http_date_to_iso, _iso_day, _md5, _siyuan_date, is_configured,
    scrub_json, scrub_text,
)
from ingest_core.files import (
    AUDIO_EXTS, DATA_EXTS, EXCLUDED_PATHS, EXCLUDED_TAGS, IMAGE_OCR_PROMPT, MAX_DATA_MB,
    MAX_DOC_MB, MEDIA_EXTS, MEDIA_MAX_SECONDS, MEDIA_TRANSCRIBE_TIMEOUT, PDF_CHARS_PER_PAGE,
    PDF_VISION_MAX_PAGES, PDF_VISION_PROMPT, SUPPORTED_EXTS, VIDEO_EXTS, VIDEO_FRAME_COUNT,
    VIDEO_FRAME_INTERVAL_SECONDS, VIDEO_FRAME_PROMPT, _file_ext, _guess_mime, _has_excluded_tag,
    _is_excluded_path, _is_media, _is_supported, _is_too_big, _legacy_md_paths, _max_bytes_for,
    _safe_name, _skipped_big, _tagged_out, delete_markdown, md_exists, md_find_path, md_path,
    write_markdown,
)
from ingest_core.state import (
    HEARTBEAT_FILE, STATE_FILE, load_state, mark_full_scan, rolling_sync_window, save_state,
    stale_in_window,
)
from ingest_core.scopes import (
    AFFINE_OWNERS, CONN_CACHE_TTL, NC_RULES, NC_SHARED_ACCOUNTS, PAPERLESS_ROUTING_VERSION,
    PAPERLESS_RULES, PAPERLESS_UNMATCHED, PAPERLESS_UNOWNED_USER, PAPERLESS_USER_MAP,
    _ALL_USERS_FALLBACK, _ENV_OWNER, _conn_cache, _env_config, _env_owner, _fetch_connections,
    _parse_rules, _pl_unmatched, _users_cache, all_users, cfg_int, connections, paperless_route,
    refresh_shared_config, shared_config, user_for_affine, user_for_nc, user_for_paperless,
)
from ingest_core.autotag import (
    AUTOTAG_API_KEY, AUTOTAG_BASE_URL, AUTOTAG_CATEGORIES, AUTOTAG_ENABLED, AUTOTAG_MODEL,
    AUTOTAG_PROMPT, auto_tag,
)
from ingest_core.rag import (
    _degraded_sources, _enqueue_failure_summary, _enqueue_failures, _enqueue_rag_part, _rag_post,
    evict_if_owner_changed, is_known_unchanged, purge_distilled, queue_worker, rag_delete,
    rag_delete_known_owners, rag_fetch_known, rag_ingest, split_for_ingest, split_spans,
)
from ingest_core.distill import (
    DISTILL_PROMPT, DISTILL_WEEKLY_PROMPT, UMBRELLA_KEY, _distill_fact_key, _parse_facts,
    distill_to_memory, enqueue_weekly_distill, run_weekly_distill,
)
from ingest_core.extract_docs import (
    _extract_docx, _extract_eml, _extract_epub, _extract_html, _extract_image_ocr, _extract_ipynb,
    _extract_libreoffice, _extract_msg, _extract_pptx, _extract_rtf, _extract_xls, _extract_xlsx,
    _extract_xml, extract_pdf,
)
from ingest_core.media import (
    _describe_video_frames, _media_to_wav, _probe_media_duration, _run_ffmpeg,
    _sample_video_frames, _transcribe_audio_path, extract_media_file,
)
from ingest_core.extract import (
    _download_to_temp, _extract_members, _extract_tar, _extract_text_raw, _extract_zip,
    extract_text,
)
from ingest_core.sources.notes import (
    NOTES_MIN_CHARS, _ingest_notes_one, _siyuan_api, ingest_notes, ingest_siyuan,
    siyuan_notebook_routes,
)
from ingest_core.sources.monica import (
    _ingest_monica_one, ingest_monica,
)
from ingest_core.sources.pim import (
    _ingest_pim_one, ingest_pim,
)
from ingest_core.sources.paperless import (
    _paperless_names, _paperless_token_username, _paperless_usernames, ingest_paperless,
    paperless_pages,
)
from ingest_core.sources.nextcloud import (
    PropfindError, _ingest_nextcloud_one, _same_origin, ingest_nextcloud, propfind_entries,
)
from ingest_core.sources.affine import (
    _affine_mcp_url, affine_list_workspaces, affine_mcp_call, ingest_affine,
)
from ingest_core.sources.feeds import (
    _fmt_dur, _ingest_dawarich_one, _ingest_hinotes_one, _ingest_wearables_one, ingest_dawarich,
    ingest_hinotes, ingest_wearables,
)
from ingest_core.sources.immich import (
    _ingest_immich_one, _link_photos_to_monica_one, ingest_immich, link_photos_to_monica,
)
from ingest_core.sources.calendar import (
    _ingest_calendar_one, _parse_ics_events, caldav_connections, caldav_creds, caldav_home,
    ingest_calendar,
)
from ingest_core.sources.digest import (
    ingest_daily_digest,
)
from ingest_core.cycle import (
    _hc_ping, _run_source, run_all,
)
from ingest_core.scheduler import (
    CATCHUP_DELAY_SECONDS, INGEST_HOUR_DEFAULT, LIVENESS_EVERY_SECONDS, LIVENESS_FILE,
    NIGHTLY_STALE_SECONDS, _avvisa_se_notturno_vecchio, _battito, _naive, _ora_ingest,
    _riallinea_orario, _serve_recupero, _ultima_occorrenza, _ultimo_avviso_notturno, _ultimo_ciclo,
    _ultimo_successo, liveness_loop, main,
)


# The credentials that ``refresh_shared_config`` re-reads every cycle live in
# ``ingest_core.config``; read them from there so that a copy taken at import
# time never goes stale.
_REFRESHED = frozenset({"NC_URL", "NC_USER", "NC_PASS", "NC_PATH", "PAPERLESS_URL", "PAPERLESS_TOKEN",
                        "SIYUAN_URL", "SIYUAN_TOKEN", "AFFINE_URL", "AFFINE_TOKEN", "AFFINE_WS"})


def __getattr__(name):
    if name in _REFRESHED:
        return getattr(config, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    config.require_llm_config()
    asyncio.run(main())
