# SPDX-License-Identifier: MPL-2.0
"""Liveness, catch-up of a missed nightly run, and the scheduler entry point (`main`)."""

import asyncio
import logging
import os
from datetime import datetime, timedelta

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from ingest_core.config import _REST_H, ERI_BRAIN_API_URL
from ingest_core import enrich
from ingest_core.cycle import run_all
from ingest_core.distill import run_weekly_distill
from ingest_core.rag import queue_worker
from ingest_core.state import HEARTBEAT_FILE, load_state

log = logging.getLogger("ingest")

INGEST_HOUR_DEFAULT = "1"

# ── Liveness and catch-up of a missed cycle ────────────────────────────────
# The scenario: the container is recreated by a deploy at 01:04, four
# minutes after the 01:00 cycle. `misfire_grace_time` only applies inside a
# running scheduler: in a new process the 01:00 job never existed, so the
# cycle was skipped and the next one was scheduled 24h later. The healthcheck
# of the time (nightly-cycle heartbeat < 26h) kept the container `unhealthy`
# all day while the queue worker was working perfectly, and that `unhealthy`
# made the deploy of another service fail. Two fixes, two separate signals:
#
#   * LIVENESS: the live process touches LIVENESS_FILE every minute, but only
#     if the scheduler is running and the queue worker has not terminated.
#     This is what the Dockerfile HEALTHCHECK reads. It lives in /tmp on
#     purpose: it is the state of THIS container; a file left over from the
#     previous one would lie.
#   * NIGHTLY CYCLE: the heartbeat on /data/markdown stays, plus the
#     Healthchecks ping (HC_PING_URL, /start and /fail), which is the real
#     alarm. If the last successful cycle is older than NIGHTLY_STALE_SECONDS,
#     a WARNING is logged every hour. And at startup, if the last occurrence
#     of the scheduled hour has passed without a cycle, the cycle starts
#     CATCHUP_DELAY_SECONDS after startup (not immediately: the deploy smoke
#     tests must not compete with the ingest for the LLM), on the SAME
#     "ingest" job, hence with the same max_instances=1 guard.
LIVENESS_FILE = os.getenv("INGEST_LIVENESS_FILE", "/tmp/ingest-alive")

LIVENESS_EVERY_SECONDS = 60

# Same as the previous healthcheck threshold: 24h period + 2h margin.
NIGHTLY_STALE_SECONDS = 26 * 3600

CATCHUP_DELAY_SECONDS = int(os.getenv("INGEST_CATCHUP_DELAY_SECONDS", "300"))

_ultimo_avviso_notturno: list = [None]

def _naive(dt: datetime) -> datetime:
    """Local time without timezone: this is what run_all writes (`datetime.now()`)."""
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt

def _ultimo_successo():
    """The last SUCCESSFUL cycle: the heartbeat, or `_meta.last_success_at`."""
    candidati = []
    try:
        candidati.append(datetime.fromtimestamp(os.path.getmtime(HEARTBEAT_FILE)))
    except OSError:
        pass
    try:
        candidati.append(_naive(datetime.fromisoformat(load_state()["_meta"]["last_success_at"])))
    except Exception:
        pass
    return max(candidati, default=None)

def _ultimo_ciclo():
    """The last cycle that FINISHED, successful or not.

    To decide on catch-up, the attempt counts, not the success: a cycle with
    a broken source has already run (and has already sent /fail to Healthchecks);
    repeating it on every deploy of the day would cost a full ingest, with the
    LLM contended, only to get the same error again.
    """
    candidati = []
    ok = _ultimo_successo()
    if ok:
        candidati.append(ok)
    try:
        candidati.append(_naive(datetime.fromisoformat(load_state()["_meta"]["last_completed_at"])))
    except Exception:
        pass
    return max(candidati, default=None)

def _ultima_occorrenza(ora: str, adesso: datetime):
    """The last time, <= now, that the cron `hour=ora, minute=0` fired.

    `ora` is the one from the settings ("1", "1,13"). Any expression other than
    a list of hours returns None: the caller falls back to 24h.
    """
    try:
        ore = {int(h) for h in str(ora).split(",")}
    except ValueError:
        return None
    if not ore or any(h < 0 or h > 23 for h in ore):
        return None
    oggi = adesso.replace(minute=0, second=0, microsecond=0)
    candidati = [oggi.replace(hour=h) - timedelta(days=d) for d in (0, 1) for h in ore]
    return max(c for c in candidati if c <= adesso)

