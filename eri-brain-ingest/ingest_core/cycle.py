# SPDX-License-Identifier: MPL-2.0
"""One ingest cycle: runs every source in order, records its status and pings Healthchecks."""

import importlib
import logging
from datetime import datetime

import httpx
from brain_core.connectors import registry as connector_registry

from ingest_core import autotag, autotag_queue, enrich
from ingest_core import config as _cfg
from ingest_core import outcome
from ingest_core import parity
from ingest_core import switch
from ingest_core.config import HC_PING_URL
from ingest_core.rag import _degraded_sources, _enqueue_failure_summary, _enqueue_failures, _rag_post
from ingest_core.erased import fetch_erased, fetch_forgotten_docs, sweep_erased, sweep_forgotten_docs
from ingest_core.scopes import refresh_shared_config
from ingest_core.sources.affine import ingest_affine
from ingest_core.sources.calendar import ingest_calendar
from ingest_core.sources.digest import ingest_daily_digest
from ingest_core.sources.feeds import ingest_dawarich, ingest_hinotes, ingest_wearables
from ingest_core.sources.gdrive import ingest_gdrive
from ingest_core.sources.local_folder import ingest_local_folder
from ingest_core.sources.webdav import ingest_webdav
from ingest_core.sources.immich import ingest_immich, link_photos_to_monica
from ingest_core.sources.monica import ingest_monica
from ingest_core.sources.nextcloud import ingest_nextcloud
from ingest_core.sources.notes import ingest_notes, ingest_siyuan
from ingest_core.sources.paperless import ingest_paperless
from ingest_core.sources.pim import ingest_pim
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
    outcome.clear()
    if parity.is_external(name):
        # Run by another engine (INGEST_EXTERNAL_SOURCES): one writer per source, so nothing here touches it.
        details = {"last_started_at": started, "last_completed_at": started, "last_error": "", "not_queued": 0}
        state = load_state()
        state.setdefault("_source_health", {})[name] = {"status": "delegated", **details}
        save_state(state)
        try:
            await _rag_post(f"/v1/ingest-status/{name}", params={"status": "delegated"}, json=details)
        except Exception as e:
            log.warning(f"{name}: status publish failed: {e}")
        return True
    if switch.is_off(name):
        # Switched off on purpose (INGEST_SOURCES_OFF, or INGEST_SIYUAN=off): not a failure, and the job body never runs.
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
            "not_queued": len(_enqueue_failures), **outcome.details(),
        }
        save_state(state)
        try:
            await _rag_post(f"/v1/ingest-status/{name}", params={"status": "failed"}, json=state["_source_health"][name])
        except Exception:
            pass
        log.exception(f"{name}: failure not handled internally")
        return False
    not_queued = _enqueue_failure_summary()
    status = outcome.status(bool(_enqueue_failures))
    # The errors the source caught itself (outcome.failed) come first: they say why NOTHING may have happened.
    reasons = " | ".join(x for x in (outcome.summary(), not_queued) if x)[:500]
    if status == "failed":
        state = load_state()
        state.setdefault("_source_health", {})[name] = {
            "status": "failed", "last_started_at": started, "last_error_at": datetime.now().isoformat(),
            "last_error": reasons, "not_queued": len(_enqueue_failures), **outcome.details()}
        save_state(state)
        log.error(f"{name}: sorgente FAILED — {reasons}")
        try:
            await _rag_post(f"/v1/ingest-status/{name}", params={"status": "failed"}, json=state["_source_health"][name])
        except Exception as e:
            log.warning(f"{name}: status publish failed: {e}")
        return False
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
               "last_error": reasons,
               "not_queued": len(_enqueue_failures), **outcome.details()}
    state.setdefault("_source_health", {})[name] = {"status": status, **details}
    save_state(state)
    if status == "degraded":
        _degraded_sources.append(f"{name} ({len(_enqueue_failures)} doc)" if _enqueue_failures else name)
        log.error(f"{name}: sorgente DEGRADED — {reasons}")
    try:
        await _rag_post(f"/v1/ingest-status/{name}", params={"status": status}, json=details)
    except Exception as e:
        log.warning(f"{name}: status publish failed: {e}")
    return True

# Sources that have no connector card, with their place in the cycle. Everything else is declared by the
# connectors (`Connector.ingest_sources`, read through the registry): gdrive is a plugin, digest is derived.
_SOURCES_WITHOUT_CONNECTOR = (("gdrive", 140, "ingest_gdrive"), ("pim", 75, "ingest_pim"), ("digest", 10**9, "ingest_daily_digest"))
_BUILTIN_MODULE_PREFIX = "ingest_core.sources."


def _resolve(source_id: str, target: str):
    """The coroutine function of a declared source.

    A built-in one (module under `ingest_core.sources`) is read from THIS module's own names, exactly as
    the literal list used to: the functions imported above are the ones the tests stub. Any other
    `module:function` (an add-on's source) is imported on the spot; if that fails the source becomes a job
    that raises, so the cycle records it as failed instead of dying."""
    module, _, func = target.partition(":")
    if module.startswith(_BUILTIN_MODULE_PREFIX) and func in globals():
        return globals()[func]
    try:
        return getattr(importlib.import_module(module), func)
    except Exception as e:  # noqa: BLE001 - one broken add-on never stops the other sources
        err = f"source {source_id}: cannot load {target}: {type(e).__name__}: {e}"

        async def _broken():
            raise RuntimeError(err)
        return _broken


def _jobs() -> list:
    """`[(source_id, coroutine function), ...]` in cycle order: connectors' declared sources by `order`,
    plus the two that have no connector."""
    entries = [(order, sid, target) for sid, target, order, _key in connector_registry.ingest_sources()]
    entries += [(order, sid, f"{_BUILTIN_MODULE_PREFIX}-:{fn}") for sid, order, fn in _SOURCES_WITHOUT_CONNECTOR]
    entries.sort(key=lambda e: (e[0], e[1]))
    return [(sid, _resolve(sid, target)) for _order, sid, target in entries]


async def run_all():
    """One cycle, then the tagging pass for the documents that got no tags on the way in."""
    try:
        await _run_cycle()
    finally:
        await _tag_pending()


async def _tag_pending():
    """After the cycle and its heartbeat, so a slow model never delays indexing or the cycle's own status:
    the tags of new documents arrive a little later, written on the chunks already indexed. By default in the
    one-shot eri-brain-enrich process (`ingest_core.enrich`), so the LLM pass leaves nothing in this heap."""
    try:
        if enrich.mode() == "inline":
            await autotag_queue.drain()
        elif autotag_queue.load_pending():
            await enrich.launch("tags")
    except Exception as e:  # noqa: BLE001 - tags are a bonus: never fail the cycle for them
        log.warning(f"autotag queue: pass failed ({type(e).__name__} {e})".rstrip())
    finally:
        release_memory()


def release_memory():
    """Give the freed heap of the cycle back to the system (glibc keeps it otherwise, and it ends up in swap)."""
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:  # noqa: BLE001 - not glibc (musl, macOS): nothing to trim
        pass


async def _run_cycle():
    log.info(f"=== Ingest avviato {datetime.now().isoformat()} ===")
    autotag.SYNC_BREAKER.reset()
    parity.start_cycle()
    parity.save_input("state", load_state())
    refresh_shared_config()
    sweep_forgotten_docs(fetch_forgotten_docs())   # contacts forgotten one by one: their Markdown copy goes
    sweep_erased(fetch_erased())     # people erased since the last cycle: their Markdown mirror goes (audit P-1)
    await _hc_ping("/start")
    jobs = _jobs()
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
