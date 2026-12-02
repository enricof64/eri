# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: _FakeMonica TestMonicaAttivita"""
from __future__ import annotations

import os
import unittest
from pathlib import Path

from test_support import ING, _FakeMonica, _IngestCase, _run


class TestMonicaAttivita(_IngestCase):
    """The defect: Monica HAS the interactions, the RAG does not.

    In production the `source='monica'` documents were contact cards where the
    only useful text was the name:

        [crm] Bob
        [crm] Bob Esempio (Bob)

    while `GET /api/activities` answered with `summary`, `happened_at` and
    `attendees`. Nobody asked it for them. The defect was only visible from the
    other end ("when did I see X" with no answer from any source), which is the
    typical way the gaps in this codebase show up.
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
            # Honors `only_user` like the real one: a stub that ignored it
            # would turn exactly the defect we are avoiding green.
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

    # -- the defect ----------------------------------------------------------

    def test_le_attivita_entrano_nel_rag(self):
        """The regression. Before this change the connector only requested
        `/api/contacts`: `/api/activities` was not queried at all."""
        srv = _FakeMonica()
        self.cycle(srv)
        assert any(p.startswith("/api/activities") for p in srv.richieste), \
            "il connettore non ha nemmeno chiesto le attività"
        ids = {d["doc_id"] for d in self.ingested}
        assert {"monica:activity:2", "monica:activity:6", "monica:activity:8"} <= ids

    def test_il_documento_dice_con_chi_e_quando(self):
        """The name and the date are in the BODY, not only in the metadata.

        Whoever consumes the RAG lays out the text: a document saying "2 photos
        together" without saying with whom or when answers no question, and is
        exactly the level of information the contact cards had ("Bob", and
        nothing else).
        """
        self.cycle(_FakeMonica())
        testo = self.doc("monica:activity:6")["text"]
        assert "Bob Esempio (Bob)" in testo
        assert "2026-03-09" in testo
        assert "46 foto insieme a Exempleville" in testo

    def test_doc_date_contatto_e_attivita(self):
        """SPEC §119: the contact carries `updated_at` as `doc_date`, the
        activity carries `happened_at`: the date of the EVENT, not of the
        contact."""
        self.cycle(_FakeMonica())
        contatto = self.doc("monica:2")
        self.assertEqual(contatto["doc_date"], "2026-03-21T10:00:00Z")
        attivita = self.doc("monica:activity:6")
        self.assertEqual(attivita["doc_date"], "2026-03-09")

    def test_e_questo_e_cio_che_rende_rispondibile_quando_ho_visto_bob(self):
        """The original question, on the corpus produced.

        Searching for "bob" among the generated documents, the most recent date
        must be 13/07, which is the true answer. Before, there was no document
        to search in.
        """
        self.cycle(_FakeMonica())
        date_con_bob = sorted(
            d["text"].split("Data: ")[1][:10]
            for d in self.ingested
            if d["doc_id"].startswith("monica:activity:") and "Bob" in d["text"])
        assert date_con_bob == ["2026-03-02", "2026-03-09"]
        assert date_con_bob[-1] == "2026-03-09"

    def test_le_note_sensibili_non_entrano_nel_rag(self):
        """SPEC §190.4: a fact note tagged `sensibile` stays in Monica only."""
        from brain_core import crm_facts as cf
        sens = cf.format_note("aaaaaaaaaaaa", "Mi ha detto il 2026-11-04 che SEGRETO-DI-PROVA", ["salute"],
                              "whatsapp-1:1", "2026-11-04")
        neutra = cf.format_note("bbbbbbbbbbbb", "Mi ha detto il 2026-11-04 che NOTA-NEUTRA", [],
                                "whatsapp-1:1", "2026-11-04")
        self.cycle(_FakeMonica(note=[{"body": sens}, {"body": neutra}, {"body": "nota normale"}]))
        testo = self.doc("monica:2")["text"]
        assert "SEGRETO-DI-PROVA" not in testo and "sensibile" not in testo
        assert "NOTA-NEUTRA" in testo and "nota normale" in testo

    # -- stable doc_ids ------------------------------------------------------

    def test_due_cicli_stesso_doc_id_nessun_duplicato_nessuna_cancellazione(self):
        """`doc_id` stable across cycles: without it, every night the RAG would
        accumulate one more copy and the pruning would delete one at random."""
        srv = _FakeMonica()
        self.cycle(srv)
        primo = {d["doc_id"] for d in self.ingested}
        self.ingested.clear()
        self.cycle(srv)
        assert self.ingested == [], "un secondo giro identico ha rifatto il lavoro"
        assert self.deleted == [], f"un secondo giro identico ha cancellato: {self.deleted}"
        assert primo == set(self.known)

    def test_id_di_attivita_e_di_contatto_non_si_scontrano(self):
        """Monica's two id sequences both start from 1: activity 2 and contact
        2 exist, and they exist together (verified in production). Without the
        `activity:` discriminator they would be the same document and one would
        delete the other on every pass."""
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

    # -- pruning -------------------------------------------------------------

    def test_il_giro_di_un_utente_non_pota_i_documenti_di_un_altro(self):
        """The defect that has already happened in this codebase, and the reason
        `rag_fetch_known` takes `only_user`. Bob has HIS activities in his own
        Monica: Alice's pass must neither see nor delete them."""
        self.known["monica:activity:99"] = {"bob": "hash-di-bob\0v1"}
        self.cycle(_FakeMonica())
        assert self.deleted == [], f"ha cancellato documenti altrui: {self.deleted}"
        assert self.known["monica:activity:99"] == {"bob": "hash-di-bob\0v1"}

    def test_lo_specchio_markdown_si_pota_solo_per_il_proprietario(self):
        """`delete_markdown` without `user` uses a wildcard across all trees: on
        a PER-USER connector it deletes another person's mirror. The RAG does
        not have the problem (`rag_delete_known_owners` already filters), which
        is why the hole was invisible: it heals on the next cycle, but in the
        meantime the readable copy of the corpus has a gap nobody reports."""
        srv = _FakeMonica()
        self.cycle(srv)
        srv.attivita = [a for a in srv.attivita if a["id"] != 8]
        self.cycle(srv)
        assert self.md_deleted, "non ha potato niente: il test non prova nulla"
        for doc_id, user in self.md_deleted:
            assert user == "alice", f"potatura senza proprietario su {doc_id}"

    def test_una_scansione_incompleta_non_cancella_niente(self):
        """Fail-safe: if `/api/activities` answers badly, its documents do not
        end up in `live_ids` and would all look stale. An HTTP 500 from Monica
        must not empty the corpus."""
        srv_ok = _FakeMonica()
        self.cycle(srv_ok)
        prima = set(self.known)
        self.cycle(_FakeMonica(stato_attivita=500))
        assert self.deleted == [], f"un 500 ha cancellato documenti: {self.deleted}"
        assert set(self.known) == prima

    def test_le_attivita_si_tentano_anche_se_i_contatti_falliscono(self):
        """Two independent collections: a failure on contacts does not concern
        the interactions, and pruning stays switched off regardless."""
        srv = _FakeMonica(contatti=[])
        self.cycle(srv)
        assert any(p.startswith("/api/activities") for p in srv.richieste)

    def test_lo_stato_di_un_documento_potato_non_resta_a_gonfiarsi(self):
        """The state key of the deleted activity disappears with it. It is not
        cosmetic: the state is a JSON file re-read on every cycle, and orphaned
        keys never expire on their own."""
        srv = _FakeMonica()
        self.cycle(srv)
        assert "monica:alice:activity:8" in ING.load_state()
        srv.attivita = [a for a in srv.attivita if a["id"] != 8]
        self.cycle(srv)
        assert "monica:alice:activity:8" not in ING.load_state()

    def test_lo_specchio_markdown_riceve_le_attivita(self):
        """The mirror is the readable copy of the corpus and the input of
        `md_exists`: if it were not written, `md_exists` would stay false
        forever and every night the connector would re-embed the same
        activities without ever concluding anything: a cycle that never ends
        and never reports."""
        self.cycle(_FakeMonica())
        path = ING.md_path("monica", "x", "monica:activity:6", "alice")
        assert os.path.exists(path), f"nessuno specchio in {path}"
        corpo = Path(path).read_text(encoding="utf-8")
        assert "Bob Esempio (Bob)" in corpo and "2026-03-09" in corpo
        assert ING.md_exists("monica", "x", "monica:activity:6", "alice")


if __name__ == "__main__":
    unittest.main(verbosity=2)
