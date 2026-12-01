# SPDX-License-Identifier: AGPL-3.0-only
"""Test del riconoscimento temporale che accende il layer calendario.

I casi che contano non sono quelli che sollevano un'eccezione: sono quelli che
restituiscono tranquillamente la cosa sbagliata. Qui sono tre famiglie —
l'espressione non riconosciuta (layer spento, la domanda resta senza risposta,
che è il difetto di partenza), l'espressione riconosciuta male (finestra
sbagliata, eventi giusti fuori) e il falso positivo (layer acceso su una
domanda che con il calendario non c'entra).
"""
from datetime import date

import pytest

from brain_core.retrieval import (
    Timeframe,
    calendar_window,
    content_terms,
    has_calendar_intent,
    is_retrospective,
    parse_timeframe,
)

# Giovedì 3 settembre 2026: il giorno della diagnosi. Fissato, perché un test
# che dipende da date.today() cambia comportamento di lunedì.
GIO = date(2026, 9, 3)
LUN = date(2026, 8, 31)
DOM = date(2026, 9, 6)


def test_questa_settimana_e_la_settimana_di_calendario_non_sette_giorni():
    """Il difetto di partenza, nella sua forma minima.

    «questa settimana» non è «da oggi a +7»: chiesto giovedì deve includere il
    lunedì e il martedì appena passati (un appuntamento di due giorni fa è
    ancora «questa settimana») e fermarsi alla domenica. La versione
    «today..today+7» sconfinerebbe nella settimana dopo.
    """
    tf = parse_timeframe("appuntamenti in calendario questa settimana", GIO)
    assert (tf.start, tf.end) == (LUN, DOM)


def test_domanda_senza_parole_da_calendario_riconosce_comunque_la_finestra():
    """«cosa ho questa settimana» non contiene nessun termine di calendario.

    È il caso che una regola basata sull'intento («la domanda nomina l'agenda?»)
    lascerebbe scoperto, ed è la forma in cui la domanda viene posta più spesso.
    """
    assert calendar_window("cosa ho questa settimana?", GIO) == Timeframe(LUN, DOM, "questa settimana")


def test_domanda_senza_finestra_ma_con_intento_usa_il_ripiego():
    w = calendar_window("cosa ho in agenda?", GIO)
    assert w is not None and not w.explicit
    assert w.start == date(2026, 9, 2) and w.end == date(2026, 10, 3)


def test_niente_finestra_e_niente_intento_tiene_il_layer_spento():
    """Il falso positivo è costoso quanto il falso negativo.

    Ogni evento immesso nella fusione occupa uno dei dodici risultati: un layer
    che si accende su «quanto ho pagato il mutuo» ruba posti alle memorie che
    rispondono davvero. Nessuna di queste domande deve accenderlo.
    """
    for q in ["quando ho firmato il mutuo e a che tasso?",
              "qual è il mio numero di previdenza sociale",
              "riassumi il contratto di affitto",
              "chi è Bob",
              "come si chiama il mio dentista"]:
        assert calendar_window(q, GIO) is None, q


def test_quando_da_solo_non_e_una_finestra():
    """«quando» è la parola più tentante e la più sbagliata da usare come segnale:
    compare in «quando scade la garanzia», «quando ho comprato l'auto», «quando
    è nata Bob» — tutte domande di archivio, nessuna di agenda."""
    assert parse_timeframe("quando scade la garanzia del forno", GIO) is None


@pytest.mark.parametrize("q,attesa", [
    ("che appuntamenti ho oggi", (GIO, GIO)),
    ("cosa ho domani", (date(2026, 9, 4), date(2026, 9, 4))),
    ("e dopodomani?", (date(2026, 9, 5), date(2026, 9, 5))),
    ("cosa avevo ieri", (date(2026, 9, 2), date(2026, 9, 2))),
    ("impegni la settimana prossima", (date(2026, 9, 7), date(2026, 9, 13))),
    ("impegni della prossima settimana", (date(2026, 9, 7), date(2026, 9, 13))),
    ("cosa ho fatto la settimana scorsa", (date(2026, 8, 24), date(2026, 8, 30))),
    ("eventi questo mese", (date(2026, 9, 1), date(2026, 9, 30))),
    ("eventi del mese prossimo", (date(2026, 10, 1), date(2026, 10, 31))),
    ("cosa c'era il mese scorso", (date(2026, 8, 1), date(2026, 8, 31))),
    ("che programmi ho questo weekend", (date(2026, 9, 5), date(2026, 9, 6))),
    ("appuntamenti nei prossimi 3 giorni", (GIO, date(2026, 9, 6))),
    ("agenda delle prossime 2 settimane", (GIO, date(2026, 9, 17))),
    ("what do I have this week", (LUN, DOM)),
    ("qu'est-ce que j'ai cette semaine", (LUN, DOM)),
    ("what's on tomorrow", (date(2026, 9, 4), date(2026, 9, 4))),
])
def test_espressioni_temporali(q, attesa):
    tf = parse_timeframe(q, GIO)
    assert tf is not None, q
    assert (tf.start, tf.end) == attesa, q