def _serve_recupero(ora: str, adesso: datetime) -> bool:
    """Was the cycle of the last occurrence of the scheduled hour skipped?

    "Last cycle older than 24h" is not enough: if the previous cycle
    finished at 01:18 the day before and the restart is at
    01:04, i.e. 23h46m later — under 24h, yet the 01:00 cycle
    was skipped. We compare against the occurrence, not against an interval.
    """
    ultimo = _ultimo_ciclo()
    if ultimo is None:
        return True  # fresh install: no cycle has ever finished
    occorrenza = _ultima_occorrenza(ora, adesso)
    if occorrenza is None:
        return adesso - ultimo > timedelta(hours=24)
    return ultimo < occorrenza

def _avvisa_se_notturno_vecchio(adesso: datetime) -> bool:
    """WARNING (at most one per hour) if the last successful cycle is too
    old. The container stays healthy: it is alive, it is the cycle that is missing."""
    ok = _ultimo_successo()
    if ok is not None and (adesso - ok).total_seconds() < NIGHTLY_STALE_SECONDS:
        return False
    prima = _ultimo_avviso_notturno[0]
    if prima is not None and adesso - prima < timedelta(hours=1):
        return False
    _ultimo_avviso_notturno[0] = adesso
    quando = ok.isoformat(timespec="minutes") if ok else "mai"
    log.warning(f"Ingest: nessun ciclo notturno riuscito da oltre "
                f"{NIGHTLY_STALE_SECONDS // 3600}h (ultimo: {quando}). Il servizio e' vivo; "
                f"guarda i log del ciclo e il ping di Healthchecks.")
    return True

def _battito(scheduler, worker) -> bool:
    """One liveness round: touch LIVENESS_FILE only if there is really life."""
    if not getattr(scheduler, "running", False) or worker.done():
        log.error("Liveness: scheduler fermo o worker della coda terminato; "
                  f"{LIVENESS_FILE} non viene piu' aggiornato (il container diventera' unhealthy)")
        return False
    try:
        with open(LIVENESS_FILE, "a"):
            pass
        os.utime(LIVENESS_FILE, None)
    except OSError as e:
        log.warning(f"Liveness: {LIVENESS_FILE} non scrivibile: {e}")
        return False
    return True

async def liveness_loop(scheduler, worker):
    while True:
        _battito(scheduler, worker)
        _avvisa_se_notturno_vecchio(datetime.now())
        await asyncio.sleep(LIVENESS_EVERY_SECONDS)

def _ora_ingest() -> str:
    """The ingest hour: first the setting, then the environment, then the default.

    This order is deliberate. The setting wins because it is the only one the
    user can change on their own; INGEST_HOUR stays below as a fallback for the
    case where eri-brain-api does not answer — an unreachable API must not
    prevent the scheduler from starting, otherwise a Brain failure takes
    indexing down with it.
    """
    try:
        r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/internal/settings/ingest",
                      headers=_REST_H, timeout=10)
        if r.status_code == 200:
            ore = str((r.json() or {}).get("hour") or "").strip()
            if ore:
                return ore
    except Exception as e:
        log.info(f"Ingest: orario dall'API non leggibile ({e}), uso il ripiego")
    return (os.environ.get("INGEST_HOUR") or INGEST_HOUR_DEFAULT).strip()

def _riallinea_orario(scheduler) -> None:
    """Reschedule the cycle if the hour has changed in the settings."""
    job = scheduler.get_job("ingest")
    if job is None:
        return
    voluta = _ora_ingest()
    # `str()` of an APScheduler cron field returns the expression as it was
    # written ("1", "1,13"): verified, not inferred. It is therefore
    # directly comparable with the value from the settings.
    campi = getattr(job.trigger, "fields", []) or []
    attuale = next((str(f) for f in campi if f.name == "hour"), "")
    if voluta and voluta != attuale:
        scheduler.reschedule_job("ingest", trigger="cron", hour=voluta, minute=0)
        log.info(f"Ingest: orario cambiato da {attuale} a {voluta}, riprogrammato")

async def _weekly_distill():
    if enrich.mode() == "inline":
        await run_weekly_distill()
    else:
        await enrich.launch("distill")


