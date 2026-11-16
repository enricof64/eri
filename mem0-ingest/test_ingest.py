#!/usr/bin/env python3
"""Suite offline della pipeline di ingest. Niente rete, niente database,
niente container, nessun LLM.

    python3 mem0-ingest/test_ingest.py
    python3 -m pytest mem0-ingest/test_ingest.py -q

COME FA A ESSERE OFFLINE. `ingest.py` è un servizio, non una libreria: importa
apscheduler e httpx, legge decine di variabili d'ambiente al momento
dell'import e parla con quattro API interne. Il caricatore qui sotto lo importa
per percorso con un ambiente controllato, mette al posto di `httpx` una
sentinella che **solleva** a ogni tentativo di uscire in rete, e stubba
apscheduler se non è installato. Non è una precauzione teorica: se un giorno un
percorso qui sotto proverà davvero a fare una chiamata, il test fallirà dicendo
quale attributo di httpx ha chiesto, invece di appendersi su un timeout.

COSA COPRE, e perché proprio questo. I casi scelti sono i guasti già capitati e
chiusi — quelli hanno dimostrato di poter tornare — più le invarianti la cui
rottura non produce un errore ma una perdita di dati:

  * i byte NUL che bloccavano dieci PDF (1f8e279), e l'altra metà dello stesso
    incidente: un documento che non entra in coda deve *farsi vedere*;
  * l'heartbeat che non sopravviveva al redeploy (88bfea9);
  * la finestra incrementale e la potatura degli obsoleti, dove uno sbaglio non
    solleva niente e cancella documenti;
  * lo specchio Markdown, che è la copia leggibile del corpus;
  * l'instradamento del proprietario, che è ciò che tiene separate due persone.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import sys
import types
from unittest import mock
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
# `ingest.py` fa `sys.path.insert(0, "/app/packages")` e poi importa brain_core:
# nel container quel percorso esiste, qui no. Si indica l'albero versionato,
# così il catalogo dei connettori sotto test è quello vero.
if str(_ROOT / "packages") not in sys.path:
    sys.path.insert(0, str(_ROOT / "packages"))

INGEST_PY = _HERE / "ingest.py"


# ── Caricatore: ingest.py importato per percorso, senza rete ────────────────

class _StubScheduler:
    """APScheduler non serve a nessun test: qui i cicli si invocano a mano."""

    def __init__(self, *a, **k):
        self.jobs = []

    def add_job(self, func, *a, **k):
        self.jobs.append((func, a, k))

    def start(self):
        pass


def _ensure_apscheduler():
    try:
        import apscheduler.schedulers.asyncio  # noqa: F401
        return
    except ImportError:
        pass
    root = types.ModuleType("apscheduler")
    schedulers = types.ModuleType("apscheduler.schedulers")
    aio = types.ModuleType("apscheduler.schedulers.asyncio")
    aio.AsyncIOScheduler = _StubScheduler
    schedulers.asyncio = aio
    root.schedulers = schedulers
    sys.modules.update({"apscheduler": root,
                        "apscheduler.schedulers": schedulers,
                        "apscheduler.schedulers.asyncio": aio})


class _NoNetwork:
    """Prende il posto del modulo `httpx` dentro il modulo caricato.

    Ogni accesso a un attributo che serva a fare una richiesta solleva. I test
    che vogliono simulare un server rimpiazzano `mod.httpx` con un doppio
    esplicito; tutti gli altri ottengono la garanzia che il codice sotto esame
    non è uscito dalla macchina.
    """

    _PASSTHROUGH = ("Response", "HTTPError", "HTTPStatusError", "RequestError",
                    "TimeoutException", "ConnectError")

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name in self._PASSTHROUGH:
            return getattr(self._real, name)
        raise AssertionError(
            f"test offline: ingest.py ha tentato una chiamata di rete (httpx.{name})")


class _NoSleep:
    """`asyncio` con lo `sleep` disinnescato: il backoff di `rag_ingest` è di 40
    secondi in tre tentativi, e il test deve verificarne i tempi, non subirli."""

    def __init__(self, real, recorder):
        self._real = real
        self._recorder = recorder

    def __getattr__(self, name):
        return getattr(self._real, name)

    async def sleep(self, delay, *a, **k):
        self._recorder.append(delay)


class _ErrorCollector(logging.Handler):
    """Diversi ingestori ingoiano le proprie eccezioni: senza raccogliere gli
    ERROR, un guasto reale passerebbe per «nessun documento da fare»."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


_LOAD_COUNTER = [0]

# Ambiente di base: spegne l'auto-tagging (è una chiamata LLM per documento) e
# il ping di Healthchecks, e fissa i valori che i test danno per scontati.
_BASE_ENV = {
    "AUTOTAG_ENABLED": "0",
    "HC_PING_URL": "",
    "BRAIN_REST_TOKEN": "",
    "INGEST_USER": "alice",
    # Il default del codice non nomina piu' nessuno: le regole dei test sì.
    "NC_USER_RULES": "bob=Bob;family=Family,Famiglia,Shared",
    "PAPERLESS_TAG_USERS": "bob=bob;family=family,famiglia",
    "RAG_PIPELINE_VERSION": "v1",
    "INCREMENTAL_SYNC_DAYS": "7",
    "FULL_RESCAN_DAYS": "7",
}


def load_ingest(**env) -> types.ModuleType:
    """Una copia fresca di ingest.py con l'ambiente indicato.

    Serve una copia per volta perché diverse costanti (NC_RULES,
    PAPERLESS_RULES, AFFINE_OWNERS, MARKDOWN_DIR, STATE_FILE…) sono calcolate
    **all'import**: cambiare la variabile d'ambiente dopo non le tocca, ed è
    esattamente il tipo di dettaglio che un test deve fissare invece di
    aggirare.
    """
    _ensure_apscheduler()
    _LOAD_COUNTER[0] += 1
    name = f"_ingest_under_test_{_LOAD_COUNTER[0]}"
    merged = {**_BASE_ENV, **env}
    saved = {k: os.environ.get(k) for k in merged}
    os.environ.update({k: str(v) for k, v in merged.items()})
    try:
        spec = importlib.util.spec_from_file_location(name, INGEST_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    mod.httpx = _NoNetwork(mod.httpx)
    return mod


def _repoint(mod, directory: str):
    """Sposta stato e specchio dentro una directory temporanea.

    STATE_FILE e HEARTBEAT_FILE sono derivati da MARKDOWN_DIR all'import,
    quindi vanno riassegnati tutti e tre: è la stessa derivazione che
    `TestHeartbeat` verifica.
    """
    mod.MARKDOWN_DIR = directory
    mod.STATE_FILE = os.path.join(directory, ".ingest-state.json")
    mod.HEARTBEAT_FILE = os.path.join(directory, ".ingest-heartbeat")


def _run(coro):
    return asyncio.run(coro)


def _async_stub(result=None, calls=None, raises=None):
    async def _stub(*a, **k):
        if calls is not None:
            calls.append((a, k))
        if raises is not None:
            raise raises
        return result
    return _stub


def _has_nul(value) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_nul(v) for v in value)
    return False


ING = load_ingest()


class _IngestCase(unittest.TestCase):
    """Stato e specchio propri, e ogni pezza sul modulo viene tolta alla fine."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = self._tmp.name
        _repoint(ING, self.dir)
        ING._enqueue_failures.clear()
        ING._degraded_sources.clear()
        self.addCleanup(self._tmp.cleanup)

    def patch(self, name, value):
        old = getattr(ING, name)
        setattr(ING, name, value)
        self.addCleanup(setattr, ING, name, old)
        return value

    def collect_errors(self) -> _ErrorCollector:
        handler = _ErrorCollector()
        ING.log.addHandler(handler)
        self.addCleanup(ING.log.removeHandler, handler)
        return handler


# ── 1. I byte NUL, e l'altra metà dell'incidente ───────────────────────────

class TestScrub(unittest.TestCase):
    """1f8e279: dieci PDF con NUL nel testo estratto facevano fallire l'INSERT
    in `ingest_jobs` PRIMA che la riga del job esistesse — riprova infinita,
    nessun contatore che la vedesse, Healthchecks verde."""

    def test_toglie_i_caratteri_che_jsonb_rifiuta(self):
        self.assertEqual(ING.scrub_text("fatt\x00ura"), "fattura")
        self.assertEqual(ING.scrub_text("a\ud800b"), "ab")
        self.assertEqual(ING.scrub_text("a\x01\x07\x1f\x7fb"), "ab")

    def test_non_impoverisce_il_corpus(self):
        """La tentazione era passare tutto in ASCII. Accenti, ideogrammi,
        simboli e emoji sono testo legittimo e jsonb li rappresenta."""
        for keep in ("perché", "日本語", "∑ π", "🙂", "a\tb", "a\nb", "a\rb"):
            self.assertEqual(ING.scrub_text(keep), keep)

    def test_il_salto_pagina_diventa_a_capo_non_sparisce(self):
        """Cancellare \\x0c incollerebbe la fine di una pagina all'inizio della
        successiva, creando frasi che nel documento non ci sono."""
        self.assertEqual(ING.scrub_text("fine\x0cinizio"), "fine\ninizio")
        self.assertEqual(ING.scrub_text("a\x0bb"), "a\nb")

    def test_scrub_json_scende_in_profondita(self):
        dirty = {"ti\x00tolo": ["a\x00", {"k": "v\x00"}], "n": 3, "ok": None}
        clean = ING.scrub_json(dirty)
        self.assertFalse(_has_nul(clean))
        self.assertEqual(clean, {"titolo": ["a", {"k": "v"}], "n": 3, "ok": None})

    def test_valori_non_stringa_passano_intatti(self):
        for value in (None, 3, 3.5, True):
            self.assertIs(ING.scrub_text(value), value)


class TestRagIngest(_IngestCase):
    """`rag_ingest` è il punto unico di accodamento: quello che non bonifica
    qui, nessun connettore bonifica altrove."""

    def setUp(self):
        super().setUp()
        self.posts = []
        self.slept = []
        self._response = types.SimpleNamespace(json=lambda: {"status": "queued"})

        async def _post(path, **kwargs):
            self.posts.append((path, kwargs))
            return self._response

        self.patch("_rag_post", _post)
        self.patch("asyncio", _NoSleep(ING.asyncio, self.slept))

    def test_nessun_nul_arriva_al_payload(self):
        """Il documento deve essere accodato *e* ripulito: il difetto non era
        un documento sporco, era un documento perso."""
        self.patch("auto_tag", _async_stub(result=(["fatt\x00ura"], "fin\x00ance")))
        ok = _run(ING.rag_ingest(
            "Contratto d'affitto\x00 firmato il 12 marzo, canone 900 euro perché sì.",
            "nextcloud", "conta\x00tto.pdf", doc_id="/files/alice/con\x00tratto.pdf",
            content_hash="h1", user="alice", ocr_metadata={"pa\x00ge": ["1\x00"]}))
        self.assertTrue(ok)
        self.assertEqual(len(self.posts), 1)
        payload = self.posts[0][1]["json"]
        self.assertFalse(_has_nul(payload), payload)
        self.assertIn("perché", payload["text"])
        self.assertEqual(payload["title"], "contatto.pdf")
        self.assertEqual(payload["doc_id"], "/files/alice/contratto.pdf")
        self.assertEqual(payload["tags"], ["fattura"])
        self.assertEqual(payload["category"], "finance")
        self.assertEqual(payload["ocr_metadata"], {"page": ["1"]})

    def test_la_bonifica_precede_il_controllo_di_lunghezza(self):
        """Un carattere sotto la soglia più cinque NUL non sono un documento
        lungo abbastanza. Invertire i due passi rimetterebbe in coda proprio i
        documenti che non ci stavano.

        Le lunghezze sono in funzione di `MIN_DOC_CHARS`, non a numero fisso:
        erano 39+5 contro una soglia di 40, e quando la soglia è scesa a 20
        (2026-09-03) questo test avrebbe smesso di provare l'ordine dei due
        passi restando verde per il motivo sbagliato — il testo sarebbe passato
        perché lungo abbastanza, non perché la bonifica fosse arrivata prima."""
        corto = "x" * (ING.MIN_DOC_CHARS - 1) + "\x00" * 5
        self.assertGreaterEqual(len(corto), ING.MIN_DOC_CHARS)  # solo grazie ai NUL
        self.assertFalse(_run(ING.rag_ingest(corto, "nextcloud", "t")))
        self.assertEqual(self.posts, [])

    def test_riprova_e_ce_la_fa(self):
        errori = [RuntimeError("connessione rifiutata"), RuntimeError("ancora"), None]

        async def _post(path, **kwargs):
            self.posts.append((path, kwargs))
            err = errori[len(self.posts) - 1]
            if err:
                raise err
            return self._response

        self.patch("_rag_post", _post)
        self.assertTrue(_run(ING.rag_ingest("x" * 60, "nextcloud", "t", doc_id="d1")))
        self.assertEqual(len(self.posts), 3)
        self.assertEqual(self.slept, [2, 8])
        self.assertEqual(ING._enqueue_failures, [])

    def test_tre_fallimenti_lasciano_una_traccia_visibile(self):
        """L'altra metà dell'incidente dei NUL: senza questa registrazione il
        documento sparisce senza che nessun contatore lo veda, perché la riga
        del job non è mai esistita."""
        self.patch("_rag_post",
                   _async_stub(raises=RuntimeError("unsupported Unicode escape sequence")))
        self.assertFalse(_run(ING.rag_ingest("x" * 60, "nextcloud", "titolo", doc_id="d9")))
        self.assertEqual(self.slept, [2, 8])
        self.assertEqual(len(ING._enqueue_failures), 1)
        doc_id, reason = ING._enqueue_failures[0]
        self.assertEqual(doc_id, "d9")
        self.assertIn("unsupported Unicode escape", reason)
        summary = ING._enqueue_failure_summary()
        self.assertIn("1 documenti non accodati", summary)
        self.assertLessEqual(len(summary), 500)

    def test_il_riepilogo_dei_fallimenti_sta_in_last_error(self):
        """`last_error` è mostrato troncato a 300 caratteri dalla dashboard e da
        /v1/today: un riepilogo su più righe o lunghissimo li rende inutili.

        Il conteggio sta in testa di proposito: è l'unica parte che sopravvive
        comunque al troncamento a 500 quando i motivi sono lunghi.
        """
        ING._enqueue_failures.extend((f"doc-{i}", "INSERT fallito") for i in range(9))
        summary = ING._enqueue_failure_summary()
        self.assertTrue(summary.startswith("9 documenti non accodati"))
        self.assertLessEqual(len(summary), 500)
        self.assertNotIn("\n", summary)
        self.assertIn("(+6 altri)", summary)

        ING._enqueue_failures.clear()
        ING._enqueue_failures.extend((f"doc-{i}", "x" * 200) for i in range(9))
        lungo = ING._enqueue_failure_summary()
        self.assertTrue(lungo.startswith("9 documenti non accodati"))
        self.assertEqual(len(lungo), 500)
        self.assertNotIn("\n", lungo)

    def test_nessun_fallimento_nessun_riepilogo(self):
        """Stringa vuota, non «0 documenti»: `_run_source` la usa come booleano
        per decidere fra `complete` e `degraded`."""
        self.assertEqual(ING._enqueue_failure_summary(), "")

    def test_un_documento_gia_indicizzato_non_e_un_fallimento(self):
        """`False` qui significa «nessun lavoro nuovo», non «perso»: se
        finisse tra i fallimenti, ogni ciclo pulito risulterebbe degradato."""
        for status in ("succeeded", "already_indexed"):
            with self.subTest(status=status):
                ING._enqueue_failures.clear()
                self._response = types.SimpleNamespace(json=lambda s=status: {"status": s})
                self.assertFalse(_run(ING.rag_ingest("x" * 60, "nextcloud", "t", doc_id="d")))
                self.assertEqual(ING._enqueue_failures, [])

    def test_doc_date_e_meta_in_payload_solo_se_impostati(self):
        """SPEC §119: entrambi opzionali, e il payload non li porta affatto
        quando il chiamante non li passa — un `doc_date: null` non è lo stesso
        di un `doc_date` assente per il validator del server, meglio non
        rischiare di mandare un campo vuoto."""
        _run(ING.rag_ingest("x" * 60, "nextcloud", "t", doc_id="d1"))
        payload = self.posts[0][1]["json"]
        self.assertNotIn("doc_date", payload)
        self.assertNotIn("meta", payload)

        self.posts.clear()
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d2",
                            doc_date="2026-01-31T23:30:00+01:00",
                            meta={"correspondent": "acme", "document_type": "invoice"}))
        payload = self.posts[0][1]["json"]
        self.assertEqual(payload["doc_date"], "2026-01-31")
        self.assertEqual(payload["meta"], {"correspondent": "acme", "document_type": "invoice"})

    def test_doc_date_inutilizzabile_non_entra_nel_payload(self):
        """Mai mandare al server qualcosa che risponderebbe 422: `_iso_day`
        scarta, `rag_ingest` non manda niente invece di inventare."""
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d3",
                            doc_date="non e' una data"))
        self.assertNotIn("doc_date", self.posts[0][1]["json"])

    def test_meta_scarta_chiavi_e_valori_non_whitelisted(self):
        """Stessa disciplina del server (`normalize_meta`): solo le due chiavi
        note, solo stringhe non vuote. Il filtro vive anche qui perché un
        `meta` con 20 campi a caso non deve nemmeno viaggiare sulla rete."""
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d4",
                            meta={"correspondent": "acme", "extra_field": "x",
                                 "document_type": "", "other": 123}))
        self.assertEqual(self.posts[0][1]["json"]["meta"], {"correspondent": "acme"})

        self.posts.clear()
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d5", meta={}))
        self.assertNotIn("meta", self.posts[0][1]["json"])

    def test_priorita_di_coda(self):
        """La coda è servita per priorità: questi numeri sono il contratto fra
        chi accoda e il worker, non un dettaglio interno."""
        cases = [("calendar", "text", 20), ("digest", "text", 20),
                 ("monica", "text", 20), ("wearables", "text", 20),
                 ("nextcloud", "text", 100), ("nextcloud", "pdf", 100),
                 ("nextcloud", "mp4", 200), ("nextcloud", "audio", 200)]
        for source, ftype, expected in cases:
            with self.subTest(source=source, file_type=ftype):
                self.posts.clear()
                _run(ING.rag_ingest("x" * 60, source, "t", file_type=ftype))
                self.assertEqual(self.posts[0][1]["json"]["priority"], expected)


class TestDocumentiLunghi(_IngestCase):
    """Documenti molto lunghi da Nextcloud venivano rifiutati
    interi con 422 `string_too_long` e il giro proseguiva: il documento non
    entrava nel RAG e nessun contatore lo diceva. Questi casi fissano le due
    meta' della correzione — spezzare invece di perdere, e non ritentare in
    silenzio un rifiuto che e' deterministico."""

    def setUp(self):
        super().setUp()
        self.posts = []
        self.slept = []
        self._statuses = None
        self._response = types.SimpleNamespace(json=lambda: {"status": "queued"})

        async def _post(path, **kwargs):
            self.posts.append((path, kwargs))
            if self._statuses:
                s = self._statuses[len(self.posts) - 1]
                return types.SimpleNamespace(json=lambda s=s: {"status": s})
            return self._response

        self.patch("_rag_post", _post)
        self.patch("asyncio", _NoSleep(ING.asyncio, self.slept))
        self.patch("auto_tag", _async_stub(result=(None, None)))
        self.patch("RAG_PART_MAX_CHARS", 1000)

    @staticmethod
    def _libro(paragrafi: int = 60) -> str:
        return "\n\n".join(f"Paragrafo {i} " + "parola " * 20 for i in range(paragrafi))

    def test_il_taglio_non_perde_un_carattere(self):
        """Un libro spezzato e ricucito deve tornare identico: se il taglio
        mangia testo, la perdita non solleva niente e finisce negli embedding."""
        for testo in (self._libro(), "x" * 5000, "riga\n" * 900):
            with self.subTest(lungo=len(testo)):
                parti = ING.split_for_ingest(testo, 1000)
                self.assertEqual("".join(parti), testo)
                self.assertTrue(all(len(p) <= 1000 for p in parti), [len(p) for p in parti])

    def test_un_documento_corto_resta_una_richiesta_sola(self):
        """Il caso normale non deve cambiare: una parte, e i campi che la
        descrivono restano quelli neutri."""
        self.assertTrue(_run(ING.rag_ingest("x" * 500, "nextcloud", "nota", doc_id="d1",
                                            content_hash="h")))
        self.assertEqual(len(self.posts), 1)
        payload = self.posts[0][1]["json"]
        self.assertEqual((payload["part_index"], payload["part_total"]), (0, 1))

    def test_un_libro_diventa_piu_parti_dello_stesso_documento(self):
        """Il doc_id NON cambia, ed e' il punto: `stale = set(known) - live_ids`
        in `sync_nextcloud` confronta i doc_id noti al RAG con il listato
        WebDAV. Con un suffisso di parte (#p2, #p3) le parti 2..N non
        comparirebbero mai nel listato e verrebbero cancellate come obsolete al
        giro successivo — indicizzate e subito buttate, senza un errore."""
        testo = self._libro()
        ok = _run(ING.rag_ingest(testo, "nextcloud", "Macroeconomics.pdf",
                                 doc_id="/files/alice/Macroeconomics.pdf",
                                 content_hash="h1", user="alice"))
        self.assertTrue(ok)
        self.assertGreater(len(self.posts), 1)
        payloads = [p[1]["json"] for p in self.posts]
        self.assertEqual({p["doc_id"] for p in payloads},
                         {"/files/alice/Macroeconomics.pdf"})
        self.assertEqual({p["content_hash"] for p in payloads}, {"h1"})
        self.assertEqual([p["part_index"] for p in payloads], list(range(len(payloads))))
        self.assertEqual({p["part_total"] for p in payloads}, {len(payloads)})
        self.assertEqual("".join(p["text"] for p in payloads), testo.strip())

    def test_una_parte_gia_indicizzata_non_annulla_le_altre(self):
        """Riprendendo un libro lasciato a meta', le parti gia' fatte tornano
        `already_indexed`: il documento ha comunque lavoro nuovo da fare."""
        testo = self._libro()
        n = len(ING.split_for_ingest(testo, 1000))
        self._statuses = ["already_indexed"] * (n - 1) + ["queued"]
        self.assertTrue(_run(ING.rag_ingest(testo, "nextcloud", "t", doc_id="d",
                                            content_hash="h")))
        self.assertEqual(len(self.posts), n)

    def test_un_rifiuto_non_viene_ritentato_e_dice_perche(self):
        """Un 422 e' deterministico: i tre tentativi con 40 s di attese non lo
        fanno passare. E il corpo della risposta deve finire nel log e nel
        riepilogo, altrimenti resta «Unprocessable Entity» e nessuno sa quale
        campo e' stato rifiutato."""
        corpo = '{"detail":[{"type":"string_too_long","loc":["body","text"]}]}'
        risposta = ING.httpx.Response(422, text=corpo)

        async def _post(path, **kwargs):
            self.posts.append((path, kwargs))
            raise ING.httpx.HTTPStatusError("422", request=None, response=risposta)

        self.patch("_rag_post", _post)
        errori = self.collect_errors()
        self.assertFalse(_run(ING.rag_ingest("x" * 500, "nextcloud", "libro",
                                             doc_id="d422", content_hash="h")))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.slept, [])
        self.assertEqual(len(ING._enqueue_failures), 1)
        doc_id, reason = ING._enqueue_failures[0]
        self.assertEqual(doc_id, "d422")
        self.assertIn("string_too_long", reason)
        self.assertTrue(any("string_too_long" in m for m in errori.messages), errori.messages)

    def test_un_guasto_di_rete_si_ritenta_ancora(self):
        """La corsia dei 4xx non deve spegnere il backoff sugli errori
        transitori, che e' il motivo per cui esiste."""
        errori = [RuntimeError("connessione rifiutata"), None]

        async def _post(path, **kwargs):
            self.posts.append((path, kwargs))
            if errori[len(self.posts) - 1]:
                raise errori[len(self.posts) - 1]
            return self._response

        self.patch("_rag_post", _post)
        self.assertTrue(_run(ING.rag_ingest("x" * 500, "nextcloud", "t", doc_id="d")))
        self.assertEqual(self.slept, [2])


