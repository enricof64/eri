# SPDX-License-Identifier: MPL-2.0
"""Chi possiede cosa in eri-brain-api: le correzioni dell'audit multi-utente del
2026-10-11 (finding 8, 9, 13, 22, 26) controllate sul TESTO del codice di eri-brain-api
(server.py e brain_api/).

Stesso approccio di test_calendar_scope.py e per la stessa ragione: eri-brain-api
non si importa senza FastAPI, mem0, psycopg2, SiYuan e CalDAV. Le regole vere
(chi possiede un taccuino, una collezione, un'istanza Wealthfolio) vivono in
brain_core/scopes/labels.py e sono provate lì con dati; qui si verifica che
eri-brain-api le USI in ogni punto in cui serve — il difetto dell'audit non era
una regola sbagliata, era un punto che non la chiamava.

Ogni ricerca conta quello che trova prima di asserire: un controllo che non
trova niente deve fallire, non passare su niente.
"""
import ast
import re

import pytest

import mem0_api_source as m0src


@pytest.fixture(scope="module")
def sorgente():
    return m0src.source()


@pytest.fixture(scope="module")
def albero():
    return m0src.tree()


def _funzioni(albero):
    return {n.name: n for n in ast.walk(albero)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _chiamate(nodo, nome):
    return [c for c in ast.walk(nodo) if isinstance(c, ast.Call)
            and ((isinstance(c.func, ast.Name) and c.func.id == nome)
                 or (isinstance(c.func, ast.Attribute) and c.func.attr == nome))]


def _src(sorgente, nodo):
    return m0src.get_source_segment(nodo)


# ── finding 9: calendario ───────────────────────────────────────────────────

def test_caldav_owner_non_e_piu_family_per_default(sorgente):
    m = re.search(r"^CALDAV_OWNER = (.+)$", sorgente, re.M)
    assert m, "assegnazione di CALDAV_OWNER non trovata"
    assert "family" not in m.group(1)
    assert "DEFAULT_USER" in m.group(1)


def test_ogni_lettura_di_collezioni_passa_il_filtro_allowlist(albero):
    """Lo scope condiviso legge l'agenda del proprietario: senza `only=` in UN
    solo punto, Bob vedrebbe di nuovo tutte le collezioni di Alice."""
    fn = _funzioni(albero)
    chiamate = [c for name, f in fn.items() if name != "_caldav_calendars"
                for c in _chiamate(f, "_caldav_calendars")]
    assert len(chiamate) >= 4, f"trovate solo {len(chiamate)} chiamate a _caldav_calendars"
    for c in chiamate:
        assert any(k.arg == "only" for k in c.keywords), \
            f"_caldav_calendars senza only= alla riga {c.lineno}"


def test_calendar_events_riceve_il_filtro(albero):
    chiamate = []
    for nodo in ast.walk(albero):
        if isinstance(nodo, ast.Call):
            nomi = [a.id for a in nodo.args if isinstance(a, ast.Name)]
            if (isinstance(nodo.func, ast.Name) and nodo.func.id == "_calendar_events") \
                    or "_calendar_events" in nomi:
                chiamate.append(nodo)
    assert len(chiamate) >= 2
    for c in chiamate:
        assert any(k.arg == "only" for k in c.keywords), \
            f"_calendar_events senza only= alla riga {c.lineno}"


def test_lo_scope_condiviso_prende_in_prestito_solo_con_allowlist(sorgente, albero):
    f = _funzioni(albero)["_caldav_creds_for"]
    assert "_caldav_shared_borrowed" in _src(sorgente, f)


# ── finding 8/13: SiYuan ────────────────────────────────────────────────────

def test_layer_knowledge_filtra_per_proprietario_del_taccuino(sorgente, albero):
    # /v1/ask is split into phase functions (ask_brain orchestrates; the knowledge
    # layer lives in _collect_knowledge and _collect_graph): read them all.
    fn = _funzioni(albero)
    testo = "\n".join(_src(sorgente, fn[n]) for n in (
        "ask_brain", "_fan_out", "_collect_knowledge", "_collect_graph"))
    assert "visible_notebook" in testo
    assert "_siyuan_doc_owners" in testo, "i documenti collegati dal grafo non sono filtrati"
    # nessun risultato `knowledge` etichettato d'ufficio come scope condiviso
    knowledge = re.findall(r'"layer": "knowledge".{0,120}', testo, re.S)
    assert len(knowledge) >= 2
    for k in knowledge:
        assert "SHARED_SCOPE" not in k, k


def test_il_grafo_include_solo_taccuini_leggibili(sorgente, albero):
    testo = _src(sorgente, _funzioni(albero)["_build_graph"])
    assert "visible_notebook" in testo
    assert '"user_id": SHARED_SCOPE' not in testo


def test_la_mappa_dei_taccuini_fallisce_chiusa(sorgente, albero):
    """Un errore sulla tabella non deve diventare una mappa vuota: ogni
    taccuino ricadrebbe su SIYUAN_OWNER."""
    testo = _src(sorgente, _funzioni(albero)["_siyuan_notebook_owner_map"])
    assert "except" not in testo


def test_siyuan_owner_default_e_l_utente_primario(sorgente):
    m = re.search(r"^SIYUAN_OWNER = (.+)$", sorgente, re.M)
    assert m and "DEFAULT_USER" in m.group(1) and "family" not in m.group(1)


# ── finding 8: tasks (were the owner's Vikunja, now each person's store) ────

@pytest.mark.parametrize("funzione", ["_collect_tasks", "_sec_tasks", "_tl_done_tasks"])
def test_task_solo_della_persona(sorgente, albero, funzione):
    """Each person's OWN task store (brain-assist, SPEC §36.11), never one
    account shown to everybody; a `reader` grant does not open somebody's
    tasks (`_may_see_tasks` = may write there)."""
    testo = _src(sorgente, _funzioni(albero)[funzione])
    assert "_own_tasks(user" in testo
    assert "_may_see_tasks" in testo, f"{funzione} legge i task senza controllo"
    assert "VIKUNJA" not in testo


def test_nessun_account_vikunja_globale(sorgente):
    assert "VIKUNJA_TOKEN =" not in sorgente and "_vikunja_headers" not in sorgente


# ── finding 22: Wealthfolio ─────────────────────────────────────────────────

def test_wealthfolio_url_mai_globale_nelle_richieste(sorgente):
    """Ogni richiesta va all'istanza DI chi chiede: WEALTHFOLIO_URL compare
    solo come ripiego del proprietario, mai in un f-string di richiesta."""
    usi = re.findall(r'f"\{WEALTHFOLIO_URL\}', sorgente)
    assert usi == []
    assert len(re.findall(r'f"\{(?:wf_)?url\}/api/v1/', sorgente)) >= 4


def test_cookie_wealthfolio_per_utente(sorgente, albero):
    testo = _src(sorgente, _funzioni(albero)["_wealthfolio_cookie"])
    assert "_wealthfolio_target(user)" in testo
    assert re.search(r"_wf_auth\[key\]", testo)


# ── finding 26: fatti distillati ────────────────────────────────────────────

def test_purge_distillati_solo_servizio_e_solo_righe_distillate(sorgente, albero):
    f = _funzioni(albero)["internal_purge_distilled"]
    testo = _src(sorgente, f)
    assert '"/v1/internal/distilled/purge"' in sorgente
    assert "Depends(require_service)" in testo
    assert "payload->>'distilled' = 'true'" in testo
    assert "payload->>'source_doc_id'" in testo
    assert "payload->>'user_id'" in testo
