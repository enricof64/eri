# SPDX-License-Identifier: MPL-2.0
import pytest
from second_brain.client import BrainClient, CircuitOpen


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload

    @property
    def ok(self):
        return 200 <= self.status_code < 300


class FakeSession:
    """Sostituto di requests.Session: registra le richieste e restituisce code fisse."""

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.requests = []

    def request(self, method, url, **kw):
        self.requests.append((method, url, kw))
        if not self.responses:
            return FakeResponse(200, {"results": []})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def make(session):
    return BrainClient("http://eri-brain-api:8050", "tok", timeout=1.0, session=session)


def test_list_memories_passa_user_id_e_category():
    s = FakeSession([FakeResponse(200, {"results": [{"text": "x"}]})])
    c = make(s)
    out = c.list_memories("alice-agents", category="soul", limit=3)
    method, url, kw = s.requests[0]
    assert method == "GET"
    assert url.endswith("/v1/memories/")
    # con category il limit inviato al server e' il lotto ampio, non quello
    # richiesto: il server filtra DOPO aver applicato il limite (vedi in fondo)
    assert kw["params"] == {"user_id": "alice-agents",
                            "limit": BrainClient.CATEGORY_FETCH_LIMIT,
                            "category": "soul"}
    assert kw["headers"]["Authorization"] == "Bearer tok"
    assert out == [{"text": "x"}]


def test_risposta_a_lista_nuda_viene_accettata():
    s = FakeSession([FakeResponse(200, [{"text": "y"}])])
    assert make(s).list_memories("alice") == [{"text": "y"}]


def test_add_memory_usa_il_contratto_reale_messages_e_metadata():
    """Contratto verificato sull'API: `messages` (non `text`) e fact_key in metadata.

    La versione precedente inviava {"text":..., "fact_key":...} e veniva rifiutata:
    ogni scrittura finiva nello spool e nessun fatto arrivava nel brain.
    """
    s = FakeSession([FakeResponse(200, {"id": "1"})])
    c = make(s)
    c.add_memory("stipendio 1000", "alice", category="finance",
                 fact_key="salary", tags=["work"])
    _, url, kw = s.requests[0]
    body = kw["json"]
    assert url.endswith("/v1/memories/")
    assert body["messages"] == [{"role": "user", "content": "stipendio 1000"}]
    assert "text" not in body
    # `source_ui` sta accanto a `fact_key` e non al primo livello: lo schema non
    # lo prevede li'. Va SEMPRE, e' cio' che rende contabile quanto produce
    # questo provider rispetto agli altri scrittori del brain.
    assert body["metadata"] == {"source_ui": "hermes", "fact_key": "salary"}
    assert "fact_key" not in body
    assert body["category"] == "finance"
    assert body["tags"] == ["work"]
    assert body["user_id"] == "alice"
    assert body["infer"] is False   # il fatto e' gia' distillato: non rielaborarlo


def test_add_memory_senza_fact_key_manda_comunque_la_provenienza():
    """Senza fact_key resta la sola `source_ui`, mai un metadata assente.

    CORREZIONE 2026-08-01: questi due test asserivano ancora il contratto di
    prima — metadata assente senza fact_key, e uguale a {"fact_key": ...} con —
    mentre client.py manda `source_ui` sempre. Erano rossi da allora e nessuno
    li aveva rieseguiti: girano da fuori repository, quindi non entravano in
    nessuna verifica. Sono la ragione per cui questi test ora stanno in git.
    """
    s = FakeSession([FakeResponse(200, {})])
    make(s).add_memory("nota", "alice")
    body = s.requests[0][2]["json"]
    assert body["metadata"] == {"source_ui": "hermes"}
    assert "fact_key" not in body["metadata"]


def test_save_session_usa_project_e_tags_non_type():
    """SessionRequest richiede `project` e `summary`; `type` non esiste."""
    s = FakeSession([FakeResponse(200, {})])
    make(s).save_session("sid", "riassunto", "alice")
    body = s.requests[0][2]["json"]
    assert body["project"] == "hermes_chat"
    assert body["tags"] == ["hermes_chat"]
    assert body["summary"] == "riassunto"
    assert body["source_ui"] == "hermes"
    assert body["session_id"] == "sid"
    assert body["session_type"] == "hermes_chat"
    assert "type" not in body