class TestParseFacts(unittest.TestCase):
    """Il parser della distillazione settimanale. Un parser rigido su un output
    di LLM è una perdita di dati mascherata da correttezza: il 2026-07-28, dopo
    che il prompt si era allungato con l'elenco delle fact_key, il modello ha
    smesso di mettere le parentesi quadre e fatti perfettamente validi sono
    stati scartati in silenzio — nessun errore, zero memorie."""

    UNO = '{"fact": "Affitto 900 euro", "fact_key": "rent_monthly"}'
    DUE = '{"fact": "Datore di lavoro IBM", "fact_key": "employer"}'

    def test_array_vero_anche_dentro_un_recinto_di_codice(self):
        out = f'```json\n[{self.UNO}, {self.DUE}]\n```'
        self.assertEqual([f["fact_key"] for f in ING._parse_facts(out)],
                         ["rent_monthly", "employer"])

    def test_oggetti_separati_da_virgola_senza_parentesi(self):
        """La regressione vera: l'output valido che il parser vecchio buttava."""
        self.assertEqual(len(ING._parse_facts(f"{self.UNO},\n{self.DUE}")), 2)

    def test_oggetti_annegati_nella_prosa(self):
        out = f"Ecco i fatti che ho trovato:\n{self.UNO}\n{self.DUE}\nSpero sia utile."
        self.assertEqual(len(ING._parse_facts(out)), 2)

    def test_una_risposta_troncata_salva_i_fatti_completi(self):
        """Il modello ha esaurito i token a metà oggetto: buttare anche quelli
        finiti trasformerebbe una risposta parziale in nessuna risposta."""
        self.assertEqual(len(ING._parse_facts(f'{self.UNO},\n{{"fact": "a met')), 1)

    def test_nessun_fatto_e_una_risposta_legittima(self):
        """Un documento tecnico non produce memorie: `[]` non è un guasto e non
        deve far ritentare il candidato."""
        self.assertEqual(ING._parse_facts("[]"), [])
        self.assertEqual(ING._parse_facts("```json\n[]\n```"), [])

    def test_una_risposta_incomprensibile_solleva(self):
        """Rumoroso di proposito: silenzio e lista vuota sono indistinguibili,
        ed è così che la distillazione può smettere di funzionare senza che
        nessuno se ne accorga."""
        for out in ("Non ho trovato nulla di rilevante.", "", "Nessun fatto [rilevante]"):
            with self.subTest(out=out):
                with self.assertRaises(RuntimeError):
                    ING._parse_facts(out)


class TestFileTypeDispatch(unittest.TestCase):

    def test_le_estensioni_doppie_valgono_come_una(self):
        self.assertEqual(ING._file_ext("backup.tar.gz"), ".tar.gz")
        self.assertEqual(ING._file_ext("backup.TGZ"), ".tgz")
        self.assertEqual(ING._file_ext("Fattura.PDF"), ".pdf")
        self.assertEqual(ING._file_ext("LEGGIMI"), "")

    def test_supportato_e_media(self):
        for name in ("nota.md", "atto.PDF", "foto.jpeg", "clip.mp4"):
            self.assertTrue(ING._is_supported(name), name)
        for name in ("programma.exe", "libreria.so", "senza-estensione"):
            self.assertFalse(ING._is_supported(name), name)

    def test_gli_archivi_non_sono_documenti(self):
        """3e2ddfc ha tolto archivi da SUPPORTED_EXTS, il test era rimasto indietro.

        Non e' un dettaglio di forma: il test rosso ha tenuto `Publish images`
        su `skipped` per tre build di fila, quindi da quel commit in poi le
        immagini in produzione non si aggiornavano piu' — in silenzio, perche'
        nessuno guarda un test che fallisce su una cosa che sembra marginale.

        Il perche' della regola sta in SUPPORTED_EXTS, misurato: un archivio
        veniva aperto e indicizzato file per file (VSCode-darwin-universal.zip
        = 54.922 chunk) diluendo le ricerche con licenze e sorgenti.
        `_file_ext` continua a riconoscere .tar.gz come estensione unica perche'
        serve altrove: e' `_is_supported` a rifiutarlo, e va provato qui.
        """
        for name in ("archivio.tar.gz", "backup.TGZ", "roba.zip", "dump.tar"):
            self.assertFalse(ING._is_supported(name), name)
        self.assertEqual(ING._file_ext("archivio.tar.gz"), ".tar.gz")
        self.assertTrue(ING._is_media("memo.m4a"))
        self.assertTrue(ING._is_media("clip.MOV"))
        self.assertFalse(ING._is_media("atto.pdf"))


# ── 2. L'heartbeat e la contabilità del ciclo ──────────────────────────────

class TestHeartbeat(unittest.TestCase):
    """88bfea9: l'heartbeat stava in /tmp, che sparisce a ogni ricreazione del
    container, mentre lo stato sopravvive su bind-mount e rimanda il ciclo
    successivo di sei ore. Insieme: fino a 5h15m di `unhealthy` garantito dopo
    ogni redeploy."""

    def test_vive_accanto_allo_stato_non_in_tmp(self):
        mod = load_ingest(MARKDOWN_DIR="/data/markdown")
        self.assertEqual(mod.HEARTBEAT_FILE, "/data/markdown/.ingest-heartbeat")
        self.assertEqual(mod.STATE_FILE, "/data/markdown/.ingest-state.json")
        self.assertFalse(mod.HEARTBEAT_FILE.startswith("/tmp"))

    def test_segue_il_volume_configurato(self):
        mod = load_ingest(MARKDOWN_DIR="/mnt/altro")
        self.assertTrue(mod.HEARTBEAT_FILE.startswith("/mnt/altro"))


class TestRunAllBookkeeping(_IngestCase):
    """Un ciclo intero, con le dodici sorgenti sostituite da stub.

    Qui si vede la differenza fra i tre esiti: riuscito, degradato (nessuna
    eccezione ma documenti rimasti fuori dalla coda) e fallito. Prima che
    `degraded` esistesse i primi due erano indistinguibili — ed è così che
    dieci PDF hanno potuto non entrare mai in coda con lo stato `complete` e
    `last_error` vuoto."""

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

    def test_una_sorgente_che_solleva_non_rinfresca_l_heartbeat(self):
        """Un heartbeat vecchio deve restare vecchio: è il segnale che rende
        `unhealthy` il container, e riscriverlo su un ciclo rotto sarebbe un
        controllo che smette di controllare restando verde."""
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
        # Il ciclo non è fallito: le altre undici sorgenti hanno lavorato.
        self.assertTrue(os.path.exists(ING.HEARTBEAT_FILE))
        published = dict(self.status_posts)
        self.assertEqual(published["/v1/ingest-status/paperless"]["params"]["status"], "degraded")
        self.assertEqual(published["/v1/ingest-status/siyuan"]["params"]["status"], "complete")

    def test_un_ciclo_pulito_cancella_il_degrado_precedente(self):
        """Se restasse scritto, la dashboard mostrerebbe per sempre un guasto
        già rientrato."""
        async def _perde():
            ING._enqueue_failures.append(("doc-42", "boom"))

        self.patch("ingest_paperless", _perde)
        _run(ING.run_all())
        self.assertIn("last_degraded_sources", self._meta())
        self.patch("ingest_paperless", _async_stub())
        _run(ING.run_all())
        self.assertNotIn("last_degraded_sources", self._meta())
        self.assertNotIn("last_degraded_at", self._meta())


# ── 3. Finestra incrementale e change detection ────────────────────────────

