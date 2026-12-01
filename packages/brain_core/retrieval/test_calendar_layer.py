# SPDX-License-Identifier: AGPL-3.0-only
"""Test della costruzione degli item del layer calendario.

Gli eventi di questi test sono inventati: riproducono la forma di una risposta
di `GET /v1/calendar/events?start=2026-09-01&end=2026-09-08`, compreso un
appuntamento copiato in due calendari — il caso che ha motivato `dedup_key`.
"""
from datetime import date, timezone

from brain_core.retrieval import (
    MAX_EVENTS,
    calendar_sources,
    content_key,
    dedup_key,
    event_mentions,
    event_text,
    events_to_items,
    window_iso,
)

GIO = date(2026, 9, 3)

EVENTI = [
    {"uid": "u1", "calendar": "Personale", "summary": "Scadenza modulo Globex",
     "start": "2026-09-01", "end": "2026-09-02", "all_day": True, "location": "", "description": ""},
    {"uid": "u2", "calendar": "Personale", "summary": "Riunione Acme",
     "start": "2026-09-01T10:00:00+02:00", "end": "2026-09-01T10:30:00+02:00",
     "all_day": False, "location": "", "description": ""},
    # Il duplicato, con UID DIVERSI. Non è la stessa risorsa CalDAV vista due
    # volte, è lo stesso appuntamento copiato in due calendari.
    {"uid": "11111111-2222-4333-8444-555555555555", "calendar": "Lavoro",
     "summary": "Riunione con Alice DUPONT",
     "start": "2026-09-02T13:00:00+02:00", "end": "2026-09-02T13:30:00+02:00",
     "all_day": False, "location": "Sala A", "description": ""},
    {"uid": "66666666-7777-4888-9999-000000000000", "calendar": "Condiviso",
     "summary": "Riunione con Alice DUPONT",
     "start": "2026-09-02T13:00:00+02:00", "end": "2026-09-02T13:30:00+02:00",
     "all_day": False, "location": "Sala A", "description": ""},
    {"uid": "u4", "calendar": "Personale", "summary": "Corso Acme - sala 2",
     "start": "2026-09-04T12:00:00+02:00", "end": "2026-09-04T12:45:00+02:00",
     "all_day": False, "location": "", "description": ""},
    {"uid": "u5", "calendar": "Compleanni", "summary": "\U0001f382 Luca Bianchi (1990)",
     "start": "2026-09-05", "end": "2026-09-06", "all_day": True, "location": "", "description": ""},
]


def test_il_compleanno_ricorrente_arriva_con_l_anno_corrente():
    """La ragione per cui il layer interroga CalDAV invece del RAG.

    Nel RAG lo stesso evento è indicizzato come «Date: 1990-09-05», perché
    l'ingest legge il DTSTART della prima occorrenza e non espande la RRULE
    (su un calendario con compleanni ricorrenti, ogni evento annuale ha l'anno
    di nascita al posto dell'anno corrente). Un filtro per intervallo applicato a QUEL dato non
    troverebbe comunque il compleanno di questa settimana.
    """
    items = events_to_items(EVENTI, "alice", today=GIO)
    compleanno = [i for i in items if "Bianchi" in i["meta"]["title"]]
    assert compleanno and compleanno[0]["date"] == "2026-09-05"


def test_lo_stesso_appuntamento_in_due_calendari_entra_una_volta_sola():
    """Regressione sul difetto che una prima versione di questo codice AVEVA.

    Deduplicava per UID + istante, ragionando che due copie dello stesso evento
    condividessero l'UID. Non è così: due copie dello stesso appuntamento in due
    calendari hanno UID diversi, e passavano tutte e due, occupando due dei
    dodici posti della risposta. L'identità
    di un appuntamento, per chi fa la domanda, è titolo + istante."""
    a, b = EVENTI[2], EVENTI[3]
    assert a["uid"] != b["uid"]
    assert dedup_key(a) == dedup_key(b)
    items = events_to_items(EVENTI, "alice", today=GIO)
    assert len([i for i in items if "DUPONT" in i["meta"]["title"]]) == 1


def test_la_deduplica_per_contenuto_della_fusione_non_basterebbe():
    """Il motivo per cui la deduplica sta qui e non a valle.

    /v1/ask deduplica per identificatore OPPURE per contenuto normalizzato. Il
    duplicato della riunione DUPONT sfugge a entrambi: gli identificatori sono UID
    diversi e il testo contiene il nome del calendario, quindi `content_key` dei
    due item è DIVERSA e la fusione li terrebbe tutti e due."""
    a, b = EVENTI[2], EVENTI[3]
    assert content_key(event_text(a)) != content_key(event_text(b))