def test_dicembre_a_dicembre_non_salta_all_anno_dopo():
    """Il capodanno rompe l'aritmetica dei mesi in due punti: «mese prossimo»
    a dicembre e «questo mese» il 31. Entrambi qui."""
    dic = date(2026, 12, 31)
    assert parse_timeframe("eventi questo mese", dic)[:2] == (date(2026, 12, 1), date(2026, 12, 31))
    assert parse_timeframe("eventi il mese prossimo", dic)[:2] == (date(2027, 1, 1), date(2027, 1, 31))


def test_settimana_a_cavallo_del_mese():
    """Lunedì 31 agosto: «questa settimana» deve attraversare il cambio di mese."""
    tf = parse_timeframe("cosa ho questa settimana", LUN)
    assert (tf.start, tf.end) == (LUN, DOM)


def test_weekend_gia_iniziato_resta_questo_weekend():
    """Chiesto di sabato, «questo weekend» è oggi e domani, non fra sei giorni."""
    sab = date(2026, 9, 5)
    assert parse_timeframe("che si fa questo weekend", sab)[:2] == (sab, date(2026, 9, 6))


def test_accenti_e_apostrofi_non_cambiano_il_risultato():
    """Scritto da telefono gli accenti cadono; una regola che dipende
    dall'accento smette di funzionare senza dare nessun segnale."""
    assert parse_timeframe("qu'est-ce que j'ai aujourd'hui", GIO)[:2] == (GIO, GIO)
    assert parse_timeframe("quoi de prevu cette semaine", GIO)[:2] == (LUN, DOM)


def test_mese_nominato_guarda_avanti():
    """«a novembre» chiesto a settembre è il novembre che viene; «a marzo» è
    marzo dell'anno prossimo, non quello passato — è la convenzione dell'agenda."""
    assert parse_timeframe("cosa ho a novembre", GIO)[:2] == (date(2026, 11, 1), date(2026, 11, 30))
    assert parse_timeframe("appuntamenti a marzo", GIO)[:2] == (date(2027, 3, 1), date(2027, 3, 31))
    assert parse_timeframe("appuntamenti a marzo 2025", GIO)[:2] == (date(2025, 3, 1), date(2025, 3, 31))


def test_data_esplicita():
    assert parse_timeframe("cosa ho il 2026-09-05", GIO)[:2] == (date(2026, 9, 5), date(2026, 9, 5))
    assert parse_timeframe("cosa ho il 05/09/2026", GIO)[:2] == (date(2026, 9, 5), date(2026, 9, 5))
    # data impossibile: non deve esplodere, deve semplicemente non essere una data
    assert parse_timeframe("il 45/13/2026 non esiste", GIO) is None


def test_prossimi_n_giorni_ha_un_tetto():
    """`prossimi 999 giorni` non deve tradursi in una query CalDAV di tre anni
    su tutti i calendari: è il modo in cui un endpoint di retrieval diventa un
    denial of service scritto da chi fa la domanda."""
    tf = parse_timeframe("appuntamenti nei prossimi 999 giorni", GIO)
    assert (tf.end - tf.start).days == 400


def test_intento_calendario():
    assert has_calendar_intent("che appuntamenti ho")
    assert has_calendar_intent("guarda in agenda")
    assert not has_calendar_intent("quanto ho speso in bollette")
    # 'data' e 'quando' sono deliberatamente fuori dal vocabolario
    assert not has_calendar_intent("qual è la data di scadenza della carta")


# ── Il difetto: domanda sul passato, eventi futuri ──────────────────────────
#
# `/v1/ask` con `user_id=alice` e la domanda «quando ho visto Bob ultima
# volta incontro» rispondeva con TRE EVENTI FUTURI (esempio inventato):
#
#     [calendar] Evento: Riunione Acme             2026-09-04 19:00
#     [calendar] Evento: Corso Acme                2026-09-04 12:00
#     [calendar] Evento: Consegna modulo Globex    2026-09-05 14:00
#
# Nessuno riguardava Bob e nessuno era nel passato. È il falso positivo con
# risposta sicura di sé: il modello a valle non ha modo di sapere che quella
# lista non c'entra niente con la domanda, e la presenta come risposta.
#
# La catena: `parse_timeframe` faceva la cosa GIUSTA e restituiva
# None («ultima volta» non è un intervallo). Poi `has_calendar_intent` scattava
# su «incontro» — che è legittimamente in CALENDAR_TERMS — e il ripiego apriva
# l'unica finestra che sapeva aprire, ieri → +30 giorni. Il difetto non era nel
# riconoscimento della data: era che il ripiego non aveva una direzione.

