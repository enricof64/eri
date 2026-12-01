# SPDX-License-Identifier: AGPL-3.0-only
"""I due punti in cui un errore sugli insight si vede solo dopo settimane.

Non sono ipotesi: sono i due modi in cui questa funzione si guasta in silenzio.

  1. **La chiave non è stabile.** Tutto funziona per un giorno. Poi il
     generatore rigira, la stessa segnalazione riceve un id nuovo, e la riga di
     «Ignora» di ieri copre un id che non esiste più: la contraddizione
     ricompare ogni mattina, e l'utente smette di fidarsi della card — che è
     esattamente il rischio per cui §4.3 del piano di refactoring consigliava di
     non costruirla affatto.
  2. **La deduplica non c'è.** Il modello emette la stessa contraddizione due
     volte con parole diverse, e in home compaiono due righe che dicono la
     stessa cosa. Non è un guasto vistoso — sembra solo che il brain sia
     confuso, che è il difetto peggiore per un prodotto di memoria.

Nessun database, nessun LLM: sono funzioni pure, ed è il motivo per cui vivono
in `brain_core` invece che in `scripts/insights.py`.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.facts.insights import (  # noqa: E402
    build_insight,
    dedupe,
    from_llm_items,
    insight_id,
    insight_key,
    normalise_key,
)

MEMS = [f"1e1b3c{i:02d}-0000-4000-8000-000000000000" for i in range(20)]


def _ins(subject="salary_net_monthly", type_="contradiction", text="Due valori vivi.",
         ev=(MEMS[0],), user="alice"):
    return build_insight(user, type_, subject, text, ev)


# ── 1. La chiave stabile ─────────────────────────────────────────────────────

def test_la_riformulazione_non_cambia_l_id():
    """Il caso che rompe «Ignora»: stesso fatto, frase riscritta dal modello.

    Un hash del testo — la scelta ovvia — avrebbe prodotto due id diversi, e il
    dismissal di ieri non avrebbe coperto l'insight di oggi.
    """
    ieri = _ins(text="Ci sono due stipendi netti attivi: 1.000 e 1.100 EUR.")
    oggi = _ins(text="Lo stipendio netto risulta sia 1100 sia 1000 euro.")
    assert ieri["id"] == oggi["id"]
    assert ieri["insight_key"] == "contradiction:salary_net_monthly"


def test_le_prove_nuove_non_cambiano_l_id():
    """Arriva la quindicesima busta paga: è la stessa contraddizione.

    Se gli evidence_ids entrassero nella chiave, ogni documento nuovo farebbe
    ricomparire una segnalazione già scartata.
    """
    prima = _ins(ev=(MEMS[0], MEMS[1]))
    dopo = _ins(ev=(MEMS[1], MEMS[0], MEMS[7]))
    assert prima["id"] == dopo["id"]


def test_l_id_e_deterministico_fra_esecuzioni():
    """Nessun uuid4, nessun timestamp, nessun ordine di dizionario: il valore
    è ricalcolabile, e questo test lo fissa per iscritto."""
    atteso = insight_id("alice", "contradiction:salary_net_monthly")
    assert _ins()["id"] == atteso
    assert len(atteso) == 32 and atteso == atteso.lower()
    assert insight_id("alice", "contradiction:salary_net_monthly") == atteso


def test_utenti_diversi_non_condividono_l_ignora():
    assert _ins(user="alice")["id"] != _ins(user="bob")["id"]


def test_tipi_diversi_sullo_stesso_soggetto_sono_insight_diversi():
    a = _ins(type_="contradiction")
    b = _ins(type_="novelty")
    assert a and b and a["id"] != b["id"]


def test_la_normalizzazione_e_quella_della_fact_key():
    assert normalise_key("  Salary Net Monthly ") == "salary_net_monthly"
    assert normalise_key("Salary-Net (monthly)!") == "salary_net_monthly"
    assert normalise_key("SALARY__NET") == "salary_net"
    assert normalise_key("") == ""
    assert len(normalise_key("a" * 200)) == 60


def test_chiavi_che_non_nominano_niente_sono_rifiutate():
    # Tipo inventato, soggetto troppo corto, chiave ombrello: tre modi in cui
    # un «Ignora» finirebbe per nascondere qualcosa di diverso da ciò che
    # l'utente ha guardato.
    assert insight_key("weirdness", "salary_net_monthly") == ""
    assert insight_key("contradiction", "x") == ""
    assert insight_key("contradiction", "finance_info") == ""
    assert insight_key("contradiction", "!!!") == ""


# ── 2. La deduplica ──────────────────────────────────────────────────────────

def test_la_stessa_segnalazione_due_volte_resta_una():
    doppio = dedupe([
        _ins(text="Due valori vivi per lo stipendio netto."),
        _ins(text="Lo stipendio netto ha due valori in contraddizione."),
    ])
    assert len(doppio) == 1
    # Vince la prima: il prompt chiede l'ordine di importanza.
    assert doppio[0]["text"].startswith("Due valori")


def test_la_deduplica_non_accorpa_soggetti_diversi():
    assert len(dedupe([_ins(subject="salary_net_monthly"),
                       _ins(subject="home_address")])) == 2


def test_la_deduplica_e_per_utente():
    assert len(dedupe([_ins(user="alice"), _ins(user="bob")])) == 2


def test_la_deduplica_ignora_i_none():
    assert dedupe([None, _ins(), None]) == [_ins()]


# ── Il filtro contro il falso positivo ───────────────────────────────────────

def test_un_insight_senza_prove_non_esiste():
    assert _ins(ev=()) is None
    assert _ins(ev=("",)) is None


def test_un_indice_di_prova_inventato_butta_l_insight():
    """Il modello cita la memoria 99 di un elenco che ne ha 20: non si mostra.

    È il caso reale — un modello locale che deve ricopiare degli identificatori
    ne inventa — ed è la ragione per cui il prompt chiede indici e non UUID: un
    UUID inventato è indistinguibile da uno vero finché non lo si cerca.
    """
    items = [{"i": [0, 99], "type": "contradiction", "subject": "salary_net_monthly",
              "text": "Due valori vivi."}]
    assert from_llm_items(items, MEMS, "alice") == []


def test_gli_indici_validi_diventano_id_di_memoria():
    items = [{"i": [2, 3], "type": "novelty", "subject": "home_address",
              "text": "Indirizzo nuovo trovato in un documento di luglio.",
              "action": {"kind": "open_memory", "payload": {"id": MEMS[2]}}}]
    out = from_llm_items(items, MEMS, "alice", model="eri-nothink", generated_at="2026-08-13T03:00:00Z")
    assert len(out) == 1
    assert out[0]["evidence_ids"] == [MEMS[2], MEMS[3]]
    assert out[0]["action_kind"] == "open_memory"
    assert out[0]["model"] == "eri-nothink"


def test_un_azione_sconosciuta_diventa_sola_lettura():
    """Un `kind` che l'interfaccia non sa eseguire sarebbe un bottone morto."""
    out = build_insight("alice", "suggestion", "photo_backfill", "Mancano i luoghi.",
                        [MEMS[0]], action_kind="rm -rf")
    assert out["action_kind"] == "" and out["action_payload"] == {}


def test_il_payload_dell_azione_punta_sempre_a_una_memoria_che_esiste():
    """Il payload non è un parametro e non viene dal modello: si costruisce dalla
    prima prova, che è già stata risolta in un id vero. Un id inventato aprirebbe
    una scheda vuota — un guasto peggiore del bottone assente, perché sembra
    colpa dei dati."""
    items = [{"i": [4], "type": "contradiction", "subject": "auto",
              "text": "Due modelli diversi per la stessa auto.",
              "action": {"kind": "open_memory",
                         "payload": {"id": "00000000-dead-4000-8000-000000000000"}}}]
    out = from_llm_items(items, MEMS, "alice")
    assert out[0]["action_payload"] == {"id": MEMS[4]}


def test_una_risposta_del_modello_completamente_sbagliata_non_esplode():
    """Nessun campo giusto, tipi sbagliati, spazzatura: lista vuota, non un'eccezione.
    Un generatore notturno che solleva è un generatore che smette di girare."""
    assert from_llm_items(["stringa", 42, None, {}, {"i": "x"}], MEMS, "alice") == []
    assert from_llm_items(None, MEMS, "alice") == []
