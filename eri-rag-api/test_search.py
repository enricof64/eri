#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Suite offline del percorso di ricerca RAG. Niente rete, niente database,
niente container, nessun modello.

    python3 eri-rag-api/test_search.py
    python3 -m pytest eri-rag-api/test_search.py -q

COME FA A ESSERE OFFLINE. `server.py` importa psycopg2, pgvector e requests,
e `/v1/search` fa tre cose esterne: una chiamata di embedding, due query
Postgres e — se configurato — una chiamata al cross-encoder. Qui i tre moduli
sono sostituiti da doppi prima dell'import, `get_conn` restituisce una
connessione finta che risponde alle due gambe con righe scritte a mano, e
`embed` restituisce un vettore costante. Quello che resta sotto esame è
esattamente la parte interessante: **come le due gambe vengono fuse, che cosa
succede quando una delle due non risponde, e chi decide l'ordine finale**.

PERCHÉ QUESTE PROVE. La ricerca ibrida non è un'ottimizzazione: è il motivo per
cui un numero di fattura, un cognome o un seriale si ritrovano (README, «What
it remembers»). Il vettore da solo non li trova, e la gamba lessicale da sola
non trova le parafrasi. I casi qui sotto tengono fermi i due contratti che
`/v1/ask` legge dall'altra parte:

  * un documento trovato da entrambe le gambe deve battere un documento primo
    in una sola (è tutta la RRF);
  * il campo `score` è la **cosine** per un hit vettoriale e `rrf*K` per un hit
    solo lessicale — due scale diverse nello stesso campo. È già costato un
    difetto (78c2830: riordinare per `score` promuoveva gli hit FTS per
    artefatto di scala e buttava via il riordino del cross-encoder appena
    pagato), quindi va fissato invece che ricordato.

