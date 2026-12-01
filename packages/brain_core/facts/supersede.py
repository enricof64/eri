# SPDX-License-Identifier: AGPL-3.0-only
"""Quale valore sopravvive quando un fatto a valore singolo ne ha più d'uno.

Vive qui, e non dentro `mem0-api/server.py`, per la stessa ragione di
`brain_core.retrieval`: dentro server.py non sarebbe collaudabile, perché
importarlo tira su FastAPI, mem0 e psycopg2. E questa è una regola che ha già
sbagliato in silenzio su un dato personale, quindi è esattamente quella che
deve avere dei test.
"""
import os
from datetime import datetime
from typing import Dict, List, Sequence, Tuple

# Una riga candidata: (id, testo, valid_from, created_at).
Riga = Sequence

# Quanti anni di scarto fra `valid_from` e la data di ingestione bastano a dire
# che quel `valid_from` è la data del FATTO e non quella del documento.
ANNI_FATTO_DATATO = int(os.getenv("BRAIN_FACT_DATED_YEARS", "5"))


def e_datato_dal_fatto(rows: List[Riga], anni: int = None) -> bool:
    """True se `valid_from` qui è la data del fatto, non quella del documento.

    `valid_from` porta due significati nella stessa colonna, ed è la radice del
    guasto più costoso trovato:

    - per una busta paga è la data del DOCUMENTO — «lo stipendio vale da
      luglio» — e ordinare per valid_from è giusto: i documenti arrivano fuori
      ordine, e quello scansionato oggi può essere più vecchio di quello
      scansionato ieri.
    - per una data di nascita è la data del FATTO. Ordinare per valid_from
      diventa non solo inutile ma dannoso: giorno e mese invertiti producono un
      valid_from più alto (2000-02-01 invece di 2000-01-02), quindi l'ERRORE
      vince sul dato corretto. È successo — una memoria sbagliata ha
      soppiantato molte memorie giuste, e la correzione scritta per via
      pulita veniva ritirata all'istante.

    Distinguerli non richiede un elenco di chiavi da mantenere a mano: lo dicono
    i dati. Se `valid_from` precede di molti anni la creazione della memoria, è
    la data del fatto — la nascita è del 1970 e la memoria del 2026. Se le due
    coincidono, è la data del documento.
    """
    soglia = ANNI_FATTO_DATATO if anni is None else anni
    scarti = []
    for riga in rows:
        vf, created = riga[2], riga[3]
        if not vf or not created:
            continue
        try:
            scarti.append((datetime.fromisoformat(created[:10]).date()
                           - datetime.fromisoformat(vf[:10]).date()).days / 365.25)
        except ValueError:
            continue
    if not scarti:
        return False
    # La maggioranza decide: una singola memoria con una data assurda non deve
    # cambiare la regola per tutte le altre.
    return sum(1 for a in scarti if a >= soglia) * 2 > len(scarti)


def vincitore(rows: List[Riga]) -> Tuple[Riga, str]:
    """Quale valore sopravvive, e con quale regola.

    Per i fatti datati dal documento resta la regola di sempre: vince il
    `valid_from` più alto, cioè l'asserzione più recente.

    Per i fatti datati dal fatto la recenza non vuol dire nulla — una data di
    nascita non diventa più recente — e vince il CONSENSO: si raggruppa per
    `valid_from`, che per un fatto-data è il valore già normalizzato, e si tiene
    il gruppo più numeroso. Un errore di trascrizione o di trasposizione è per
    costruzione una minoranza: molti documenti dicono 02/01/2000 e uno solo
    dice 01/02/2000.

    Se nessun gruppo è in maggioranza netta si ricade sulla regola di prima:
    senza un segnale di consenso non si inventa una preferenza. È anche ciò che
    tiene al sicuro i fatti che cambiano davvero nel tempo e che per caso hanno
    un valid_from lontano — due datori di lavoro con date d'inizio diverse non
    formano gruppi, quindi vince comunque il più recente.

    Si aspetta `rows` ordinato per (valid_from, created_at) crescente.
    """
    if not rows:
        raise ValueError("vincitore() su un insieme vuoto")
    if not e_datato_dal_fatto(rows):
        return rows[-1], "recenza"
    gruppi: Dict[str, list] = {}
    for r in rows:
        gruppi.setdefault(r[2] or "", []).append(r)
    ordinati = sorted(gruppi.values(), key=len, reverse=True)
    if len(ordinati) < 2 or len(ordinati[0]) == len(ordinati[1]):
        return rows[-1], "recenza (nessun consenso)"
    # Dentro il gruppo vincente tiene la memoria ingerita più di recente: è in
    # genere la più completa, ed è comunque lo stesso valore.
    return max(ordinati[0], key=lambda r: (r[3] or "")), f"consenso {len(ordinati[0])}/{len(rows)}"
