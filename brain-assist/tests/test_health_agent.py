# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Health: the preset agent and health-agent's OpenAPI document, checked
with brain-assist's OWN code paths (agent validation, OpenAPI discovery,
schema sanitiser, broker declaration), plus the end-of-conversation memory
rule for health conversations. health-agent is imported from the repository;
no network."""
import asyncio
import json
import re
import sys
from pathlib import Path

from conftest import bearer

from assist import memory_end
from assist.agents import service as agents
from assist.history import service as history
from assist.mcp_client import broker, openapi, registry
from assist.tools import REGISTRY

HEALTH = Path(__file__).resolve().parents[2] / "integrations" / "open-wearables"
PRESET = json.loads((HEALTH / "agent" / "eri-health.json").read_text(encoding="utf-8"))
WRITES = {"registra_esami", "elimina_esami", "aggiorna_farmaci_e_integratori", "aggiorna_scheda_salute"}
WEARABLES = {"stato_salute", "andamento", "allenamenti"}


def test_preset_is_a_valid_agent(client, fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    r = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_alice"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["tools"] == PRESET["tools"] and a["name"] == "ERI Health" and a["emoji"] == "🩺"
    assert a["instructions"] == PRESET["instructions"] and len(PRESET["instructions"]) < 8000
    assert a["starters"] == PRESET["starters"] and 6 <= len(a["starters"]) <= 8
    turn = agents.AgentTurn(a["id"], a["name"], tools=a["tools"])
    for op in ("stato_salute", "registra_esami", "esami", "interazioni", "sintomi_triage", "cerca_manuale_salute",
               "farmaci_e_integratori", "scheda_salute"):
        assert turn.allows(f"oapi__health__{op}"), op
        assert op in PRESET["instructions"], op
    for t in ("terapia_pianifica", "aderenza_terapia", "terapia_annulla", "ask_user", "ask_brain",
              "web_search", "oapi__chef__info_alimento"):
        assert turn.allows(t), t
    for t in ("terapia_pianifica", "aderenza_terapia", "terapia_annulla"):
        assert t in REGISTRY and t in PRESET["instructions"]
    # a health assistant never touches mail, the house, the server, money or the phone's SMS
    for other in ("mail_send", "home_control", "azione_server", "oapi__finance__patrimonio", "camera_look",
                  "oapi__chef__crea_ricetta", "location"):
        assert not turn.allows(other), other
    ins = PRESET["instructions"]
    assert "conferma=true" not in ins          # SPEC V3-H2: the approval card is the confirmation, not a model-set flag
    for must in ("NOT a doctor", "approval IS the confirmation", "emergency number", "ask_user", "never guess a dose",
                 "ONLY to the user themselves"):
        assert must in ins, must


def test_health_openapi_document_is_read_by_eri():
    sys.path.insert(0, str(HEALTH / "server"))
    from health_agent.app import lean_openapi
    doc = lean_openapi()
    assert broker.parse_declaration(doc.get("x-second-brain")) == {"connectors": ["wearables"]}
    ops = openapi.operations(doc)
    names = {op["name"] for op in ops}
    assert WRITES | WEARABLES | {"cerca_manuale_salute", "sintomi_triage", "interazioni"} <= names
    for op in ops:
        name = op["name"]
        assert len(registry.exposed_name("health", name, "openapi")) <= 64
        assert op["annotations"]["readOnlyHint"] == (name not in WRITES), name
        t = registry.clean_tool(op)
        assert (t.get("connector") == "optional") == (name not in WEARABLES), name
        assert set(t["input_schema"]["properties"]) == set(op["inputSchema"].get("properties", {})), name
        assert t["description"] and len(t["description"]) <= 500, name
        # no parameter of any tool can name a person
        keys = set(re.findall(r'"([a-z_]+)": \{', json.dumps(t["input_schema"])))
        assert not keys & {"user", "user_id", "utente", "persona", "owner"}, name


# ── no end-of-conversation memory from health conversations ─────────────────

def _episode(cid):
    memory_end._exec("DELETE FROM memory_episodes")
    memory_end._exec("INSERT INTO memory_episodes (id, conversation_id, session_id, user_id, role, channel, "
                     "from_seq, created, last, status) VALUES ('e1', ?, 's', 'erin', NULL, 'app', 1, 0, 0, "
                     "'pending')", (cid,))
    return memory_end._exec("SELECT * FROM memory_episodes")[0]


TURNS = [{"user": "ho la ferritina a 18 e mi sento stanco", "answer": "…", "tools": [], "device": [],
          "remembered": []},
         {"user": "e quindi?", "answer": "…", "tools": [], "device": [], "remembered": []}]


def test_health_agent_conversation_writes_no_memory(client, fake, monkeypatch):
    monkeypatch.setenv("MEMORY_END_SESSION_MODE", "live")
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    agents.store()._rows("DELETE FROM agents")
    aid = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_e")).json()["id"]
    history.store().create_conversation("erin", "app", cid="c-health", meta={"agent_id": aid})
    row = _episode("c-health")
    monkeypatch.setattr(memory_end, "episode_turns", lambda r: TURNS)
    n = len(fake.llm_requests)
    res = asyncio.run(memory_end.process(row))
    assert res["status"] == "skipped" and res["reason"] == "sensitive_health"
    assert len(fake.llm_requests) == n                       # the extraction model never saw it


def test_health_tool_used_in_plain_eri_writes_no_memory(fake, monkeypatch):
    history.store().create_conversation("erin", "app", cid="c-plain")
    row = _episode("c-plain")
    turns = [dict(TURNS[0], tools=["oapi__health__esami"]), TURNS[1]]
    assert memory_end.sensitive_episode(row, turns)
    assert memory_end.sensitive_episode(row, [dict(TURNS[0], tools=["terapia_pianifica"]), TURNS[1]])
    assert not memory_end.sensitive_episode(row, TURNS)
    monkeypatch.setenv("MEMORY_END_SENSITIVE_TOOLS", r"^oapi__salute__")
    assert not memory_end.sensitive_episode(row, turns)