`packages/brain_core/retrieval/test_fusion.py` copre già la normalizzazione per
scope e la fusione a terzili lato eri-brain-api: qui non si duplica niente di
quello, si copre la fusione RRF dentro eri-rag-api e il chunking.
"""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
# `server.py` fa `import rest_auth`: nel container arriva da shared/ copiato in
# /app. Si carica il sorgente versionato, così l'autorizzazione sotto test è
# quella vera e non un finto permissivo.
if str(_ROOT / "shared") not in sys.path:
    sys.path.insert(0, str(_ROOT / "shared"))

SERVER_PY = _HERE / "server.py"


# ── Doppi dei moduli esterni, installati prima dell'import ─────────────────

class _FakeRequests(types.ModuleType):
    """`requests` senza rete: ogni POST passa da qui e i test la governano."""

    def __init__(self):
        super().__init__("requests")
        self.calls: list = []
        self.handler = None

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.handler is None:
            raise AssertionError(f"test offline: chiamata di rete non prevista verso {url}")
        return self.handler(url, **kwargs)


def _install_stubs() -> _FakeRequests:
    psycopg2 = types.ModuleType("psycopg2")
    extras = types.ModuleType("psycopg2.extras")

    class RealDictCursor:            # solo un marcatore: i cursori qui sono finti
        pass

    extras.RealDictCursor = RealDictCursor
    psycopg2.extras = extras
    psycopg2.connect = lambda **k: (_ for _ in ()).throw(
        AssertionError("test offline: tentata una connessione a Postgres"))

    pgvector = types.ModuleType("pgvector")
    pgvector_psycopg2 = types.ModuleType("pgvector.psycopg2")
    pgvector_psycopg2.register_vector = lambda conn: None
    pgvector.psycopg2 = pgvector_psycopg2

    fake_requests = _FakeRequests()
    sys.modules.update({"psycopg2": psycopg2, "psycopg2.extras": extras,
                        "pgvector": pgvector, "pgvector.psycopg2": pgvector_psycopg2,
                        "requests": fake_requests})
    return fake_requests


REQUESTS = _install_stubs()

_spec = importlib.util.spec_from_file_location("_rag_server_under_test", SERVER_PY)
srv = importlib.util.module_from_spec(_spec)
sys.modules["_rag_server_under_test"] = srv
_spec.loader.exec_module(srv)

import rest_auth  # noqa: E402  (dopo gli stub, ma è stdlib-only)
# server.py ha già messo packages/ nel path: l'attore si risolve con brain_core.
from brain_core.auth import deps as auth_deps  # noqa: E402
from brain_core.auth.actor import Actor  # noqa: E402

#: Chi chiama nei test di ricerca: il token di servizio (scope 'all'), come
#: eri-brain-api e brain-assist. L'autorizzazione per persona ha la sua suite
#: (test_isolation.py); qui interessa la fusione.
SERVICE = Actor(user_id="alice", via="service-token", scopes=["all"])


# ── Doppio della connessione psycopg2 ──────────────────────────────────────

def row(rid: str, text: str, score: float, user: str = "alice",
        source: str = "nextcloud", title: str = "", doc_id: str = ""):
    """Una riga come la restituisce RealDictCursor."""
    return {"id": rid, "score": score,
            "payload": {"text": text, "source": source, "title": title or rid,
                        "doc_id": doc_id or rid, "user_id": user}}


class FakeCursor:
    def __init__(self, conn):
        self._conn = conn
        self._rows: list = []

    def execute(self, sql, params=None):
        self._conn.executed.append((sql, params))
        if self._conn.fail_on and self._conn.fail_on in sql:
            raise RuntimeError("syntax error in tsquery: deliberato")
        if "ts_rank" in sql:
            self._rows = self._conn.fts_rows
        elif "embedding <=>" in sql:
            self._rows = self._conn.vec_rows
        else:
            self._rows = []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def close(self):
        self._conn.cursors_closed += 1


class FakeConn:
    """Registra l'SQL, e distingue la gamba vettoriale da quella lessicale sul
    testo della query — che è anche il modo in cui un test si accorge che una
    delle due ha smesso di partire."""

    def __init__(self, vec_rows=(), fts_rows=(), fail_on=None):
        self.vec_rows = list(vec_rows)
        self.fts_rows = list(fts_rows)
        self.fail_on = fail_on
        self.executed: list = []
        self.rollbacks = 0
        self.closed = 0
        self.cursors_closed = 0

    def cursor(self, cursor_factory=None):
        return FakeCursor(self)

    def rollback(self):
        self.rollbacks += 1

    def commit(self):
        pass

    def close(self):
        self.closed += 1

    # comodità per i test
    def sql_of(self, needle):
        return [(s, p) for s, p in self.executed if needle in s]


class _SearchCase(unittest.TestCase):

    def patch(self, name, value):
        old = getattr(srv, name)
        setattr(srv, name, value)
        self.addCleanup(setattr, srv, name, old)
        return value

    def setUp(self):
        REQUESTS.calls.clear()
        REQUESTS.handler = None
        ctx = auth_deps.acting_as(SERVICE)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.patch("embed", lambda text: [0.1] * 4)
        self.patch("RERANK_URL", "")

    def search(self, conn, **kwargs):
        self.conn = conn
        self.patch("get_conn", lambda: conn)
        kwargs.setdefault("query", "quando ho firmato il contratto")
        return srv.search(srv.SearchRequest(**kwargs))

    def ids(self, result):
        return [r["doc_id"] for r in result["results"]]


# ── 1. Chunking ────────────────────────────────────────────────────────────

class TestChunking(unittest.TestCase):
    """Il chunking decide cosa è recuperabile: un pezzo perso non è un
    risultato peggiore, è un fatto che non esiste più."""

    def test_nessun_chunk_supera_la_dimensione_dichiarata(self):
        text = "Frase numero {}. ".format(0) + " ".join(
            f"Frase numero {i} del documento." for i in range(1, 400))
        for c in srv.chunk_text(text):
            self.assertLessEqual(len(c), srv.CHUNK_SIZE)

    def test_niente_va_perso_per_strada(self):
        """Ogni paragrafo deve comparire in almeno un chunk: è la proprietà che
        l'utente vede, perché un paragrafo che non finisce in nessun chunk non
        è più cercabile in nessun modo."""
        paragrafi = [f"Paragrafo {i}: " + "contenuto di riempimento. " * 12
                     for i in range(12)]
        chunks = srv.chunk_text("\n\n".join(paragrafi))
        for i in range(12):
            self.assertTrue(any(f"Paragrafo {i}:" in c for c in chunks),
                            f"paragrafo {i} sparito dal chunking")

    def test_i_chunk_consecutivi_si_sovrappongono(self):
        """La sovrapposizione è ciò che salva una frase a cavallo di due chunk:
        senza, la risposta a una domanda può cadere esattamente nella
        giuntura."""
        text = "".join(f"{i:04d}-parola " for i in range(500))
        chunks = srv.chunk_text(text)
        self.assertGreater(len(chunks), 2)
        for a, b in zip(chunks, chunks[1:]):
            coda = a[-(srv.CHUNK_OVER // 2):]
            self.assertTrue(any(tok and tok in b for tok in coda.split()),
                            "nessuna sovrapposizione fra due chunk consecutivi")

    def test_taglia_sul_confine_di_paragrafo_quando_ce(self):
        primo = "A" * 600
        text = primo + "\n\n" + "B" * 600
        chunks = srv.chunk_text(text)
        self.assertEqual(chunks[0], primo)
        self.assertTrue(chunks[1].startswith("A") or chunks[1].startswith("B"))

    def test_ripiega_sul_confine_di_frase(self):
        text = "x" * 500 + ". " + "y" * 600
        chunks = srv.chunk_text(text)
        self.assertTrue(chunks[0].endswith("."), chunks[0][-20:])

    def test_termina_anche_senza_nessun_confine(self):
        """Un CSV o un PDF estratto male sono una riga unica di 100k caratteri:
        il passo minimo `start + 1` è ciò che impedisce il ciclo infinito."""
        for n in (srv.CHUNK_SIZE - 1, srv.CHUNK_SIZE, srv.CHUNK_SIZE + 1, 100_000):
            with self.subTest(n=n):
                chunks = srv.chunk_text("z" * n)
                self.assertGreaterEqual(len(chunks), 1)
                self.assertEqual(len("".join(chunks)) > 0, True)

    def test_testo_vuoto_o_minuscolo_non_produce_chunk(self):
        self.assertEqual(srv.chunk_text(""), [])
        self.assertEqual(srv.chunk_text("   "), [])
        self.assertEqual(srv.chunk_text("x" * srv.CHUNK_MIN), [])

    def test_appena_sopra_la_soglia_un_chunk_c_e(self):
        """`eri-brain-ingest` accetta un documento da 40 caratteri in su; qui la
        soglia è `> CHUNK_MIN`, cioè 41. I due estremi non coincidono: vedi la
        nota nel report della PR."""
        self.assertEqual(srv.chunk_text("x" * (srv.CHUNK_MIN + 1)),
                         ["x" * (srv.CHUNK_MIN + 1)])


# ── 2. Fusione RRF delle due gambe ─────────────────────────────────────────

class TestHybridFusion(_SearchCase):

    def test_chi_e_trovato_da_entrambe_le_gambe_vince(self):
        """Il cuore della RRF: un documento mediocre per entrambe batte un
        documento primo per una sola. Senza, la gamba lessicale sarebbe solo
        una seconda lista appiccicata in fondo."""
        conn = FakeConn(
            vec_rows=[row("solo-vettore", "parafrasi del contratto", 0.71),
                      row("entrambe", "il contratto di locazione", 0.55)],
            fts_rows=[row("solo-fts", "contratto contratto", 0.9),
                      row("entrambe", "il contratto di locazione", 0.4)])
        self.assertEqual(self.ids(self.search(conn, limit=5))[0], "entrambe")

    def test_il_numero_di_fattura_lo_trova_solo_la_gamba_lessicale(self):
        """Il caso dichiarato nel README. Il vettore restituisce parafrasi
        plausibili e NON la riga con il numero; l'FTS la mette prima. Se la
        gamba lessicale smettesse di essere fusa, questo documento sparirebbe
        dai risultati — non scenderebbe di qualche posto: sparirebbe."""
        vec = [row(f"parafrasi-{i}", f"riepilogo pagamenti {i}", 0.62 - i * 0.01)
               for i in range(5)]
        conn = FakeConn(vec_rows=vec,
                        fts_rows=[row("fattura", "Fattura n. 2026-00412, IBAN FR76…", 0.31)])
        out = self.search(conn, query="fattura 2026-00412", limit=6)
        self.assertIn("fattura", self.ids(out))
        self.assertLess(self.ids(out).index("fattura"), 3)

    def test_il_campo_score_porta_due_scale_diverse(self):
        """Contratto letto da /v1/ask: cosine per un hit vettoriale, `rrf*K`
        (0,90-0,98) per un hit solo lessicale. Chi riordina su questo campo
        mescolando due liste promuove gli hit FTS per artefatto di scala —
        è il difetto 78c2830, e questo test dice esattamente perché."""
        conn = FakeConn(vec_rows=[row("vettoriale", "parafrasi", 0.62)],
                        fts_rows=[row("lessicale", "token esatto", 0.31)])
        per_id = {r["doc_id"]: r["score"] for r in self.search(conn, limit=5)["results"]}
        self.assertEqual(per_id["vettoriale"], 0.62)
        self.assertEqual(per_id["lessicale"], round((1 / 61) * 60, 4))
        self.assertGreater(per_id["lessicale"], per_id["vettoriale"])

    def test_gamba_lessicale_vuota(self):
        punteggi = [0.7, 0.6, 0.5, 0.4]
        vec = [row(f"v{i}", f"testo {i}", s) for i, s in enumerate(punteggi)]
        out = self.search(FakeConn(vec_rows=vec, fts_rows=[]), limit=10)
        self.assertEqual(self.ids(out), ["v0", "v1", "v2", "v3"])
        self.assertEqual([r["score"] for r in out["results"]], punteggi)

    def test_gamba_vettoriale_vuota(self):
        """Corpus filtrato via dallo scope, o indice vuoto: la ricerca deve
        restituire quello che ha, non un errore."""
        fts = [row(f"f{i}", f"testo {i}", 0.5) for i in range(3)]
        out = self.search(FakeConn(vec_rows=[], fts_rows=fts), limit=10)
        self.assertEqual(self.ids(out), ["f0", "f1", "f2"])
        self.assertTrue(all(r["score"] > 0.9 for r in out["results"]))

    def test_entrambe_vuote(self):
        self.assertEqual(self.search(FakeConn(), limit=10), {"results": []})

    def test_la_gamba_lessicale_che_esplode_non_porta_giu_la_ricerca(self):
        """`websearch_to_tsquery` fallisce su certi input, e in psycopg2 uno
        statement fallito aborta la transazione: senza il rollback anche la
        chiusura del cursore e ogni uso successivo della connessione
        fallirebbero. Il risultato atteso è degradare a sola ricerca
        vettoriale, non restituire un 500."""
        vec = [row("v0", "testo", 0.6), row("v1", "altro", 0.5)]
        conn = FakeConn(vec_rows=vec, fts_rows=[row("f0", "x", 0.9)], fail_on="ts_rank")
        out = self.search(conn, query='fattura "non chiusa', limit=10)
        self.assertEqual(self.ids(out), ["v0", "v1"])
        self.assertEqual(conn.rollbacks, 1)
        self.assertEqual(conn.closed, 1)

    def test_il_limite_vale_sul_risultato_fuso(self):
        vec = [row(f"v{i}", "t", 0.9 - i / 100) for i in range(3)]
        fts = [row(f"f{i}", "t", 0.5) for i in range(3)]
        out = self.search(FakeConn(vec_rows=vec, fts_rows=fts), limit=3)
        self.assertEqual(len(out["results"]), 3)

    def test_ogni_hit_dichiara_il_proprio_scope(self):
        """Con più scope in una sola query il chiamante non può più dedurre la
        provenienza dal parametro che ha passato: deve arrivare per riga."""
        conn = FakeConn(vec_rows=[row("a", "t", 0.6, user="alice"),
                                  row("b", "t", 0.5, user="family")])
        out = self.search(conn, user_ids=["alice", "family"], limit=5)
        self.assertEqual({r["doc_id"]: r["user_id"] for r in out["results"]},
                         {"a": "alice", "b": "family"})

    def test_ogni_hit_porta_l_hash_del_contenuto_indicizzato(self):
        """ERI Files `ask` scarta il passaggio di una versione piu' vecchia del
        file: gli serve l'hash che era stato indicizzato (additivo)."""
        r = row("a", "t", 0.6)
        r["payload"]["content_hash"] = "ab" * 32
        out = self.search(FakeConn(vec_rows=[r, row("b", "t", 0.5)]), limit=5)
        by = {x["doc_id"]: x for x in out["results"]}
        self.assertEqual(by["a"]["content_hash"], "ab" * 32)
        self.assertIsNone(by["b"]["content_hash"])