def test_le_ricorrenze_espanse_non_vengono_deduplicate_fra_loro():
    """Stesso titolo, giorni diversi: occorrenze distinte, tutte legittime.
    È l'altra faccia della deduplica per titolo — se ignorasse l'istante,
    di un compleanno annuale ne mostrerebbe uno solo."""
    ric = [{"uid": f"bday-{y}", "summary": "\U0001f382 X", "start": f"202{y}-09-05",
            "all_day": True, "calendar": "Compleanni"} for y in (5, 6, 7)]
    assert len({dedup_key(e) for e in ric}) == 3
    assert len(events_to_items(ric, "alice", today=GIO)) == 3


def test_la_deduplica_non_dipende_dall_ordine_dei_calendari():
    """Quale delle due copie sopravvive non deve dipendere da quale calendario
    CalDAV ha risposto per primo: l'ordine di iterazione non è garantito, e un
    risultato che cambia fra due giri identici è indiagnosticabile."""
    dritto = events_to_items(EVENTI, "alice", today=GIO)
    rovescio = events_to_items(list(reversed(EVENTI)), "alice", today=GIO)
    assert [i["meta"]["calendar"] for i in dritto] == [i["meta"]["calendar"] for i in rovescio]


def test_ordina_per_vicinanza_a_oggi_non_cronologicamente():
    """Su una finestra che comincia prima di oggi, l'ordine cronologico darebbe
    i posti agli eventi già passati. La domanda riguarda quasi sempre quelli che
    devono ancora succedere."""
    giorni = [i["date"] for i in events_to_items(EVENTI, "alice", today=GIO)]
    assert giorni[0] == "2026-09-04"   # domani: distanza 1, e il futuro vince i pari
    assert giorni[1] == "2026-09-02"   # ieri: distanza 1
    # dopodomani prima di due giorni fa, che in ordine cronologico sarebbe ultimo
    assert giorni.index("2026-09-05") < giorni.index("2026-09-01")


def test_a_parita_di_distanza_vince_il_futuro():
    ev = [{"uid": "passato", "summary": "passato", "start": "2026-09-02", "all_day": True},
          {"uid": "futuro", "summary": "futuro", "start": "2026-09-04", "all_day": True}]
    assert [i["meta"]["title"] for i in events_to_items(ev, "alice", today=GIO)] == ["futuro", "passato"]


def test_tetto_sul_numero_di_eventi():
    """Senza tetto una finestra da un mese con quaranta eventi si prende tutti e
    dodici i risultati di /v1/ask, che smetterebbe di essere unificato."""
    tanti = [{"uid": f"u{n}", "summary": f"ev{n}", "start": f"2026-09-{n:02d}",
              "all_day": True} for n in range(1, 29)]
    assert len(events_to_items(tanti, "alice", today=GIO)) == 8
    assert len(events_to_items(tanti, "alice", today=GIO, max_events=3)) == 3


def test_ordinamento_deterministico():
    """Due giri della stessa domanda non devono dare due risposte diverse: la
    fusione a valle ordina per rango, quindi un pareggio risolto dall'ordine di
    arrivo si propaga fino ai risultati."""
    import random
    mescolati = EVENTI[:]
    prima = [i["id"] for i in events_to_items(EVENTI, "alice", today=GIO)]
    for seed in range(5):
        random.Random(seed).shuffle(mescolati)
        assert [i["id"] for i in events_to_items(mescolati, "alice", today=GIO)] == prima


def test_il_testo_dice_quando_non_solo_cosa():
    """/v1/ask/answer impagina il solo `text`: un evento senza data nel testo
    diventa «hai SEMINARIO» senza dire quando."""
    t = event_text(EVENTI[4])
    assert "Corso Acme" in t and "2026-09-04" in t and "12:00" in t
    tutto_il_giorno = event_text(EVENTI[0])
    assert "2026-09-01" in tutto_il_giorno and "giornata intera" in tutto_il_giorno
    # un evento all-day non deve inventarsi un orario di mezzanotte
    assert "00:00" not in tutto_il_giorno


def test_eventi_senza_data_utile_vengono_scartati_non_fatti_esplodere():
    rotti = [{"uid": "x", "summary": "senza data", "start": ""},
             {"uid": "y", "summary": "data non valida", "start": "boh"},
             {"uid": "z", "summary": "buono", "start": "2026-09-04", "all_day": True}]
    items = events_to_items(rotti, "alice", today=GIO)
    assert [i["meta"]["title"] for i in items] == ["buono"]


def test_gli_item_hanno_il_campo_date_che_la_fusione_usa():
    """La fusione moltiplica il punteggio per un fattore di recency letto da
    `date`; il layer documenti lo lascia vuoto e prende il valore neutro. Per
    gli eventi il campo deve esserci, altrimenti un appuntamento di domani pesa
    quanto un PDF del 2018."""
    for i in events_to_items(EVENTI, "alice", today=GIO):
        assert len(i["date"]) == 10
        date.fromisoformat(i["date"])
        assert i["layer"] == "calendar" and i["meta"]["source"] == "caldav"