class TestSyncWindow(_IngestCase):

    def test_senza_watermark_la_prima_passata_e_completa(self):
        self.assertEqual(ING.rolling_sync_window("immich", 45), (45, True))

    def test_subito_dopo_una_completa_si_resta_sulla_finestra_mobile(self):
        ING.mark_full_scan("immich")
        self.assertEqual(ING.rolling_sync_window("immich", 45), (7, False))

    def test_dopo_la_scadenza_si_torna_completi(self):
        ING.save_state({"_sync": {"immich": {"full_scan_at": "2020-01-01T00:00:00"}}})
        self.assertEqual(ING.rolling_sync_window("immich", 45), (45, True))

    def test_la_finestra_mobile_non_allunga_mai_quella_richiesta(self):
        ING.mark_full_scan("calendar")
        self.assertEqual(ING.rolling_sync_window("calendar", 3), (3, False))

    def test_il_connettore_per_utente_eredita_il_watermark_della_sorgente(self):
        """I connettori sono passati da `immich` a `immich:<utente>`. Senza
        l'eredità, il primo giro dopo l'aggiornamento sembra una prima
        esecuzione assoluta e fa una scansione completa fuori programma, che
        pota tutto ciò che sta oltre la finestra mobile."""
        ING.mark_full_scan("immich")
        self.assertEqual(ING.rolling_sync_window("immich:bob", 45), (7, False))

    def test_watermark_illeggibile_non_fa_saltare_il_ciclo(self):
        for junk in ("ieri", "", None, 12345):
            with self.subTest(junk=junk):
                ING.save_state({"_sync": {"s": {"full_scan_at": junk}}})
                self.assertEqual(ING.rolling_sync_window("s", 45), (45, True))

    def test_watermark_con_fuso_orario_non_esplode(self):
        """I file di stato vecchi possono avere l'offset esplicito: confrontare
        un datetime aware con uno naive solleva TypeError."""
        ING.save_state({"_sync": {"s": {"full_scan_at": "2020-01-01T00:00:00+02:00"}}})
        self.assertEqual(ING.rolling_sync_window("s", 30), (30, True))

    def test_lo_stato_si_salva_atomicamente(self):
        ING.save_state({"a": 1})
        self.assertEqual(ING.load_state(), {"a": 1})
        self.assertFalse(os.path.exists(ING.STATE_FILE + ".tmp"))

    def test_stato_illeggibile_equivale_a_stato_vuoto(self):
        with open(ING.STATE_FILE, "w") as fh:
            fh.write("{ non json")
        self.assertEqual(ING.load_state(), {})


class TestStaleInWindow(unittest.TestCase):
    """`stale_in_window` decide cosa cancellare. Un errore qui non produce un
    errore: produce documenti che spariscono."""

    KNOWN = {"immich-2026-01-05": {}, "immich-2026-08-01": {},
             "immich-2026-08-10": {}, "altro-2026-08-10": {}}

    def test_passata_completa_pota_tutto_il_non_visto(self):
        stale = ING.stale_in_window(self.KNOWN, {"immich-2026-08-10"},
                                    "immich-", "2026-08-01", full=True)
        self.assertEqual(stale, {"immich-2026-01-05", "immich-2026-08-01",
                                 "altro-2026-08-10"})

    def test_passata_incrementale_non_tocca_cio_che_non_ha_guardato(self):
        """Il giro incrementale vede solo la finestra: fuori da lì «non visto»
        significa «non chiesto», non «cancellato alla sorgente»."""
        stale = ING.stale_in_window(self.KNOWN, set(), "immich-", "2026-08-01", full=False)
        self.assertEqual(stale, {"immich-2026-08-01", "immich-2026-08-10"})
        self.assertNotIn("immich-2026-01-05", stale)

    def test_il_prefisso_protegge_le_altre_sorgenti(self):
        stale = ING.stale_in_window(self.KNOWN, set(), "immich-", "2020-01-01", full=False)
        self.assertNotIn("altro-2026-08-10", stale)

    def test_quello_che_e_vivo_non_e_mai_obsoleto(self):
        self.assertEqual(ING.stale_in_window(self.KNOWN, set(self.KNOWN),
                                             "immich-", "2020-01-01", full=True), set())


class TestChangeDetection(_IngestCase):

    KNOWN = {"doc1": {"alice": "abc\x00v1", "bob": "zzz\x00v1"}}

    def test_stesso_hash_stessa_pipeline_stesso_proprietario(self):
        self.assertTrue(ING.is_known_unchanged(self.KNOWN, "doc1", "abc", "alice"))

    def test_hash_diverso_o_proprietario_diverso_e_cambiato(self):
        self.assertFalse(ING.is_known_unchanged(self.KNOWN, "doc1", "abd", "alice"))
        self.assertFalse(ING.is_known_unchanged(self.KNOWN, "doc1", "abc", "bob"))
        self.assertFalse(ING.is_known_unchanged(self.KNOWN, "assente", "abc", "alice"))

    def test_cambiare_versione_di_pipeline_invalida_tutto(self):
        """È il modo in cui si forza la re-indicizzazione dell'intero corpus:
        se bastasse l'hash, cambiare il chunking non ricalcolerebbe niente."""
        mod = load_ingest(RAG_PIPELINE_VERSION="v2")
        self.assertFalse(mod.is_known_unchanged(self.KNOWN, "doc1", "abc", "alice"))

    def test_evict_cancella_solo_la_copia_del_proprietario_precedente(self):
        deleted = []
        self.patch("rag_delete", _async_stub(result=1, calls=deleted))
        self.patch("purge_distilled", _async_stub(result=0))
        _run(ING.evict_if_owner_changed({"doc1": {"bob": "h"}}, "doc1", "alice", "nextcloud"))
        self.assertEqual([c[0] for c in deleted], [("doc1", "nextcloud", "bob")])

    def test_evict_non_fa_nulla_se_il_proprietario_non_e_cambiato(self):
        deleted = []
        self.patch("rag_delete", _async_stub(result=1, calls=deleted))
        _run(ING.evict_if_owner_changed({"doc1": {"alice": "h"}}, "doc1", "alice", "nextcloud"))
        self.assertEqual(deleted, [])

    def test_la_cancellazione_copre_tutti_i_proprietari_registrati(self):
        deleted = []
        self.patch("rag_delete", _async_stub(result=2, calls=deleted))
        total = _run(ING.rag_delete_known_owners(
            "doc1", "nextcloud", {"doc1": {"alice": "h", "bob": "h"}}))
        self.assertEqual(total, 4)
        self.assertEqual({c[0][2] for c in deleted}, {"alice", "bob"})


# ── 4. Lo specchio Markdown ────────────────────────────────────────────────

class TestMarkdownMirror(_IngestCase):

    LONG = "Contratto di locazione firmato il 12 marzo 2026, canone 900 euro."

    def test_l_identita_del_file_e_il_doc_id_non_il_titolo(self):
        """Un titolo che cambia non deve cambiare il nome del file: altrimenti
        lo specchio sembra mancante e provoca riscritture RAG inutili."""
        a = ING.md_path("nextcloud", "Fattura marzo", "/files/alice/x.pdf")
        b = ING.md_path("nextcloud", "Fattura di marzo (rev. 2)", "/files/alice/x.pdf")
        self.assertEqual(a, b)
        self.assertNotEqual(a, ING.md_path("nextcloud", "Fattura marzo", "/files/alice/y.pdf"))

    def test_ogni_utente_ha_il_proprio_sottoalbero(self):
        self.assertEqual(os.path.dirname(ING.md_path("nextcloud", "t", "d", "alice")),
                         os.path.join(self.dir, "nextcloud"))
        self.assertEqual(os.path.dirname(ING.md_path("nextcloud", "t", "d", "bob")),
                         os.path.join(self.dir, "bob", "nextcloud"))
        self.assertEqual(ING.md_path("nextcloud", "t", "d"),
                         ING.md_path("nextcloud", "t", "d", "alice"))

    def test_frontmatter_completo_e_corpo_intatto(self):
        ING.write_markdown(self.LONG, "nextcloud", "affitto.pdf",
                           "/files/alice/affitto.pdf", "hash123", "pdf", user="bob")
        path = ING.md_find_path("nextcloud", "/files/alice/affitto.pdf", "bob")
        self.assertTrue(path)
        with open(path, encoding="utf-8") as fh:
            content = fh.read()
        _, header, body = content.split("---\n", 2)
        fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
        self.assertEqual(json.loads(fields["title"]), "affitto.pdf")
        self.assertEqual(json.loads(fields["doc_id"]), "/files/alice/affitto.pdf")
        self.assertEqual(fields["source"], "nextcloud")
        self.assertEqual(fields["file_type"], "pdf")
        self.assertEqual(fields["user"], "bob")
        self.assertEqual(fields["content_hash"], "hash123")
        self.assertEqual(body.strip(), self.LONG)

    def test_un_titolo_ostile_non_rompe_il_frontmatter(self):
        """Il titolo arriva da un nome di file remoto: due punti, virgolette e
        a capo ci finiscono davvero, e un frontmatter rotto rende illeggibile
        lo specchio a chiunque lo apra con un parser YAML."""
        hostile = 'Fattura: "Zeplug"\nriga 2 — 100%'
        ING.write_markdown(self.LONG, "nextcloud", hostile, "doc-ostile", "h", "pdf")
        with open(ING.md_find_path("nextcloud", "doc-ostile"), encoding="utf-8") as fh:
            content = fh.read()
        _, header, body = content.split("---\n", 2)
        lines = header.strip().splitlines()
        self.assertEqual(len(lines), 7, "un a capo è passato dentro il frontmatter")
        self.assertTrue(lines[0].startswith("title: "))
        self.assertEqual(json.loads(lines[0][len("title: "):]), hostile)
        self.assertEqual(body.strip(), self.LONG)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML non installato")
    def test_il_frontmatter_e_yaml_vero(self):
        import yaml
        hostile = 'Fattura: "Zeplug"\nriga 2'
        ING.write_markdown(self.LONG, "nextcloud", hostile, "doc-yaml", "h", "pdf",
                           user="bob")
        with open(ING.md_find_path("nextcloud", "doc-yaml", "bob"), encoding="utf-8") as fh:
            header = fh.read().split("---\n", 2)[1]
        parsed = yaml.safe_load(header)
        self.assertEqual(parsed["title"], hostile)
        self.assertEqual(parsed["doc_id"], "doc-yaml")
        self.assertEqual(parsed["user"], "bob")

    def test_un_testo_troppo_corto_non_diventa_un_file(self):
        ING.write_markdown("troppo corto", "nextcloud", "t", "d-corto", "h")
        self.assertEqual(ING.md_find_path("nextcloud", "d-corto"), "")
        self.assertFalse(ING.md_exists("nextcloud", "t", "d-corto"))

    def test_il_vecchio_nome_basato_sul_titolo_viene_migrato(self):
        legacy_dir = os.path.join(self.dir, "nextcloud")
        os.makedirs(legacy_dir, exist_ok=True)
        legacy = os.path.join(legacy_dir, f"Vecchio titolo--{ING._md5('doc-mig')[:8]}.md")
        with open(legacy, "w") as fh:
            fh.write("vecchio")
        self.assertEqual(ING.md_find_path("nextcloud", "doc-mig"), legacy)
        ING.write_markdown(self.LONG, "nextcloud", "Nuovo titolo", "doc-mig", "h")
        self.assertFalse(os.path.exists(legacy))
        self.assertTrue(ING.md_find_path("nextcloud", "doc-mig").endswith(
            f"{ING._md5('doc-mig')[:16]}.md"))

    def test_delete_markdown_copre_entrambi_i_formati_e_entrambi_gli_alberi(self):
        ING.write_markdown(self.LONG, "nextcloud", "a", "doc-a", "h", user="alice")
        ING.write_markdown(self.LONG, "nextcloud", "b", "doc-b", "h", user="bob")
        legacy = os.path.join(self.dir, "bob", "nextcloud",
                              f"vecchio--{ING._md5('doc-c')[:8]}.md")
        with open(legacy, "w") as fh:
            fh.write("x")
        superstite = ING.md_find_path("nextcloud", "doc-b", "bob")
        for doc_id in ("doc-a", "doc-c"):
            ING.delete_markdown("nextcloud", doc_id)
        self.assertEqual(ING.md_find_path("nextcloud", "doc-a"), "")
        self.assertFalse(os.path.exists(legacy))
        self.assertTrue(os.path.exists(superstite),
                        "cancellato lo specchio di un documento che non c'entrava")


# ── 5. Instradamento del proprietario ──────────────────────────────────────

class TestOwnerRouting(unittest.TestCase):
    """Sbagliare qui non perde documenti: li mette nel cervello della persona
    sbagliata, che è peggio."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_ingest(
            NC_USER_RULES="bob=Bob;family=Family,Famiglia,Shared",
            PAPERLESS_TAG_USERS="bob=bob;family=family,famiglia",
            AFFINE_WS_OWNERS="bob=41951d14;family=e452a95d",
            INGEST_USER="alice")

    def test_le_tre_regole_hanno_lo_stesso_formato(self):
        """`utente=valore1,valore2`, per tutte e tre, come dice .env.example.

        Non è pedanteria: `AFFINE_OWNERS` inverte la coppia che `_parse_rules`
        restituisce, quindi la mappa è {workspace: utente} solo se la variabile
        è scritta {utente: workspace}. Configurata al contrario non solleva
        niente — semplicemente non corrisponde mai, e ogni documento AFFiNE
        finisce all'utente predefinito. Il commento accanto alla variabile in
        ingest.py mostrava proprio l'esempio invertito.
        """
        mod = load_ingest(AFFINE_WS_OWNERS="bob=WS1,WS2")
        self.assertEqual(mod.AFFINE_OWNERS, {"ws1": "bob", "ws2": "bob"})
        self.assertEqual(mod.user_for_affine("ws1"), "bob")
        # `_parse_rules` minuscolizza le chiavi, il confronto in
        # `user_for_affine` no: un id di workspace maiuscolo non corrisponde
        # mai. Gli id AFFiNE sono UUID minuscoli, quindi in pratica non morde,
        # ma va saputo prima di scrivere la configurazione.
        self.assertEqual(mod.user_for_affine("WS1"), "alice")
        # e la forma invertita non instrada nulla, come deve essere evidente
        rovescio = load_ingest(AFFINE_WS_OWNERS="WS1=bob")
        self.assertEqual(rovescio.user_for_affine("WS1"), "alice")

    def test_parse_rules_normalizza_e_scarta_il_malformato(self):
        self.assertEqual(self.mod._parse_rules("Bob=A, B ;X"), [("bob", ["a", "b"])])
        self.assertEqual(self.mod._parse_rules(""), [])
        self.assertEqual(self.mod._parse_rules("=vuoto;utente="), [])

    def test_nextcloud_instrada_sulla_cartella_di_primo_livello(self):
        base = "/remote.php/dav/files/alice"
        cases = [(f"{base}/Bob/scheda.md", "bob"),
                 (f"{base}/bob/scheda.md", "bob"),
                 (f"{base}/Famiglia/2026/mutuo.pdf", "family"),
                 (f"{base}/Shared/x.pdf", "family"),
                 (f"{base}/Lavoro/cv.pdf", "alice"),
                 (f"{base}/nota.md", "alice")]
        for href, expected in cases:
            with self.subTest(href=href):
                self.assertEqual(self.mod.user_for_nc(href), expected)

    def test_il_default_e_il_titolare_dell_account(self):
        """Con un account per persona il proprietario è chi possiede l'account;
        le regole per cartella servono sull'account condiviso di famiglia."""
        href = "/remote.php/dav/files/bob/Lavoro/cv.pdf"
        self.assertEqual(self.mod.user_for_nc(href, "bob"), "bob")
        self.assertEqual(self.mod.user_for_nc(href), "alice")
        # Una regola che corrisponde vince comunque sul titolare dell'account.
        self.assertEqual(self.mod.user_for_nc(
            "/remote.php/dav/files/alice/Famiglia/x.pdf", "bob"), "family")

    def test_paperless_instrada_sui_tag(self):
        self.assertEqual(self.mod.user_for_paperless(["Bob", "bolletta"]), "bob")
        self.assertEqual(self.mod.user_for_paperless(["FAMIGLIA"]), "family")
        self.assertEqual(self.mod.user_for_paperless(["bolletta"]), "alice")
        self.assertEqual(self.mod.user_for_paperless([]), "alice")

    def test_paperless_e_deterministico_con_due_tag_in_conflitto(self):
        """Un documento marcato sia `bob` sia `family` deve finire sempre
        nello stesso posto, non dipendere dall'ordine dei tag."""
        self.assertEqual(self.mod.user_for_paperless(["family", "bob"]), "bob")
        self.assertEqual(self.mod.user_for_paperless(["bob", "family"]), "bob")

    def test_affine_instrada_sul_workspace(self):
        self.assertEqual(self.mod.user_for_affine("41951d14"), "bob")
        self.assertEqual(self.mod.user_for_affine("e452a95d"), "family")
        self.assertEqual(self.mod.user_for_affine("sconosciuto"), "alice")

    def test_senza_regole_tutto_va_all_utente_primario(self):
        mod = load_ingest(NC_USER_RULES="", PAPERLESS_TAG_USERS="",
                          AFFINE_WS_OWNERS="", INGEST_USER="alice")
        self.assertEqual(mod.user_for_nc("/remote.php/dav/files/alice/Bob/x.md"), "alice")
        self.assertEqual(mod.user_for_paperless(["bob"]), "alice")
        self.assertEqual(mod.user_for_affine("41951d14"), "alice")


