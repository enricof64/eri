# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""CF12: the cash-flow write tool (a card after a server-side prepare), its flag, its executor and the screens-only ops. The finance service is
mocked; ids and figures are invented."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from test_finance_writes import cards, world  # noqa: F401

from assist import llm, tools
from assist.finance import cashflow_tools as fct, writes as finance_writes
from assist.auth import Principal
from assist.tools import ToolContext

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
SVC = Principal(user_id="all", scopes=("all",), token_name="internal-services", declared_scope="all", unrestricted=True)
NATIVE = "finance/app/view/v1/native/plan"
RESERVE = {"sid": "aaaaaaaaaaaa", "action": "set"}


def ctx(p=ALICE):
    sess = SimpleNamespace(id="s1", ephemeral=False, client="chat", token_name=p.token_name, attachments=[], attachments_at=time.time())
    return ToolContext(principal=p, session=sess, turn_id="t1", channel={})


def run(args, p=ALICE):
    return asyncio.run(fct.FINANCE_CASHFLOW_WRITE.handler(ctx(p), args))


@pytest.fixture
def svc(world, fake):
    seen, _ = world
    state = {"status": 200, "rev": "r7"}

    def prepare(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": "nothing to do here"})
        return httpx.Response(200, json={"operation": b["operation"], "args": b["args"], "rev": state["rev"], "preview": "Set money aside for it. Nothing is moved."})

    def write(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b, "proof": r.headers.get("x-finance-card-proof")})
        return httpx.Response(200, json={"ok": True, "message": "The reserve is on."})
    fake.routes[f"POST {NATIVE}/prepare"] = prepare
    fake.routes[f"POST {NATIVE}/write"] = write
    return seen, state


def test_the_tool_exists_only_while_the_flag_is_on_and_is_declared_like_the_plan_ones(world, monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "cloud-big")
    from assist import approval_batch, undo_log
    assert "finance_cashflow_write" not in tools.REGISTRY and not finance_writes.cashflow_agent_enabled()     # flag off: the tool list is what it was
    t = fct.FINANCE_CASHFLOW_WRITE
    assert t.idempotency == "natural" and t.source == "finance" and not t.owner_only
    assert llm.sensitive_tool("finance_cashflow_write") and llm.tool_blocked_for_model("finance_cashflow_write", "cloud-big")
    assert undo_log.REVERSIBILITY["finance_cashflow_write"].cls == undo_log.NONE and "finance_write" in approval_batch.NO_BATCH_KINDS
    assert t.parameters["properties"]["op"]["enum"] == list(finance_writes.CASHFLOW_AGENT_OPS)
    fct.register_all()
    try:
        assert tools.REGISTRY["finance_cashflow_write"] is t
    finally:
        tools.REGISTRY.pop("finance_cashflow_write", None)


def test_the_agent_subset_is_inside_the_screens_and_leaves_out_roles_pairs_income_and_debts():
    assert set(finance_writes.CASHFLOW_AGENT_OPS) - {"alert_snooze"} <= set(finance_writes.CASHFLOW_OPS)
    for op in ("role_set", "role_clear", "pair_confirm", "pair_clear", "income_confirm", "income_clear", "debt_terms_set", "plan_setting_set"):
        assert op not in finance_writes.CASHFLOW_AGENT_OPS
    assert not set(finance_writes.CASHFLOW_AGENT_OPS) & set(finance_writes.PLAN_OPS)            # the plan tools are untouched


def test_refused_for_spaces_unrestricted_and_when_writes_are_off(svc, monkeypatch):
    sec = Principal(user_id="secretary", scopes=("alice",), token_name="channel:wa", declared_scope="alice")
    for p in (SVC, sec):
        assert "own session" in run({"op": "reserve_set", "args": RESERVE}, p=p)
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert "not enabled" in run({"op": "reserve_set", "args": RESERVE}) and not cards


def test_a_screens_only_op_or_a_bad_shape_asks_nothing(svc):
    seen, _ = svc
    for op in ("role_set", "debt_terms_set", "plan_setting_set", "wipe"):
        assert "op is one of" in run({"op": op, "args": {}}) and not cards
    assert "args is an object" in run({"op": "reserve_set", "args": "x"}) and not cards
    assert not seen


def test_an_off_service_and_a_missing_revision_ask_nothing(svc):
    _, state = svc
    state["status"] = 404
    assert "not available" in run({"op": "reserve_set", "args": RESERVE}) and not cards
    state["status"], state["rev"] = 200, ""
    assert "no revision" in run({"op": "reserve_set", "args": RESERVE}) and not cards


def test_a_card_freezes_the_arguments_and_the_revision_and_executes_only_on_approval(svc, monkeypatch):
    seen, _ = svc
    out = run({"op": "earmark_set", "args": {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 25000}})
    assert "needs the person's approval" in out and "NOTHING has been done" in out and "25000" not in out
    assert [s["path"] for s in seen] == ["/app/view/v1/native/plan/prepare"] and seen[0]["body"]["via"] == "card"      # only the prepare: nothing written
    c = cards[0]
    assert c["kind"] == "finance_write" and c["verb"] == "earmark_set"
    pl = json.loads(c["payload"])
    assert pl["args"] == {"sid": "aaaaaaaaaaaa", "account": "sav", "amount_cents": 25000, "rev": "r7"} and pl["owner"] == "alice"
    row = {**c, "owner": "alice", "id": "ap0"}
    ok, _, text = asyncio.run(finance_writes.execute_approved(row))                            # flag off in this process: the executor refuses
    assert not ok and "not enabled" in text and seen[-1]["path"].endswith("/prepare")
    monkeypatch.setenv("FINANCE_CASHFLOW_AGENT_ENABLED", "1")
    monkeypatch.setenv("FINANCE_CARD_SECRET", "test-card-secret")
    ok, _, text = asyncio.run(finance_writes.execute_approved(row))
    assert ok and "reserve is on" in text
    last = seen[-1]
    assert last["path"] == "/app/view/v1/native/plan/write" and last["body"] == {"operation": "earmark_set", "args": pl["args"], "via": "card"} and last["proof"]


def test_a_card_of_another_owner_is_refused(svc, monkeypatch):
    monkeypatch.setenv("FINANCE_CASHFLOW_AGENT_ENABLED", "1")
    run({"op": "reserve_set", "args": RESERVE})
    ok, _, text = asyncio.run(finance_writes.execute_approved({**cards[-1], "owner": "bob", "id": "ap0"}))
    assert not ok and "does not belong" in text