def test_save_session_fa_una_sola_post():
    s = FakeSession([FakeResponse(200, {"id": "s1"}), FakeResponse(200, {"id": "s1"})])
    c = make(s)
    c.save_session("abc", "riassunto", "alice")
    c.save_session("abc", "riassunto 2", "alice")
    # sempre POST: la PATCH del brain rietichetta il progetto, non aggiorna il
    # riassunto, e vuole l'id interno (misurato: 404 col nostro session_id)
    assert [r[0] for r in s.requests] == ["POST", "POST"]
    assert all(r[1].endswith("/v1/sessions/") for r in s.requests)


def test_circuit_breaker_si_apre_dopo_5_fallimenti():
    s = FakeSession([RuntimeError("boom")] * 5)
    c = make(s)
    for _ in range(5):
        with pytest.raises(Exception):
            c.list_memories("alice")
    with pytest.raises(CircuitOpen):
        c.list_memories("alice")
    assert len(s.requests) == 5  # la sesta non parte


def test_status_4xx_non_apre_il_circuito():
    s = FakeSession([FakeResponse(404, {})] * 6)
    c = make(s)
    for _ in range(6):
        with pytest.raises(Exception):
            c.list_memories("alice")
    assert len(s.requests) == 6


# -- ask(): forma REALE della risposta di /v1/ask -----------------------------
# Questi test mancavano, ed e' per questo che il difetto e' passato: ask()
# cercava un campo "answer" che il brain non restituisce. Forma verificata
# contro eri-brain-api reale: {query, user_id, results: [...], timings: {...}}.

ASK_REALE = {
    "query": "dove abita l'utente?",
    "user_id": "alice",
    "results": [
        {"layer": "memory", "text": "abita a Springfield", "score": 0.51,
         "rank_score": 0.07, "date": "2026-07-19", "user_id": "family"},
        {"layer": "document", "text": "contratto di affitto", "score": 0.33,
         "rank_score": 0.02, "date": "2026-05-01", "user_id": "alice"},
    ],
    "timings": {"_fanout_wall": 1.532, "rerank:memory": 0.406},
}


def test_ask_restituisce_i_results_grezzi():
    s = FakeSession([FakeResponse(200, ASK_REALE)])
    out = make(s).ask("dove abita l'utente?", "alice")
    assert isinstance(out, list) and len(out) == 2
    assert out[0]["layer"] == "memory"
    assert out[0]["text"] == "abita a Springfield"


def test_ask_invia_query_e_user_id_nel_body():
    s = FakeSession([FakeResponse(200, ASK_REALE)])
    make(s).ask("q", "alice")
    method, url, kw = s.requests[0]
    assert method == "POST"
    assert url.endswith("/v1/ask")
    assert kw["json"] == {"query": "q", "user_id": "alice"}


def test_ask_senza_results_restituisce_lista_vuota():
    s = FakeSession([FakeResponse(200, {"query": "q", "user_id": "u", "timings": {}})])
    assert make(s).ask("q", "u") == []


def test_ask_tollera_timings_malformati():
    s = FakeSession([FakeResponse(200, {"results": [{"layer": "memory", "text": "t"}],
                                        "timings": {"_fanout_wall": "non-un-numero"}})])
    out = make(s).ask("q", "u")
    assert len(out) == 1


def test_ask_su_payload_non_dict_non_solleva():
    s = FakeSession([FakeResponse(200, ["inatteso"])])
    assert make(s).ask("q", "u") == []


# -- il server applica limit PRIMA del filtro category ------------------------
# Misurato su uno scope agente (160 memorie, 4 soul): limit=15 -> 0 soul, limit=500 -> 4.
# Col limit richiesto dal chiamante il soul non compariva mai nel prompt.

def test_con_category_chiede_un_lotto_ampio_e_taglia_in_locale():
    memorie = [{"text": "s%d" % i, "category": "soul"} for i in range(30)]
    s = FakeSession([FakeResponse(200, {"results": memorie})])
    out = make(s).list_memories("alice-agents", category="soul", limit=15)
    inviato = s.requests[0][2]["params"]
    assert inviato["limit"] == BrainClient.CATEGORY_FETCH_LIMIT   # non 15
    assert inviato["category"] == "soul"
    assert len(out) == 15                                        # tagliato in locale


def test_senza_category_il_limit_resta_quello_richiesto():
    s = FakeSession([FakeResponse(200, {"results": [{"text": "x"}] * 5})])
    out = make(s).list_memories("alice", limit=10)
    assert s.requests[0][2]["params"]["limit"] == 10
    assert len(out) == 5