# ── 3. Scope e filtri: una query sola, autorizzata scope per scope ─────────

class TestScopesAndFilters(_SearchCase):

    def test_gli_scope_finiscono_in_una_sola_query(self):
        """Una query per scope non fondeva: pagava un rerank per scope e
        produceva punteggi non confrontabili (78c2830)."""
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.search(conn, user_ids=["Alice", " family "], limit=5)
        vec_queries = conn.sql_of("embedding <=>")
        self.assertEqual(len(vec_queries), 1)
        self.assertIn(["alice", "family"], vec_queries[0][1])
        self.assertIn("= ANY(", vec_queries[0][0])

    def test_uno_scope_non_autorizzato_non_passa_dalla_lista(self):
        """`user_ids` non deve diventare la porta di servizio per leggere lo
        scope di un altro: norm_user va applicato a OGNI elemento."""
        token = rest_auth._current_scope.set("alice")
        self.addCleanup(rest_auth._current_scope.reset, token)
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.patch("get_conn", lambda: conn)
        with self.assertRaises(srv.HTTPException) as caught:
            srv.search(srv.SearchRequest(query="x", user_ids=["alice", "family"]))
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(conn.executed, [], "la query è partita comunque")

    def test_user_id_singolo_resta_supportato(self):
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.search(conn, user_id="Bob", limit=5)
        self.assertIn(["bob"], conn.sql_of("embedding <=>")[0][1])

    def test_il_filtro_di_sorgente_vale_su_entrambe_le_gambe(self):
        """Applicarlo a una gamba sola farebbe rientrare dall'altra i documenti
        di sorgenti che il chiamante ha escluso."""
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)], fts_rows=[row("b", "t", 0.4)])
        self.search(conn, source="paperless", limit=5)
        for sql, params in conn.executed:
            self.assertIn("payload->>'source' = %s", sql)
            self.assertIn("paperless", params)


