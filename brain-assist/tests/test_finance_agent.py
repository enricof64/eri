# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the preset agent and finance-agent's OpenAPI document, checked
with brain-assist's OWN code paths (agent validation, OpenAPI discovery,
schema sanitiser, broker declaration), so a change on either side that would
break the wiring shows up here. finance-agent is imported from the
repository; no network.
"""
import json
import sys
from pathlib import Path

from conftest import bearer

from assist.agents import service as agents
from assist.mcp_client import broker, openapi, registry

FIN = Path(__file__).resolve().parents[2] / "integrations" / "portfolio-tracker"
PRESET = json.loads((FIN / "agent" / "eri-finance.json").read_text(encoding="utf-8"))
WRITES = {"registra_operazione", "imposta_fonte_prezzo", "aggiorna_prezzo_manuale", "modifica_operazione", "elimina_operazione", "riclassifica_trasferimento"}
# reads with a native twin: answered from the native ledger when the wrapper source is off, so declared connector-optional
NATIVE_TWINS = {"patrimonio", "storico_patrimonio", "conti", "posizioni", "allocazione", "rendimento",
                "redditi_da_investimenti", "costi_e_commissioni", "obiettivi", "cerca_operazioni"}
WEALTHFOLIO = {"patrimonio", "storico_patrimonio", "conti", "posizioni", "allocazione", "rendimento",
               "redditi_da_investimenti", "costi_e_commissioni", "obiettivi", "cerca_operazioni",
               "registra_operazione", "imposta_fonte_prezzo", "aggiorna_prezzo_manuale", "modifica_operazione", "elimina_operazione",
               "cerca_uscita_collegata", "controlla_cassa", "riclassifica_trasferimento", "cerca_trasferimenti_mancanti",
               "risk_metrics", "portfolio_stress", "benchmark_comparison", "dividend_calendar", "earnings_calendar",
               "news_for_holdings"}


def test_preset_is_a_valid_agent(client, fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    r = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_alice"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["tools"] == PRESET["tools"] and a["name"] == "ERI Finance" and a["emoji"] == "📈"
    assert a["can_consult"] is True and "consult_agent" in PRESET["instructions"]          # asks the tax specialists
    assert "Italian citizen" not in PRESET["instructions"]                                  # nothing about one person in the repo
    assert a["instructions"] == PRESET["instructions"]          # within the 8000-char cap
    assert len(PRESET["instructions"]) < 8000
    assert a["starters"] == PRESET["starters"] and 6 <= len(a["starters"]) <= 8
    turn = agents.AgentTurn(a["id"], a["name"], tools=a["tools"])
    for op in ("patrimonio", "flussi_mensili", "abbonamenti_ricorrenti", "simula_pac", "registra_operazione",
               "rendimento", "allocazione", "fondo_emergenza"):
        assert turn.allows(f"oapi__finance__{op}"), op
        assert op in PRESET["instructions"], op
    assert turn.allows("web_search") and turn.allows("read_url") and turn.allows("ask_user")
    # a finance analyst never touches mail, tasks, the house or the server
    for other in ("mail_send", "task_add", "home_control", "azione_server", "oapi__chef__crea_ricetta"):
        assert not turn.allows(other)
    # the prompt keeps the safety rules
    ins = PRESET["instructions"]
    assert "approval IS the confirmation" in ins and "conferma=true" not in ins and "NEVER" in ins and "tax advisor" in ins


def test_finance_openapi_document_is_read_by_eri():
    sys.path.insert(0, str(FIN / "server"))
    from finance_agent.app import lean_openapi
    doc = lean_openapi()
    assert broker.parse_declaration(doc.get("x-second-brain")) == {"connectors": ["wealthfolio"]}
    ops = openapi.operations(doc)
    names = {op["name"] for op in ops}
    assert len(ops) == 49 and WEALTHFOLIO <= names   # 47 + native_status, native_institutions (SPEC §936); SPEC 943 adds five reads only while FINANCE_PLAN_ENABLED is on
    for op in ops:
        name = op["name"]
        assert len(registry.exposed_name("finance", name, "openapi")) <= 64
        # GET = read (runs at once), POST = write (approval unless trusted)
        assert op["annotations"]["readOnlyHint"] == (name not in WRITES), name
        t = registry.clean_tool(op)
        # cash flow and arithmetic do not need the caller's Wealthfolio
        assert (t.get("connector") == "optional") == (name not in WEALTHFOLIO or name in NATIVE_TWINS), name
        raw = op["inputSchema"].get("properties", {})
        props = t["input_schema"]["properties"]
        assert set(props) == set(raw), name
        assert t["description"] and len(t["description"]) <= 500, name
