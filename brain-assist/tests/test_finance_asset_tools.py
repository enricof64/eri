# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""SPEC 922.8: the assets write tool (a card after a server-side prepare), the executor, the screens' direct routes and the read allow-list.
The finance service is mocked; ids and figures are invented."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from conftest import bearer
from test_finance_writes import cards, world  # noqa: F401

from assist import llm, tools
from assist.finance import asset_tools as fat, view as finance_view, writes as finance_writes
from assist.auth import Principal
from assist.tools import ToolContext

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
SVC = Principal(user_id="all", scopes=("all",), token_name="internal-services", declared_scope="all", unrestricted=True)
NATIVE = "finance/app/view/v1/native/assets"
A = bearer("sbmcp_alice")
VALUE = {"asset": "ast_one", "amount": "250000", "date": "2026-10-01"}


def ctx(p=ALICE):
    sess = SimpleNamespace(id="s1", ephemeral=False, client="chat", token_name=p.token_name, attachments=[], attachments_at=time.time())
    return ToolContext(principal=p, session=sess, turn_id="t1", channel={})


def run(args, p=ALICE):
    return asyncio.run(tools.REGISTRY["finance_asset_write"].handler(ctx(p), args))


@pytest.fixture
def svc(world, fake):
    seen, _ = world
    state = {"status": 200}

    def prepare(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": "finance.asset_not_found" if state["status"] == 404 and state.get("nf") else "nothing to do here"})
        return httpx.Response(200, json={"operation": b["operation"], "args": b["args"], "rev": "r9", "preview": "Record a value of 250000.0 EUR for a real estate.",
                                         "card": "Record a new value for one of your assets."})

    def write(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        return httpx.Response(200, json={"ok": True, "message": "Value recorded."})
    fake.routes[f"POST {NATIVE}/prepare"] = prepare
    fake.routes[f"POST {NATIVE}/write"] = write
    return seen, state


def test_the_tool_is_declared_like_the_other_finance_writes(world, monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "cloud-big")
    from assist import approval_batch, undo_log
    t = tools.REGISTRY["finance_asset_write"]
    assert t.idempotency == "natural" and t.source == "finance" and not t.owner_only
    assert llm.sensitive_tool("finance_asset_write") and llm.tool_blocked_for_model("finance_asset_write", "cloud-big")
    assert undo_log.REVERSIBILITY["finance_asset_write"].cls == undo_log.NONE and "finance_write" in approval_batch.NO_BATCH_KINDS
    assert set(finance_writes.ASSET_AGENT_OPS) <= set(finance_writes.ASSET_OPS) and "asset_delete" not in finance_writes.ASSET_AGENT_OPS
    assert t.parameters["properties"]["op"]["enum"] == list(finance_writes.ASSET_AGENT_OPS)


def test_refused_for_spaces_unrestricted_and_when_writes_are_off(svc, monkeypatch):
    sec = Principal(user_id="secretary", scopes=("alice",), token_name="channel:wa", declared_scope="alice")
    for p in (SVC, sec):
        assert "own session" in run({"op": "asset_set_value", "args": VALUE}, p=p)
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert "not enabled" in run({"op": "asset_set_value", "args": VALUE}) and not cards


def test_validation_and_an_off_service_ask_nothing(svc):
    seen, state = svc
    assert "op is one of" in run({"op": "asset_delete", "args": {}}) and not cards
    assert "args is an object" in run({"op": "asset_set_value", "args": "x"}) and not cards
    state["status"] = 404
    assert "not available" in run({"op": "asset_set_value", "args": VALUE}) and not cards
    state["status"] = 422
    assert "Not done" in run({"op": "asset_set_value", "args": VALUE}) and not cards


def test_a_card_freezes_the_arguments_and_the_revision_and_executes_only_on_approval(svc):
    seen, _ = svc
    out = run({"op": "asset_set_value", "args": VALUE})
    assert "needs the person's approval" in out and "NOTHING has been done" in out and "250000" not in out
    assert [s["path"] for s in seen] == ["/app/view/v1/native/assets/prepare"]                    # only the prepare: nothing written yet
    assert seen[0]["body"]["via"] == "card" and seen[0]["user"] == "alice"
    c = cards[0]
    assert c["kind"] == "finance_write" and c["verb"] == "asset_set_value" and "ast_one" not in c["title"]
    pl = json.loads(c["payload"])
    assert pl["args"] == {**VALUE, "rev": "r9"} and pl["owner"] == "alice" and "250000" not in c["body"] and not any(ch.isdigit() for ch in c["body"])        # the card body travels in the push: no figure
    ok, title, text = asyncio.run(finance_writes.execute_approved({**c, "owner": "alice", "id": "ap0"}))
    assert ok and "recorded" in text
    last = seen[-1]
    assert last["path"] == "/app/view/v1/native/assets/write" and last["body"] == {"operation": "asset_set_value", "args": pl["args"], "via": "card"}


def test_a_card_of_another_owner_is_refused(svc):
    run({"op": "asset_set_value", "args": VALUE})
    ok, title, text = asyncio.run(finance_writes.execute_approved({**cards[-1], "owner": "bob", "id": "ap0"}))
    assert not ok and "does not belong" in text


def test_screens_direct_routes_forward_as_the_person(svc, client):
    seen, _ = svc
    r = client.post("/v1/finance/view/assets/prepare", headers=A, json={"operation": "asset_update", "args": {"asset": "x"}})
    assert r.status_code == 200 and r.json()["rev"] == "r9" and seen[-1]["body"]["via"] == "screen"
    assert client.post("/v1/finance/view/assets/prepare", headers=A, json={"operation": "nope", "args": {}}).status_code == 422
    r = client.post("/v1/finance/view/assets/write", headers=A, json={"operation": "asset_delete", "args": {"asset": "x", "rev": "r9"}})
    assert r.status_code == 200 and seen[-1]["body"]["via"] == "screen" and seen[-1]["path"].endswith("/native/assets/write")


def test_the_screens_read_the_assets_paths_and_nothing_else():
    for p in ("assets", "liabilities", "assets/ast_1", "assets/reconciliation", "assets/providers", "assets/resolve", "assets/ast_1/valuations",
              "assets/ast_1/profitability", "assets/ast_1/transactions", "assets/ast_1/documents"):
        assert finance_view.PATH_RX.match(p), p
    for p in ("assets/prepare/x", "assets/ast_1/write", "assets/a/b/c", "native/assets/write", "assets/ast_1/valuations/refresh"):
        assert not finance_view.PATH_RX.match(p), p
    assert {"from", "to", "confirmed", "ids"} <= set(finance_view.QUERY_KEYS)


def test_a_refused_link_has_its_own_stable_code(svc, client, fake):
    fake.routes[f"POST {NATIVE}/prepare"] = lambda r: httpx.Response(422, json={"detail": "finance.asset_link_invalid: the shares of one loan add up to more than 100%"})
    r = client.post("/v1/finance/view/assets/prepare", headers=A, json={"operation": "asset_link_liability", "args": {"asset": "x", "liability": "y"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "finance.asset_link_invalid"
