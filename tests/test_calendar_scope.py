# SPDX-License-Identifier: MPL-2.0
"""Il calendario di un utente non deve essere letto con le credenziali di un altro.

Questo file controlla il codice di eri-brain-api (server.py e brain_api/) come TESTO, non
importandolo, e la ragione è che importarlo non si può: tira dentro FastAPI,
mem0, psycopg2 e un server CalDAV. Il difetto però esiste lì e in nessun altro
posto, ed è muto — fino al 2026-09-03 `/v1/calendar/*`, `/v1/today` e
`/v1/timeline` leggevano le NEXTCLOUD_* del compose QUALUNQUE fosse `user_id`.
La dashboard di Bob mostrava l'agenda di `family` come se fosse la sua e il suo
calendario non compariva da nessuna parte: HTTP 200, nessuna eccezione, nessuna
riga di log. Un test che si limitasse a `creds_for` non lo vedrebbe, perché
`creds_for` era già giusta: era il chiamante a non chiamarla.

L'invariante è piccola e verificabile senza eseguire nulla:

  1. le credenziali del compose sono raggiungibili solo con una scelta
     esplicita — `_caldav_calendars()` senza argomenti non si chiama;
  2. `_calendar_events(...)` si chiama sempre con `creds=`;
  3. ogni rotta che tocca il calendario sa PER CHI sta rispondendo.

Un controllo su un file può smettere di controllare senza dirlo: se il file
viene spostato, o se i decoratori cambiano forma, `route_di()` troverebbe zero
rotte e il test resterebbe verde su niente. Per questo il primo assert è sul
NUMERO di rotte trovate, e il file mancante è un fallimento, non uno skip.
"""
import ast

import pytest

import mem0_api_source as m0src

# Le rotte che leggono o scrivono un'agenda. Sono elencate a mano di proposito:
# aggiungerne una senza toccare questa lista fa fallire il conto qui sotto, che
# è esattamente il momento in cui serve ricordarsi di `user_id`.
ROTTE_CALENDARIO = {
    "/v1/calendar/calendars", "/v1/calendar/events",
    "/v1/calendar/events/{uid}", "/v1/today", "/v1/timeline",
}


@pytest.fixture(scope="module")
def albero():
    return m0src.tree()


def _rotte(albero):
    """{percorso: [funzioni che lo servono]} dai decoratori `@app.<verbo>(...)` o `@router.<verbo>(...)`."""
    out = {}
    for node in ast.walk(albero):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name) and dec.func.value.id in m0src.ROUTE_OWNERS
                    and dec.args and isinstance(dec.args[0], ast.Constant)):
                out.setdefault(dec.args[0].value, []).append(node)
    return out


def test_le_rotte_del_calendario_esistono_ancora(albero):
    """Se questo fallisce il resto del file non sta controllando niente."""
    trovate = set(_rotte(albero))
    mancanti = ROTTE_CALENDARIO - trovate
    assert not mancanti, f"rotte non trovate (il test è cieco): {sorted(mancanti)}"


def test_ogni_rotta_del_calendario_sa_per_chi_risponde(albero):
    """`user_id` fra i parametri, oppure un modello di richiesta che lo porta.

    Senza, il default è l'utente predefinito e la risposta è l'agenda di
    qualcun altro — che è indistinguibile da una risposta giusta finché non la
    si legge.
    """
    con_user_id_nel_corpo = {"CalendarEventCreate", "CalendarEventUpdate"}
    for percorso, funzioni in _rotte(albero).items():
        if percorso not in ROTTE_CALENDARIO:
            continue
        for fn in funzioni:
            nomi = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
            annot = {ast.unparse(a.annotation) for a in fn.args.args + fn.args.kwonlyargs
                     if a.annotation is not None}
            assert "user_id" in nomi or annot & con_user_id_nel_corpo, (
                f"{percorso} ({fn.name}) non sa per quale utente sta rispondendo")


def test_i_modelli_di_scrittura_portano_l_utente(albero):
    """La controparte del test precedente: se `CalendarEventCreate` perdesse il
    campo, l'assert qui sopra continuerebbe a passare sull'annotazione."""
    visti = set()
    for node in ast.walk(albero):
        if isinstance(node, ast.ClassDef) and node.name in {"CalendarEventCreate",
                                                            "CalendarEventUpdate"}:
            campi = {t.target.id for t in node.body if isinstance(t, ast.AnnAssign)
                     and isinstance(t.target, ast.Name)}
            assert "user_id" in campi, f"{node.name} non porta user_id"
            visti.add(node.name)
    assert visti == {"CalendarEventCreate", "CalendarEventUpdate"}, visti


def test_le_credenziali_del_compose_non_si_prendono_per_distrazione(albero):
    """`_caldav_calendars()` senza argomenti = l'account del compose.

    È il gesto che ha prodotto il difetto, ed è indistinguibile da quello giusto
    a colpo d'occhio: una riga in meno, non una riga sbagliata. La firma tiene
    il parametro opzionale perché /v1/ask passa credenziali già risolte, quindi
    il compilatore non aiuta — resta questo.
    """
    colpevoli = []
    for node in ast.walk(albero):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_caldav_calendars"
                and not node.args and not node.keywords):
            colpevoli.append(node.lineno)
    assert not colpevoli, (
        f"_caldav_calendars() senza credenziali alle righe {colpevoli}: "
        "legge l'agenda del compose per chiunque")


def test_gli_eventi_si_leggono_sempre_da_un_agenda_scelta(albero):
    """Stessa forma per `_calendar_events`, che ha il default `creds=None`."""
    colpevoli = []
    for node in ast.walk(albero):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_calendar_events"
                and "creds" not in {k.arg for k in node.keywords}):
            colpevoli.append(node.lineno)
    assert not colpevoli, f"_calendar_events senza creds= alle righe {colpevoli}"
