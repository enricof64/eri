# SPDX-License-Identifier: MPL-2.0
"""Ingest suite: TestRunAllBookkeeping TestOraIngest TestRiallineaOrario TestLivenessERecupero"""
from __future__ import annotations

import asyncio
import os
import re
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from test_support import _HERE, ING, _async_stub, _IngestCase, _run, load_ingest


class TestRunAllBookkeeping(_IngestCase):
    """A whole cycle, with the twelve sources replaced by stubs.

    This is where the difference between the three outcomes shows: succeeded,
    degraded (no exception but documents left out of the queue) and failed.
    Before `degraded` existed the first two were indistinguishable, which is how
    ten PDFs could never get into the queue with status `complete` and an
    empty `last_error`."""

    SOURCES = ["ingest_paperless", "ingest_affine", "ingest_nextcloud",
               "ingest_hinotes", "ingest_siyuan", "ingest_notes", "ingest_monica",
               "ingest_dawarich", "ingest_immich", "link_photos_to_monica",
               "ingest_wearables", "ingest_calendar", "ingest_daily_digest"]

    def setUp(self):
        super().setUp()
        self.status_posts = []

        async def _post(path, **kwargs):
            self.status_posts.append((path, kwargs))
            return types.SimpleNamespace(json=lambda: {})

        self.patch("_rag_post", _post)
        for name in self.SOURCES:
            self.patch(name, _async_stub())
        self.collect_errors()

    def _meta(self):
        return ING.load_state().get("_meta", {})

    def _health(self, name):
        return ING.load_state().get("_source_health", {}).get(name, {})

    def test_ciclo_pulito_scrive_heartbeat_e_stato(self):
        _run(ING.run_all())
        self.assertTrue(os.path.exists(ING.HEARTBEAT_FILE))
        self.assertIn("last_success_at", self._meta())
        self.assertNotIn("last_failed_sources", self._meta())
        self.assertEqual(self._health("siyuan")["status"], "complete")
        self.assertEqual(self._health("siyuan")["not_queued"], 0)

    def test_siyuan_retired_is_not_run_and_not_red(self):
        """INGEST_SIYUAN=off: the job body never runs, the status is `retired`, the cycle stays clean."""
        ran = []

        async def _siyuan():
            ran.append(1)

        self.patch("ingest_siyuan", _siyuan)
        with mock.patch.dict(os.environ, {"INGEST_SIYUAN": "off"}):
            _run(ING.run_all())
        self.assertEqual(ran, [])
        self.assertEqual(self._health("siyuan")["status"], "retired")
        self.assertNotIn("last_failed_sources", self._meta())
        published = dict(self.status_posts)
        self.assertEqual(published["/v1/ingest-status/siyuan"]["params"]["status"], "retired")

    def test_siyuan_runs_by_default(self):
        ran = []

        async def _siyuan():
            ran.append(1)

        self.patch("ingest_siyuan", _siyuan)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INGEST_SIYUAN", None)
            _run(ING.run_all())
        self.assertEqual(ran, [1])
        self.assertEqual(self._health("siyuan")["status"], "complete")

    def test_sources_off_switches_several_sources_and_nothing_runs(self):
        """INGEST_SOURCES_OFF is the one switch: a named source (or its connector) never runs, status `retired`."""
        ran = []

        async def _stub(*_a, **_k):
            ran.append(1)

        for name in ("ingest_affine", "ingest_hinotes", "ingest_paperless"):
            self.patch(name, _stub)
        with mock.patch.dict(os.environ, {"INGEST_SOURCES_OFF": "affine, hinotes"}):
            _run(ING.run_all())
        self.assertEqual(ran, [1])                              # only paperless ran
        for name in ("affine", "hinotes"):
            self.assertEqual(self._health(name)["status"], "retired")
            self.assertEqual(dict(self.status_posts)[f"/v1/ingest-status/{name}"]["params"]["status"], "retired")
        self.assertEqual(self._health("paperless")["status"], "complete")
        self.assertNotIn("last_failed_sources", self._meta())

    def test_switch_unit_aliases_and_defaults(self):
        from ingest_core import switch
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INGEST_SOURCES_OFF", None)
            os.environ.pop("INGEST_SIYUAN", None)
            self.assertFalse(switch.is_off("affine"))
        with mock.patch.dict(os.environ, {"INGEST_SIYUAN": "off"}):
            self.assertTrue(switch.is_off("siyuan"))
            self.assertFalse(switch.is_off("affine"))
        with mock.patch.dict(os.environ, {"INGEST_SOURCES_OFF": " AFFINE ,monica"}):
            self.assertTrue(switch.is_off("affine"))
            self.assertTrue(switch.is_off("monica"))
            self.assertFalse(switch.is_off("paperless"))

    def test_una_sorgente_che_solleva_non_rinfresca_l_heartbeat(self):
        """A stale heartbeat must stay stale: it is the signal that makes the
        container `unhealthy`, and rewriting it on a broken cycle would be a
        check that stops checking while staying green."""
        with open(ING.HEARTBEAT_FILE, "w") as fh:
            fh.write("2026-08-01T00:00:00")
        self.patch("ingest_siyuan", _async_stub(raises=RuntimeError("SiYuan HTTP 500")))
        _run(ING.run_all())
        with open(ING.HEARTBEAT_FILE) as fh:
            self.assertEqual(fh.read(), "2026-08-01T00:00:00")
        self.assertEqual(self._meta()["last_failed_sources"], ["siyuan"])
        self.assertNotIn("last_success_at", self._meta())
        health = self._health("siyuan")
        self.assertEqual(health["status"], "failed")
        self.assertIn("SiYuan HTTP 500", health["last_error"])
        self.assertEqual(self._health("paperless")["status"], "complete")

    def test_documenti_non_accodati_marcano_la_sorgente_degraded(self):
        async def _paperless_che_perde_documenti():
            ING._enqueue_failures.append(("doc-42", "unsupported Unicode escape sequence"))

        self.patch("ingest_paperless", _paperless_che_perde_documenti)
        _run(ING.run_all())
        health = self._health("paperless")
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["not_queued"], 1)
        self.assertIn("doc-42", health["last_error"])
        self.assertEqual(self._meta()["last_degraded_sources"], ["paperless (1 doc)"])
        # The cycle did not fail: the other eleven sources did their work.
        self.assertTrue(os.path.exists(ING.HEARTBEAT_FILE))
        published = dict(self.status_posts)
        self.assertEqual(published["/v1/ingest-status/paperless"]["params"]["status"], "degraded")
        self.assertEqual(published["/v1/ingest-status/siyuan"]["params"]["status"], "complete")

    def test_un_ciclo_pulito_cancella_il_degrado_precedente(self):
        """If it stayed on record, the dashboard would show a fault that has
        already cleared forever."""
        async def _perde():
            ING._enqueue_failures.append(("doc-42", "boom"))

        self.patch("ingest_paperless", _perde)
        _run(ING.run_all())
        self.assertIn("last_degraded_sources", self._meta())
        self.patch("ingest_paperless", _async_stub())
        _run(ING.run_all())
        self.assertNotIn("last_degraded_sources", self._meta())
        self.assertNotIn("last_degraded_at", self._meta())


