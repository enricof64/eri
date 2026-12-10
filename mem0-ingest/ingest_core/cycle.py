# SPDX-License-Identifier: AGPL-3.0-only
"""One ingest cycle: runs every source in order, records its status and pings Healthchecks."""

import logging
from datetime import datetime

import httpx

from ingest_core import config as _cfg
from ingest_core.config import HC_PING_URL
from ingest_core.rag import _degraded_sources, _enqueue_failure_summary, _enqueue_failures, _rag_post
from ingest_core.erased import fetch_erased, sweep_erased
from ingest_core.scopes import refresh_shared_config
from ingest_core.sources.affine import ingest_affine
from ingest_core.sources.calendar import ingest_calendar
from ingest_core.sources.digest import ingest_daily_digest
from ingest_core.sources.feeds import ingest_dawarich, ingest_hinotes, ingest_wearables
from ingest_core.sources.gdrive import ingest_gdrive
from ingest_core.sources.local_folder import ingest_local_folder
from ingest_core.sources.immich import ingest_immich, link_photos_to_monica
from ingest_core.sources.monica import ingest_monica
from ingest_core.sources.nextcloud import ingest_nextcloud
from ingest_core.sources.notes import ingest_notes, ingest_siyuan
from ingest_core.sources.paperless import ingest_paperless
from ingest_core.state import HEARTBEAT_FILE, load_state, save_state

log = logging.getLogger("ingest")

async def _hc_ping(suffix: str = ""):
    """Best-effort Healthchecks ping (no-op if HC_PING_URL unset). Never raises."""
    if not HC_PING_URL:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.get(f"{HC_PING_URL}{suffix}")
    except Exception:
        pass

async def _run_source(name: str, func) -> bool:
    """Isolate source failures and persist a per-source operational status.

    Non basta piu' distinguere `complete` da `failed`: un connettore puo'
    terminare senza sollevare nulla e aver comunque lasciato indietro dei
    documenti, perche' `rag_ingest` inghiotte il proprio fallimento e ritorna
    False — che per il chiamante e' indistinguibile da "niente di nuovo". E' cosi'
    che dieci PDF hanno potuto non entrare mai in coda mentre lo stato diceva
    `complete` con `last_error` vuoto. Un terzo stato, `degraded`, porta il
    conteggio e i doc_id fin dentro `ingest_source_status`, cioe' dentro la
    dashboard (:8769) e `/v1/today`, che leggono `status` e `last_error` cosi'
    come sono.
    """
    started = datetime.now().isoformat()
    _enqueue_failures.clear()
    if name == "siyuan" and not _cfg.siyuan_ingest_on():
        # Retired on purpose (INGEST_SIYUAN=off): not a failure, and the job body never runs.
        state = load_state()
        details = {"last_started_at": started, "last_completed_at": started, "last_error": "", "not_queued": 0}
        state.setdefault("_source_health", {})[name] = {"status": "retired", **details}
        save_state(state)
        try:
            await _rag_post(f"/v1/ingest-status/{name}", params={"status": "retired"}, json=details)
        except Exception as e:
            log.warning(f"{name}: status publish failed: {e}")
        return True
    try:
        await func()
    except Exception as e:
        not_queued = _enqueue_failure_summary()
        state = load_state()
        state.setdefault("_source_health", {})[name] = {
            "status": "failed", "last_started_at": started,
            "last_error_at": datetime.now().isoformat(),
            "last_error": (f"{e} | {not_queued}" if not_queued else str(e))[:500],
            "not_queued": len(_enqueue_failures),
        }
        save_state(state)
        try:
            await _rag_post(f"/v1/ingest-status/{name}", params={"status": "failed"}, json=state["_source_health"][name])
        except Exception:
            pass
        log.exception(f"{name}: failure not handled internally")
        return False
    not_queued = _enqueue_failure_summary()
    state = load_state()
    details = {"last_started_at": started, "last_completed_at": datetime.now().isoformat(),
               # `last_error` describes ALWAYS and ONLY this run. Until
               # 2026-09-01 there was a fallback `or previous.get("last_error")` that
               # did the opposite of the comment next to it: on every clean
               # run the old error was rewritten as-is, so it survived
               # forever. Observed result: "18 documents not queued" shown
               # for weeks next to `not_queued: 0` and `status: complete`,
               # with the 18 documents actually already indexed. A REAL
               # exclusion would have been indistinguishable from that
               # fossil. If history is needed, it lives in `last_error_at`
               # of the failure branch, not here.
               "last_error": not_queued,
               "not_queued": len(_enqueue_failures)}
    status = "degraded" if _enqueue_failures else "complete"
    state.setdefault("_source_health", {})[name] = {"status": status, **details}
    save_state(state)
    if _enqueue_failures:
        _degraded_sources.append(f"{name} ({len(_enqueue_failures)} doc)")
        log.error(f"{name}: sorgente DEGRADED — {not_queued}")
    try:
        await _rag_post(f"/v1/ingest-status/{name}", params={"status": status}, json=details)
    except Exception as e:
        log.warning(f"{name}: status publish failed: {e}")
    return True

async def run_all():
    log.info(f"=== Ingest avviato {datetime.now().isoformat()} ===")
    refresh_shared_config()
    sweep_erased(fetch_erased())     # people erased since the last cycle: their Markdown mirror goes (audit P-1)
    await _hc_ping("/start")
    jobs = [
        ("paperless", ingest_paperless), ("affine", ingest_affine),
        ("nextcloud", ingest_nextcloud), ("hinotes", ingest_hinotes),
        ("siyuan", ingest_siyuan), ("notes", ingest_notes), ("monica", ingest_monica),
        ("dawarich", ingest_dawarich), ("immich", ingest_immich),
        ("monica-photo-link", link_photos_to_monica), ("wearables", ingest_wearables),
        ("calendar", ingest_calendar), ("local_folder", ingest_local_folder), ("gdrive", ingest_gdrive),
        ("digest", ingest_daily_digest),
    ]
    _degraded_sources.clear()
    failed = [name for name, func in jobs if not await _run_source(name, func)]
    now = datetime.now()
    state = load_state()
    meta = state.setdefault("_meta", {})
    meta["last_completed_at"] = now.isoformat()
    # Degradation does not fail the cycle (the other sources did their work), but
    # it must stay on record: without this line a cycle with lost documents is
    # indistinguishable from a perfect one, both in the state and in the logs.
    if _degraded_sources:
        meta["last_degraded_sources"] = list(_degraded_sources)
        meta["last_degraded_at"] = now.isoformat()
        log.error("=== Ingest: documenti NON accodati in " + ", ".join(_degraded_sources) +
                  " — sorgenti marcate degraded in ingest_source_status ===")
    else:
        meta.pop("last_degraded_sources", None)
        meta.pop("last_degraded_at", None)
    if failed:
        meta["last_failed_sources"] = failed
        save_state(state)
        await _hc_ping("/fail")
        log.error("=== Ingest completato con sorgenti fallite: " + ", ".join(failed) + " ===")
        return
    # Heartbeat only represents a cycle whose source calls all completed.
    with open(HEARTBEAT_FILE, "w") as hb:
        hb.write(now.isoformat())
    meta["last_success_at"] = now.isoformat()
    meta.pop("last_failed_sources", None)
    save_state(state)
    await _hc_ping()
    log.info("=== Ingest completato ===")