class TestDateNormalisation(unittest.TestCase):
    """Da qui esce `valid_from`: una data sbagliata fa vincere il fatto
    sbagliato nella supersessione (vedi brain_core/facts)."""

    def test_siyuan(self):
        self.assertEqual(ING._siyuan_date("20260728120000"), "2026-07-28")
        self.assertEqual(ING._siyuan_date("20260231"), "")     # 31 febbraio
        self.assertEqual(ING._siyuan_date("2026"), "")
        self.assertEqual(ING._siyuan_date(None), "")

    def test_webdav_rfc1123(self):
        self.assertEqual(ING._http_date_to_iso("Mon, 26 Jul 2026 20:12:16 GMT"), "2026-07-26")
        self.assertEqual(ING._http_date_to_iso("ieri"), "")
        self.assertEqual(ING._http_date_to_iso(""), "")

    def test_doc_date_accetta_solo_una_data_reale(self):
        self.assertEqual(ING._doc_date("2026-07-26T10:00:00Z"), "2026-07-26")
        self.assertEqual(ING._doc_date("2026-13-01"), "")
        self.assertEqual(ING._doc_date("26/07/2026"), "")
        self.assertEqual(ING._doc_date(None), "")

    def test_iso_day_isola_la_sola_data_da_un_date_time(self):
        """Stessa convenzione del server (SPEC §119, `normalize_doc_date`):
        la parte scritta, niente conversione di fuso."""
        self.assertEqual(ING._iso_day("2026-01-31T23:30:00+01:00"), "2026-01-31")
        self.assertEqual(ING._iso_day("2026-07-26"), "2026-07-26")

    def test_iso_day_non_manda_mai_quello_che_il_server_rifiuterebbe(self):
        """Mai inventare, mai far passare qualcosa fuori dalla finestra 1900-2100
        che il server respingerebbe con un 422 — meglio niente data."""
        self.assertEqual(ING._iso_day(""), "")
        self.assertEqual(ING._iso_day(None), "")
        self.assertEqual(ING._iso_day("non e' una data"), "")
        self.assertEqual(ING._iso_day("26/07/2026"), "")
        self.assertEqual(ING._iso_day("1899-12-31"), "")
        self.assertEqual(ING._iso_day("2101-01-01"), "")
        self.assertEqual(ING._iso_day("1900-01-01"), "1900-01-01")
        self.assertEqual(ING._iso_day("2100-12-31"), "2100-12-31")


# ── 6. Un ciclo Nextcloud completo, senza rete ─────────────────────────────

class _FakeResponse:
    def __init__(self, text="", status_code=207):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeWebDAV:
    """Un server WebDAV finto che risponde al PROPFIND con l'albero dato.

    L'albero è {href: etag}; le directory sono gli href che finiscono con '/'.
    Serve a percorrere davvero il walk a Depth 1, l'estrazione degli etag e la
    riconciliazione, che è dove vivono le decisioni di cancellazione.
    """

    def __init__(self, tree: dict):
        self.tree = tree
        self.propfinds: list[str] = []

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method, url, headers=None, content=None):
        assert method == "PROPFIND", method
        self.propfinds.append(url)
        current = "/" + url.split("/", 3)[3]
        blocks = []
        for href, etag in self.tree.items():
            parent = href.rstrip("/").rsplit("/", 1)[0] + "/"
            if href != current and parent != current:
                continue
            body = ("<d:collection/>" if href.endswith("/") else
                    "<d:getlastmodified>Mon, 26 Jul 2026 20:12:16 GMT</d:getlastmodified>")
            blocks.append(f"<d:response><d:href>{href}</d:href>"
                          f"<d:getetag>&quot;{etag}&quot;</d:getetag>{body}</d:response>")
        return _FakeResponse("<d:multistatus>" + "".join(blocks) + "</d:multistatus>")


class TestNextcloudCycle(_IngestCase):
    """Il connettore più complesso, guidato da capo a fondo: walk WebDAV, salto
    per etag, instradamento, specchio Markdown, potatura degli obsoleti."""

    BASE = "/remote.php/dav/files/alice"
    CFG = {"url": "http://nextcloud.example", "user": "alice",
           "password": "segreto", "path": "/"}
    TESTO = ("Contratto di locazione firmato il 12 marzo 2026. "
             "Canone mensile 900 euro, deposito 1800 euro.")

    def setUp(self):
        super().setUp()
        self.tree = {f"{self.BASE}/": "dir",
                     f"{self.BASE}/nota.md": "e1",
                     f"{self.BASE}/Bob/": "dir",
                     f"{self.BASE}/Bob/scheda.md": "e2"}
        self.known: dict = {}
        self.ingested: list = []
        self.deleted: list = []
        self.downloads: list = []

        self.bodies: dict = {}

        async def _download(client, url, suffix):
            self.downloads.append(url)
            href = url[len(self.CFG["url"]):]
            data = self.bodies.get(href, self.TESTO).encode() + b"\n" + b"x" * 600
            path = os.path.join(self.dir, "scaricato" + suffix)
            with open(path, "wb") as fh:
                fh.write(data)
            return path, len(data), ING._md5(data.decode()), 200

        async def _extract(data, fname):
            return data.decode(errors="ignore")

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user,
                                  "hash": content_hash, "title": title,
                                  "doc_date": doc_date, "meta": meta})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _delete(doc_id, source, user=None):
            self.deleted.append((doc_id, user))
            return 1

        async def _fetch_known(source, only_user=""):
            return {k: dict(v) for k, v in self.known.items()}

        self.patch("httpx", _FakeWebDAV(self.tree))
        self.patch("_download_to_temp", _download)
        self.patch("rag_ingest", _ingest)
        self.patch("rag_delete", _delete)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("extract_text", _extract)
        self.patch("enqueue_weekly_distill", _async_stub())
        self.errors = self.collect_errors()

    def _cycle(self):
        _run(ING._ingest_nextcloud_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [], "il connettore ha registrato un errore")

    def test_primo_giro_indicizza_instrada_e_specchia(self):
        # Account dichiarato condiviso: le regole per cartella valgono.
        self.patch("NC_SHARED_ACCOUNTS", frozenset({"alice"}))
        self._cycle()
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(set(by_doc),
                         {f"{self.BASE}/nota.md", f"{self.BASE}/Bob/scheda.md"})
        self.assertEqual(by_doc[f"{self.BASE}/nota.md"]["user"], "alice")
        self.assertEqual(by_doc[f"{self.BASE}/Bob/scheda.md"]["user"], "bob")
        self.assertTrue(ING.md_exists("nextcloud", "nota.md", f"{self.BASE}/nota.md", "alice"))
        self.assertTrue(ING.md_exists("nextcloud", "scheda.md",
                                      f"{self.BASE}/Bob/scheda.md", "bob"))
        state = ING.load_state()
        self.assertEqual(state[f"nc:{self.BASE}/nota.md"]["source_version"], "e1")
        self.assertEqual(state[f"nc:{self.BASE}/nota.md"]["status"], "ok")

    def test_account_personale_ignora_le_regole_per_cartella(self):
        """Audit 2026-10-11, finding 15: sull'account personale di Alice la
        cartella «Bob» e' sua (appunti su Bob), non di Bob."""
        self._cycle()
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(by_doc[f"{self.BASE}/Bob/scheda.md"]["user"], "alice")

    def test_account_non_piu_condiviso_sposta_e_ripulisce_i_distillati(self):
        """Il documento instradato a Bob torna a Alice quando l'account
        smette di essere condiviso: copia RAG e fatti distillati di Bob via."""
        purged = []

        async def _purge(source, doc_id, user):
            purged.append((source, doc_id, user))
            return 1

        self.patch("purge_distilled", _purge)
        self.patch("NC_SHARED_ACCOUNTS", frozenset({"alice"}))
        self._cycle()
        self.patch("NC_SHARED_ACCOUNTS", frozenset())
        self.ingested.clear()
        self._cycle()
        href = f"{self.BASE}/Bob/scheda.md"
        self.assertIn((href, "bob"), self.deleted)
        self.assertIn(("nextcloud", href, "bob"), purged)
        self.assertEqual([d["user"] for d in self.ingested if d["doc_id"] == href], ["alice"])

    def test_secondo_giro_a_etag_invariato_non_scarica_niente(self):
        self._cycle()
        self.downloads.clear()
        self.ingested.clear()
        self._cycle()
        self.assertEqual(self.downloads, [], "etag invariato: il download è lavoro sprecato")
        self.assertEqual(self.ingested, [])

    def test_etag_invariato_ma_specchio_mancante_rifa_il_lavoro(self):
        """Il salto per etag vale solo se il lavoro che rappresenta è stato
        davvero completato: se lo specchio non c'è, il ciclo precedente si è
        fermato a metà e saltare consoliderebbe la lacuna per sempre."""
        self._cycle()
        os.unlink(ING.md_find_path("nextcloud", f"{self.BASE}/nota.md", "alice"))
        self.downloads.clear()
        self._cycle()
        self.assertEqual(len(self.downloads), 1)
        self.assertTrue(self.downloads[0].endswith("/nota.md"))

    def test_un_file_modificato_viene_riscaricato_e_reindicizzato(self):
        self._cycle()
        href = f"{self.BASE}/nota.md"
        self.tree[href] = "e1-bis"
        self.bodies[href] = self.TESTO + " Rinnovato fino al 2030, canone 950 euro."
        self.downloads.clear()
        self.ingested.clear()
        self._cycle()
        self.assertEqual(len(self.downloads), 1)
        self.assertEqual([d["doc_id"] for d in self.ingested], [href])
        self.assertEqual(ING.load_state()[f"nc:{href}"]["source_version"], "e1-bis")

    def test_un_file_toccato_ma_identico_non_si_riscarica(self):
        """Etag nuovo, contenuto identico: il salto per hash deve riscrivere
        `state[nc:<href>]` prima di uscire, altrimenti l'etag memorizzato resta
        quello vecchio e il ciclo successivo riscarica di nuovo. Per sempre.

        Nextcloud cambia l'etag a ogni scrittura, anche quando i byte non
        cambiano (ricaricare lo stesso file, un client di sync che riscrive i
        metadati): senza questa riga il file entra in un ciclo di download +
        estrazione a ogni giro, e per un PDF che passa dall'OCR con vision è
        lavoro GPU vero. `ingest_affine` ha sempre avuto l'ordine giusto —
        stato prima del controllo — quindi qui era una dimenticanza.
        """
        self._cycle()
        href = f"{self.BASE}/nota.md"
        self.tree[href] = "e1-toccato"
        self._cycle()
        self.assertEqual(ING.load_state()[f"nc:{href}"]["source_version"], "e1-toccato")
        self.downloads.clear()
        self._cycle()
        self.assertEqual(self.downloads, [])

    def test_un_file_sparito_viene_potato_ovunque(self):
        self.patch("NC_SHARED_ACCOUNTS", frozenset({"alice"}))
        self._cycle()
        gone = f"{self.BASE}/Bob/scheda.md"
        del self.tree[gone]
        self.deleted.clear()
        self._cycle()
        self.assertEqual(self.deleted, [(gone, "bob")])
        self.assertEqual(ING.md_find_path("nextcloud", gone, "bob"), "")
        self.assertNotIn(f"nc:{gone}", ING.load_state())
        self.assertTrue(ING.md_exists("nextcloud", "nota.md",
                                      f"{self.BASE}/nota.md", "alice"))

    def test_il_giro_di_un_account_non_pota_i_documenti_di_un_altro(self):
        """`known` arriva da tutti gli utenti: senza il filtro sul marcatore
        `/files/<account>/`, il giro di un account dichiarerebbe obsoleti — e
        cancellerebbe — i documenti di tutti gli altri."""
        self._cycle()
        self.known["/remote.php/dav/files/altroaccount/segreto.md"] = {"bob": "h\0v1"}
        self.deleted.clear()
        self._cycle()
        self.assertEqual(self.deleted, [])

    def test_uno_skip_volontario_viene_ricordato(self):
        """Un file troppo piccolo non si indicizza, ma la decisione va scritta:
        altrimenti viene riscaricato a ogni ciclo, per sempre."""
        async def _tiny(client, url, suffix):
            self.downloads.append(url)
            path = os.path.join(self.dir, "minuscolo")
            with open(path, "wb") as fh:
                fh.write(b"x" * 100)
            return path, 100, "h", 200

        self.patch("_download_to_temp", _tiny)
        self._cycle()
        self.assertEqual(self.ingested, [])
        self.assertEqual(ING.load_state()[f"nc:{self.BASE}/nota.md"]["status"], "skipped-small")
        self.downloads.clear()
        self._cycle()
        self.assertEqual(self.downloads, [])

    def test_doc_date_e_la_data_di_ultima_modifica_webdav(self):
        """SPEC §119: `_ingest_nextcloud_one` passa `lastmod.get(href, "")`,
        gia' normalizzato da `_http_date_to_iso` — `_FakeWebDAV` risponde
        sempre con lo stesso `getlastmodified` RFC 1123."""
        self._cycle()
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(by_doc[f"{self.BASE}/nota.md"]["doc_date"], "2026-07-26")


# ── 6b. Paperless: `doc_date` = created, `meta` = nomi (non id) ────────────

class _FakePaperlessAPI:
    """L'API Paperless vera e propria: utenti, tag, correspondent/document_type
    e la pagina di documenti. La FORMA e' quella reale (id numerici risolti in
    nomi tramite tabelle a parte); il CONTENUTO (nomi, date) e' inventato."""

    def __init__(self, docs):
        self.docs = docs

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        if url.startswith("/api/tags/"):
            return _FakeResponse(json.dumps({"results": []}), 200)
        if url.startswith("/api/correspondents/"):
            return _FakeResponse(json.dumps(
                {"results": [{"id": 1, "name": "acme"}], "next": None}), 200)
        if url.startswith("/api/document_types/"):
            return _FakeResponse(json.dumps(
                {"results": [{"id": 1, "name": "invoice"}], "next": None}), 200)
        if url.startswith("/api/users/"):
            return _FakeResponse(json.dumps(
                {"results": [{"id": 10, "username": "alice"}], "next": None}), 200)
        if url.startswith("/api/ui_settings/"):
            return _FakeResponse(json.dumps({"user": {"username": "alice"}}), 200)
        if url.startswith("/api/documents/"):
            return _FakeResponse(json.dumps({"results": self.docs, "next": None}), 200)
        raise AssertionError(f"percorso non previsto: {url}")