# ── The ingest schedule ────────────────────────────────────────────────────

class TestOraIngest(_IngestCase):
    """2026-09-02: the schedule went from hard-wired (`interval, hours=6`) to a
    setting editable from the dashboard.

    Why it deserves tests instead of being "just a time": a value that does not
    arrive, or arrives malformed, raises nothing. The scheduler starts at the
    wrong hour and the fault shows the next day, when the ingest did not run.
    And the reason the hour matters is measured: while the ingest grinds, the
    model's generation drops from 58.1 to 24.3 tok/s because the two
    llama-server slots share the GPU bandwidth.
    """

    def _risposta(self, corpo, codice=200):
        class _R:
            status_code = codice
            def json(self_inner): return corpo
        return _R()

    def test_vince_l_impostazione_sull_ambiente(self):
        self.patch("httpx", type("H", (), {
            "get": staticmethod(lambda *a, **k: self._risposta({"hour": "3"}))})())
        with mock.patch.dict(os.environ, {"INGEST_HOUR": "9"}):
            self.assertEqual(ING._ora_ingest(), "3")

    def test_api_muta_ripiega_sull_ambiente(self):
        """An unreachable Brain must not take the indexing down with it."""
        def _boom(*a, **k): raise RuntimeError("connessione rifiutata")
        self.patch("httpx", type("H", (), {"get": staticmethod(_boom)})())
        with mock.patch.dict(os.environ, {"INGEST_HOUR": "9"}):
            self.assertEqual(ING._ora_ingest(), "9")

    def test_senza_niente_resta_l_una_di_notte(self):
        self.patch("httpx", type("H", (), {
            "get": staticmethod(lambda *a, **k: self._risposta({}, 500))})())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INGEST_HOUR", None)
            self.assertEqual(ING._ora_ingest(), "1")

    def test_valore_vuoto_dall_api_non_azzera_l_orario(self):
        """`{"hour": ""}` is the tricky case: without the empty-string check
        the scheduler would receive "" and die at startup."""
        self.patch("httpx", type("H", (), {
            "get": staticmethod(lambda *a, **k: self._risposta({"hour": "  "}))})())
        with mock.patch.dict(os.environ, {"INGEST_HOUR": "5"}):
            self.assertEqual(ING._ora_ingest(), "5")