class TestDocIdPrefixes(_SearchCase):
    """SPEC §21.6: brain-assist searches one project's folders through a doc_id
    prefix (the Nextcloud doc_id is the WebDAV href)."""

    def test_prefix_applies_to_both_legs_and_is_escaped(self):
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)], fts_rows=[row("b", "t", 0.4)])
        self.search(conn, source="nextcloud",
                    doc_id_prefixes=["/remote.php/dav/files/u/Work/Client_100%/"], limit=5)
        self.assertEqual(len(conn.executed), 2)
        for sql, params in conn.executed:
            self.assertIn("payload->>'doc_id' LIKE %s", sql)
            self.assertIn("/remote.php/dav/files/u/Work/Client\\_100\\%/%", params)

    def test_several_prefixes_are_or_ed(self):
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.search(conn, doc_id_prefixes=["/a/", "/b/"], limit=5)
        sql, params = conn.sql_of("embedding <=>")[0]
        self.assertEqual(sql.count("LIKE %s"), 2)
        self.assertIn(" OR ", sql)
        self.assertIn("/a/%", params)
        self.assertIn("/b/%", params)

    def test_filtered_vector_leg_does_not_go_through_the_hnsw_index(self):
        """An HNSW scan filters AFTER taking its ef_search nearest rows of the
        whole table: a small folder would almost always come back empty."""
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.search(conn, doc_id_prefixes=["/a/"], limit=5)
        self.assertIn("OFFSET 0", conn.sql_of("embedding <=>")[0][0])
        conn2 = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.search(conn2, limit=5)
        self.assertNotIn("OFFSET 0", conn2.sql_of("embedding <=>")[0][0])

    def test_empty_prefix_list_means_no_filter(self):
        conn = FakeConn(vec_rows=[row("a", "t", 0.6)])
        self.search(conn, doc_id_prefixes=["", "  "], limit=5)
        self.assertNotIn("LIKE", conn.sql_of("embedding <=>")[0][0])

    def test_like_prefix(self):
        self.assertEqual(srv.like_prefix("/x_y%z\\"), "/x\\_y\\%z\\\\%")


