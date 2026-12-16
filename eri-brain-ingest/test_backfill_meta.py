#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Suite offline di backfill_meta.py. Niente rete, niente database, niente
container — stesso principio di test_ingest.py: `ingest` è un modulo caricato
con un `httpx` sentinella, e `backfill_meta` viene caricato DOPO, con quel
modulo già piazzato in `sys.modules["ingest"]`.

    python3 eri-brain-ingest/test_backfill_meta.py
    python3 -m pytest eri-brain-ingest/test_backfill_meta.py -q

COSA COPRE. Che ogni sorgente derivi la data/i metadati nel modo descritto
nel docstring di backfill_meta.py senza scaricare il contenuto dei documenti
(tranne il calendario, un chunk corto); che il batching rispetti `--batch`;
che `--dry-run` non scriva nulla; che il backfill di Nextcloud faccia UN
PROPFIND per cartella, non uno per file; che l'unica rotta di scrittura sia
`PATCH /v1/documents/meta` — mai `/v1/ingest` o `/v1/jobs/ingest`, perché
questo script non deve MAI re-incorporare un documento.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

from test_support import _FakeResponse, _run, load_ingest

_HERE = Path(__file__).resolve().parent
BACKFILL_PY = _HERE / "backfill_meta.py"

_LOAD_COUNTER = [0]


def load_backfill(ingest_mod):
    """Carica backfill_meta.py per percorso con `ingest` già risolto.

    `import ingest` dentro backfill_meta.py deve trovare il modulo di test
    (quello con l'ambiente fissato e `httpx` disinnescato), non un
    `ingest.py` vero cercato sul path — da cui il piazzamento in
    `sys.modules` PRIMA di eseguire il file."""
    sys.modules["ingest"] = ingest_mod
    _LOAD_COUNTER[0] += 1
    name = f"_backfill_under_test_{_LOAD_COUNTER[0]}"
    spec = importlib.util.spec_from_file_location(name, BACKFILL_PY)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ING = load_ingest()
BF = load_backfill(ING)


def _dumps(obj):
    return json.dumps(obj)


class _FakeBackfillHTTP:
    """Un solo doppio per le tre API che backfill_meta parla: eri-rag-api
    (sources/document/documents-meta), Paperless e Nextcloud — dispaccia in
    base all'URL, perché ogni collettore apre il proprio `AsyncClient` con
    argomenti diversi (`headers=`, `base_url=`, `auth=`) che qui non contano:
    `AsyncClient(*a, **k)` li ignora tutti e restituisce sempre se stesso.
    """

    def __init__(self, sources=None, documents=None, paperless_docs=None,
                correspondents=None, document_types=None, nc_tree=None):
        self.sources = sources or {}        # {(user, source): [sources...]}
        self.documents = documents or {}     # {(user, doc_id): "text"}
        self.paperless_docs = paperless_docs or []
        self.correspondents = correspondents or []
        self.document_types = document_types or []
        self.nc_tree = nc_tree or {}          # {href: "RFC1123 lastmod"}
        self.calls: list = []
        self.patched: list = []
        self.propfinds: list = []

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        self.calls.append(url)
        if url.endswith("/v1/sources"):
            key = (params["user_id"], params["source"])
            return _FakeResponse(_dumps({"sources": self.sources.get(key, [])}), 200)
        if url.endswith("/v1/document"):
            key = (params["user_id"], params["doc_id"])
            text = self.documents.get(key)
            if text is None:
                return _FakeResponse("", 404)
            return _FakeResponse(_dumps({"chunks": [{"index": 0, "text": text}]}), 200)
        if url.startswith("/api/correspondents/"):
            return _FakeResponse(_dumps({"results": self.correspondents, "next": None}), 200)
        if url.startswith("/api/document_types/"):
            return _FakeResponse(_dumps({"results": self.document_types, "next": None}), 200)
        if url.startswith("/api/documents/"):
            return _FakeResponse(_dumps({"results": self.paperless_docs, "next": None}), 200)
        raise AssertionError(f"GET non previsto: {url}")

    async def patch(self, url, json=None, headers=None):
        self.calls.append(url)
        self.patched.append(json["items"])
        n = len(json["items"])
        return _FakeResponse(_dumps({"items": n, "updated_documents": n, "updated_chunks": n}), 200)

    async def post(self, url, *a, **k):
        # Non deve MAI succedere: il backfill non re-incorpora.
        raise AssertionError(f"POST non previsto (il backfill non deve mai ingest-are): {url}")

    async def request(self, method, url, headers=None, content=None):
        assert method == "PROPFIND", method
        self.propfinds.append(url)
        blocks = []
        for href, lastmod in self.nc_tree.items():
            parent = href.rsplit("/", 1)[0] + "/"
            if not url.endswith(parent):
                continue
            blocks.append(f"<d:response><d:href>{href}</d:href>"
                          f"<d:getlastmodified>{lastmod}</d:getlastmodified></d:response>")
        return _FakeResponse("<d:multistatus>" + "".join(blocks) + "</d:multistatus>", 207)


