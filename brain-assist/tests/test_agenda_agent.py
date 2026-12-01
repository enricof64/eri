# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Agenda (SPEC §35): the preset agent, checked with brain-assist's own
agent validation, and the tools its instructions send the model to."""
import json
import re
from pathlib import Path

from conftest import bearer

from assist.agents import service as agents
from assist.tools import CANONICAL, REGISTRY

PRESET = json.loads((Path(__file__).resolve().parents[1] / "presets" / "eri-agenda.json")
                    .read_text(encoding="utf-8"))
PHONE = {"calendar_events", "calendar_create"}


def test_preset_shape():
    assert PRESET["name"] == "ERI Agenda" and PRESET["emoji"] == "📅"
    assert re.fullmatch(r"#[0-9a-f]{6}", PRESET["color"])
    assert 6 <= len(PRESET["starters"]) <= 8
    assert len(PRESET["instructions"]) < agents.INSTR_CHARS
    assert PRESET["visibility"] == "everyone"      # each person, their own data


def test_preset_is_a_valid_agent(client, fake):
    fake.add_token("sbmcp_cleo", "cleo", ["cleo"], name="app-cleo")
    agents.store()._rows("DELETE FROM agents")
    # a person WITHOUT mail or Mealie can create it too: those tools are patterns
    r = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_cleo"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["tools"] == PRESET["tools"] and a["instructions"] == PRESET["instructions"]
    assert a["starters"] == PRESET["starters"] and a["visibility"] == "everyone"
    turn = agents.AgentTurn(a["id"], a["name"], tools=a["tools"])
    for t in ("agenda_brief", "calendar_list", "calendar_free", "calendar_add", "calendar_move",
              "task_list", "task_add", "task_update", "ask_user", "mail_search", "mail_read",
              "mail_triage", "oapi__chef__menu", "oapi__chef__lista_spesa"):
        assert turn.allows(t), t
    assert turn.allows("calendar_events", device=True) and turn.allows("calendar_create", device=True)
    # no sending mail, no Mealie writes, no house or server actions, no other phone actions
    for t in ("mail_send", "oapi__chef__svuota_spesa", "oapi__chef__pianifica_pasto", "home_control",
              "azione_server", "camera_look", "location"):
        assert not turn.allows(t), t
    assert not turn.allows("send_sms", device=True) and not turn.allows("call", device=True)


def test_instructions_name_only_real_tools():
    instr = PRESET["instructions"]
    for t in ("agenda_brief", "calendar_free", "calendar_add", "calendar_move", "task_update",
              "calendar_events", "ask_user", "journal_note", "mail_search", "contact_info"):
        assert t in instr, t
    for t in ("agenda_brief", "calendar_free", "calendar_add", "calendar_move", "task_update"):
        assert t in REGISTRY and t in CANONICAL, t
    named = set(re.findall(r"\b([a-z]+_[a-z_]+)\b", instr))
    unknown = {n for n in named if n not in REGISTRY and n not in PHONE
               and not n.startswith("mail_") and n not in ("lista_spesa", "confirm_id", "due_date")}
    assert not unknown, unknown