class TestSourcesPrefix(_SearchCase):
    """SPEC §21.9: brain-assist asks which files of one folder are indexed and
    since when, to prefer the Second Brain's text when it is up to date."""

    class _Conn(FakeConn):
        def cursor(self, cursor_factory=None):
            conn = self

            class C(FakeCursor):
                def execute(self, sql, params=None):
                    conn.executed.append((sql, params))
                    self._rows = conn.vec_rows
            return C(self)

    def test_prefix_filter_and_indexed_at(self):
        import datetime
        when = datetime.datetime(2026, 10, 5, 10, 0, tzinfo=datetime.timezone.utc)
        conn = self._Conn(vec_rows=[("nextcloud", "a.pdf", "/d/Work/a.pdf", 3, "h", "v1", when)])
        self.patch("get_conn", lambda: conn)
        out = srv.list_sources(user_id="Alice", source="nextcloud", doc_id_prefix="/d/Work_1/")
        sql, params = conn.executed[0]
        self.assertIn("payload->>'doc_id' LIKE %s", sql)
        self.assertEqual(params, ["alice", "nextcloud", "/d/Work\\_1/%"])
        self.assertEqual(out["sources"][0]["indexed_at"], "2026-10-05T10:00:00+00:00")
        self.assertEqual(out["sources"][0]["content_hash"], "h")

    def test_no_prefix_no_filter(self):
        conn = self._Conn(vec_rows=[])
        self.patch("get_conn", lambda: conn)
        srv.list_sources(user_id="alice", source="nextcloud")
        self.assertNotIn("LIKE", conn.executed[0][0])