class _Case(unittest.TestCase):
    def setUp(self):
        self._saved = {}
        self.addCleanup(self._restore)

    def patch_ing(self, name, value):
        self._saved[("ing", name)] = getattr(ING, name)
        setattr(ING, name, value)

    def patch_bf(self, name, value):
        """`backfill_meta.py` does its own `import httpx`: patching
        `ingest.httpx` (as the connector tests do) has no effect on it, so
        the double has to go on `BF`, not on `ING`."""
        self._saved[("bf", name)] = getattr(BF, name)
        setattr(BF, name, value)

    def _restore(self):
        for (where, name), value in self._saved.items():
            setattr(ING if where == "ing" else BF, name, value)


# ── sorgenti per-giorno: la data e' la coda del doc_id ──────────────────────

class TestGiornoDalDocId(_Case):
    def test_immich_dawarich_wearables(self):
        fake = _FakeBackfillHTTP(sources={
            ("alice", "immich"): [{"doc_id": "immich-2026-03-02", "title": "Photos 2026-03-02"}],
            ("alice", "dawarich"): [{"doc_id": "dawarich-2026-03-03", "title": "Places 2026-03-03"}],
            ("alice", "wearables"): [{"doc_id": "wearables-2026-03-04", "title": "Health 2026-03-04"}],
        })
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        for source, day in (("immich", "2026-03-02"), ("dawarich", "2026-03-03"),
                            ("wearables", "2026-03-04")):
            with self.subTest(source=source):
                seen, items = _run(BF.COLLECTORS[source]())
                self.assertEqual(seen, 1)
                self.assertEqual(items, [{"user_id": "alice", "source": source,
                                          "doc_id": f"{source}-{day}", "doc_date": day}])

    def test_doc_id_senza_data_riconoscibile_viene_scartato(self):
        fake = _FakeBackfillHTTP(sources={
            ("alice", "immich"): [{"doc_id": "immich-???", "title": "mah"}],
        })
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF.COLLECTORS["immich"]())
        self.assertEqual(seen, 1)
        self.assertEqual(items, [])


# ── calendario: dal contenuto, poi dal doc_id ───────────────────────────────

class TestCalendario(_Case):
    def test_data_dal_contenuto(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "calendar"): [{"doc_id": "calendar-riunione-20260315"}]},
            documents={("alice", "calendar-riunione-20260315"):
                      "Event: Riunione\nDate: 2026-03-15\nLocation: ufficio"})
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF._collect_calendar())
        self.assertEqual(seen, 1)
        self.assertEqual(items, [{"user_id": "alice", "source": "calendar",
                                  "doc_id": "calendar-riunione-20260315", "doc_date": "2026-03-15"}])

    def test_senza_contenuto_ripiega_sulla_coda_a_8_cifre_del_doc_id(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "calendar"): [{"doc_id": "calendar-bday-luca-20270905"}]})
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF._collect_calendar())
        self.assertEqual(items, [{"user_id": "alice", "source": "calendar",
                                  "doc_id": "calendar-bday-luca-20270905", "doc_date": "2027-09-05"}])

    def test_evento_singolo_senza_coda_e_senza_contenuto_resta_senza_data(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "calendar"): [{"doc_id": "calendar-notaio"}]})
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF._collect_calendar())
        self.assertEqual(seen, 1)
        self.assertEqual(items, [])


# ── paperless: created + nomi di correspondent/document_type ───────────────

class TestPaperless(_Case):
    def test_data_e_nomi(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "paperless"): [{"doc_id": "paperless:42"}]},
            paperless_docs=[{"id": 42, "created": "2026-03-15T10:00:00+01:00",
                            "correspondent": 1, "document_type": 1}],
            correspondents=[{"id": 1, "name": "acme"}],
            document_types=[{"id": 1, "name": "invoice"}])
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        self.patch_ing("PAPERLESS_URL", "http://paperless.example")
        self.patch_ing("PAPERLESS_TOKEN", "t0k3n")
        seen, items = _run(BF._collect_paperless())
        self.assertEqual(seen, 1)
        self.assertEqual(items, [{"user_id": "alice", "source": "paperless",
                                  "doc_id": "paperless:42", "doc_date": "2026-03-15",
                                  "meta": {"correspondent": "acme", "document_type": "invoice"}}])

    def test_non_configurato_non_vede_e_non_invia_niente(self):
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", _FakeBackfillHTTP())
        self.patch_ing("PAPERLESS_URL", "")
        self.patch_ing("PAPERLESS_TOKEN", "")
        seen, items = _run(BF._collect_paperless())
        self.assertEqual((seen, items), (0, []))

    def test_documento_non_piu_indicizzato_viene_ignorato(self):
        """Un documento che Paperless ha ma che /v1/sources non elenca più
        (cancellato dal RAG) non deve generare un PATCH a vuoto."""
        fake = _FakeBackfillHTTP(
            sources={("alice", "paperless"): []},
            paperless_docs=[{"id": 99, "created": "2026-01-01", "correspondent": None,
                            "document_type": None}])
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_bf("httpx", fake)
        self.patch_ing("PAPERLESS_URL", "http://paperless.example")
        self.patch_ing("PAPERLESS_TOKEN", "t0k3n")
        seen, items = _run(BF._collect_paperless())
        self.assertEqual((seen, items), (0, []))


