# SPDX-License-Identifier: MPL-2.0
"""Ingest suite: TestNextcloudCycle TestEsclusionePerTagNextcloud"""
from __future__ import annotations

import os
import unittest

from test_support import ING, _async_stub, _FakeResponse, _FakeWebDAV, _IngestCase, _run


class TestNextcloudCycle(_IngestCase):
    """The most complex connector, driven end to end: WebDAV walk, etag skip,
    routing, Markdown mirror, pruning of stale documents."""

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
        # Account declared shared: the per-folder rules apply.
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
        """Audit 2026-10-11, finding 15: on Alice's personal account the "Bob"
        folder is hers (notes about Bob), not Bob's."""
        self._cycle()
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(by_doc[f"{self.BASE}/Bob/scheda.md"]["user"], "alice")

    def test_account_non_piu_condiviso_sposta_e_ripulisce_i_distillati(self):
        """A document routed to Bob goes back to Alice when the account stops
        being shared: Bob's RAG copy and distilled facts are removed."""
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
        """The etag skip is valid only if the work it stands for was really
        completed: if the mirror is missing, the previous cycle stopped halfway
        and skipping would cement the gap forever."""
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
        """New etag, identical content: the hash skip must rewrite
        `state[nc:<href>]` before exiting, otherwise the stored etag stays the
        old one and the next cycle downloads again. Forever.

        Nextcloud changes the etag on every write, even when the bytes do not
        change (re-uploading the same file, a sync client rewriting metadata):
        without this line the file enters a download + extraction loop on every
        pass, and for a PDF going through vision OCR that is real GPU work.
        `ingest_affine` always had the right order (state before the check), so
        this was an oversight here.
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

    def test_un_elenco_illeggibile_non_cancella_nulla(self):
        """A listing nobody could parse used to read as "no files" and every document was deleted as
        stale. It stops the pass, loudly, and deletes nothing."""
        self._cycle()
        self.deleted.clear()

        class _Broken(_FakeWebDAV):
            async def request(self, method, url, headers=None, content=None):
                return _FakeResponse("<html><body>502 Bad Gateway</body></html>")

        self.patch("httpx", _Broken(self.tree))
        _run(ING._ingest_nextcloud_one("alice", self.CFG))
        self.assertEqual(self.deleted, [])
        self.assertTrue(any("not well-formed" in m or "not a DAV" in m for m in self.errors.messages),
                        self.errors.messages)

    def test_la_sparizione_di_massa_e_rifiutata_dall_interruttore(self):
        """Many documents vanishing at once is a broken source until proven otherwise: nothing is
        deleted, the pass is reported as failed. A single removal still goes through."""
        for i in range(10):
            self.tree[f"{self.BASE}/f{i}.md"] = f"e{i}"
        self._cycle()
        os.environ["INGEST_STALE_MAX_COUNT"] = "2"
        self.addCleanup(os.environ.pop, "INGEST_STALE_MAX_COUNT", None)
        for i in range(8):
            del self.tree[f"{self.BASE}/f{i}.md"]
        self.deleted.clear()
        _run(ING._ingest_nextcloud_one("alice", self.CFG))
        self.assertEqual(self.deleted, [])
        self.assertTrue(any("stale deletion refused" in m for m in self.errors.messages), self.errors.messages)

    def test_il_giro_di_un_account_non_pota_i_documenti_di_un_altro(self):
        """`known` comes from all users: without the filter on the
        `/files/<account>/` marker, one account's pass would declare every other
        account's documents stale and delete them."""
        self._cycle()
        self.known["/remote.php/dav/files/altroaccount/segreto.md"] = {"bob": "h\0v1"}
        self.deleted.clear()
        self._cycle()
        self.assertEqual(self.deleted, [])

    def test_uno_skip_volontario_viene_ricordato(self):
        """A file that is too small is not indexed, but the decision must be
        recorded: otherwise it is downloaded again on every cycle, forever."""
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
        """SPEC §119: `_ingest_nextcloud_one` passes `lastmod.get(href, "")`,
        already normalized by `_http_date_to_iso`; `_FakeWebDAV` always answers
        with the same RFC 1123 `getlastmodified`."""
        self._cycle()
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(by_doc[f"{self.BASE}/nota.md"]["doc_date"], "2026-07-26")


class TestEsclusionePerTagNextcloud(unittest.TestCase):
    """The `nobrain` tag on a Nextcloud folder keeps it out of the ingest.

    The XML blocks below reproduce the SHAPE of a real Nextcloud response
    (made-up paths and names): the shape of the response is exactly what hides
    the trap. The server ALWAYS answers with a 404 propstat for
    `oc:system-tags`, even when the tag is there; the good value is in
    `nc:system-tags` with status 200. Whoever queries the `oc:` namespace reads
    "no tags" and never notices.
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
        """There is only one exclusion tag: any other label the user uses for
        their own purposes must not make the folder disappear."""
        assert not ING._has_excluded_tag(self.ALTRO_TAG)

    def test_basta_uno_dei_tag_e_le_maiuscole_non_contano(self):
        assert ING._has_excluded_tag(self.PIU_TAG)

    def test_senza_proprieta_non_esclude_nulla(self):
        """Regression: if the PROPFIND ever stopped requesting
        `nc:system-tags`, the filter must switch off rather than exclude at
        random."""
        assert not ING._has_excluded_tag('<d:href>/x/</d:href>')


if __name__ == "__main__":
    unittest.main(verbosity=2)