class TestRiallineaOrario(_IngestCase):
    """Hot rescheduling: without it, changing the time from the dashboard
    would have no effect until the redeploy: the UI would say one thing and the
    service would silently do another."""

    class _Job:
        def __init__(self, ora):
            campo = type("F", (), {"name": "hour", "__str__": lambda s: ora})()
            self.trigger = type("T", (), {"fields": [campo]})()

    class _Sched:
        def __init__(self, job): self._job, self.riprogrammato = job, None
        def get_job(self, _): return self._job
        def reschedule_job(self, _id, **kw): self.riprogrammato = kw.get("hour")

    def _con_ora(self, voluta):
        self.patch("_ora_ingest", lambda: voluta)

    def test_riprogramma_se_cambia(self):
        s = self._Sched(self._Job("1"))
        self._con_ora("4")
        ING._riallinea_orario(s)
        self.assertEqual(s.riprogrammato, "4")

    def test_non_riprogramma_se_uguale(self):
        """Rescheduling on every pass would push the next run forward every
        10 minutes: the ingest would never start."""
        s = self._Sched(self._Job("1"))
        self._con_ora("1")
        ING._riallinea_orario(s)
        self.assertIsNone(s.riprogrammato)

    def test_job_assente_non_solleva(self):
        s = self._Sched(None)
        self._con_ora("4")
        ING._riallinea_orario(s)
        self.assertIsNone(s.riprogrammato)


# ── Liveness and recovery of a skipped nightly cycle ────────────────────────

