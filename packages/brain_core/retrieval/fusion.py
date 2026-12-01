# SPDX-License-Identifier: AGPL-3.0-only
"""Fusione di liste di risultati che vengono da ricerche diverse."""
import re
from typing import Dict, List

NORM_KEY = "_norm"

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def content_key(text: str) -> str:
    """Chiave di deduplica sul CONTENUTO, non sull'identificatore.

    /v1/ask deduplicava con `id or text[:60]`, e per il layer memorie l'`id` c'è
    sempre (è un UUID di mem0): il ripiego sul testo non è mai entrato in
    funzione, quindi di fatto non c'era nessuna deduplica di contenuto. Il
    sintomo: su una domanda come «quando e nata Bob» le prime tre memorie
    potevano essere tre volte la stessa frase, con tre UUID diversi.

    Normalizza in minuscolo, butta la punteggiatura e collassa gli spazi, quindi
    unisce solo ciò che è la STESSA frase scritta uguale. Deliberatamente NON
    fa somiglianza fuzzy: 'own an apartment at 12 Rue de l'Exemple' e 'own Apartment
    7 at 12 Rue de l'Exemple' hanno Jaccard 1.00 sui token lunghi (il numero interno
    '7' è corto e cade), e fonderle butterebbe via il numero
    dell'appartamento. Scegliere quale variante sopravvive fra due quasi-uguali
    è una decisione di prodotto, non un dettaglio di fusione: qui si collassa
    solo l'identico, che è sempre sicuro.
    """
    return " ".join(_PUNCT.sub(" ", (text or "").lower()).split())


# ── fusione con un cross-encoder ────────────────────────────────────────────
#
# Misurato sui candidati del layer memorie di otto query di prova
# (bge-reranker-v2-m3 su CPU, 12 candidati), qui con etichette generiche:
#
#   query                         max        mediana   max/med    CV
#   A (domanda utile)             0.000510   0.000063     8.05   1.148
#   B (su una persona)            0.896979   0.083048    10.80   1.118
#   C                             0.002758   0.000398     6.94   1.294
#   D                             0.004141   0.000336    12.34   1.683
#   E                             0.000515   0.000120     4.30   0.961
#   F (su una persona)            0.131202   0.000517   253.91   1.757
#   G                             0.633589   0.007205    87.94   1.761
#   rumore: asdfgh qwerty zxcvbn  0.000103   0.000017     5.94   0.875
#
# Due conclusioni, entrambe controintuitive e entrambe misurate.
#
# 1. I punteggi ASSOLUTI non dicono se l'opinione è utile. La query A —
#    quella su cui il reranker ha ragione, e sposta le memorie giuste in
#    cima — ha un massimo di 0.00051, cioè lo stesso ordine di grandezza di
#    'asdfgh qwerty zxcvbn' (0.00010). Un cancello su spread o massimo assoluto
#    che escluda il rumore escluderebbe anche A. E i rapporti relativi
#    non separano meglio: la query senza senso ha max/med 5.94, PIÙ ALTO di
#    E (4.30) — su punteggi quasi nulli il rapporto
#    amplifica il rumore invece di misurare la confidenza.
#
# 2. Quindi l'ordinamento FINE del reranker non è affidabile, ma il suo
#    giudizio GROSSO sì: distingue «questo è fra i più pertinenti» da «questo
#    non lo è». `coarse_rank` è esattamente questa affermazione epistemica —
#    si tiene il terzile e si butta la posizione dentro il terzile.
#
# È anche ciò che rende la fusione robusta invece che sintonizzata a mano: a
# pari terzile il rango del reranker si annulla e decide l'ordine corrente,
# per costruzione e non per un peso azzeccato. Con la fusione a grana fine i
# due criteri di accettazione erano incompatibili (misurato: B
# richiede peso_reranker/peso_corrente < 0.97, A richiede > 0.86 — una
# finestra dell'11% da centrare a mano); a terzili passano entrambi con pesi
# uguali e K standard.


