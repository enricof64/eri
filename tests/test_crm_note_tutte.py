# SPDX-License-Identifier: MPL-2.0
"""Il dettaglio contatto deve restituire TUTTE le note di Monica, non la prima pagina.

L'API di Monica pagina (15 voci di default, 100 al massimo) e ordina per
`created_at` ASCENDENTE. Fino al 2026-10-07 `/v1/crm/contacts/{id}` chiedeva
una pagina sola con `limit=50` e poi tagliava a 50: su un contatto con piu'
note l'app avrebbe mostrato le PIU' VECCHIE e perso le nuove, senza errori.

Come `test_calendar_scope.py`, eri-brain-api non si importa (tira dentro mem0,
psycopg2, CalDAV): si estrae dall'AST la sola funzione di paginazione e la si
esegue contro un finto client HTTP. Se la funzione sparisce o cambia nome il
test FALLISCE, non salta: un controllo che non trova cosa controllare non deve
restare verde.
"""
import ast
import asyncio

import pytest

import mem0_api_source as m0src


@pytest.fixture(scope="module")
def albero():
    return m0src.tree()


def _funzione(albero, nome):
    for node in ast.walk(albero):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == nome:
            return node
    raise AssertionError(f"{nome} non trovata in eri-brain-api")


@pytest.fixture(scope="module")
def all_pages(albero):
    mod = ast.Module(body=[_funzione(albero, "_monica_all_pages")], type_ignores=[])
    ns = {"MONICA_MAX_PAGES": 20}
    exec(compile(mod, str(m0src.API_DIR / "brain_api" / "crm.py"), "exec"), ns)
    return ns["_monica_all_pages"]


class _Risp:
    def __init__(self, j):
        self._j = j

    def raise_for_status(self):
        pass

    def json(self):
        return self._j


class FintoMonica:
    """Pagina come Monica: `limit` (default 15, max 100), ordine created_at asc."""

    def __init__(self, n):
        self.voci = [{"id": i, "created_at": f"2026-01-01T00:00:{i:02d}"} for i in range(1, n + 1)]
        self.chiamate = []

    async def get(self, url, headers=None):
        self.chiamate.append(url)
        q = dict(p.split("=") for p in url.split("?", 1)[1].split("&")) if "?" in url else {}
        lim = min(int(q.get("limit", 15)), 100)
        pag = int(q.get("page", 1))
        dati = self.voci[(pag - 1) * lim: pag * lim]
        last = max(1, -(-len(self.voci) // lim))
        return _Risp({"data": dati, "meta": {"current_page": pag, "last_page": last,
                                             "per_page": lim, "total": len(self.voci)}})


@pytest.mark.parametrize("n", [0, 1, 15, 16, 100, 101, 237])
def test_restituisce_tutte_le_voci(all_pages, n):
    c = FintoMonica(n)
    out = asyncio.run(all_pages(c, "http://monica/api/contacts/7/notes", {}))
    assert [x["id"] for x in out] == list(range(1, n + 1))


def test_le_piu_recenti_non_si_perdono(all_pages):
    """Il difetto vero: con l'ordine ascendente le note nuove stanno in fondo."""
    c = FintoMonica(120)
    out = asyncio.run(all_pages(c, "http://monica/api/contacts/7/notes", {}))
    assert max(x["id"] for x in out) == 120   # la piu recente, in fondo all ordine asc
    assert len(c.chiamate) == 2           # 100 + 20, non una pagina sola


def test_tetto_di_pagine(all_pages):
    c = FintoMonica(10_000)
    out = asyncio.run(all_pages(c, "http://monica/api/x", {}, max_pages=3))
    assert len(out) == 300 and len(c.chiamate) == 3


def test_il_dettaglio_contatto_usa_la_paginazione_e_non_taglia_le_note(albero):
    f = _funzione(albero, "crm_get_contact")
    src = ast.unparse(f)
    assert "_monica_all_pages" in src, "il dettaglio contatto non pagina piu' gli elenchi Monica"
    assert "limit={cap}" not in src
    # nessun [:N] sulla lista delle note
    for node in ast.walk(f):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "notes":
                    assert not isinstance(v, ast.Subscript), "le note vengono ancora troncate"
                    return
    raise AssertionError("chiave 'notes' non trovata nella risposta di crm_get_contact")