class TestLivenessERecupero(_IngestCase):
    """The scenario: a deploy recreates the container a few minutes AFTER the
    nightly cycle's scheduled time. `misfire_grace_time` does not help a new
    process: cycle skipped, heartbeat stale, container `unhealthy` until the
    next cycle even though the queue worker is working, and a deploy of another
    service that depends on that healthcheck stays blocked."""

    def _ciclo(self, quando: datetime, riuscito: bool = True):
        meta = {"last_completed_at": quando.isoformat()}
        if riuscito:
            meta["last_success_at"] = quando.isoformat()
            Path(ING.HEARTBEAT_FILE).write_text(quando.isoformat())
            ts = quando.timestamp()
            os.utime(ING.HEARTBEAT_FILE, (ts, ts))
        ING.save_state({"_meta": meta})

    # -- recovery at startup -----------------------------------------------

    def test_riavvio_poco_dopo_l_ora_del_ciclo(self):
        """23h46m since the last cycle: under 24h, yet the 01:00 run was missed."""
        self._ciclo(datetime(2030, 1, 10, 1, 18))
        self.assertTrue(ING._serve_recupero("1", datetime(2030, 1, 11, 1, 4)))

    def test_ciclo_di_stanotte_gia_fatto(self):
        self._ciclo(datetime(2026, 10, 21, 1, 18))
        self.assertFalse(ING._serve_recupero("1", datetime(2026, 10, 21, 21, 0)))

    def test_prima_dell_orario_aspetta_il_cron(self):
        self._ciclo(datetime(2026, 10, 20, 1, 18))
        self.assertFalse(ING._serve_recupero("1", datetime(2026, 10, 21, 0, 30)))

    def test_ciclo_fallito_conta_come_tentativo(self):
        """Repeating a cycle with a broken source on every deploy would cost a
        whole ingest just to get the same /fail again."""
        self._ciclo(datetime(2026, 10, 21, 1, 20), riuscito=False)
        self.assertFalse(ING._serve_recupero("1", datetime(2026, 10, 21, 9, 0)))

    def test_mai_girato_recupera(self):
        self.assertTrue(ING._serve_recupero("1", datetime(2026, 10, 21, 9, 0)))

    def test_piu_ore(self):
        self._ciclo(datetime(2026, 10, 21, 1, 18))
        self.assertTrue(ING._serve_recupero("1,13", datetime(2026, 10, 21, 14, 0)))
        self.assertFalse(ING._serve_recupero("1,13", datetime(2026, 10, 21, 12, 0)))

    def test_orario_non_interpretabile_ripiega_sulle_24h(self):
        self._ciclo(datetime(2026, 10, 20, 8, 0))
        self.assertTrue(ING._serve_recupero("*/6", datetime(2026, 10, 21, 9, 0)))
        self.assertFalse(ING._serve_recupero("*/6", datetime(2026, 10, 20, 20, 0)))

    def _main_jobs(self):
        jobs = []

        class _Sched:
            running = True
            def __init__(self, *a, **k): pass
            def add_job(self, func, *a, **k): jobs.append((func, a, k))
            def start(self): pass

        self.patch("AsyncIOScheduler", _Sched)
        self.patch("_ora_ingest", lambda: "1")
        self.patch("queue_worker", _async_stub())
        self.patch("liveness_loop", _async_stub())

        async def _gira():
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(ING.main(), 0.2)
        _run(_gira())
        return {k.get("id"): (func, a, k) for func, a, k in jobs}

    def test_main_anticipa_lo_stesso_job_ingest(self):
        """Same "ingest" id and same max_instances=1 guard: the recovery cannot
        overlap the cron. Not immediately: the deploy smoke tests go first."""
        self._ciclo(datetime.now() - timedelta(days=2))
        prima = datetime.now()
        func, a, k = self._main_jobs()["ingest"]
        self.assertIs(func, ING.run_all)
        self.assertEqual(a, ("cron",))
        self.assertEqual(k["max_instances"], 1)
        attesa = (k["next_run_time"] - prima).total_seconds()
        self.assertGreaterEqual(attesa, ING.CATCHUP_DELAY_SECONDS - 1)
        self.assertLess(attesa, ING.CATCHUP_DELAY_SECONDS + 5)
        self.assertGreater(ING.CATCHUP_DELAY_SECONDS, 0)

    def test_main_senza_ciclo_saltato_lascia_il_cron(self):
        self._ciclo(datetime.now())
        _, _, k = self._main_jobs()["ingest"]
        self.assertNotIn("next_run_time", k)

    # -- liveness ------------------------------------------------------------

    class _Worker:
        def __init__(self, finito=False): self.finito = finito
        def done(self): return self.finito

    def _sched(self, running=True):
        return type("S", (), {"running": running})()

    def test_battito_tocca_il_file_se_tutto_vive(self):
        f = self.patch("LIVENESS_FILE", os.path.join(self.dir, "alive"))
        self.assertTrue(ING._battito(self._sched(), self._Worker()))
        self.assertTrue(os.path.exists(f))

    def test_worker_morto_o_scheduler_fermo_niente_battito(self):
        f = self.patch("LIVENESS_FILE", os.path.join(self.dir, "alive"))
        self.assertFalse(ING._battito(self._sched(), self._Worker(finito=True)))
        self.assertFalse(ING._battito(self._sched(running=False), self._Worker()))
        self.assertFalse(os.path.exists(f))

    def test_liveness_non_dipende_dal_ciclo_notturno(self):
        """The 21/10 case: cycle heartbeat days old, process alive."""
        self._ciclo(datetime.now() - timedelta(days=3))
        f = self.patch("LIVENESS_FILE", os.path.join(self.dir, "alive"))
        self.assertTrue(ING._battito(self._sched(), self._Worker()))
        self.assertLess(datetime.now().timestamp() - os.path.getmtime(f), 5)

    def test_healthcheck_del_dockerfile_legge_lo_stesso_file(self):
        mod = load_ingest()
        dockerfile = (_HERE / "Dockerfile").read_text()
        hc = dockerfile[dockerfile.index("HEALTHCHECK"):].split("\nCMD")[0]
        self.assertIn(mod.LIVENESS_FILE, hc)
        soglia_min = int(re.search(r"-mmin -(\d+)", hc).group(1))
        self.assertGreater(soglia_min * 60, 3 * mod.LIVENESS_EVERY_SECONDS)

    # -- the nightly cycle stays visible ------------------------------------

    def test_ciclo_vecchio_avvisa_una_volta_all_ora(self):
        self.patch("_ultimo_avviso_notturno", [None])
        adesso = datetime(2026, 10, 22, 9, 0)
        self._ciclo(datetime(2026, 10, 20, 1, 18))
        with self.assertLogs(ING.log, level="WARNING") as cm:
            self.assertTrue(ING._avvisa_se_notturno_vecchio(adesso))
        self.assertIn("nessun ciclo notturno riuscito", cm.output[0])
        self.assertFalse(ING._avvisa_se_notturno_vecchio(adesso + timedelta(minutes=30)))
        self.assertTrue(ING._avvisa_se_notturno_vecchio(adesso + timedelta(minutes=61)))

    def test_ciclo_recente_tace(self):
        self.patch("_ultimo_avviso_notturno", [None])
        self._ciclo(datetime(2026, 10, 21, 1, 18))
        self.assertFalse(ING._avvisa_se_notturno_vecchio(datetime(2026, 10, 21, 20, 0)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
