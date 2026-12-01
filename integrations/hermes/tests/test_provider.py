# SPDX-License-Identifier: AGPL-3.0-only
import tempfile
from pathlib import Path

import second_brain as sb

# id sintetici, come in test_identity.py: nessun dato reale nel repository
DM = "dm-proprietario"
MAPPING = {DM: {"read_users": ["alice", "family"], "write_user": "alice"}}


def make_provider(client, **kw):
    p = sb.SecondBrainMemoryProvider()
    p._client = client
    p._mapping = kw.pop("mapping", MAPPING)
    p._complete = kw.pop("complete", lambda prompt: "[]")
    p.initialize("sess-1", platform="whatsapp",
                 user_id=kw.pop("user_id", DM),
                 agent_context=kw.pop("agent_context", "primary"),
                 hermes_home=kw.pop("hermes_home", None) or tempfile.mkdtemp())
    return p


def test_name_e_stabile():
    assert sb.SecondBrainMemoryProvider().name == "second-brain"


def test_prompt_block_include_soul_e_persona(fake_client, monkeypatch):
    monkeypatch.setenv("SECOND_BRAIN_SOUL_SCOPE", "alice-agents")
    fake_client._memories = [
        {"user_id": "alice-agents", "category": "soul", "text": "sono su GPU1"},
        {"user_id": "alice", "text": "vive a Springfield"},
    ]
    p = make_provider(fake_client)
    out = p.system_prompt_block()
    assert "sono su GPU1" in out and "vive a Springfield" in out


def test_prompt_block_esclude_il_rumore_senza_category_soul(fake_client, monkeypatch):
    monkeypatch.setenv("SECOND_BRAIN_SOUL_SCOPE", "alice-agents")
    fake_client._memories = [
        {"user_id": "alice-agents", "text": "un container usa 99.9% della memory limit"},
    ]
    p = make_provider(fake_client)
    assert "99.9%" not in p.system_prompt_block()


def test_mittente_sconosciuto_non_vede_dati_personali(fake_client):
    fake_client._memories = [{"user_id": "alice", "text": "vive a Springfield"}]
    p = make_provider(fake_client, user_id="mittente-mai-visto")
    assert "Springfield" not in p.system_prompt_block()


def test_session_end_accoda_e_ritorna_subito(fake_client, tmp_path):
    """on_session_end e' ASINCRONO per progetto, non per pigrizia.

    Gira nel ThreadPoolExecutor a singolo worker dei confini di sessione: una
    distillazione da ~15s tenuta qui dentro veniva abbandonata alla chiusura
    dell'executor, senza eccezione e senza log (misurato in produzione). Ora
    accoda la conversazione grezza e delega. Il test verifica il CONTRATTO
    NUOVO: dopo il ritorno la voce e' su disco, quindi nulla puo' perdersi.
    """
    import json
    payload = '[{"text": "ha comprato una macchina", "fact_key": "auto", "category": "personal"}]'
    p = make_provider(fake_client, complete=lambda prompt: payload)
    p._spool = type(p._spool)(tmp_path / "spool.jsonl")   # spool isolato
    # on_session_end accoda E lancia il flush in un thread: qui il flush va
    # neutralizzato, altrimenti svuota la coda prima dell'assert. La corsa e' nel
    # test, non nel codice: si sta verificando SOLO la persistenza sincrona.
    p._flush_spool = lambda: None
    p.on_session_end([{"role": "user", "content": "ho comprato una macchina"}])
    voci = [json.loads(l) for l in p._spool.path.read_text().splitlines() if l.strip()]
    accodate = [v for v in voci if v.get("kind") == "pending_session"]
    assert len(accodate) == 1
    assert accodate[0]["user_id"] == "alice"
    assert accodate[0]["messages"][0]["content"] == "ho comprato una macchina"


def test_flush_spool_distilla_e_scrive_fatti_e_log(fake_client, tmp_path):
    """Il lavoro lento: e' qui che i fatti arrivano davvero nel brain."""
    payload = '[{"text": "ha comprato una macchina", "fact_key": "auto", "category": "personal"}]'
    p = make_provider(fake_client, complete=lambda prompt: payload)
    p._spool = type(p._spool)(tmp_path / "spool.jsonl")
    p.on_session_end([{"role": "user", "content": "ho comprato una macchina"}])
    p._flush_spool()          # sincrono nel test: nessuna corsa
    assert any(a["fact_key"] == "auto" and a["user_id"] == "alice"
               for a in fake_client.added)
    assert fake_client.sessions and fake_client.sessions[0]["type"] == "hermes_chat"
    assert p._spool.path.read_text().strip() == ""    # coda svuotata


def test_una_sessione_in_coda_viene_ripresa_al_flush_successivo(fake_client, tmp_path):
    """Se il processo muore prima del thread, il lavoro non si perde."""
    payload = '[{"text": "t", "fact_key": "k", "category": "personal"}]'
    p = make_provider(fake_client, complete=lambda prompt: payload)
    p._spool = type(p._spool)(tmp_path / "spool.jsonl")
    p.on_session_end([{"role": "user", "content": "qualcosa di durevole"}])
    # nuovo provider, stesso spool: simula un riavvio
    q = make_provider(fake_client, complete=lambda prompt: payload)
    q._spool = type(q._spool)(tmp_path / "spool.jsonl")
    q._flush_spool()
    assert any(a["fact_key"] == "k" for a in fake_client.added)


def test_contesto_cron_non_scrive_nulla(fake_client):
    payload = '[{"text": "t", "fact_key": "k", "category": "personal"}]'
    p = make_provider(fake_client, agent_context="cron", complete=lambda prompt: payload)
    p.on_session_end([{"role": "user", "content": "qualcosa"}])
    assert fake_client.added == []
    assert fake_client.sessions == []