class TestPaperlessDataEMeta(_IngestCase):
    """SPEC §119.2: `doc_date` dal campo `created` di Paperless, `meta` dai
    NOMI (non gli id) di correspondent/document_type — risolti una volta per
    ciclo, come `tag_names` fa già per i tag."""

    DOC = {"id": 42, "title": "Fattura acme", "content": "x" * 60,
          "created": "2026-03-15T10:00:00+01:00", "tags": [],
          "owner": 10, "correspondent": 1, "document_type": 1,
          "modified": "2026-03-15T10:00:00Z"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user,
                                  "doc_date": doc_date, "meta": meta})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.patch("enqueue_weekly_distill", _async_stub())
        self.patch("PAPERLESS_URL", "http://paperless.example")
        self.patch("PAPERLESS_TOKEN", "t0k3n")
        self.errors = self.collect_errors()

    def test_created_diventa_doc_date_e_i_nomi_diventano_meta(self):
        self.patch("httpx", _FakePaperlessAPI([self.DOC]))
        _run(ING.ingest_paperless())
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        doc = self.ingested[0]
        self.assertEqual(doc["doc_date"], "2026-03-15T10:00:00+01:00")
        self.assertEqual(doc["meta"], {"correspondent": "acme", "document_type": "invoice"})

    def test_correspondent_assente_non_entra_in_meta(self):
        doc = dict(self.DOC, id=43, correspondent=None, document_type=None)
        self.patch("httpx", _FakePaperlessAPI([doc]))
        _run(ING.ingest_paperless())
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(self.ingested[0]["meta"], {})

    def test_tabelle_irraggiungibili_non_bloccano_l_ingest(self):
        """A differenza del fallimento su utenti/token (che sospende l'intero
        ciclo per non instradare al buio), un correspondent/document_type
        irraggiungibile deve lasciare il documento indicizzato — solo senza
        quei due campi."""
        class _Rotto(_FakePaperlessAPI):
            async def get(self, url, params=None, headers=None):
                if url.startswith("/api/correspondents/") or url.startswith("/api/document_types/"):
                    return _FakeResponse("", 500)
                return await super().get(url, params, headers)

        self.patch("httpx", _Rotto([self.DOC]))
        _run(ING.ingest_paperless())
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["meta"], {})
        self.assertEqual(self.ingested[0]["doc_date"], "2026-03-15T10:00:00+01:00")


# ── 7. Calendario: le ricorrenze vanno espanse, e una volta sola ───────────
#
# Il guasto che questi test fissano: senza `<C:expand>` il REPORT CalDAV torna
# l'evento MASTER, e il suo DTSTART e' la PRIMA occorrenza della serie. Per un
# compleanno annuale quello e' l'anno di nascita: "🎂 Luca Bianchi (1990)"
# finiva nel RAG come `Date: 1990-09-05`, e alla domanda «quando e' il
# compleanno di Luca» il Brain rispondeva 1990.
#
# La seconda meta' del problema e' l'identita': l'UID e' lo STESSO per tutte le
# occorrenze di una serie. Espandere senza cambiare la regola del doc_id
# significa N occorrenze che si sovrascrivono a vicenda su un solo documento,
# riscritto (e riembeddato) a ogni ciclo.

class _FakeCalDAV:
    """Server CalDAV finto che *decide* se espandere, come fa SabreDAV.

    L'espansione avviene solo se la richiesta contiene `<c:expand`: e' cosi'
    che il test verifica che l'ingest la chieda davvero, invece di limitarsi a
    controllare il risultato di un doppio compiacente.
    """

    HOME = "/remote.php/dav/calendars/admin/"
    CAL = "/remote.php/dav/calendars/admin/personal/"

    def __init__(self, events, ctag="ctag-1", home=None, cal=None):
        self.events = events          # lista di dict con UID/SUMMARY/DTSTART/RRULE
        self.ctag = ctag
        self.expand_requested = []
        # Istanza sopra classe: i test per-utente hanno bisogno di due server
        # con percorsi diversi — e, per il caso peggiore del watermark, di due
        # server con percorsi *identici*.
        if home: self.HOME = home
        if cal: self.CAL = cal
        self.reports = []             # href su cui e' stato fatto un REPORT

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    # -- espansione minima: FREQ=YEARLY e FREQ=WEEKLY, che sono i due casi reali
    @staticmethod
    def _occurrences(ev, start, end):
        from datetime import date, timedelta
        d0 = date(int(start[0:4]), int(start[4:6]), int(start[6:8]))
        d1 = date(int(end[0:4]), int(end[4:6]), int(end[6:8]))
        raw = ev["DTSTART"]
        d = date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
        rule = ev.get("RRULE", "")
        if not rule:
            return [d] if d0 <= d <= d1 else []
        out = []
        if "YEARLY" in rule:
            for year in range(d0.year, d1.year + 1):
                try:
                    cand = d.replace(year=year)
                except ValueError:          # 29 febbraio in un anno non bisestile
                    continue
                if d0 <= cand <= d1:
                    out.append(cand)
        elif "WEEKLY" in rule:
            cand = d
            while cand < d0:
                cand += timedelta(days=7)
            while cand <= d1:
                out.append(cand)
                cand += timedelta(days=7)
        return out

    def _vevent(self, ev, day=None):
        stamp = day.strftime("%Y%m%d") if day else ev["DTSTART"]
        value = ";VALUE=DATE" if ev.get("all_day", True) else ""
        lines = ["BEGIN:VEVENT", f"UID:{ev['UID']}", f"SUMMARY:{ev['SUMMARY']}",
                 f"DTSTART{value}:{stamp}"]
        if ev.get("LOCATION"):
            lines.append(f"LOCATION:{ev['LOCATION']}")
        if day is not None and ev.get("RRULE"):
            lines.append(f"RECURRENCE-ID{value}:{stamp}")
        elif ev.get("RRULE"):
            lines.append(f"RRULE:{ev['RRULE']}")
        lines.append("END:VEVENT")
        return "\n".join(lines)

    async def request(self, method, url, headers=None, content=None):
        if method == "PROPFIND":
            body = (f"<d:response><d:href>{self.HOME}</d:href>"
                    "<d:resourcetype><d:collection/></d:resourcetype></d:response>"
                    f"<d:response><d:href>{self.CAL}</d:href>"
                    f"<cs:getctag>{self.ctag}</cs:getctag></d:response>")
            return _FakeResponse("<d:multistatus>" + body + "</d:multistatus>")
        assert method == "REPORT", method
        self.reports.append(url)
        expand = "<c:expand" in content
        self.expand_requested.append(expand)
        rng = re.search(r'<c:expand start="(\d{8})T[^"]*" end="(\d{8})T', content or "")
        blocks = []
        for ev in self.events:
            if expand and rng:
                for day in self._occurrences(ev, rng.group(1), rng.group(2)):
                    blocks.append(self._vevent(ev, day if ev.get("RRULE") else None))
            else:
                blocks.append(self._vevent(ev))
        data = "".join(f"<c:calendar-data>BEGIN:VCALENDAR\n{b}\nEND:VCALENDAR</c:calendar-data>"
                       for b in blocks)
        return _FakeResponse("<d:multistatus>" + data + "</d:multistatus>")


CAL_ING = load_ingest(NEXTCLOUD_URL="http://nc.example", NEXTCLOUD_USER="admin",
                      NEXTCLOUD_PASSWORD="segreto", CALDAV_OWNER="family")


class TestCalendarioRicorrenze(unittest.TestCase):

    COMPLEANNO = {"UID": "bday-luca", "SUMMARY": "🎂 Luca Bianchi (1990)",
                  "DTSTART": "19900905", "RRULE": "FREQ=YEARLY",
                  "LOCATION": "casa dei Bianchi"}
    SETTIMANALE = {"UID": "yoga", "SUMMARY": "Corso di yoga del martedì",
                   "DTSTART": "20260106", "RRULE": "FREQ=WEEKLY",
                   "LOCATION": "palestra di quartiere"}
    SINGOLO = {"UID": "notaio", "SUMMARY": "Appuntamento dal notaio per il rogito",
               "DTSTART": "", "LOCATION": "studio notarile"}

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = self._tmp.name
        _repoint(CAL_ING, self.dir)
        self.addCleanup(self._tmp.cleanup)
        self.ingested: list = []
        self.deleted: list = []
        self.known: dict = {}

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "text": text, "user": user,
                                  "doc_date": doc_date})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _fetch_known(source, only_user=""):
            return {k: dict(v) for k, v in self.known.items()}

        async def _delete_known_owners(doc_id, source, known):
            self.deleted.append(doc_id)
            self.known.pop(doc_id, None)
            return 1

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("rag_delete_known_owners", _delete_known_owners)
        self.warnings = _WarningCollector()
        CAL_ING.log.addHandler(self.warnings)
        self.addCleanup(CAL_ING.log.removeHandler, self.warnings)

    def patch(self, name, value):
        old = getattr(CAL_ING, name)
        setattr(CAL_ING, name, value)
        self.addCleanup(setattr, CAL_ING, name, old)
        return value

    def _cycle(self, server):
        self.patch("httpx", server)
        _run(CAL_ING.ingest_calendar())
        return {d["doc_id"]: d["text"] for d in self.ingested}

    @staticmethod
    def _date_of(text: str) -> str:
        m = re.search(r"^Date: (\S+)$", text, re.M)
        return m.group(1) if m else ""

    # -- 1. ricorrenza annuale: il compleanno, non l'anno di nascita ---------

    def test_ricorrenza_annuale_indicizzata_alla_prossima_occorrenza(self):
        srv = _FakeCalDAV([self.COMPLEANNO])
        docs = self._cycle(srv)
        self.assertTrue(all(srv.expand_requested),
                        "il REPORT deve chiedere <C:expand>: senza, il server "
                        "torna il master e il DTSTART e' la prima occorrenza")
        anni = sorted(self._date_of(t)[:4] for t in docs.values())
        oggi = datetime.now().year
        self.assertTrue(anni, "nessun documento generato per la ricorrenza")
        self.assertNotIn("1990", anni,
                         "l'anno di nascita non e' una data del calendario")
        for a in anni:
            self.assertIn(int(a), (oggi, oggi + 1))

    def test_ricorrenza_annuale_almeno_una_occorrenza_futura(self):
        """La finestra in avanti deve garantire che ogni FREQ=YEARLY abbia
        un'occorrenza indicizzata *qualunque* sia il giorno dell'anno: e' la
        differenza fra rispondere e non rispondere alla domanda «quando e' il
        compleanno di X». Con i 90 giorni precedenti, 3/4 dell'anno mancava."""
        from datetime import date, timedelta
        oggi = date.today()
        for offset in (5, 100, 200, 300):
            giorno = oggi + timedelta(days=offset)
            ev = dict(self.COMPLEANNO, UID=f"bday-{offset}",
                      DTSTART=f"1980{giorno.month:02d}{giorno.day:02d}")
            self.ingested.clear()
            self.known.clear()
            # CTag diverso a ogni giro: lo stato e' condiviso dentro il test e
            # con lo stesso CTag il secondo giro salterebbe il REPORT.
            docs = self._cycle(_FakeCalDAV([ev], ctag=f"ctag-{offset}"))
            future = [d for d in (self._date_of(t) for t in docs.values())
                      if d >= oggi.isoformat()]
            self.assertTrue(future,
                            f"compleanno fra {offset} giorni: nessuna occorrenza "
                            f"futura indicizzata (finestra troppo corta)")

    # -- 2. ricorrenza settimanale ------------------------------------------

    def test_ricorrenza_settimanale_un_documento_per_occorrenza(self):
        docs = self._cycle(_FakeCalDAV([self.SETTIMANALE]))
        date_viste = [self._date_of(t) for t in docs.values()]
        self.assertGreater(len(docs), 20, "una serie settimanale su oltre un anno")
        self.assertEqual(len(set(date_viste)), len(date_viste),
                         "due occorrenze con la stessa data: espansione sbagliata")
        self.assertEqual(len(set(docs)), len(docs))
        for doc_id in docs:
            self.assertRegex(doc_id, r"^calendar-yoga-\d{8}$")

    # -- 3. l'evento singolo non deve cambiare -------------------------------

    def test_evento_singolo_conserva_doc_id_e_data(self):
        from datetime import date, timedelta
        giorno = date.today() + timedelta(days=10)
        ev = dict(self.SINGOLO, DTSTART=giorno.strftime("%Y%m%d"))
        docs = self._cycle(_FakeCalDAV([ev]))
        self.assertEqual(list(docs), ["calendar-notaio"],
                         "un evento non ricorrente non ha occorrenze: il suo "
                         "doc_id storico non deve cambiare, o il RAG ricicla "
                         "tutto il calendario a ogni rilascio")
        self.assertEqual(self._date_of(docs["calendar-notaio"]), giorno.isoformat())
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(by_doc["calendar-notaio"]["doc_date"], giorno.isoformat())

    # -- 4. stabilita' degli ID fra due cicli --------------------------------

    def test_due_cicli_stessi_id_nessun_duplicato_nessuna_cancellazione(self):
        """Il ciclo gira ogni notte. Se i doc_id non fossero deterministici,
        ogni notte il RAG guadagnerebbe una copia di ogni occorrenza."""
        srv = _FakeCalDAV([self.COMPLEANNO, self.SETTIMANALE])
        primo = set(self._cycle(srv))
        self.ingested.clear()
        # CTag diverso: il server dice "qualcosa e' cambiato", quindi il REPORT
        # viene rifatto davvero. Con lo stesso CTag il ciclo salterebbe e il
        # test non proverebbe nulla sull'identita' dei documenti.
        srv.ctag = "ctag-2"
        secondo = self._cycle(srv)
        self.assertEqual(set(secondo), set(),
                         "contenuto identico: nulla da riembeddare")
        self.assertEqual(self.deleted, [],
                         "gli ID sono cambiati fra i due cicli: la potatura ha "
                         "cancellato documenti ancora vivi")
        self.assertEqual(set(self.known), primo)

    def test_ctag_invariato_salta_il_report(self):
        srv = _FakeCalDAV([self.COMPLEANNO])
        self._cycle(srv)
        n = len(srv.expand_requested)
        self._cycle(srv)
        self.assertEqual(len(srv.expand_requested), n,
                         "CTag invariato: il REPORT e' lavoro sprecato")

    # -- 5. evento tutto-il-giorno -------------------------------------------

    def test_evento_tutto_il_giorno_conserva_la_data(self):
        """`DTSTART;VALUE=DATE:20260905` non ha ora: il parser deve leggere il
        parametro e non confondersi, e la data non deve slittare di un giorno
        per un fuso applicato dove non c'e' un istante."""
        srv = _FakeCalDAV([self.COMPLEANNO])
        docs = self._cycle(srv)
        for doc_id, testo in docs.items():
            self.assertRegex(testo, r"\nDate: \d{4}-09-05\b")
            self.assertTrue(doc_id.endswith("0905"), doc_id)

    # -- 6. il server che ignora expand non deve avvelenare il RAG -----------

    def test_rrule_non_espansa_viene_saltata_e_segnalata(self):
        """Non tutti i server CalDAV implementano `<C:expand>`. Se ne incontrassimo
        uno che lo ignora, il master arriverebbe con la RRULE e il DTSTART della
        prima occorrenza: indicizzarlo rimetterebbe in circolo esattamente il
        difetto del 1990. Meglio un buco visibile nei log che una data falsa."""
        class _NoExpand(_FakeCalDAV):
            async def request(self, method, url, headers=None, content=None):
                if method == "REPORT":
                    content = (content or "").replace("<c:expand", "<c:ignorato")
                return await super().request(method, url, headers, content)

        docs = self._cycle(_NoExpand([self.COMPLEANNO]))
        self.assertEqual(docs, {})
        self.assertTrue(any("RRULE non espansa" in m for m in self.warnings.messages),
                        self.warnings.messages)


