# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Chef (SPEC §30): the preset agent and chef-agent's OpenAPI document,
checked with brain-assist's OWN code paths (agent validation, OpenAPI
discovery, schema sanitiser), so a change on either side that would break the
wiring shows up here. chef-agent is imported from the repository; no network.
"""
import json
import sys
from pathlib import Path

from conftest import bearer

from assist.agents import service as agents
from assist.mcp_client import openapi, registry

CHEF = Path(__file__).resolve().parents[2] / "integrations" / "mealie"
PRESET = json.loads((CHEF / "agent" / "eri-chef.json").read_text(encoding="utf-8"))
WRITES = {"importa_ricetta_url", "crea_ricetta", "aggiorna_ricetta", "aggiungi_strumento",
          "rimuovi_strumento", "pianifica_pasto", "rimuovi_dal_menu", "aggiungi_alla_spesa",
          "aggiungi_ricetta_alla_spesa", "spunta_spesa", "svuota_spesa", "crea_variante"}
# POST only for their structured body: they write nothing (trusted in
# integrations/mealie/scripts/register.py), so ERI sees them as writes.
CALC = {"calcola_cottura", "leggi_ricetta_video"}
# Work without the caller's Mealie connector (SPEC §32.7): knowledge and arithmetic.
NO_MEALIE = {"scala_porzioni", "converti_unita", "tabella_cotture", "converti_forno", "calcola_cottura",
             "cerca_manuale", "info_alimento", "abbinamenti", "leggi_ricetta_video"}


def test_preset_is_a_valid_agent(client, fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    r = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_alice"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["tools"] == PRESET["tools"]
    assert a["instructions"] == PRESET["instructions"]          # within the 8000-char cap
    assert a["starters"] == PRESET["starters"] and a["model"] is None
    turn = agents.AgentTurn(a["id"], a["name"], tools=a["tools"])
    assert turn.allows("oapi__chef__crea_ricetta") and turn.allows("ask_user")
    # the wildcard covers every chef operation, the new ones too: variants,
    # the cooking calculator and the manual the prompt sends the model to
    for op in ("crea_variante", "varianti_ricetta", "calcola_cottura", "tabella_cotture",
               "cerca_manuale", "info_alimento", "abbinamenti", "leggi_ricetta_video"):
        assert turn.allows(f"oapi__chef__{op}"), op
        assert op in PRESET["instructions"], op
    assert turn.allows("set_timer", device=True)
    assert turn.allows("timer")              # the in-chat timer card (SPEC §33)
    # the shopping list is Mealie's: no task tools, no mail, no server actions
    for other in ("task_add", "task_list", "mail_send", "azione_server", "home_control"):
        assert not turn.allows(other)


def test_chef_openapi_document_is_read_by_eri():
    sys.path.insert(0, str(CHEF / "server"))
    from chef_agent.app import lean_openapi
    ops = openapi.operations(lean_openapi())
    assert len(ops) == 29   # + leggi_ricetta_video
    for op in ops:
        name = op["name"]
        assert len(registry.exposed_name("chef", name, "openapi")) <= 64
        # GET = read (runs at once), POST = write (approval unless trusted)
        assert op["annotations"]["readOnlyHint"] == (name not in WRITES | CALC), name
        t = registry.clean_tool(op)
        # the knowledge tools reach people without Mealie; the others never
        assert (t.get("connector") == "optional") == (name in NO_MEALIE), name
        raw = op["inputSchema"].get("properties", {})
        props = t["input_schema"]["properties"]
        assert set(props) == set(raw), name
        for k, sub in raw.items():      # nothing dropped by the size cap
            if sub.get("description"):
                assert props[k].get("description"), (name, k)
        assert t["description"] and len(t["description"]) <= 500, name