def test_pre_compress_restituisce_i_fatti_per_il_summary(fake_client):
    payload = '[{"text": "fatto importante", "fact_key": "k", "category": "personal"}]'
    p = make_provider(fake_client, complete=lambda prompt: payload)
    out = p.on_pre_compress([{"role": "user", "content": "x"}])
    assert "fatto importante" in out
    assert any(a["fact_key"] == "k" for a in fake_client.added)


def test_brain_giu_non_solleva_da_nessun_hook():
    # `conftest` e non `tests.conftest`: la seconda forma funzionava solo
    # lanciando pytest da questa directory, e dalla radice del repository si
    # scontrava con il pacchetto tests/ di primo livello.
    from conftest import FakeClient
    broken = FakeClient(fail=True)
    p = make_provider(broken)
    assert p.system_prompt_block() == ""
    assert p.on_pre_compress([{"role": "user", "content": "x"}]) == ""
    p.on_session_end([{"role": "user", "content": "x"}])   # non deve sollevare
    p.on_delegation("task", "result")                       # non deve sollevare
    assert p.prefetch("q") == ""


def test_scritture_fallite_finiscono_nello_spool(tmp_path):
    # `conftest` e non `tests.conftest`: la seconda forma funzionava solo
    # lanciando pytest da questa directory, e dalla radice del repository si
    # scontrava con il pacchetto tests/ di primo livello.
    from conftest import FakeClient
    broken = FakeClient(fail=True)
    payload = '[{"text": "t", "fact_key": "k", "category": "personal"}]'
    p = sb.SecondBrainMemoryProvider()
    p._client = broken
    p._mapping = MAPPING
    p._complete = lambda prompt: payload
    p.initialize("s", platform="cli", user_id=DM,
                 agent_context="primary", hermes_home=str(tmp_path))
    p.on_session_end([{"role": "user", "content": "x"}])
    assert p._spool.path.exists()
    assert "k" in p._spool.path.read_text()


# -- configurazione: nulla di cablato -----------------------------------------

def test_senza_soul_scope_configurato_nessun_soul(fake_client, monkeypatch):
    monkeypatch.delenv("SECOND_BRAIN_SOUL_SCOPE", raising=False)
    fake_client._memories = [
        {"user_id": "alice-agents", "category": "soul", "text": "sono su GPU1"}]
    p = make_provider(fake_client)
    assert "GPU1" not in p.system_prompt_block()


def test_is_available_vuole_url_e_token(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))     # nessun .env
    monkeypatch.delenv("SECOND_BRAIN_URL", raising=False)
    monkeypatch.delenv("SECOND_BRAIN_TOKEN", raising=False)
    p = sb.SecondBrainMemoryProvider()
    assert p.is_available() is False
    assert "SECOND_BRAIN_URL" in p.unavailable_reason()
    monkeypatch.setenv("SECOND_BRAIN_URL", "http://brain.invalid")
    assert p.is_available() is False
    monkeypatch.setenv("SECOND_BRAIN_TOKEN", "sbmcp_x")
    assert p.is_available() is True


def test_spool_nella_cartella_dati_non_nel_plugin(fake_client, tmp_path, monkeypatch):
    monkeypatch.delenv("SECOND_BRAIN_DATA_DIR", raising=False)
    p = make_provider(fake_client, hermes_home=str(tmp_path))
    assert p._spool.path == tmp_path / "second-brain" / "spool.jsonl"
    plugin_dir = Path(sb.__file__).resolve().parent
    assert plugin_dir not in p._spool.path.resolve().parents
    monkeypatch.setenv("SECOND_BRAIN_DATA_DIR", str(tmp_path / "altrove"))
    q = make_provider(fake_client, hermes_home=str(tmp_path))
    assert q._spool.path == tmp_path / "altrove" / "spool.jsonl"


def test_traccia_spenta_di_default(fake_client, tmp_path, monkeypatch):
    monkeypatch.delenv("SECOND_BRAIN_TRACE", raising=False)
    make_provider(fake_client, hermes_home=str(tmp_path)).system_prompt_block()
    assert not (tmp_path / "second-brain" / "trace.log").exists()


def test_distillazione_spenta_senza_modello(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("SECOND_BRAIN_LLM_URL", "http://llm.invalid/v1")
    monkeypatch.delenv("SECOND_BRAIN_LLM_MODEL", raising=False)
    # nessuna rete: senza modello si esce prima di qualunque richiesta
    assert sb.SecondBrainMemoryProvider()._llm_complete("x") == ""


def test_register_consegna_il_provider():
    class Ctx:
        provider = None

        def register_memory_provider(self, p):
            self.provider = p
    ctx = Ctx()
    sb.register(ctx)
    assert isinstance(ctx.provider, sb.SecondBrainMemoryProvider)


# -- posizione: solo per concessione esplicita --------------------------------

LOC = {"found": True, "place": "Springfield", "age_seconds": 600,
       "lat": 1.0, "lon": 2.0}


def test_posizione_assente_senza_concessione(fake_client):
    fake_client._location = LOC
    p = make_provider(fake_client)
    assert "Springfield" not in p.system_prompt_block()
    assert fake_client.location_asked == []


def test_posizione_presente_con_location_user(fake_client):
    fake_client._location = LOC
    mapping = {DM: {"read_users": ["alice", "family"], "write_user": "alice",
                    "location_user": "alice"}}
    p = make_provider(fake_client, mapping=mapping)
    out = p.system_prompt_block()
    assert "Springfield" in out and "10 minutes ago" in out
    assert fake_client.location_asked == ["alice"]
