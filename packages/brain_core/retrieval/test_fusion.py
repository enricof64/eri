# SPDX-License-Identifier: AGPL-3.0-only
from brain_core.retrieval import content_key, normalise_by_scope


def _norms(items):
    return [round(i["_norm"], 4) for i in items]


def test_normalises_each_scope_against_its_own_best():
    items = [
        {"user_id": "alice", "score": 0.60},
        {"user_id": "alice", "score": 0.30},
        {"user_id": "family", "score": 0.40},
        {"user_id": "family", "score": 0.20},
    ]
    normalise_by_scope(items)
    assert _norms(items) == [1.0, 0.5, 1.0, 0.5]


def test_regressione_mutuo_lo_scope_condiviso_entra_nei_primi_posti():
    """Punteggi di esempio per una query sul mutuo di coppia.

    Il difetto non era che UNA memoria finisse fuori: era che l'intero scope
    condiviso restava sotto l'intero scope personale, sempre, per costruzione.
    Qui `alice` ha il pavimento a 0.5077 e `family` il tetto a 0.4907, quindi
    ordinando per punteggio grezzo nessuna memoria condivisa entra nei primi
    otto — e le memorie condivise sono quelle che parlano del mutuo, mentre le
    personali sono fatture di un fornitore. Dopo la normalizzazione il
    grappolo rilevante deve risalire.

    Nota su cosa NON garantisce: la memoria di riga singola sul mutuo (0.4162) è la meno somigliante del suo scope e resta ultima
    anche dopo. Il guadagno misurato è il grappolo condiviso nelle prime
    posizioni, non la promozione di quel singolo record.
    """
    alice = [0.5901, 0.5273, 0.5218, 0.5200, 0.5142, 0.5109, 0.5087, 0.5077]
    family = [0.4907, 0.4893, 0.4839, 0.4655, 0.4162]
    items = ([{"user_id": "alice", "score": s} for s in alice]
             + [{"user_id": "family", "score": s} for s in family])

    def family_in_top(seq, n):
        return sum(1 for i in seq[:n] if i["user_id"] == "family")

    by_raw = sorted(items, key=lambda x: x["score"], reverse=True)
    assert family_in_top(by_raw, 8) == 0, "prima: nessuna memoria condivisa nei primi otto"

    normalise_by_scope(items)
    by_norm = sorted(items, key=lambda x: x["_norm"], reverse=True)
    assert family_in_top(by_norm, 5) >= 3, "dopo: il grappolo condiviso deve risalire"


def test_uno_scope_che_crolla_resta_penalizzato():
    """La normalizzazione non deve degenerare in round-robin: il secondo
    risultato di uno scope che si stacca molto dal proprio migliore deve
    restare sotto il secondo di uno scope più uniforme."""
    items = [
        {"user_id": "uniforme", "score": 0.50},
        {"user_id": "uniforme", "score": 0.48},
        {"user_id": "crollato", "score": 0.90},
        {"user_id": "crollato", "score": 0.09},
    ]
    normalise_by_scope(items)
    uniforme_2 = items[1]["_norm"]
    crollato_2 = items[3]["_norm"]
    assert crollato_2 < uniforme_2


def test_punteggi_assenti_o_nulli_non_dividono_per_zero():
    items = [
        {"user_id": "a", "score": None},
        {"user_id": "a"},
        {"user_id": "b", "score": 0.0},
        {"user_id": "c", "score": -1.0},
    ]
    normalise_by_scope(items)
    assert _norms(items) == [0.0, 0.0, 0.0, 0.0]


def test_scope_mancante_trattato_come_uno_solo():
    items = [{"score": 0.8}, {"score": 0.4}]
    normalise_by_scope(items)
    assert _norms(items) == [1.0, 0.5]


# ── content_key: deduplica sul contenuto ────────────────────────────────────

def test_collassa_la_stessa_frase_scritta_uguale():
    """Il caso: «quando e nata Bob» restituiva tre volte la stessa frase
    (qui inventata) con tre UUID mem0 diversi, e la vecchia chiave `id or text[:60]` le teneva
    tutte perché l'id c'era sempre."""
    assert content_key("Nata il 1 gennaio 1970") == content_key("Nata il 1 gennaio 1970")


def test_ignora_maiuscole_punteggiatura_e_spazi():
    assert content_key("Lieu de travail : Exempleville") == content_key("lieu de travail: exempleville")
    assert content_key("  Alice  è   qui.  ") == content_key("Alice è qui")