def coarse_rank(position: int, n: int, buckets: int = 3) -> float:
    """Rango 'sgrossato': il centro del terzile in cui cade `position`.

    `position` è 0-based, il valore tornato è 1-based come vuole l'RRF. Due
    elementi nello stesso terzile ottengono lo STESSO rango, quindi nella
    fusione il contributo del reranker si elide e a decidere resta l'ordine
    corrente — che è la proprietà che fa passare «chi è Bob».
    """
    if n <= 0:
        return 1.0
    buckets = max(1, min(buckets, n))
    b = min(buckets - 1, (position * buckets) // n)
    lo = (b * n + buckets - 1) // buckets
    hi = ((b + 1) * n + buckets - 1) // buckets - 1
    return (lo + hi) / 2.0 + 1.0


def rrf_score(rank_a: float, rank_b: float, k: float = 60.0) -> float:
    """Reciprocal Rank Fusion di due ranghi 1-based.

    Si fondono i RANGHI e non i punteggi perché i punteggi non sono
    commensurabili: il reranker sta su ~0.0005 e i `rank_score` di /v1/ask su
    ~0.03-0.06. Sommarli darebbe al reranker un voto vicino allo zero; è lo
    stesso errore di scala che rendeva il layer documenti insensibile al
    proprio reranker.
    """
    return 1.0 / (k + rank_a) + 1.0 / (k + rank_b)


def rerank_informative(scores: List[float], min_items: int = 3) -> bool:
    """Cancello di confidenza, deliberatamente MINIMO.

    Chiude solo quando l'opinione del reranker è priva di informazione per
    costruzione: meno di `min_items` candidati (i terzili non vogliono dire
    niente) oppure punteggi tutti identici (nessun ordine da fondere).

    Non chiude su «punteggi tutti piccoli», e non è una scelta prudente: è che
    non si può. Sui dati misurati sopra la query del mutuo — quella che il
    reranker deve correggere — ha punteggi dello stesso ordine della query
    senza senso, quindi qualunque soglia su spread, massimo o rapporto che
    escluda il rumore esclude anche il caso utile. La protezione contro le
    opinioni sbagliate non sta qui, sta in `coarse_rank`: sui dati di prova
    questo cancello si chiude su 0 query su 8.
    """
    if len(scores) < min_items:
        return False
    return (max(scores) - min(scores)) > 1e-9


def normalise_by_scope(items: List[Dict], *, key: str = "user_id") -> None:
    """Rende confrontabili i punteggi di ricerche vettoriali DIVERSE, sul posto.

    Il problema. `/v1/ask` interroga uno
    scope per volta (`alice`, `family`, …), concatena i risultati in un'unica
    lista per layer e la riordina per punteggio grezzo. Ma ogni scope è una
    ricerca separata su una popolazione diversa, e le cosine che tornano non
    stanno sulla stessa scala: uno scope personale con molte centinaia di
    memorie, in gran parte auto-distillate da fatture, ha il top-20 TUTTO sopra
    il massimo assoluto di uno scope condiviso con una decina di memorie curate
    a mano.
    Avere più vicini alza il pavimento di similarità, quindi ordinare per
    punteggio grezzo non fonde niente: fa vincere sistematicamente lo scope più
    popoloso. Non è la sfortuna di una query, è strutturale — lo scope condiviso
    non poteva quasi mai aggiudicarsi un posto nel risultato finale.

    L'effetto su una domanda su un fatto condiviso: la memoria giusta, quarta nel
    suo scope condiviso, finiva oltre il ventesimo posto del layer, fuori dal
    top-12 — dietro una fila di memorie di fatture di un fornitore. Il recupero la trovava; era la fusione a sotterrarla.

    La cura: normalizzare per il massimo del proprio scope, così ogni lista
    compete sui propri termini (il quarto miglior fatto condiviso contro la
    quarta miglior memoria personale). Si preferisce al round-robin puro perché
    NON appiattisce: uno scope il cui secondo risultato crolla resta
    penalizzato, che è il comportamento giusto — la posizione conta, ma conta
    anche di quanto si è staccati dal proprio migliore.

    Scrive `_norm` in ogni elemento; è un dettaglio della fusione e chi la usa
    lo toglie prima di rispondere. Gli elementi senza `score` valgono 0.0, e uno
    scope in cui tutti i punteggi sono nulli o negativi resta a 0.0 invece di
    dividere per zero.
    """
    by_scope: Dict[str, List[Dict]] = {}
    for it in items:
        by_scope.setdefault(it.get(key) or "", []).append(it)
    for group in by_scope.values():
        top = max((g.get("score") or 0.0) for g in group)
        for g in group:
            g[NORM_KEY] = ((g.get("score") or 0.0) / top) if top > 0 else 0.0