# ── 4. Riordino col cross-encoder ──────────────────────────────────────────

def _reranker(order):
    """Un cross-encoder finto che impone l'ordine dato (indici in `documents`)."""
    def handler(url, **kwargs):
        n = len(order)
        return types.SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"results": [{"index": idx, "relevance_score": (n - pos) / n}
                                      for pos, idx in enumerate(order)]})
    return handler


class TestRerank(_SearchCase):

    def _rows(self, n=5):
        return [row(f"d{i}", f"documento {i} " + "x" * 900, 0.9 - i / 100) for i in range(n)]

    def test_spento_se_non_configurato(self):
        self.search(FakeConn(vec_rows=self._rows()), limit=5)
        self.assertEqual(REQUESTS.calls, [], "rerank chiamato senza RERANK_URL")

    def test_l_ordine_del_reranker_vince_sulla_rrf(self):
        self.patch("RERANK_URL", "http://reranker.example")
        REQUESTS.handler = _reranker([3, 0, 4, 1, 2])
        out = self.search(FakeConn(vec_rows=self._rows()), limit=5)
        self.assertEqual(self.ids(out), ["d3", "d0", "d4", "d1", "d2"])

    def test_i_documenti_partono_troncati_a_800_caratteri(self):
        """La latenza del cross-encoder su CPU è lineare nella lunghezza: 12
        documenti a 800 caratteri sono 3,2 s, a 400 sono 1,5 s. Il troncamento
        è la leva, non un dettaglio."""
        self.patch("RERANK_URL", "http://reranker.example")
        REQUESTS.handler = _reranker([0, 1, 2, 3, 4])
        self.search(FakeConn(vec_rows=self._rows()), limit=5)
        payload = REQUESTS.calls[0][1]["json"]
        self.assertTrue(all(len(d) <= 800 for d in payload["documents"]))
        self.assertEqual(payload["top_n"], len(payload["documents"]))
        self.assertEqual(payload["query"], "quando ho firmato il contratto")

    def test_riordina_prima_di_tagliare_sul_limite(self):
        """È tutto il valore del reranker: deve poter promuovere nel top-3 un
        candidato che la RRF aveva messo sesto. Riordinare dopo il taglio
        renderebbe la chiamata inutile e comunque pagata."""
        self.patch("RERANK_URL", "http://reranker.example")
        vec = [row(f"v{i}", "t " + "x" * 900, 0.9 - i / 100) for i in range(3)]
        fts = [row(f"f{i}", "t " + "x" * 900, 0.5) for i in range(3)]
        REQUESTS.handler = _reranker([5, 0, 1, 2, 3, 4])
        out = self.search(FakeConn(vec_rows=vec, fts_rows=fts), limit=3)
        self.assertEqual(len(out["results"]), 3)
        self.assertEqual(self.ids(out)[0], "f2")

    def test_solo_i_primi_RERANK_TOPN_e_la_coda_resta_in_fondo(self):
        self.patch("RERANK_URL", "http://reranker.example")
        self.addCleanup(srv.os.environ.pop, "RERANK_TOPN", None)
        srv.os.environ["RERANK_TOPN"] = "3"
        REQUESTS.handler = _reranker([2, 1, 0])
        out = self.search(FakeConn(vec_rows=self._rows()), limit=5)
        self.assertEqual(len(REQUESTS.calls[0][1]["json"]["documents"]), 3)
        self.assertEqual(self.ids(out), ["d2", "d1", "d0", "d3", "d4"])

    def test_un_reranker_rotto_non_rompe_la_ricerca(self):
        """Il cross-encoder è opzionale e gira su CPU: quando è giù, la ricerca
        deve degradare all'ordine RRF, non restituire un errore."""
        self.patch("RERANK_URL", "http://reranker.example")
        casi = {
            "irraggiungibile": lambda url, **k: (_ for _ in ()).throw(OSError("connection refused")),
            "http 500": lambda url, **k: types.SimpleNamespace(
                raise_for_status=lambda: (_ for _ in ()).throw(RuntimeError("500")),
                json=lambda: {}),
            "risposta senza results": lambda url, **k: types.SimpleNamespace(
                raise_for_status=lambda: None, json=lambda: {}),
            "indice fuori intervallo": _reranker([99, 0]),
        }
        for nome, handler in casi.items():
            with self.subTest(caso=nome):
                REQUESTS.handler = handler
                out = self.search(FakeConn(vec_rows=self._rows()), limit=5)
                self.assertEqual(self.ids(out), ["d0", "d1", "d2", "d3", "d4"])

    def test_un_solo_candidato_non_si_riordina(self):
        """Niente da fondere e niente da riordinare: pagare 250 ms di CPU per
        confermare l'unico risultato è puro spreco."""
        self.patch("RERANK_URL", "http://reranker.example")
        self.search(FakeConn(vec_rows=self._rows(1)), limit=5)
        self.assertEqual(REQUESTS.calls, [])


class TestHitPosition(unittest.TestCase):
    """SPEC §153.3: a hit says where it is in its document, so a cited source
    opens at that chunk (additive keys; old rows have none)."""

    def test_posizione_del_risultato(self):
        self.assertEqual(srv._hit_position({"chunk_index": 12, "part_index": "1", "part_total": 3}),
                         {"chunk_index": 12, "part_index": 1, "part_total": 3})
        self.assertEqual(srv._hit_position({"text": "x"}), {})
        self.assertEqual(srv._hit_position({"chunk_index": True, "page": "boh"}), {})
        self.assertEqual(srv._hit_position({"page": 4}), {"page": 4})


if __name__ == "__main__":
    unittest.main(verbosity=2)