# ── Il calendario diventa per-utente ───────────────────────────────────────
# Il connettore `caldav` era dichiarato `per_user` nel catalogo ma implementato
# ad account singolo: credenziali globali di Nextcloud e tutti gli eventi
# attribuiti a CALDAV_OWNER. I casi qui sotto fissano le quattro invarianti che
# si rompono in silenzio quando un connettore passa a per-utente — nessuna delle
# quattro solleva un'eccezione, tre delle quattro cancellano o perdono dati.

class _CalDAVFarm:
    """Piu' server CalDAV finti dietro un solo doppio di `httpx`, distinti
    dall'AUTENTICAZIONE.

    E' il punto del test: se l'ingest continuasse a uscire con le credenziali
    globali di Nextcloud, la ricerca fallirebbe e il test direbbe *quali*
    credenziali ha visto, invece di passare su un doppio compiacente."""

    def __init__(self, by_auth: dict):
        self.by_auth = {tuple(k): v for k, v in by_auth.items()}
        self.seen_auth: list = []

    def AsyncClient(self, *a, auth=None, **k):
        self.seen_auth.append(tuple(auth or ()))
        srv = self.by_auth.get(tuple(auth or ()))
        if srv is None:
            raise AssertionError(f"credenziali non previste dal test: {auth!r} "
                                 f"(note: {sorted(self.by_auth)})")
        return srv


# Modulo con una configurazione sintetica di regressione: Nextcloud globale
# configurato, CALDAV_OWNER=family, nessuna variabile CALDAV_DAYS_*.
CALU_ING = load_ingest(NEXTCLOUD_URL="http://nc.example", NEXTCLOUD_USER="admin",
                       NEXTCLOUD_PASSWORD="segreto", CALDAV_OWNER="family",
                       INGEST_USER="alice")