MER = date(2026, 9, 2)   # un mercoledì qualunque


def test_domanda_retrospettiva_non_riceve_piu_eventi_futuri():
    """La regressione, nella forma esatta in cui si presentava."""
    w = calendar_window("quando ho visto Bob ultima volta incontro", MER)
    assert w is not None, "il layer resta acceso: il calendario È la fonte giusta"
    assert w.retrospective
    assert w.end <= MER, f"finestra sul futuro per una domanda sul passato: {w}"
    assert w.start < MER


def test_la_finestra_retrospettiva_copre_un_anno():
    """Tre mesi risponderebbero «non risulta» a chiunque si veda meno di
    quattro volte l'anno: una negazione falsa, peggiore del silenzio."""
    w = calendar_window("quando ho visto Bob ultima volta incontro", MER)
    assert (w.end - w.start).days == 365


def test_i_termini_della_domanda_sono_il_soggetto_non_il_tipo_di_evento():
    """«incontro» dice CHE COSA si cerca, «Bob» dice DI CHI.

    Filtrare per «incontro» pescherebbe «Incontro condominio», che è
    esattamente il genere di risposta plausibile e sbagliata da cui nasce
    questo lavoro.
    """
    assert content_terms("quando ho visto Bob ultima volta incontro") == ["bob"]
    assert content_terms("qual è stato l'ultimo appuntamento dal dentista") == ["dentista"]


def test_senza_soggetto_non_si_filtra():
    """«cosa ho fatto ultimamente» l'elenco lo vuole davvero: nessun termine
    da cercare significa nessun filtro, non zero risultati."""
    assert content_terms("cosa ho fatto ultimamente in agenda") == []


def test_il_ripiego_in_avanti_resta_quello_di_prima():
    """Il caso verificato che NON deve cambiare: «cosa ho in agenda?» guarda
    avanti, e continua a farlo."""
    w = calendar_window("cosa ho in agenda?", MER)
    assert not w.retrospective
    assert (w.start, w.end) == (date(2026, 9, 1), date(2026, 10, 2))


@pytest.mark.parametrize("q,attesa", [
    ("che appuntamenti ho nei prossimi 7 giorni", (MER, date(2026, 9, 9))),
    ("che eventi ho questa settimana", (date(2026, 8, 31), date(2026, 9, 6))),
    ("cosa ho domani", (date(2026, 9, 3), date(2026, 9, 3))),
])
def test_i_casi_gia_verificati_non_si_muovono(q, attesa):
    """Casi già verificati prima di questa modifica: restano identici e
    non retrospettivi."""
    w = calendar_window(q, MER)
    assert (w.start, w.end) == attesa
    assert not w.retrospective


def test_un_intervallo_esplicito_sul_passato_non_diventa_retrospettivo():
    """«cosa ho fatto la settimana scorsa» è già un intervallo: la finestra
    esplicita vince, e l'elenco completo di quella settimana è la risposta
    giusta. Marcarla `retrospective` la farebbe filtrare per soggetto e
    svuoterebbe una domanda che oggi funziona."""
    w = calendar_window("cosa ho fatto la settimana scorsa", MER)
    assert w.explicit and not w.retrospective
    assert (w.start, w.end) == (date(2026, 8, 24), date(2026, 8, 30))


def test_riconoscimento_retrospettivo_nelle_tre_lingue():
    for q in ["quando ho visto Bob l'ultima volta",
              "qual è stata l'ultima visita dal dentista",
              "when did I last meet Marco",
              "la derniere fois que j'ai vu Bob"]:
        assert is_retrospective(q), q


def test_il_retrospettivo_da_solo_non_accende_niente():
    """Proprietà di progetto, non effetto collaterale: `is_retrospective` è un
    modificatore di direzione, non un innesco. Una domanda d'archivio al
    passato non deve accendere il layer solo perché è al passato — altrimenti
    ogni «quando ho visto l'ultima bolletta» comincerebbe a ricevere eventi.

    È la proprietà che rende innocuo un falso positivo di `is_retrospective`:
    non può accendere il layer, al massimo gira il verso di una finestra che si
    sarebbe aperta comunque.
    """
    q = "quando ho visto l'ultima bolletta del gas?"
    assert is_retrospective(q)
    assert calendar_window(q, MER) is None