async def _memory_queue_drain():
    """Ask eri-brain-api to retry the memory extractions parked after a model failure (MEMORY_EXTRACT=ours). The LLM work
    happens in eri-brain-api, not here; the endpoint answers `skipped` while the switch is off."""
    import httpx
    from ingest_core.config import ERI_BRAIN_API_URL, _REST_H
    try:
        async with httpx.AsyncClient(timeout=200, headers=_REST_H) as c:
            r = await c.post(f"{ERI_BRAIN_API_URL}/v1/internal/memory-extract-queue/drain")
        if r.status_code != 200:
            # a 401 here means BRAIN_REST_TOKEN is not a service credential: parked messages would then expire unseen
            log.warning(f"memory extract queue drain: HTTP {r.status_code}")
        elif r.json().get("done") or r.json().get("failed") or r.json().get("purged"):
            log.info(f"memory extract queue: {r.json()}")
    except Exception as e:  # noqa: BLE001 - the next tick tries again
        log.warning(f"memory extract queue drain failed ({type(e).__name__})")


async def main():
    # 2026-09-02 — FROM "every 6h" TO "every night at 01:00", and it is not cosmetic.
    #
    # With `interval, hours=6` anchored to last_success_at the hour DRIFTS: each
    # cycle starts 6h after the END of the previous one, so the window slides
    # forward from run to run and sooner or later lands in real usage hours.
    #
    # The measured cost: while the ingest is grinding, the driver's generation
    # drops from 58.1 to 24.3 tok/s — 42%. It is not a fault, it is contention:
    # llama-swap runs with `--parallel 2` and the two generations share the
    # GPU memory bandwidth. Prefill is unaffected instead (893 vs
    # 949 tok/s) because it is a matmul that saturates the GPU anyway.
    # In practice: an ERI turn that would cost 10s was costing 25.
    #
    # A fixed nightly cron removes the drift at the root. `hour=1` and not an
    # interval: overlap must be excluded by construction, not reduced.
    # INGEST_HOUR stays configurable so the image does not have to be rebuilt
    # just to move the hour — which was exactly why this change
    # required a full build round.
    ora_ingest = _ora_ingest()
    scheduler = AsyncIOScheduler()
    # Catch-up of the skipped cycle (see LIVENESS_FILE above): same job, only
    # the FIRST run is brought forward; after that, APScheduler resumes from the cron.
    recupero = {}
    adesso = datetime.now()
    if _serve_recupero(ora_ingest, adesso):
        recupero["next_run_time"] = adesso + timedelta(seconds=CATCHUP_DELAY_SECONDS)
        ultimo = _ultimo_ciclo()
        log.warning(f"Ingest: il ciclo delle {ora_ingest}:00 e' stato saltato (ultimo ciclo finito: "
                    f"{ultimo.isoformat(timespec='minutes') if ultimo else 'mai'}); "
                    f"recupero tra {CATCHUP_DELAY_SECONDS}s")
    scheduler.add_job(run_all, "cron", hour=ora_ingest, minute=0, id="ingest",
                      max_instances=1, coalesce=True,
                      misfire_grace_time=3600, **recupero)
    # Re-reads the setting and reschedules without restarting the container: without
    # this, changing the hour from the dashboard would have no effect until the
    # next redeploy — i.e. the interface would say one thing and the service would
    # do another, silently. Ten minutes are enough: it is a schedule, not an
    # emergency switch.
    scheduler.add_job(_riallinea_orario, "interval", minutes=10,
                      id="ingest-riallinea", args=[scheduler],
                      max_instances=1, coalesce=True)
    # The weekly distillation runs in the one-shot eri-brain-enrich process (INGEST_ENRICH_MODE, default
    # `subprocess`): `inline` keeps it in this process, `external` leaves it to a host cron.
    scheduler.add_job(_weekly_distill, "cron", day_of_week="sun", hour=3, minute=30,
                      id="weekly-distill", max_instances=1, coalesce=True)
    drain_min = int(os.getenv("MEMORY_QUEUE_DRAIN_MIN", "15") or 0)
    if drain_min > 0:
        scheduler.add_job(_memory_queue_drain, "interval", minutes=drain_min, id="memory-extract-queue",
                          max_instances=1, coalesce=True)
    scheduler.start()
    worker = asyncio.create_task(queue_worker(), name="rag-queue-worker")
    vivo = asyncio.create_task(liveness_loop(scheduler, worker), name="liveness")
    log.info(f"Ingest scheduler attivo (cron, ore {ora_ingest}:00)")
    try:
        await asyncio.Event().wait()
    finally:
        worker.cancel()
        vivo.cancel()
        await asyncio.gather(worker, vivo, return_exceptions=True)