def test_window_iso_include_tutto_il_giorno_finale():
    """`end` come data nuda diventa mezzanotte: chiedendo «questa settimana» di
    lunedì, la domenica sparirebbe."""
    d0, d1 = window_iso(date(2026, 8, 31), date(2026, 9, 6), timezone.utc)
    assert d0.startswith("2026-08-31T00:00:00")
    assert d1.startswith("2026-09-06T23:59:59")


# ── L'agenda è di chi fa la domanda, non di CALDAV_OWNER ─────────────────────
#
# Il layer nasceva ancorato a una variabile d'ambiente unica: /v1/ask
# interrogava sempre lo stesso account, e lo attribuiva sempre allo stesso
# utente. Da quando l'ingest è per-utente (PR #8) quella scelta produce il
# difetto peggiore che questo brain conosca — una risposta sicura di sé con i
# dati di qualcun altro: Bob riceveva gli appuntamenti di `family`, non
# vedeva mai i propri, e non c'era né eccezione né riga di log da cercare.
# I test qui sotto sono l'unico posto in cui quel caso è visibile: dentro
# server.py servirebbero FastAPI, il registro utenti e due server CalDAV veri.

AGENDE = {
    # Bob ha collegato il suo calendario; alice ripiega su quello del
    # compose, che nel registro appartiene a `family` (CALDAV_OWNER).
    "bob": ("https://nc.example.org", "bob", "sua"),
    "family": ("https://nc.example.org", "alice", "del-compose"),
    "alice": ("https://nc.example.org", "alice", "del-compose"),
}


def _creds(uid):
    return AGENDE.get(uid, ("", "", ""))


def test_bob_interroga_la_propria_agenda_e_anche_quella_condivisa():
    """Il caso muto della PR #8, preso in trappola: prima ne otteneva una sola,
    e non era la sua."""
    fonti = calendar_sources(["bob", "family"], _creds)
    assert [o for o, _ in fonti] == ["bob", "family"]
    assert dict(fonti)["bob"] == AGENDE["bob"]


def test_chi_non_ha_configurato_niente_non_finisce_nel_giro():
    """Un utente senza credenziali non deve ereditare l'account condiviso: la
    tupla incompleta si salta, non si completa con l'ambiente."""
    assert calendar_sources(["nuovo"], _creds) == []
    assert [o for o, _ in calendar_sources(["nuovo", "family"], _creds)] == ["family"]


def test_la_stessa_agenda_non_si_interroga_due_volte_e_resta_di_chi_chiede():
    """`alice` e `family` ripiegano sulle stesse NC_*: due giri costerebbero
    una seconda chiamata CalDAV (~1 s misurato) per gli stessi eventi. Vince il
    primo in `users`, cioè il richiedente — l'agenda è sua, non «condivisa»."""
    fonti = calendar_sources(["alice", "family"], _creds)
    assert [o for o, _ in fonti] == ["alice"]


def test_senza_scope_condivisi_si_vede_solo_la_propria_agenda():
    """`include_shared=false` su /v1/ask restringe `users` al solo richiedente:
    il calendario deve seguire, come ogni altro layer."""
    assert [o for o, _ in calendar_sources(["bob"], _creds)] == ["bob"]


def test_ogni_evento_resta_attribuito_al_proprio_proprietario():
    """`user_id` dell'item è ciò che distingue il proprio dal condiviso — è il
    campo su cui l'MCP stampa `[shared]` e su cui la fusione normalizza per
    scope. Con gli eventi di due agende in una lista sola, un proprietario
    unico rimetterebbe l'etichetta sbagliata su metà della risposta."""
    misti = ([{**e, "owner": "bob"} for e in EVENTI[:2]]
             + [{**e, "owner": "family"} for e in EVENTI[4:]])
    per_titolo = {i["meta"]["title"]: i["user_id"]
                  for i in events_to_items(misti, "bob", today=GIO)}
    assert per_titolo["Riunione Acme"] == "bob"
    assert per_titolo["Corso Acme - sala 2"] == "family"


def test_lo_stesso_appuntamento_su_due_agende_entra_una_volta_sola():
    """La riunione DUPONT sta sul calendario personale E su quello condiviso. La
    deduplica deve avvenire FRA gli utenti, non dentro ciascuno: costruendo gli
    item per utente e concatenando, l'appuntamento comparirebbe due volte e il
    tetto di otto eventi diventerebbe sedici — il calendario si prenderebbe
    tutti e dodici i posti della risposta di /v1/ask."""
    misti = ([{**e, "owner": "bob"} for e in EVENTI]
             + [{**e, "owner": "family"} for e in EVENTI])
    items = events_to_items(misti, "bob", today=GIO)
    assert len(items) == len({i["id"] for i in items})
    dupont = [i for i in items if "DUPONT" in i["meta"]["title"]]
    assert len(dupont) == 1
    # e il proprietario del sopravvissuto è deterministico, non figlio
    # dell'ordine di `asyncio.gather`
    import random
    for seed in range(5):
        mescolati = list(misti)
        random.Random(seed).shuffle(mescolati)
        assert [(i["id"], i["user_id"]) for i in events_to_items(mescolati, "bob", today=GIO)] \
            == [(i["id"], i["user_id"]) for i in items]


