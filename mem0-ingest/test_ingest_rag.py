# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: TestRagIngest TestDocumentiLunghi TestChangeDetection TestSogliaMinima"""
from __future__ import annotations

import logging
import re
import types
import unittest

from test_support import ING, _async_stub, _has_nul, _IngestCase, _NoSleep, _run, load_ingest, service_source


class TestRagIngest(_IngestCase):
    """`rag_ingest` is the single enqueue point: whatever it does not sanitize
    here, no connector sanitizes elsewhere."""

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
        """The document must be enqueued *and* cleaned: the defect was not a
        dirty document, it was a lost document."""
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
        """One character below the threshold plus five NULs is not a long-enough
        document. Swapping the two steps would re-queue exactly the documents
        that did not belong there.

        The lengths are expressed in terms of `MIN_DOC_CHARS`, not hard-coded:
        they used to be 39+5 against a threshold of 40, and when the threshold
        dropped to 20 (2026-09-03) this test would have stopped proving the
        order of the two steps while staying green for the wrong reason: the
        text would have passed because it was long enough, not because the
        sanitizing had run first."""
        corto = "x" * (ING.MIN_DOC_CHARS - 1) + "\x00" * 5
        self.assertGreaterEqual(len(corto), ING.MIN_DOC_CHARS)  # only thanks to the NULs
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
        """The other half of the NUL incident: without this record the document
        vanishes without any counter noticing, because the job row never
        existed."""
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
        """`last_error` is shown truncated to 300 characters by the dashboard and
        by /v1/today: a multi-line or very long summary makes them useless.

        The count is at the front on purpose: it is the only part that survives
        the truncation to 500 anyway when the reasons are long.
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
        """Empty string, not "0 documents": `_run_source` uses it as a boolean
        to decide between `complete` and `degraded`."""
        self.assertEqual(ING._enqueue_failure_summary(), "")

    def test_un_documento_gia_indicizzato_non_e_un_fallimento(self):
        """`False` here means "no new work", not "lost": if it ended up among
        the failures, every clean cycle would be reported as degraded."""
        for status in ("succeeded", "already_indexed"):
            with self.subTest(status=status):
                ING._enqueue_failures.clear()
                self._response = types.SimpleNamespace(json=lambda s=status: {"status": s})
                self.assertFalse(_run(ING.rag_ingest("x" * 60, "nextcloud", "t", doc_id="d")))
                self.assertEqual(ING._enqueue_failures, [])

    def test_doc_date_e_meta_in_payload_solo_se_impostati(self):
        """SPEC §119: both are optional, and the payload does not carry them at
        all when the caller does not pass them. A `doc_date: null` is not the
        same as an absent `doc_date` for the server's validator, so better not
        to risk sending an empty field."""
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
        """Never send the server anything it would answer with a 422: `_iso_day`
        discards it, and `rag_ingest` sends nothing instead of inventing a value."""
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d3",
                            doc_date="non e' una data"))
        self.assertNotIn("doc_date", self.posts[0][1]["json"])

    def test_meta_scarta_chiavi_e_valori_non_whitelisted(self):
        """Same discipline as the server (`normalize_meta`): only the two known
        keys, only non-empty strings. The filter lives here too because a
        `meta` with 20 random fields should not even travel over the network."""
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d4",
                            meta={"correspondent": "acme", "extra_field": "x",
                                 "document_type": "", "other": 123}))
        self.assertEqual(self.posts[0][1]["json"]["meta"], {"correspondent": "acme"})

        self.posts.clear()
        _run(ING.rag_ingest("x" * 60, "paperless", "t", doc_id="d5", meta={}))
        self.assertNotIn("meta", self.posts[0][1]["json"])

    def test_priorita_di_coda(self):
        """The queue is served by priority: these numbers are the contract
        between whoever enqueues and the worker, not an internal detail."""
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
    """Very long documents from Nextcloud used to be rejected whole with a 422
    `string_too_long` and the cycle carried on: the document never reached the
    RAG and no counter said so. These cases pin down the two halves of the
    fix: split instead of losing, and do not silently retry a rejection that
    is deterministic."""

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
        """A book split and stitched back together must come out identical: if
        the cut eats text, the loss raises nothing and ends up in the embeddings."""
        for testo in (self._libro(), "x" * 5000, "riga\n" * 900):
            with self.subTest(lungo=len(testo)):
                parti = ING.split_for_ingest(testo, 1000)
                self.assertEqual("".join(parti), testo)
                self.assertTrue(all(len(p) <= 1000 for p in parti), [len(p) for p in parti])

    def test_un_documento_corto_resta_una_richiesta_sola(self):
        """The normal case must not change: a single part, and the fields
        describing it stay the neutral ones."""
        self.assertTrue(_run(ING.rag_ingest("x" * 500, "nextcloud", "nota", doc_id="d1",
                                            content_hash="h")))
        self.assertEqual(len(self.posts), 1)
        payload = self.posts[0][1]["json"]
        self.assertEqual((payload["part_index"], payload["part_total"]), (0, 1))

    def test_un_libro_diventa_piu_parti_dello_stesso_documento(self):
        """The doc_id does NOT change, and that is the point: `stale = set(known) - live_ids`
        in `sync_nextcloud` compares the doc_ids known to the RAG with the
        WebDAV listing. With a part suffix (#p2, #p3), parts 2..N would never
        appear in the listing and would be deleted as stale on the next cycle:
        indexed and immediately thrown away, without an error."""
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
        """When resuming a book left half-done, the parts already processed come
        back as `already_indexed`: the document still has new work to do."""
        testo = self._libro()
        n = len(ING.split_for_ingest(testo, 1000))
        self._statuses = ["already_indexed"] * (n - 1) + ["queued"]
        self.assertTrue(_run(ING.rag_ingest(testo, "nextcloud", "t", doc_id="d",
                                            content_hash="h")))
        self.assertEqual(len(self.posts), n)

    def test_un_rifiuto_non_viene_ritentato_e_dice_perche(self):
        """A 422 is deterministic: three attempts with 40 s of waiting will not
        make it pass. And the response body must end up in the log and in the
        summary, otherwise all that remains is "Unprocessable Entity" and nobody
        knows which field was rejected."""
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
        """The 4xx lane must not switch off the backoff on transient errors,
        which is the reason it exists."""
        errori = [RuntimeError("connessione rifiutata"), None]

        async def _post(path, **kwargs):
            self.posts.append((path, kwargs))
            if errori[len(self.posts) - 1]:
                raise errori[len(self.posts) - 1]
            return self._response

        self.patch("_rag_post", _post)
        self.assertTrue(_run(ING.rag_ingest("x" * 500, "nextcloud", "t", doc_id="d")))
        self.assertEqual(self.slept, [2])


class TestChangeDetection(_IngestCase):

    KNOWN = {"doc1": {"alice": "abc\x00v1", "bob": "zzz\x00v1"}}

    def test_stesso_hash_stessa_pipeline_stesso_proprietario(self):
        self.assertTrue(ING.is_known_unchanged(self.KNOWN, "doc1", "abc", "alice"))

    def test_hash_diverso_o_proprietario_diverso_e_cambiato(self):
        self.assertFalse(ING.is_known_unchanged(self.KNOWN, "doc1", "abd", "alice"))
        self.assertFalse(ING.is_known_unchanged(self.KNOWN, "doc1", "abc", "bob"))
        self.assertFalse(ING.is_known_unchanged(self.KNOWN, "assente", "abc", "alice"))

    def test_cambiare_versione_di_pipeline_invalida_tutto(self):
        """This is how re-indexing of the whole corpus is forced: if the hash
        were enough, changing the chunking would recompute nothing."""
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


# ── A single threshold: the short document that vanished silently ────────────

class TestSogliaMinima(_IngestCase):
    """Until 2026-09-03 there were THREE disagreeing thresholds on the same path:
    `ingest_calendar` accepted from 20 characters, `write_markdown` wrote from 40,
    `rag_ingest` indexed from 40.

    The defect was not the waste it looked like. An event between 20 and 39
    characters was not being re-embedded every night: **it never reached the
    RAG at all**, because `rag_ingest` returned False before enqueueing it and
    no caller looks at that False. It did end up in `live_ids`, so it did not
    even show up as missing, and every night it was recomputed, proposed again
    and discarded again.

    On a typical calendar a sizeable share of the occurrences sits between 20
    and 39 characters, none below 20, while in the RAG the `source='calendar'`
    documents started at 41 characters. They were not wasted copies, they were
    absences.

    These tests are written on the SKIP condition (the two things
    `ingest_calendar` requires before not redoing the work) because that is
    where the fault shows: no error, no log, just a document that is not there.
    """

    # 33 characters: a short (made-up) event like the ones the RAG did not have.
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
        """33 characters and everything is in there: what and when. This was the
        case `rag_ingest` discarded by returning False, the same value it uses
        to signal "there was nothing to do"."""
        self.assertEqual(len(self.CORTO), 33)
        self.assertTrue(_run(ING.rag_ingest(self.CORTO, "calendar", "SEMINARIO",
                                            doc_id="calendar-semi", content_hash="h")))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0]["text"], self.CORTO)

    def test_lo_specchio_markdown_accetta_esattamente_cio_che_accetta_il_rag(self):
        """The invariant, and the only way to keep the mismatch from coming
        back: a gap between the two thresholds makes nothing fail, it produces
        indexed documents with no mirror, i.e. `md_exists` false forever and a
        round of work redone for nothing every night."""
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
        """Proof that the cycle closes. `ingest_calendar` skips a document only
        if BOTH hold: it is already in the RAG with the same hash, and it has a
        mirror. With the old threshold the first could never become true,
        because the document never reached the RAG."""
        h = ING._md5(self.CORTO)
        known: dict = {}
        # night 1: as `ingest_calendar` does it, in the order it does it
        self.assertFalse(ING.is_known_unchanged(known, "calendar-semi", h, "alice"))
        ING.write_markdown(self.CORTO, "calendar", "SEMINARIO", "calendar-semi", h,
                           user="alice")
        self.assertTrue(_run(ING.rag_ingest(self.CORTO, "calendar", "SEMINARIO",
                                            doc_id="calendar-semi", content_hash=h,
                                            user="alice")))
        known["calendar-semi"] = {"alice": f"{h}\0{ING.RAG_PIPELINE_VERSION}"}
        # night 2: no new work
        self.assertTrue(ING.is_known_unchanged(known, "calendar-semi", h, "alice"))
        self.assertTrue(ING.md_exists("calendar", "SEMINARIO", "calendar-semi", "alice"))

    def test_sotto_la_soglia_il_rifiuto_non_e_piu_muto(self):
        """`False` from `rag_ingest` is indistinguishable from "already up to
        date" for the caller. A document that does not get in must at least
        leave a trace."""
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
        """The local `< 40` checks in siyuan, monica and hinotes stay where they
        are: they are the defense against failed text extractions, and they are
        what justifies a lower common floor. A connector that accepted anything
        BELOW `MIN_DOC_CHARS` would again produce documents that vanish."""
        self.assertEqual(ING.MIN_DOC_CHARS, 20)
        sorgente = service_source()
        # The bare numeric comparisons on a content length are all
        # >= MIN_DOC_CHARS: if someone adds a lower one, this test says so
        # before it produces an invisible document.
        soglie = [int(n) for n in re.findall(
            r"len\((?:content|text|txt|excerpt)(?:\.strip\(\))?\)\s*<\s*(\d+)", sorgente)]
        self.assertTrue(soglie, "nessun confronto trovato: il test è cieco")
        self.assertTrue(all(s >= ING.MIN_DOC_CHARS for s in soglie), soglie)


if __name__ == "__main__":
    unittest.main(verbosity=2)
