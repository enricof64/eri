# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""SPEC 926.4: the participations write tool (a card after a server-side prepare), the executor, the direct routes and the read allow-list.
The finance service is mocked; ids, names and figures are invented."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from conftest import bearer
from test_finance_writes import cards, world  # noqa: F401

from assist import llm, tools
from assist.finance import entity_tools as fet, view as finance_view, writes as finance_writes
from assist.auth import Principal
from assist.tools import ToolContext

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
SVC = Principal(user_id="all", scopes=("all",), token_name="internal-services", declared_scope="all", unrestricted=True)
NATIVE = "finance/app/view/v1/native/assets"
A = bearer("sbmcp_alice")
SHARE = {"entity": "ent_one", "holder": "external", "label": "PLANTED LABEL", "percent": "33"}


def ctx(p=ALICE):
    sess = SimpleNamespace(id="s1", ephemeral=False, client="chat", token_name=p.token_name, attachments=[], attachments_at=time.time())
    return ToolContext(principal=p, session=sess, turn_id="t1", channel={})


def run(args, p=ALICE):
    return asyncio.run(fet.FINANCE_ENTITY_WRITE.handler(ctx(p), args))


@pytest.fixture
def svc(world, fake):
    seen, _ = world
    state = {"status": 200, "detail": "nothing to do here"}

    def prepare(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": state["detail"]})
        return httpx.Response(200, json={"operation": b["operation"], "args": b["args"], "rev": "r9", "preview": "Set one row of the register 33.",
                                         "card": "Change a row of an entity's register."})

    def write(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        return httpx.Response(200, json={"ok": True, "message": "Register updated."})
    fake.routes[f"POST {NATIVE}/prepare"] = prepare
    fake.routes[f"POST {NATIVE}/write"] = write
    return seen, state


def test_the_tool_exists_only_while_the_flag_is_on_and_is_declared_like_the_asset_one(world, monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "cloud-big")
    from assist import approval_batch, undo_log
    assert "finance_entity_write" not in tools.REGISTRY                    # flag off in the test process: the tool list is what it was
    assert not fet.enabled()
    t = fet.FINANCE_ENTITY_WRITE
    assert t.idempotency == "natural" and t.source == "finance" and not t.owner_only
    assert llm.sensitive_tool("finance_entity_write") and llm.tool_blocked_for_model("finance_entity_write", "cloud-big")
    assert undo_log.REVERSIBILITY["finance_entity_write"].cls == undo_log.NONE and "finance_write" in approval_batch.NO_BATCH_KINDS
    assert set(finance_writes.ENTITY_AGENT_OPS) <= set(finance_writes.ENTITY_OPS) and "entity_delete" not in finance_writes.ENTITY_AGENT_OPS
    assert t.parameters["properties"]["op"]["enum"] == list(finance_writes.ENTITY_AGENT_OPS)
    assert set(finance_writes.ENTITY_OPS) <= set(finance_writes.ASSET_OPS) and "entity_create" not in finance_writes.ASSET_AGENT_OPS     # the asset tool is untouched
    fet.register_all()
    try:
        assert tools.REGISTRY["finance_entity_write"] is t
    finally:
        tools.REGISTRY.pop("finance_entity_write", None)


def test_refused_for_spaces_unrestricted_and_when_writes_are_off(svc, monkeypatch):
    sec = Principal(user_id="secretary", scopes=("alice",), token_name="channel:wa", declared_scope="alice")
    for p in (SVC, sec):
        assert "own session" in run({"op": "shareholder_set", "args": SHARE}, p=p)
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert "not enabled" in run({"op": "shareholder_set", "args": SHARE}) and not cards


def test_validation_and_an_off_service_ask_nothing_and_say_nothing_of_the_figures(svc):
    seen, state = svc
    assert "op is one of" in run({"op": "entity_delete", "args": {}}) and not cards
    assert "args is an object" in run({"op": "shareholder_set", "args": "x"}) and not cards
    state["status"], state["detail"] = 404, "finance.entity_disabled"
    assert "not available" in run({"op": "shareholder_set", "args": SHARE}) and not cards
    state["detail"] = "finance.entity_not_found"
    assert "no such entity" in run({"op": "shareholder_set", "args": SHARE}) and not cards
    state["status"], state["detail"] = 422, "finance.entity_register_invalid"
    out = run({"op": "shareholder_set", "args": SHARE})
    assert "Not done" in out and "33" not in out and "PLANTED" not in out and not cards
    state["status"], state["detail"] = 403, "finance.entity_forbidden"
    assert "not theirs" in run({"op": "shareholder_set", "args": SHARE}) and not cards


def test_a_card_freezes_the_arguments_and_the_revision_and_executes_only_on_approval(svc):
    seen, _ = svc
    out = run({"op": "shareholder_set", "args": SHARE})
    assert "needs the person's approval" in out and "NOTHING has been done" in out and "PLANTED" not in out and "33" not in out
    assert [s["path"] for s in seen] == ["/app/view/v1/native/assets/prepare"]                    # only the prepare: nothing written yet
    c = cards[0]
    assert c["kind"] == "finance_write" and c["verb"] == "shareholder_set"
    pl = json.loads(c["payload"])
    assert pl["args"] == {**SHARE, "rev": "r9"} and pl["owner"] == "alice"
    assert "PLANTED" not in c["body"] + c["title"] and not any(ch.isdigit() for ch in c["body"])        # the card body travels in the push: no label, no figure
    ok, title, text = asyncio.run(finance_writes.execute_approved({**c, "owner": "alice", "id": "ap0"}))
    assert ok and "Register updated" in text
    last = seen[-1]
    assert last["path"] == "/app/view/v1/native/assets/write" and last["body"] == {"operation": "shareholder_set", "args": pl["args"], "via": "card"}


def test_a_card_of_another_owner_is_refused(svc):
    run({"op": "shareholder_set", "args": SHARE})
    ok, title, text = asyncio.run(finance_writes.execute_approved({**cards[-1], "owner": "bob", "id": "ap0"}))
    assert not ok and "does not belong" in text


def test_screens_direct_routes_forward_the_entity_operations(svc, client):
    seen, _ = svc
    r = client.post("/v1/finance/view/assets/prepare", headers=A, json={"operation": "entity_invite", "args": {"entity": "x", "person": "bob"}})
    assert r.status_code == 200 and seen[-1]["body"]["via"] == "screen"
    r = client.post("/v1/finance/view/assets/write", headers=A, json={"operation": "entity_accept", "args": {"entity": "x"}})
    assert r.status_code == 200 and seen[-1]["path"].endswith("/native/assets/write")


def test_the_screens_read_the_entity_paths_and_nothing_else():
    for p in ("entities", "entities/ent_1", "entities/ent_1/register", "entities/ent_1/accounts", "assets/ast_1/stake", "assets/ast_1/shareholder-loans"):
        assert finance_view.PATH_RX.match(p), p
    for p in ("entities/ent_1/write", "entities/a/b/c", "entities/ent_1/register/x", "assets/ast_1/stake/x", "native/entities"):
        assert not finance_view.PATH_RX.match(p), p


def test_stable_codes_reach_the_screens(svc, client, fake):
    for status, detail, code in ((404, "finance.entity_not_found", "finance.entity_not_found"), (404, "finance.entity_disabled", "finance.entity_disabled"),
                                 (422, "finance.entity_register_invalid", "finance.entity_register_invalid"), (422, "finance.stake_invalid", "finance.stake_invalid"),
                                 (403, "finance.entity_forbidden", "finance.entity_forbidden")):
        fake.routes[f"POST {NATIVE}/prepare"] = lambda r, s=status, d=detail: httpx.Response(s, json={"detail": d})
        r = client.post("/v1/finance/view/assets/prepare", headers=A, json={"operation": "shareholder_set", "args": SHARE})
        assert r.status_code == status and r.json()["error"]["code"] == code, (detail, r.status_code, r.text[:200])
        assert "PLANTED" not in r.text and "33" not in r.text