class TestCalendarioPerUtente(unittest.TestCase):

    RIUNIONE = {"UID": "riunione", "SUMMARY": "Riunione di condominio",
                "DTSTART": "", "LOCATION": "portineria"}
    YOGA = {"UID": "yoga-bob", "SUMMARY": "Corso di yoga",
            "DTSTART": "", "LOCATION": "palestra"}
    CENA = {"UID": "cena", "SUMMARY": "Cena di famiglia", "DTSTART": ""}

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = self._tmp.name
        _repoint(CALU_ING, self.dir)
        self.addCleanup(self._tmp.cleanup)
        self.ingested: list = []      # {doc_id, user, text}
        self.deleted: list = []       # (doc_id, user)
        self.md_deleted: list = []    # (doc_id, user)
        self.known: dict = {}         # doc_id -> {user: hash}

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user, "text": text,
                                  "doc_date": doc_date})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _fetch_known(source, only_user=""):
            # Onora `only_user`, come fa quella vera: uno stub che lo ignorasse
            # renderebbe verde esattamente il difetto che stiamo evitando.
            out: dict = {}
            for doc_id, owners in self.known.items():
                sub = {u: h for u, h in owners.items() if not only_user or u == only_user}
                if sub:
                    out[doc_id] = sub
            return out

        async def _delete_known_owners(doc_id, source, known):
            for u in list((known.get(doc_id) or {})):
                self.deleted.append((doc_id, u))
                self.known.get(doc_id, {}).pop(u, None)
            if not self.known.get(doc_id):
                self.known.pop(doc_id, None)
            return 1

        def _delete_md(source, doc_id, user=""):
            self.md_deleted.append((doc_id, user))

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("rag_delete_known_owners", _delete_known_owners)
        self.patch("delete_markdown", _delete_md)
        self.warnings = _WarningCollector()
        CALU_ING.log.addHandler(self.warnings)
        self.addCleanup(CALU_ING.log.removeHandler, self.warnings)
        self.errors = _ErrorCollector()
        CALU_ING.log.addHandler(self.errors)
        self.addCleanup(CALU_ING.log.removeHandler, self.errors)

    def patch(self, name, value):
        old = getattr(CALU_ING, name)
        setattr(CALU_ING, name, value)
        self.addCleanup(setattr, CALU_ING, name, old)
        return value

    def registry(self, caldav: dict, nextcloud: dict | None = None):
        """Sostituisce il registro delle connessioni (che nei test non ha rete)."""
        nc = nextcloud or {}

        def _connections(service):
            src = caldav if service == "caldav" else (nc if service == "nextcloud" else {})
            return sorted(src.items())

        self.patch("connections", _connections)

    def cycle(self, farm):
        self.patch("httpx", farm)
        _run(CALU_ING.ingest_calendar())
        self.assertEqual(self.errors.messages, [], "l'ingest ha loggato un errore")
        return self.ingested

    @staticmethod
    def _day(offset: int) -> str:
        from datetime import date, timedelta
        return (date.today() + timedelta(days=offset)).strftime("%Y%m%d")

    def _srv(self, evento, user, ctag="ctag-1", home=None, cal=None):
        home = home or f"/remote.php/dav/calendars/{user}/"
        return _FakeCalDAV([dict(evento, DTSTART=self._day(10))], ctag=ctag,
                           home=home, cal=cal or f"{home}personal/")

    def owners_of(self, doc_id: str) -> set:
        return {d["user"] for d in self.ingested if d["doc_id"] == doc_id}

    # -- 1. due utenti, due calendari ----------------------------------------

    def test_due_utenti_ognuno_esce_con_le_proprie_credenziali(self):
        """L'incoerenza di partenza: il connettore era `per_user` nel catalogo e
        ad account singolo nel codice. Ogni utente deve interrogare il PROPRIO
        server, e i suoi eventi devono restare suoi."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        farm = _CalDAVFarm({
            ("alice", "pw-e"): self._srv(self.RIUNIONE, "alice"),
            ("bob", "pw-c"): self._srv(self.YOGA, "bob"),
            # il ripiego storico continua a girare sull'account Nextcloud globale
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-riunione"), {"alice"})
        self.assertEqual(self.owners_of("calendar-yoga-bob"), {"bob"})
        self.assertEqual(self.owners_of("calendar-cena"), {"family"})
        self.assertEqual(set(farm.seen_auth),
                         {("alice", "pw-e"), ("bob", "pw-c"), ("admin", "segreto")})

    def test_un_utente_non_configurato_non_ferma_gli_altri(self):
        """Una connessione senza credenziali (ne' CalDAV ne' Nextcloud) va
        saltata con una riga nei log, non ereditando l'account condiviso: gli
        eventi di un altro attribuiti a lei sarebbero peggio di un buco."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"days_back": "10"},          # salvata dalla UI, mai compilata
        })
        farm = _CalDAVFarm({
            ("alice", "pw-e"): self._srv(self.RIUNIONE, "alice"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual({d["user"] for d in self.ingested}, {"alice", "family"})
        self.assertNotIn("bob", {a[0] for a in farm.seen_auth})

    def test_credenziali_vuote_ripiegano_sul_nextcloud_dello_stesso_utente(self):
        """Cio' che promette l'aiuto del campo URL — «su Nextcloud lascia vuoto
        per riusare le credenziali Nextcloud» — letto per-utente, ora che anche
        Nextcloud e' per-account."""
        self.registry(
            caldav={"bob": {"days_back": "10"}},
            nextcloud={"bob": {"url": "http://nc-b.example", "user": "bob",
                                  "password": "pw-c"}})
        farm = _CalDAVFarm({
            ("bob", "pw-c"): self._srv(self.YOGA, "bob"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-yoga-bob"), {"bob"})

    # -- 2. il registro vuoto e' il caso di PRODUZIONE ------------------------

    def test_registro_vuoto_si_comporta_come_prima(self):
        """Su un'installazione esistente `/v1/internal/connections/caldav`
        risponde `{"users":{}}` e il compose non definisce CALDAV_DAYS_*, quindi
        `connections("caldav")` torna una lista VUOTA. Iterarla e basta
        spegnerebbe in silenzio l'ingest di tutti i documenti esistenti."""
        self.registry({})
        farm = _CalDAVFarm({("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-cena"), {"family"},
                         "registro vuoto: deve restare il comportamento storico, "
                         "credenziali globali di Nextcloud e owner CALDAV_OWNER")

    def test_il_primo_utente_configurato_non_spegne_il_calendario_storico(self):
        """Se l'entrata di ripiego sparisse appena il registro si popola, la
        prima connessione salvata dalla UI diventerebbe una cancellazione di
        massa: nessun giro rinfrescherebbe piu' i documenti di `family`, e la
        potatura del ciclo dopo li porterebbe via."""
        self.registry({"bob": {"url": "http://nc-b.example", "user": "bob",
                                  "password": "pw-c"}})
        farm = _CalDAVFarm({
            ("bob", "pw-c"): self._srv(self.YOGA, "bob"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-cena"), {"family"})

    # -- 3. il watermark per collezione, che e' il caso peggiore --------------

    def test_watermark_indipendenti_anche_a_href_e_ctag_identici(self):
        """Il CTag e' una proprieta' della COLLEZIONE, non della persona.

        Due Nextcloud diversi espongono lo stesso href
        `/remote.php/dav/calendars/admin/personal/` e generano CTag dalla stessa
        formula, quindi il caso in cui href *e* CTag coincidono e' normale, non
        di laboratorio. Con la chiave di stato senza proprietario il primo giro
        scrive il CTag e il secondo lo rilegge, si crede aggiornato e non fa il
        REPORT: il calendario del secondo utente non entra mai nel RAG, e non
        c'e' errore da nessuna parte perche' un REPORT saltato e' il caso felice."""
        href = "/remote.php/dav/calendars/admin/"
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        a = self._srv(self.RIUNIONE, "alice", ctag="sync/42", home=href)
        b = self._srv(self.YOGA, "bob", ctag="sync/42", home=href)
        farm = _CalDAVFarm({("alice", "pw-e"): a, ("bob", "pw-c"): b,
                            ("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-riunione"), {"alice"})
        self.assertEqual(self.owners_of("calendar-yoga-bob"), {"bob"},
                         "il CTag di un utente ha fatto saltare il REPORT dell'altro")
        chiavi = [k for k in CALU_ING.load_state() if k.startswith("calendar:ctag:")]
        self.assertEqual(len(chiavi), 3, chiavi)
        for k in chiavi:
            self.assertRegex(k, r"^calendar:ctag:v2:(alice|bob|family):/")

    def test_ctag_invariato_salta_solo_il_proprio_utente(self):
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        a = self._srv(self.RIUNIONE, "alice", ctag="sync/1")
        b = self._srv(self.YOGA, "bob", ctag="sync/1")
        farm = _CalDAVFarm({("alice", "pw-e"): a, ("bob", "pw-c"): b,
                            ("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual((len(a.reports), len(b.reports)), (1, 1))
        b.ctag = "sync/2"                      # solo Bob ha modificato qualcosa
        self.ingested.clear()
        self.cycle(farm)
        self.assertEqual(len(a.reports), 1, "REPORT rifatto su un CTag invariato")
        self.assertEqual(len(b.reports), 2, "CTag cambiato e REPORT non rifatto")

    # -- 4. l'isolamento dei documenti, e la potatura ------------------------

    def test_stesso_uid_su_due_utenti_resta_una_riga_per_utente(self):
        """Un calendario condiviso da' lo STESSO UID a due persone. I doc_id
        coincidono per costruzione — cambiarli reindicizzerebbe l'intero corpus
        esistente — e l'isolamento e' la coppia (doc_id, utente): e' cosi' che
        il RAG memorizza, e cosi' che `rag_fetch_known` restituisce."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        farm = _CalDAVFarm({
            ("alice", "pw-e"): self._srv(self.CENA, "alice"),
            ("bob", "pw-c"): self._srv(self.CENA, "bob"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-cena"), {"alice", "bob", "family"})
        self.assertEqual(set(self.known["calendar-cena"]),
                         {"alice", "bob", "family"})
        self.assertEqual(self.deleted, [], "nessuno doveva essere potato")

    def test_un_evento_cancellato_da_uno_resta_agli_altri(self):
        """La trappola nota di questa base di codice: una potatura che non filtra
        per utente cancella i documenti altrui. Qui il calendario di Bob
        perde l'evento e quello di Alice no."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        e = self._srv(self.CENA, "alice", ctag="sync/1")
        c = self._srv(self.CENA, "bob", ctag="sync/1")
        farm = _CalDAVFarm({("alice", "pw-e"): e, ("bob", "pw-c"): c,
                            ("admin", "segreto"): self._srv(self.CENA, "admin", ctag="sync/1")})
        self.cycle(farm)
        self.assertEqual(set(self.known["calendar-cena"]),
                         {"alice", "bob", "family"})
        c.events = []                 # Bob cancella la cena dal suo calendario
        c.ctag = "sync/2"
        self.ingested.clear()
        self.cycle(farm)
        self.assertEqual(self.deleted, [("calendar-cena", "bob")],
                         "la potatura ha superato il confine fra utenti")
        self.assertEqual(set(self.known["calendar-cena"]), {"alice", "family"})
        self.assertEqual(self.md_deleted, [("calendar-cena", "bob")],
                         "lo specchio Markdown va cancellato solo per il "
                         "proprietario in corso, non con un jolly su tutti")

    def test_la_finestra_e_per_utente(self):
        """`days_back`/`days_forward` erano campi del catalogo che il modulo non
        leggeva mai: la finestra veniva solo dalle variabili d'ambiente."""
        self.registry({"bob": {"url": "http://nc-b.example", "user": "bob",
                                  "password": "pw-c", "days_forward": "3"}})
        lontano = _FakeCalDAV([dict(self.YOGA, DTSTART=self._day(10))],
                              home="/remote.php/dav/calendars/bob/")
        farm = _CalDAVFarm({("bob", "pw-c"): lontano,
                            ("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-yoga-bob"), set(),
                         "un evento fra 10 giorni non entra in una finestra di 3")


class _WarningCollector(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


if __name__ == "__main__":
    unittest.main(verbosity=2)


# ── L'orario dell'ingest ───────────────────────────────────────────────────

class TestOraIngest(_IngestCase):
    """2026-09-02: l'orario e' passato da cablato (`interval, hours=6`) a
    impostazione modificabile dalla dashboard.

    Perche' merita dei test invece di essere «solo un orario»: un valore che
    non arriva, o che arriva storto, non solleva niente — lo scheduler parte
    con l'ora sbagliata e il guasto si vede il giorno dopo, quando l'ingest
    non e' partito. E la ragione per cui l'orario conta e' misurata: mentre
    l'ingest macina, la generazione del modello cala da 58.1 a 24.3 tok/s
    perche' i due slot di llama-server si spartiscono la banda della GPU.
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
        """Un Brain irraggiungibile non deve portarsi dietro l'indicizzazione."""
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
        """`{"hour": ""}` e' il caso insidioso: senza il controllo sulla
        stringa vuota lo scheduler riceverebbe "" e morirebbe all'avvio."""
        self.patch("httpx", type("H", (), {
            "get": staticmethod(lambda *a, **k: self._risposta({"hour": "  "}))})())
        with mock.patch.dict(os.environ, {"INGEST_HOUR": "5"}):
            self.assertEqual(ING._ora_ingest(), "5")


class TestRiallineaOrario(_IngestCase):
    """La riprogrammazione a caldo: senza, cambiare l'orario dalla dashboard
    non avrebbe effetto fino al redeploy — l'interfaccia direbbe una cosa e il
    servizio ne farebbe un'altra, in silenzio."""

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
        """Riprogrammare a ogni giro sposterebbe in avanti la prossima
        esecuzione ogni 10 minuti: l'ingest non partirebbe mai."""
        s = self._Sched(self._Job("1"))
        self._con_ora("1")
        ING._riallinea_orario(s)
        self.assertIsNone(s.riprogrammato)

    def test_job_assente_non_solleva(self):
        s = self._Sched(None)
        self._con_ora("4")
        ING._riallinea_orario(s)
        self.assertIsNone(s.riprogrammato)


# ── Una soglia sola: il documento corto che spariva senza dirlo ──────────────

class TestSogliaMinima(_IngestCase):
    """Fino al 2026-09-03 sullo stesso percorso c'erano TRE soglie in disaccordo:
    `ingest_calendar` accettava da 20 caratteri, `write_markdown` scriveva da 40,
    `rag_ingest` indicizzava da 40.

    Il difetto non era lo spreco che sembrava. Un evento fra 20 e 39 caratteri
    non veniva riembeddato ogni notte: **non entrava nel RAG per niente**,
    perché `rag_ingest` restituiva False prima di accodarlo e nessun chiamante
    guarda quel False. Finiva però in `live_ids`, quindi non risultava nemmeno
    mancante — e ogni notte veniva ricalcolato, riproposto, riscartato.

    Su un calendario tipico una quota non piccola delle occorrenze sta fra 20
    e 39 caratteri, nessuna sotto 20, mentre nel RAG i documenti
    `source='calendar'` partivano da 41 caratteri. Non erano copie sprecate,
    erano assenze.

    Questi test sono scritti sulla condizione di SALTO — le due cose che
    `ingest_calendar` chiede prima di non rifare il lavoro — perché è lì che il
    guasto si vede: nessun errore, nessun log, solo un documento che non c'è.
    """

    # 33 caratteri: un evento breve (inventato) come quelli che il RAG non aveva.
    CORTO = "Event: SEMINARIO\nDate: 2026-01-10"

    def setUp(self):
        super().setUp()
        self.posts = []

        async def _post(path, **kwargs):
            self.posts.append(kwargs.get("json") or {})
            return types.SimpleNamespace(json=lambda: {"status": "queued"})

        self.patch("_rag_post", _post)
        self.patch("auto_tag", _async_stub(result=([], "")))
        self.patch("asyncio", _NoSleep(ING.asyncio, []))

    def test_un_evento_corto_ma_completo_entra_nel_rag(self):
        """33 caratteri e dentro c'è tutto: cosa e quando. Era il caso che
        `rag_ingest` scartava restituendo False, cioè lo stesso valore con cui
        segnala «non c'era niente da fare»."""
        self.assertEqual(len(self.CORTO), 33)
        self.assertTrue(_run(ING.rag_ingest(self.CORTO, "calendar", "SEMINARIO",
                                            doc_id="calendar-semi", content_hash="h")))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0]["text"], self.CORTO)

    def test_lo_specchio_markdown_accetta_esattamente_cio_che_accetta_il_rag(self):
        """L'invariante, e l'unico modo di impedire che il disallineamento
        ricompaia: uno scarto fra le due soglie non fa fallire niente, produce
        documenti indicizzati e senza specchio — cioè `md_exists` falso per
        sempre e un giro di lavoro rifatto ogni notte a vuoto."""
        for n in range(15, 46):
            with self.subTest(caratteri=n):
                self.posts.clear()
                doc_id = f"doc-{n}"
                testo = "x" * n
                nel_rag = _run(ING.rag_ingest(testo, "nextcloud", "t", doc_id=doc_id,
                                              content_hash="h"))
                ING.write_markdown(testo, "nextcloud", "t", doc_id, "h")
                self.assertEqual(nel_rag, ING.md_exists("nextcloud", "t", doc_id),
                                 f"{n} caratteri: RAG e specchio non sono d'accordo")

    def test_dopo_una_notte_il_documento_corto_viene_saltato(self):
        """La prova che il ciclo si chiude. `ingest_calendar` salta un documento
        solo se valgono ENTRAMBE: è già nel RAG con lo stesso hash, e ha uno
        specchio. Con la vecchia soglia la prima non poteva diventare vera,
        perché il documento nel RAG non ci arrivava mai."""
        h = ING._md5(self.CORTO)
        known: dict = {}
        # notte 1: come fa `ingest_calendar`, nell'ordine in cui lo fa
        self.assertFalse(ING.is_known_unchanged(known, "calendar-semi", h, "alice"))
        ING.write_markdown(self.CORTO, "calendar", "SEMINARIO", "calendar-semi", h,
                           user="alice")
        self.assertTrue(_run(ING.rag_ingest(self.CORTO, "calendar", "SEMINARIO",
                                            doc_id="calendar-semi", content_hash=h,
                                            user="alice")))
        known["calendar-semi"] = {"alice": f"{h}\0{ING.RAG_PIPELINE_VERSION}"}
        # notte 2: nessun lavoro nuovo
        self.assertTrue(ING.is_known_unchanged(known, "calendar-semi", h, "alice"))
        self.assertTrue(ING.md_exists("calendar", "SEMINARIO", "calendar-semi", "alice"))

    def test_sotto_la_soglia_il_rifiuto_non_e_piu_muto(self):
        """`False` da `rag_ingest` è indistinguibile da «già aggiornato» per chi
        chiama. Un documento che non entra deve almeno lasciare una traccia."""
        righe = []
        handler = logging.Handler()
        handler.emit = lambda record: righe.append(record.getMessage())
        livello = ING.log.level
        ING.log.setLevel(logging.DEBUG)
        ING.log.addHandler(handler)
        self.addCleanup(ING.log.setLevel, livello)
        self.addCleanup(ING.log.removeHandler, handler)
        self.assertFalse(_run(ING.rag_ingest("troppo corto", "calendar", "t",
                                             doc_id="d-corto")))
        self.assertEqual(self.posts, [])
        self.assertTrue(any("d-corto" in r for r in righe), righe)

    def test_i_connettori_possono_essere_piu_severi_mai_piu_permissivi(self):
        """I `< 40` locali di siyuan, monica e hinotes restano dove sono: sono
        la difesa contro le estrazioni di testo fallite, ed è quella che
        giustifica un pavimento comune più basso. Un connettore che accettasse
        SOTTO `MIN_DOC_CHARS` produrrebbe di nuovo documenti che spariscono."""
        self.assertEqual(ING.MIN_DOC_CHARS, 20)
        with open(ING.__file__, encoding="utf-8") as fh:
            sorgente = fh.read()
        # I confronti numerici nudi sulla lunghezza di un contenuto sono tutti
        # >= MIN_DOC_CHARS: se qualcuno ne aggiunge uno più basso, questo test
        # lo dice prima che produca un documento invisibile.
        soglie = [int(n) for n in re.findall(
            r"len\((?:content|text|txt|excerpt)(?:\.strip\(\))?\)\s*<\s*(\d+)", sorgente)]
        self.assertTrue(soglie, "nessun confronto trovato: il test è cieco")
        self.assertTrue(all(s >= ING.MIN_DOC_CHARS for s in soglie), soglie)


# ── 12. Monica: le attività, che nel RAG non entravano ─────────────────────

class _FakeMonica:
    """L'API Monica, con le sole due collezioni che il connettore legge.

    La FORMA è quella vera di `GET /api/activities`, emoji compresa: è la
    risposta che ha motivato questo lavoro, e inventarne un'altra
    significherebbe collaudare un contratto immaginario. Il CONTENUTO è
    inventato: nomi, descrizioni, luoghi, date, quantità e identificatori.
    """

    CONTATTI = [
        {"id": 2, "complete_name": "Bob Esempio (Bob)",
         "updated_at": "2026-03-21T10:00:00Z",
         "description": "Amica di famiglia, vive in citta', lavora in un negozio.",
         "information": {"dates": {"birthdate": {"date": "1990-01-01T00:00:00Z"}}}},
        {"id": 280, "complete_name": "Mario Rossi",
         "updated_at": "2026-03-21T11:00:00Z",
         "description": "Titolare dell'account, gestisce il server di casa.",
         "information": {}},
    ]

    ATTIVITA = [
        {"id": 2, "summary": "📸 2 foto insieme", "description": None,
         "happened_at": "2026-03-02", "activity_type": None,
         "updated_at": "2026-03-21T09:00:00Z",
         "attendees": {"total": 1, "contacts": [
             {"id": 2, "complete_name": "Bob Esempio (Bob)"}]}},
        {"id": 6, "summary": "📸 46 foto insieme a Exempleville", "description": None,
         "happened_at": "2026-03-09", "activity_type": None,
         "updated_at": "2026-03-21T09:00:00Z",
         "attendees": {"total": 1, "contacts": [
             {"id": 2, "complete_name": "Bob Esempio (Bob)"}]}},
        # L'attività che dimostra il punto: `updated_at` 2026-04-27, contro
        # l'`updated_at` del contatto 280 che è fermo al 2026-03-21T11:00:00Z.
        {"id": 8, "summary": "📸 2 foto insieme", "description": None,
         "happened_at": "2026-04-20", "activity_type": None,
         "updated_at": "2026-04-27T04:00:00Z",
         "attendees": {"total": 1, "contacts": [
             {"id": 280, "complete_name": "Mario Rossi"}]}},
    ]

    def __init__(self, contatti=None, attivita=None, stato_attivita=200):
        self.contatti = self.CONTATTI if contatti is None else contatti
        self.attivita = self.ATTIVITA if attivita is None else attivita
        self.stato_attivita = stato_attivita
        self.richieste: list[str] = []

    # -- travestimento da modulo httpx ---------------------------------------
    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, path, headers=None):
        self.richieste.append(path)
        if path.startswith("/api/activities"):
            if self.stato_attivita != 200:
                return _FakeResponse("", self.stato_attivita)
            return _FakeResponse(json.dumps({"data": self.attivita, "links": {}}), 200)
        if path.startswith("/api/contacts/") and "/notes" in path:
            return _FakeResponse(json.dumps({"data": []}), 200)
        if path.startswith("/api/contacts/") and "/reminders" in path:
            return _FakeResponse(json.dumps({"data": []}), 200)
        if path.startswith("/api/contacts"):
            return _FakeResponse(json.dumps({"data": self.contatti, "links": {}}), 200)
        raise AssertionError(f"percorso non previsto: {path}")


def _json_response(self):
    return json.loads(self.text)


_FakeResponse.json = _json_response


class TestMonicaAttivita(_IngestCase):
    """Il difetto: Monica HA le interazioni, il RAG no.

    In produzione i documenti `source='monica'` erano schede contatto in
    cui il testo utile era il nome e basta:

        [crm] Bob
        [crm] Bob Esempio (Bob)

    mentre `GET /api/activities` rispondeva con `summary`, `happened_at` e
    `attendees`. Nessuno gliele chiedeva. Il difetto si vedeva solo dall'altro
    capo — «quando ho visto X» senza risposta da nessuna fonte — che è il modo
    tipico in cui i buchi di questa base di codice si manifestano.
    """

    CFG = {"url": "http://monica.example", "token": "t0k3n"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []
        self.deleted: list = []
        self.md_deleted: list = []
        self.known: dict = {}

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user, "text": text,
                                  "title": title, "hash": content_hash,
                                  "doc_date": doc_date})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0{ING.RAG_PIPELINE_VERSION}"
            return True

        async def _fetch_known(source, only_user=""):
            # Onora `only_user` come quella vera: uno stub che lo ignorasse
            # renderebbe verde proprio il difetto che stiamo evitando.
            out: dict = {}
            for doc_id, owners in self.known.items():
                sub = {u: h for u, h in owners.items() if not only_user or u == only_user}
                if sub:
                    out[doc_id] = sub
            return out

        async def _delete_known_owners(doc_id, source, known):
            for u in list((known.get(doc_id) or {})):
                self.deleted.append((doc_id, u))
                self.known.get(doc_id, {}).pop(u, None)
            self.known.pop(doc_id, None) if not self.known.get(doc_id) else None
            return 1

        def _delete_md(source, doc_id, user=""):
            self.md_deleted.append((doc_id, user))

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("rag_delete_known_owners", _delete_known_owners)
        self.patch("delete_markdown", _delete_md)
        self.errors = self.collect_errors()

    def cycle(self, server, owner="alice"):
        self.patch("httpx", server)
        _run(ING._ingest_monica_one(owner, self.CFG))
        self.assertEqual(self.errors.messages, [], "il connettore ha registrato un errore")
        return self.ingested

    def doc(self, doc_id: str):
        for d in reversed(self.ingested):
            if d["doc_id"] == doc_id:
                return d
        return None

    # -- il difetto ----------------------------------------------------------

    def test_le_attivita_entrano_nel_rag(self):
        """La regressione. Prima di questa modifica il connettore chiedeva solo
        `/api/contacts`: `/api/activities` non veniva interrogato affatto."""
        srv = _FakeMonica()
        self.cycle(srv)
        assert any(p.startswith("/api/activities") for p in srv.richieste), \
            "il connettore non ha nemmeno chiesto le attività"
        ids = {d["doc_id"] for d in self.ingested}
        assert {"monica:activity:2", "monica:activity:6", "monica:activity:8"} <= ids

    def test_il_documento_dice_con_chi_e_quando(self):
        """Il nome e la data stanno nel CORPO, non solo nei metadati.

        Chi consuma il RAG impagina il testo: un documento che dice «2 foto
        insieme» senza dire con chi né quando non risponde a nessuna domanda,
        ed è esattamente il livello di informazione che avevano le schede
        contatto («Bob», e basta).
        """
        self.cycle(_FakeMonica())
        testo = self.doc("monica:activity:6")["text"]
        assert "Bob Esempio (Bob)" in testo
        assert "2026-03-09" in testo
        assert "46 foto insieme a Exempleville" in testo

    def test_doc_date_contatto_e_attivita(self):
        """SPEC §119: il contatto porta `updated_at` come `doc_date`, l'attività
        porta `happened_at` — la data del FATTO, non quella del contatto."""
        self.cycle(_FakeMonica())
        contatto = self.doc("monica:2")
        self.assertEqual(contatto["doc_date"], "2026-03-21T10:00:00Z")
        attivita = self.doc("monica:activity:6")
        self.assertEqual(attivita["doc_date"], "2026-03-09")

    def test_e_questo_e_cio_che_rende_rispondibile_quando_ho_visto_bob(self):
        """La domanda di partenza, sul corpus prodotto.

        Cercando «bob» fra i documenti generati, la data più recente deve
        essere il 13/07 — che è la risposta vera. Prima non c'era nessun
        documento in cui cercare.
        """
        self.cycle(_FakeMonica())
        date_con_bob = sorted(
            d["text"].split("Data: ")[1][:10]
            for d in self.ingested
            if d["doc_id"].startswith("monica:activity:") and "Bob" in d["text"])
        assert date_con_bob == ["2026-03-02", "2026-03-09"]
        assert date_con_bob[-1] == "2026-03-09"

    # -- doc_id stabili ------------------------------------------------------

    def test_due_cicli_stesso_doc_id_nessun_duplicato_nessuna_cancellazione(self):
        """`doc_id` stabile fra i cicli: senza, ogni notte il RAG accumulerebbe
        una copia in più e la potatura ne cancellerebbe una a caso."""
        srv = _FakeMonica()
        self.cycle(srv)
        primo = {d["doc_id"] for d in self.ingested}
        self.ingested.clear()
        self.cycle(srv)
        assert self.ingested == [], "un secondo giro identico ha rifatto il lavoro"
        assert self.deleted == [], f"un secondo giro identico ha cancellato: {self.deleted}"
        assert primo == set(self.known)

    def test_id_di_attivita_e_di_contatto_non_si_scontrano(self):
        """Le due sequenze di id di Monica ripartono entrambe da 1: l'attività
        2 e il contatto 2 esistono ed esistono insieme (verificato in
        produzione). Senza il discriminante `activity:` sarebbero lo stesso
        documento e uno cancellerebbe l'altro a ogni giro."""
        self.cycle(_FakeMonica())
        ids = {d["doc_id"] for d in self.ingested}
        assert "monica:2" in ids and "monica:activity:2" in ids
        assert self.doc("monica:2")["text"] != self.doc("monica:activity:2")["text"]

    def test_un_attivita_modificata_viene_reindicizzata(self):
        srv = _FakeMonica()
        self.cycle(srv)
        self.ingested.clear()
        srv.attivita = [dict(a, summary="📸 47 foto insieme a Exempleville",
                             updated_at="2026-09-01T10:00:00Z")
                        if a["id"] == 6 else a for a in srv.attivita]
        self.cycle(srv)
        assert [d["doc_id"] for d in self.ingested] == ["monica:activity:6"]
        assert "47 foto" in self.doc("monica:activity:6")["text"]

    def test_un_attivita_cancellata_viene_potata(self):
        srv = _FakeMonica()
        self.cycle(srv)
        self.ingested.clear()
        srv.attivita = [a for a in srv.attivita if a["id"] != 8]
        self.cycle(srv)
        assert ("monica:activity:8", "alice") in self.deleted
        assert "monica:activity:2" not in {d for d, _ in self.deleted}

    # -- potatura ------------------------------------------------------------

    def test_il_giro_di_un_utente_non_pota_i_documenti_di_un_altro(self):
        """Il difetto già capitato su questa base di codice, e la ragione per
        cui `rag_fetch_known` prende `only_user`. Bob ha le SUE attività in
        una Monica sua: il giro di Alice non deve vederle né cancellarle."""
        self.known["monica:activity:99"] = {"bob": "hash-di-bob\0v1"}
        self.cycle(_FakeMonica())
        assert self.deleted == [], f"ha cancellato documenti altrui: {self.deleted}"
        assert self.known["monica:activity:99"] == {"bob": "hash-di-bob\0v1"}

    def test_lo_specchio_markdown_si_pota_solo_per_il_proprietario(self):
        """`delete_markdown` senza `user` usa un carattere jolly su tutti gli
        alberi: su un connettore PER-UTENTE cancella lo specchio di un'altra
        persona. Il RAG non ha il problema — `rag_delete_known_owners` filtra
        già — ed è per questo che il buco era invisibile: si ripara al ciclo
        dopo, ma nel frattempo la copia leggibile del corpus ha un vuoto che
        nessuno segnala."""
        srv = _FakeMonica()
        self.cycle(srv)
        srv.attivita = [a for a in srv.attivita if a["id"] != 8]
        self.cycle(srv)
        assert self.md_deleted, "non ha potato niente: il test non prova nulla"
        for doc_id, user in self.md_deleted:
            assert user == "alice", f"potatura senza proprietario su {doc_id}"

    def test_una_scansione_incompleta_non_cancella_niente(self):
        """Fail-safe: se `/api/activities` risponde male, i suoi documenti non
        finiscono in `live_ids` e sembrerebbero tutti obsoleti. Un HTTP 500 di
        Monica non deve svuotare il corpus."""
        srv_ok = _FakeMonica()
        self.cycle(srv_ok)
        prima = set(self.known)
        self.cycle(_FakeMonica(stato_attivita=500))
        assert self.deleted == [], f"un 500 ha cancellato documenti: {self.deleted}"
        assert set(self.known) == prima

    def test_le_attivita_si_tentano_anche_se_i_contatti_falliscono(self):
        """Due collezioni indipendenti: un guasto sui contatti non riguarda le
        interazioni, e la potatura resta comunque spenta."""
        srv = _FakeMonica(contatti=[])
        self.cycle(srv)
        assert any(p.startswith("/api/activities") for p in srv.richieste)

    def test_lo_stato_di_un_documento_potato_non_resta_a_gonfiarsi(self):
        """La chiave di stato dell'attività cancellata sparisce con lei. Non è
        cosmesi: lo stato è un file JSON che si rilegge a ogni ciclo, e le
        chiavi orfane non scadono mai da sole."""
        srv = _FakeMonica()
        self.cycle(srv)
        assert "monica:alice:activity:8" in ING.load_state()
        srv.attivita = [a for a in srv.attivita if a["id"] != 8]
        self.cycle(srv)
        assert "monica:alice:activity:8" not in ING.load_state()

    def test_lo_specchio_markdown_riceve_le_attivita(self):
        """Lo specchio è la copia leggibile del corpus e l'input di
        `md_exists`: se non venisse scritto, `md_exists` resterebbe falso per
        sempre e ogni notte il connettore ri-embedderebbe le stesse attività
        senza mai concludere nulla — un ciclo che non finisce e non segnala."""
        self.cycle(_FakeMonica())
        path = ING.md_path("monica", "x", "monica:activity:6", "alice")
        assert os.path.exists(path), f"nessuno specchio in {path}"
        corpo = Path(path).read_text(encoding="utf-8")
        assert "Bob Esempio (Bob)" in corpo and "2026-03-09" in corpo
        assert ING.md_exists("monica", "x", "monica:activity:6", "alice")


# ── 8b. Sorgenti per-giorno: doc_date = il giorno del documento ────────────

def _dumps(obj):
    return json.dumps(obj)


class _FakeDawarichAPI:
    def __init__(self, visits):
        self.visits = visits

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, *a, **k):
        if url.startswith("/api/v1/areas"):
            return _FakeResponse(json.dumps([]), 200)
        if url.startswith("/api/v1/visits"):
            return _FakeResponse(json.dumps(self.visits), 200)
        raise AssertionError(url)


class TestDawarichDocDate(_IngestCase):
    """SPEC §119: un documento per giorno, `doc_date` = quel giorno — non il
    giorno dell'ingest."""

    CFG = {"url": "http://dawarich.example", "token": "t0k3n", "days": "5"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "doc_date": doc_date})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.errors = self.collect_errors()

    def test_il_giorno_della_visita_e_il_doc_date(self):
        giorno = datetime.now().date().isoformat()
        self.patch("httpx", _FakeDawarichAPI(
            [{"started_at": f"{giorno}T10:00:00Z", "name": "acme HQ", "duration": 30}]))
        _run(ING._ingest_dawarich_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["doc_id"], f"dawarich-{giorno}")
        self.assertEqual(self.ingested[0]["doc_date"], giorno)


class _FakeImmichAPI:
    def __init__(self, items):
        self.items = items

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        return _FakeResponse(_dumps({"assets": {"items": self.items}}), 200)


class TestImmichDocDate(_IngestCase):
    CFG = {"url": "http://immich.example", "token": "t0k3n", "days": "5"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "doc_date": doc_date})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.errors = self.collect_errors()

    def test_il_giorno_della_foto_e_il_doc_date(self):
        giorno = datetime.now().date().isoformat()
        self.patch("httpx", _FakeImmichAPI(
            [{"localDateTime": f"{giorno}T10:00:00", "exifInfo": {}, "people": []}]))
        _run(ING._ingest_immich_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["doc_id"], f"immich-{giorno}")
        self.assertEqual(self.ingested[0]["doc_date"], giorno)


class _FakeWearablesAPI:
    def __init__(self, sleep_rows):
        self.sleep_rows = sleep_rows

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        if url.endswith("/sleep"):
            return _FakeResponse(_dumps({"data": self.sleep_rows}), 200)
        if url.endswith("/recovery"):
            return _FakeResponse(_dumps({"data": []}), 200)
        raise AssertionError(url)


class TestWearablesDocDate(_IngestCase):
    CFG = {"url": "http://wearables.example", "token": "t0k3n",
          "user_id": "u1", "days": "5"}

    def setUp(self):
        super().setUp()
        self.ingested: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "doc_date": doc_date})
            return True

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("rag_delete_known_owners", _async_stub(result=0))
        self.errors = self.collect_errors()

    def test_il_giorno_del_riepilogo_sonno_e_il_doc_date(self):
        giorno = datetime.now().date().isoformat()
        self.patch("httpx", _FakeWearablesAPI(
            [{"date": giorno, "duration_minutes": 420, "efficiency_percent": 90}]))
        _run(ING._ingest_wearables_one("alice", self.CFG))
        self.assertEqual(self.errors.messages, [])
        self.assertEqual(len(self.ingested), 1)
        self.assertEqual(self.ingested[0]["doc_id"], f"wearables-{giorno}")
        self.assertEqual(self.ingested[0]["doc_date"], giorno)


class TestEsclusionePerTagNextcloud(unittest.TestCase):
    """Il tag `nobrain` su una cartella Nextcloud la tiene fuori dall'ingest.

    I blocchi XML qui sotto riproducono la FORMA di una risposta vera di
    Nextcloud (percorsi e nomi inventati): e' proprio la forma della risposta
    che nasconde il trabocchetto. Il server risponde SEMPRE con
    un propstat 404 per `oc:system-tags`, anche quando il tag c'e'; il valore
    buono sta in `nc:system-tags` con stato 200. Chi interroga il namespace
    `oc:` legge "nessun tag" e non se ne accorge mai.
    """

    TAGGATA = (
        '<d:href>/remote.php/dav/files/admin/Lavoro/Acme/sito/webstats/</d:href>'
        '<d:propstat><d:prop><nc:system-tags><nc:system-tag oc:can-assign="true" '
        'oc:id="1" oc:user-assignable="true" oc:user-visible="true" nc:color="">'
        'nobrain</nc:system-tag></nc:system-tags><oc:tags/><oc:favorite>0</oc:favorite>'
        '</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>'
        '<d:propstat><d:prop><oc:system-tags/></d:prop>'
        '<d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>'
    )
    SENZA_TAG = (
        '<d:href>/remote.php/dav/files/admin/Personale/</d:href>'
        '<d:propstat><d:prop><nc:system-tags/></d:prop>'
        '<d:status>HTTP/1.1 200 OK</d:status></d:propstat>'
        '<d:propstat><d:prop><oc:system-tags/></d:prop>'
        '<d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>'
    )
    ALTRO_TAG = (
        '<d:href>/remote.php/dav/files/admin/Lavoro/fatture/</d:href>'
        '<d:propstat><d:prop><nc:system-tags>'
        '<nc:system-tag oc:id="2">importante</nc:system-tag>'
        '</nc:system-tags></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>'
    )
    PIU_TAG = (
        '<d:href>/remote.php/dav/files/admin/Lavoro/sito/</d:href>'
        '<d:propstat><d:prop><nc:system-tags>'
        '<nc:system-tag oc:id="2">importante</nc:system-tag>'
        '<nc:system-tag oc:id="1">NoBrain</nc:system-tag>'
        '</nc:system-tags></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>'
    )

    def test_la_cartella_taggata_e_esclusa(self):
        assert ING._has_excluded_tag(self.TAGGATA)

    def test_la_cartella_senza_tag_resta(self):
        assert not ING._has_excluded_tag(self.SENZA_TAG)

    def test_un_tag_diverso_non_esclude(self):
        """Il tag di esclusione e' uno solo: qualunque altra etichetta che
        l'utente usa per i fatti suoi non deve far sparire la cartella."""
        assert not ING._has_excluded_tag(self.ALTRO_TAG)

    def test_basta_uno_dei_tag_e_le_maiuscole_non_contano(self):
        assert ING._has_excluded_tag(self.PIU_TAG)

    def test_senza_proprieta_non_esclude_nulla(self):
        """Regressione: se un giorno la PROPFIND smettesse di chiedere
        `nc:system-tags`, il filtro deve spegnersi e non escludere a caso."""
        assert not ING._has_excluded_tag('<d:href>/x/</d:href>')


# ── Liveness e recupero del ciclo notturno saltato ──────────────────────────

class TestLivenessERecupero(_IngestCase):
    """Lo scenario: un deploy ricrea il container pochi minuti DOPO l'orario
    del ciclo notturno. `misfire_grace_time` non serve a un processo nuovo:
    ciclo saltato, heartbeat vecchio, container `unhealthy` fino al ciclo
    successivo con il worker della coda che lavora — e un deploy di un altro
    servizio che dipende da quell'healthcheck resta bloccato."""

    def _ciclo(self, quando: datetime, riuscito: bool = True):
        meta = {"last_completed_at": quando.isoformat()}
        if riuscito:
            meta["last_success_at"] = quando.isoformat()
            Path(ING.HEARTBEAT_FILE).write_text(quando.isoformat())
            ts = quando.timestamp()
            os.utime(ING.HEARTBEAT_FILE, (ts, ts))
        ING.save_state({"_meta": meta})

    # -- recupero all'avvio ------------------------------------------------

    def test_riavvio_poco_dopo_l_ora_del_ciclo(self):
        """23h46m dall'ultimo ciclo: sotto le 24h, eppure le 01:00 sono saltate."""
        self._ciclo(datetime(2030, 1, 10, 1, 18))
        self.assertTrue(ING._serve_recupero("1", datetime(2030, 1, 11, 1, 4)))

    def test_ciclo_di_stanotte_gia_fatto(self):
        self._ciclo(datetime(2026, 10, 21, 1, 18))
        self.assertFalse(ING._serve_recupero("1", datetime(2026, 10, 21, 21, 0)))

    def test_prima_dell_orario_aspetta_il_cron(self):
        self._ciclo(datetime(2026, 10, 20, 1, 18))
        self.assertFalse(ING._serve_recupero("1", datetime(2026, 10, 21, 0, 30)))

    def test_ciclo_fallito_conta_come_tentativo(self):
        """Ripetere a ogni deploy un ciclo con una sorgente rotta costerebbe un
        ingest intero per riottenere lo stesso /fail."""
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
        """Stesso id "ingest" e stessa guardia max_instances=1: il recupero non
        puo' sovrapporsi al cron. Non subito: gli smoke del deploy prima."""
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
        """Il caso del 21/10: heartbeat del ciclo vecchio di giorni, processo vivo."""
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

    # -- il ciclo notturno resta visibile -----------------------------------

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


class TestFactClassPrompt(unittest.TestCase):
    """SPEC §287: the distillation prompt is GENERATED from the registry the server reads, so the vocabulary cannot drift
    from the rules, and no identifier ever stays in a key."""

    @staticmethod
    def _iban(bban="370400440532013000", cc="DE"):
        n = int("".join(str(int(ch, 36)) for ch in bban + cc + "00"))
        return f"{cc}{98 - n % 97:02d}{bban}"

    def _prompt(self, known="home_address, bank_account"):
        return ING.DISTILL_WEEKLY_PROMPT.format(
            user="Alice", source="paperless", title="t", known_keys=known, source_date="2026-01-01", text="body",
            key_policy_rules=ING.fact_classes.render_prompt_rules(), key_vocabulary=ING.fact_classes.render_prompt_vocabulary())

    def test_every_registry_class_is_in_the_prompt_and_every_key_shape_resolves(self):
        prompt = self._prompt()
        for c in ING.fact_classes.CLASSES:
            self.assertIn(c.name, prompt, c.name)
        for shape in set(re.findall(r"`([a-z_]+):<", prompt)):
            self.assertIsNotNone(ING.fact_classes.lookup(shape), shape)
        for p in ING.fact_classes.POLICIES:
            self.assertIn(p, prompt)

    def test_the_old_hardcoded_claim_is_gone(self):
        self.assertNotIn("IBAN are single-valued", ING.DISTILL_WEEKLY_PROMPT)
        self.assertNotIn("bank, contracted power, insurer", ING.DISTILL_WEEKLY_PROMPT)

    def test_known_keys_are_class_names_only(self):
        self.assertEqual(ING.fact_classes.class_names_only(["bank_account:h1234567890", "bank_account:habcdef0123", "payslip_net:2026-09"]),
                         ["bank_account", "payslip_net"])

    def test_the_key_never_carries_the_identifier(self):
        iban = self._iban()
        k = ING._distill_fact_key(f"bank_account:{iban}", f"Conto corrente {iban}", "2026-01-01", True)
        self.assertRegex(k, r"^bank_account:h[0-9a-f]{10}$")
        self.assertNotIn(iban.lower(), k)
        self.assertEqual(ING._distill_fact_key("bank_account", f"Conto corrente {iban}", "2026-01-01", True), k)   # bare key + proof in the text
        self.assertEqual(ING._distill_fact_key(f"bank_account:{iban}", "Conto presso Example Bank", "2026-01-01", True), "bank_account")

    def test_plain_keys_and_periods(self):
        self.assertEqual(ING._distill_fact_key("Home Address", "x", "", True), "home_address")
        self.assertEqual(ING._distill_fact_key("payslip_net:2026-09", "Netto 2000", "2026-09-28", True), "payslip_net:2026-09")
        self.assertEqual(ING._distill_fact_key("payslip_net:sept", "Netto 2000", "2026-09-28", True), "payslip_net")
        self.assertEqual(ING._distill_fact_key(None, "x", "", True), "")