def test_non_collassa_varianti_che_perderebbero_un_dettaglio():
    """Il vincolo di sicurezza: la deduplica NON deve fondere quasi-uguali.
    Queste due hanno Jaccard 1.00 sui token lunghi, perché '7' è corto e cade;
    fonderle butterebbe il numero dell'appartamento."""
    a = "Mario and Anna own an apartment at 12 Rue de l'Exemple, 00000 EXEMPLEVILLE"
    b = "Mario and Anna own Apartment 7 at 12 Rue de l'Exemple, 00000 EXEMPLEVILLE"
    assert content_key(a) != content_key(b)


def test_testo_vuoto_non_e_una_chiave():
    """Un testo vuoto normalizza a stringa vuota: chi la usa deve trattarla come
    'nessuna chiave', altrimenti il primo elemento senza testo ne scarta tutti
    gli altri."""
    assert content_key("") == ""
    assert content_key("   .,;   ") == ""
    assert content_key(None) == ""


# ── fusione col cross-encoder ───────────────────────────────────────────────

from brain_core.retrieval import coarse_rank, rerank_informative, rrf_score


def test_coarse_rank_stesso_terzile_stesso_rango():
    """La proprietà che regge tutta la fusione: dentro un terzile il reranker
    non ha voce, quindi a decidere resta l'ordine corrente."""
    assert coarse_rank(0, 12) == coarse_rank(3, 12)
    assert coarse_rank(4, 12) == coarse_rank(7, 12)
    assert coarse_rank(8, 12) == coarse_rank(11, 12)


def test_coarse_rank_terzili_ordinati_e_1_based():
    a, b, c = coarse_rank(0, 12), coarse_rank(4, 12), coarse_rank(8, 12)
    assert 1.0 <= a < b < c
    assert (a, b, c) == (2.5, 6.5, 10.5)


def test_coarse_rank_casi_degeneri():
    assert coarse_rank(0, 0) == 1.0
    assert coarse_rank(0, 1) == 1.0
    assert coarse_rank(0, 2) in (1.0, 1.5)


def test_rrf_premia_i_ranghi_bassi_ed_e_simmetrico():
    assert rrf_score(1, 1) > rrf_score(1, 5) > rrf_score(5, 5)
    assert rrf_score(2, 7) == rrf_score(7, 2)


def _fuse(rank_a_to_b, n, k=60.0):
    """Riproduce la fusione del server: rango A = posizione, rango B sgrossato."""
    return sorted(range(n), key=lambda i: (-rrf_score(i + 1, coarse_rank(rank_a_to_b[i], n), k), i))


def test_accettazione_1_chi_e_bob_non_regredisce():
    """Ranghi di esempio. 'Alice's partner is Bob' è rA=2/rB=2, un altro fatto
    su Bob è rA=3/rB=1: il reranker preferisce il secondo. Sgrossando a terzili
    finiscono nello stesso terzile, il reranker si elide e vince l'ordine
    corrente — che è il criterio di accettazione."""
    rb = {0: 9, 1: 1, 2: 0, 3: 2, 4: 3, 5: 8, 6: 4, 7: 5, 8: 6, 9: 7, 10: 10, 11: 11}
    order = _fuse(rb, 12)
    assert order.index(1) < order.index(2)


def test_accettazione_2_il_mutuo_migliora():
    """Ranghi di esempio. La memoria della fattura è rA=1 (prima per cosine) ma rB=8 per il
    reranker: sta in un terzile peggiore delle memorie family sul mutuo e deve
    uscire dai primi tre."""
    rb = {0: 7, 1: 0, 2: 1, 3: 3, 4: 2, 5: 9, 6: 4, 7: 5, 8: 6, 9: 8, 10: 10, 11: 11}
    order = _fuse(rb, 12)
    assert order.index(0) >= 3, f"la fattura è al posto {order.index(0)+1}"
    assert order[0] == 1 and order[1] == 2


def test_fusione_deterministica_a_parita_di_punteggio():
    """Tutti nello stesso terzile e quindi tutti a pari RRF: l'ordine deve
    restare quello corrente, non uno qualsiasi."""
    rb = {i: i for i in range(3)}
    assert _fuse(rb, 3) == [0, 1, 2]


def test_cancello_chiuso_solo_su_opinioni_vuote():
    assert rerank_informative([0.9, 0.5, 0.1]) is True
    # tutti identici: nessun ordine da fondere
    assert rerank_informative([0.4, 0.4, 0.4]) is False
    # troppo pochi candidati perché i terzili vogliano dire qualcosa
    assert rerank_informative([0.9, 0.1]) is False


def test_cancello_aperto_su_punteggi_piccolissimi():
    """Deliberato: la query del mutuo ha max 0.00051 ed è quella che il
    reranker deve correggere. Un cancello su magnitudine la escluderebbe."""
    assert rerank_informative([0.000510, 0.000063, 0.000016]) is True
