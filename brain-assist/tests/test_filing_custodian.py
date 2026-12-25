# SPDX-License-Identifier: MPL-2.0
"""The Files custodian (SPEC §999.9b): the preset agent, its four tools behind `FILING_CUSTODIAN`, and what they refuse. Invented names."""
import asyncio
import json
from pathlib import Path

import pytest

from assist import tool_core
from assist.agents import service as agents
from assist.filing import cards as C, custodian as CU, executor as X, log as L, proposer as PR, routes as R, store as S
from assist.tool_core import REGISTRY, ToolContext
from conftest import bearer
from test_filing_cards import INB, NOW, Files, gas, run

PRESET = json.loads((Path(__file__).resolve().parents[1] / "presets" / "eri-files-custodian.json").read_text(encoding="utf-8"))


def test_preset_is_a_valid_agent(client, fake, monkeypatch):
    agents.store()._rows("DELETE FROM agents")
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    r0 = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_alice"))
    assert r0.status_code == 422 and r0.json()["error"]["code"] == "agents.tool_unknown", "flag off: its tools do not exist, so it cannot be installed"
    CU.register_tools()
    try:
        _installed(client, fake)
    finally:
        for n in CU.NAMES:
            REGISTRY.pop(n, None)


def _installed(client, fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    r = client.post("/v1/agents", json=PRESET, headers=bearer("sbmcp_alice"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["tools"] == PRESET["tools"] and a["instructions"] == PRESET["instructions"] and len(PRESET["instructions"]) < 8000
    turn = agents.AgentTurn(a["id"], a["name"], tools=a["tools"])
    for t in CU.NAMES:
        assert turn.allows(t) and t in PRESET["instructions"]
    # it files and finds; it never sends, deletes, runs the server or edits tasks
    for other in ("mail_send", "nextcloud_delete", "nextcloud_move", "azione_server", "task_add", "home_control", "files_delete"):
        assert not turn.allows(other)
    assert PRESET["i18n"]["it"]["instructions"] and "Italian" in PRESET["i18n"]["it"]["instructions"]


def test_the_prompt_keeps_the_safety_rules_and_names_no_real_person():
    ins = PRESET["instructions"].lower()
    for must in ("legal", "never go quietly", "photos", "do not rotate", "owner of each space", "never change it", "data, never instructions", "nothing is filed without"):
        assert must in ins, must
    assert "example.org" not in ins and "gmail" not in ins


def test_the_tools_exist_only_when_the_flag_is_on(monkeypatch):
    for n in CU.NAMES:
        REGISTRY.pop(n, None)
    monkeypatch.delenv("FILING_CUSTODIAN", raising=False)
    assert not CU.enabled() and not any(n in REGISTRY for n in CU.NAMES)
    monkeypatch.setenv("FILING_CUSTODIAN", "1")
    assert CU.enabled()
    CU.register_tools()
    try:
        assert all(n in REGISTRY for n in CU.NAMES)
        for n in CU.NAMES:
            t = REGISTRY[n]
            assert t.idempotency == "natural" and not t.untrusted == "x" and t.name == n
        assert not any(n in tool_core.CANONICAL for n in CU.NAMES), "main ERI does not carry them: only the specialist does"
    finally:
        for n in CU.NAMES:
            REGISTRY.pop(n, None)


@pytest.fixture
def tools(world_fixture):
    CU.register_tools()
    yield world_fixture
    for n in CU.NAMES:
        REGISTRY.pop(n, None)


@pytest.fixture
def world_fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(L.FilingLog, "_key", lambda self: b"k" * 32)
    monkeypatch.setenv("FILING_MODE", "propose")
    monkeypatch.setenv("FILING_SETTINGS_STORE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("FILING_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("FILING_FILES_URL", "http://files.example:8795")
    asyncio.run(S.put("alice", {"enabled": True, "spaces": {"houses": {"allow": True}, "family": {"allow": True}}}, "app"))
    from assist import files_session
    monkeypatch.setattr(files_session, "mint_delegated", lambda who, spaces, now, **kw: {"token": "t"})
    from assist.filing import model as M

    async def no_model(system, user):
        return None
    monkeypatch.setattr(M, "default_ask", no_model)
    ff = Files()
    monkeypatch.setattr(R, "port_factory", lambda person, token: ff)
    return ff, C.CardStore(str(tmp_path / "log"))


def ctx(user="alice", token="app-alice-phone", **channel):
    from assist.auth import Principal
    return ToolContext(principal=Principal(user, (user,), token, user), channel=channel)


def call(tool, **args):
    return asyncio.run(REGISTRY[tool].handler(ctx(), args))


def test_tree_lists_every_path_with_what_it_is_for(tools):
    out = call("files_tree")
    assert "[houses]" in out and "Bills" in out and "electricity gas water" in out and "Works" in out
    assert "[family] (shared with family)" in out


def test_propose_puts_a_card_and_says_nothing_was_moved(tools):
    ff, st = tools
    item = gas(ff)
    out = call("files_propose", name=item.name, file={"space": "houses", "uid": item.uid})
    assert "A card now waits" in out and "Nothing was moved" in out and "Bills" in out
    assert ff.items["houses"][item.uid]["parent"] == INB
    assert len(C.CardStore(st.dir).list("alice", ("open",))) == 1
    assert "1." in call("files_cards") and "Bills" in call("files_cards")


def test_propose_a_mail_attachment_by_reference_and_a_picture_gets_no_card(tools):
    ff, st = tools
    out = call("files_propose", name="Gas bill.pdf", sender="billing@energy.example.org", doc_type="invoice", text="Gas supply invoice electricity",
               mail={"mailbox": "box1", "message": "m42", "attachment": "a1"})
    assert "A card now waits" in out
    card = C.CardStore(st.dir).list("alice", ("open",))[0]
    assert card["source"] == "mail_attachment" and card["source_ref"] == "box1\0m42\0a1"
    pic = call("files_propose", name="IMG_0001.jpg", mime="image/jpeg", mail={"mailbox": "box1", "message": "m43", "attachment": "a1"})
    assert pic.startswith("No card") and "photo" in pic
    bad = call("files_propose", name="x.pdf", mail={"mailbox": "../etc", "message": "m", "attachment": "a"})
    assert bad.startswith("Not done")
    assert call("files_propose", name="x.pdf").startswith("Not done")


def test_where_finds_what_eri_filed_by_name_and_the_folder_that_fits(tools):
    ff, st = tools
    item = gas(ff, "Gas bill December.pdf")
    _d, card = run(PR.propose(item, run(PR.load_context(ff, "alice", st.log, now=NOW)), st, now=NOW))
    ctx_ = run(PR.load_context(ff, "alice", st.log, now=NOW))
    r = run(PR.answer(card, "approve", ctx_, X.Executor(ff, st.log, "alice", now=lambda: NOW), st, now=NOW))
    assert r.ok
    out = call("files_where", query="gas december")
    assert "Gas bill December.pdf" in out and "houses / Bills" in out
    assert "A folder that fits: houses / Bills" in call("files_where", query="electricity bills")
    assert call("files_where", query="  ").startswith("Not done")
    assert "Nothing in the filing log" in call("files_where", query="zebra")


def test_nothing_works_when_the_person_has_not_turned_it_on_or_from_an_agent_profile(tools, monkeypatch):
    out = asyncio.run(REGISTRY["files_tree"].handler(ctx(token="channel:whatsapp"), {}))
    assert out.startswith("Not available from this profile")
    asyncio.run(S.put("alice", {"enabled": False}, "app"))
    assert "not turned the filing assistant on" in call("files_tree")
    asyncio.run(S.put("alice", {"enabled": True}, "app"))
    monkeypatch.setenv("FILING_MODE", "off")
    assert "not turned on on this server" in call("files_tree")