# ── nextcloud: un PROPFIND per cartella, non per file ───────────────────────

class TestNextcloud(_Case):
    BASE = "/remote.php/dav/files/alice"

    def test_un_propfind_per_cartella(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "nextcloud"): [
                {"doc_id": f"{self.BASE}/Docs/a.md"},
                {"doc_id": f"{self.BASE}/Docs/b.md"},
                {"doc_id": f"{self.BASE}/Other/c.md"},
            ]},
            nc_tree={
                f"{self.BASE}/Docs/a.md": "Mon, 26 Jul 2026 20:12:16 GMT",
                f"{self.BASE}/Docs/b.md": "Tue, 27 Jul 2026 09:00:00 GMT",
                f"{self.BASE}/Other/c.md": "Wed, 28 Jul 2026 10:00:00 GMT",
            })
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_ing("connections", lambda service: [
            ("alice", {"url": "http://nc.example", "user": "alice", "password": "segreto"})])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF._collect_nextcloud())
        self.assertEqual(seen, 3)
        self.assertEqual(len(fake.propfinds), 2, fake.propfinds)
        by_doc = {it["doc_id"]: it["doc_date"] for it in items}
        self.assertEqual(by_doc, {f"{self.BASE}/Docs/a.md": "2026-07-26",
                                  f"{self.BASE}/Docs/b.md": "2026-07-27",
                                  f"{self.BASE}/Other/c.md": "2026-07-28"})

    def test_cartella_assente_non_blocca_le_altre(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "nextcloud"): [
                {"doc_id": f"{self.BASE}/Vanished/a.md"},
                {"doc_id": f"{self.BASE}/Docs/b.md"},
            ]},
            nc_tree={f"{self.BASE}/Docs/b.md": "Tue, 27 Jul 2026 09:00:00 GMT"})
        self.patch_ing("all_users", lambda: ["alice"])
        self.patch_ing("connections", lambda service: [
            ("alice", {"url": "http://nc.example", "user": "alice", "password": "segreto"})])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF._collect_nextcloud())
        self.assertEqual(seen, 2)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["doc_id"], f"{self.BASE}/Docs/b.md")

    def test_marker_esclude_gli_href_di_un_altro_account(self):
        fake = _FakeBackfillHTTP(
            sources={("alice", "nextcloud"): [{"doc_id": f"{self.BASE}/a.md"}],
                    ("bob", "nextcloud"): [{"doc_id": "/remote.php/dav/files/bob/x.md"}]},
            nc_tree={f"{self.BASE}/a.md": "Mon, 26 Jul 2026 20:12:16 GMT",
                    "/remote.php/dav/files/bob/x.md": "Mon, 26 Jul 2026 20:12:16 GMT"})
        self.patch_ing("all_users", lambda: ["alice", "bob"])
        self.patch_ing("connections", lambda service: [
            ("alice", {"url": "http://nc.example", "user": "alice", "password": "segreto"})])
        self.patch_bf("httpx", fake)
        seen, items = _run(BF._collect_nextcloud())
        self.assertEqual(seen, 2)   # visti su /v1/sources: uno per account
        self.assertEqual([it["doc_id"] for it in items], [f"{self.BASE}/a.md"])


# ── batching e dry-run ──────────────────────────────────────────────────────

class TestApply(_Case):
    def _items(self, n):
        return [{"user_id": "alice", "source": "x", "doc_id": f"d{i}", "doc_date": "2026-01-01"}
                for i in range(n)]

    def test_batch_250_in_3_chiamate_di_massimo_100(self):
        fake = _FakeBackfillHTTP()
        self.patch_bf("httpx", fake)
        items = self._items(250)
        _run(BF._apply("x", 250, items, dry_run=False, batch=100, sleep=0))
        self.assertEqual(len(fake.patched), 3)
        self.assertEqual([len(b) for b in fake.patched], [100, 100, 50])

    def test_dry_run_non_invia_niente(self):
        fake = _FakeBackfillHTTP()
        self.patch_bf("httpx", fake)
        items = self._items(5)
        _run(BF._apply("x", 5, items, dry_run=True, batch=100, sleep=0))
        self.assertEqual(fake.patched, [])
        self.assertEqual(fake.calls, [])

    def test_solo_patch_mai_ingest(self):
        """L'unica rotta di scrittura è PATCH /v1/documents/meta: niente in
        questo giro deve mai toccare /v1/ingest o /v1/jobs/ingest."""
        fake = _FakeBackfillHTTP()
        self.patch_bf("httpx", fake)
        items = self._items(3)
        _run(BF._apply("x", 3, items, dry_run=False, batch=100, sleep=0))
        self.assertEqual(len(fake.patched), 1)
        for url in fake.calls:
            self.assertNotIn("/v1/ingest", url)
            self.assertNotIn("/v1/jobs/ingest", url)
        self.assertTrue(all("/v1/documents/meta" in c for c in fake.calls))


if __name__ == "__main__":
    unittest.main()