def test_il_tetto_di_otto_eventi_vale_per_il_layer_non_per_utente():
    tanti = [{"uid": f"u{n}", "calendar": "C", "summary": f"Evento {n}",
              "start": f"2026-09-{n:02d}", "all_day": True,
              "owner": "bob" if n % 2 else "family"}
             for n in range(1, 21)]
    assert len(events_to_items(tanti, "bob", today=GIO)) == MAX_EVENTS


# ── Filtro per soggetto sul ramo retrospettivo ──────────────────────────────
#
# I tre eventi qui sotto (inventati) illustrano il difetto: alla domanda
# «quando ho visto Bob l'ultima volta» `/v1/ask` restituiva eventi futuri
# (difetto della finestra, chiuso in timeframe.py) e nessuno riguardava
# Bob — e quest'ultima metà del difetto la finestra da sola non la chiude:
# girata all'indietro, senza filtro, restituirebbe gli otto eventi più recenti
# qualunque essi siano, con la stessa aria di risposta.

QUELLI_USCITI = [
    {"uid": "e1", "calendar": "Personale", "summary": "Riunione Acme",
     "start": "2026-09-04T19:00:00+02:00", "all_day": False},
    {"uid": "e2", "calendar": "Personale", "summary": "Corso Acme",
     "start": "2026-09-04T12:00:00+02:00", "all_day": False},
    {"uid": "e3", "calendar": "Personale", "summary": "Consegna modulo Globex",
     "start": "2026-09-05T14:00:00+02:00", "all_day": False},
]

CON_BOB = {"uid": "e4", "calendar": "Personale", "summary": "Aperitivo con Bob",
              "start": "2026-06-12T20:00:00+02:00", "all_day": False}


def test_senza_termini_il_comportamento_e_quello_storico():
    """Ogni chiamante che non passa `match_terms` non cambia di una virgola."""
    assert len(events_to_items(QUELLI_USCITI, "alice", today=GIO)) == 3


def test_gli_eventi_che_non_nominano_il_soggetto_non_entrano():
    """La seconda metà del difetto: nessuno dei tre riguardava Bob.

    Zero item è la risposta giusta e non una perdita: gli altri layer di
    /v1/ask restano liberi di rispondere, mentre tre eventi a caso avrebbero
    occupato tre dei dodici posti con una risposta plausibile e falsa.
    """
    assert events_to_items(QUELLI_USCITI, "alice", today=GIO, match_terms=["bob"]) == []


def test_l_evento_giusto_passa_e_gli_altri_no():
    items = events_to_items(QUELLI_USCITI + [CON_BOB], "alice", today=GIO,
                            match_terms=["bob"])
    assert [i["meta"]["title"] for i in items] == ["Aperitivo con Bob"]


def test_il_confronto_ignora_accenti_maiuscole_e_punteggiatura():
    """Stessa normalizzazione di chi ha estratto i termini: se le due divergono
    non salta niente, semplicemente «Bob» smette di stare dentro «Bob
    Esempio» e il layer torna muto senza dirlo."""
    ev = dict(CON_BOB, summary="Aperitivo con BÒB Esempio (Bobby)")
    assert event_mentions(ev, ["bob"])


def test_il_termine_si_cerca_anche_nel_luogo_e_nella_descrizione():
    ev = {"uid": "x", "summary": "Cena", "start": "2026-06-01",
          "location": "da Bob", "description": ""}
    assert event_mentions(ev, ["bob"])
    assert not event_mentions(ev, ["marco"])


def test_un_termine_lungo_vale_come_prefisso_uno_corto_no():
    """«dentista» deve trovare «Dentiste», ma un termine di tre lettere che
    pesca per prefisso trova qualunque cosa e riporta il falso positivo."""
    assert event_mentions({"summary": "Rendez-vous dentiste"}, ["dentist"])
    assert not event_mentions({"summary": "Riunione condominio"}, ["rio"])


def test_nessun_termine_significa_nessun_filtro():
    """«cosa ho fatto ultimamente» l'elenco lo vuole: lista vuota non è
    'scarta tutto'."""
    assert len(events_to_items(QUELLI_USCITI, "alice", today=GIO, match_terms=[])) == 3
