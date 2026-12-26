# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""SPEC 943.10-943.11: the three plan write tools (cards after a server-side prepare), the executor, the screens' direct routes and
the registries. The finance service is mocked; ids and figures are invented."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from conftest import bearer
from test_finance_writes import cards, world  # noqa: F401

from assist import llm, tools
from assist.finance import plan_tools as fpt, view as finance_view, writes as finance_writes
from assist.auth import Principal
from assist.tools import ToolContext

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
SVC = Principal(user_id="all", scopes=("all",), token_name="internal-services", declared_scope="all", unrestricted=True)
NATIVE = "finance/app/view/v1/native/plan"
A = bearer("sbmcp_alice")
NAMES = ("finance_transfer_write", "finance_plan_write", "finance_rule_write")
PAIR = {"out_tx": "aaaaaaaaaaaa", "in_tx": "bbbbbbbbbbbb"}


def ctx(p=ALICE):
    sess = SimpleNamespace(id="s1", ephemeral=False, client="chat", token_name=p.token_name, attachments=[], attachments_at=time.time())
    return ToolContext(principal=p, session=sess, turn_id="t1", channel={})


def run(name, args, p=ALICE):
    return asyncio.run(tools.REGISTRY[name].handler(ctx(p), args))


@pytest.fixture
def svc(world, fake):
    seen, _ = world
    state = {"status": 200}

    def prepare(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": "nothing to do here"})
        return httpx.Response(200, json={"operation": b["operation"], "args": b["args"], "rev": "r1", "preview": "Link 50.00 and 50.00."})

    def write(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b, "proof": r.headers.get("x-finance-card-proof")})
        return httpx.Response(200, json={"ok": True, "message": "The two movements are linked."})
    fake.routes[f"POST {NATIVE}/prepare"] = prepare
    fake.routes[f"POST {NATIVE}/write"] = write
    return seen, state


def test_tools_are_declared_local_only_and_never_batched(world, monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "cloud-big")
    from assist import approval_batch, undo_log
    for n in NAMES:
        t = tools.REGISTRY[n]
        assert t.idempotency == "natural" and t.source == "finance" and not t.owner_only
        assert llm.sensitive_tool(n) and llm.tool_blocked_for_model(n, "cloud-big")
        assert undo_log.REVERSIBILITY[n].cls == undo_log.NONE
    assert "finance_write" in approval_batch.NO_BATCH_KINDS
    assert set(finance_writes.PLAN_OPS) == set(finance_writes.TRANSFER_OPS + finance_writes.PLAN_WRITE_OPS + finance_writes.RULE_OPS)


def test_refused_for_spaces_unrestricted_and_when_writes_are_off(svc, monkeypatch):
    sec = Principal(user_id="secretary", scopes=("alice",), token_name="channel:wa", declared_scope="alice")
    for p in (SVC, sec):
        assert "own session" in run("finance_transfer_write", {"op": "transfer_link", "args": PAIR}, p=p)
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert "not enabled" in run("finance_transfer_write", {"op": "transfer_link", "args": PAIR}) and not cards


def test_validation_and_a_plan_that_is_off_ask_nothing(svc):
    seen, state = svc
    assert "op is one of" in run("finance_transfer_write", {"op": "limit_set", "args": {}}) and not cards
    assert "args is an object" in run("finance_plan_write", {"op": "limit_set", "args": "x"}) and not cards
    state["status"] = 404
    assert "not available" in run("finance_transfer_write", {"op": "transfer_link", "args": PAIR}) and not cards
    state["status"] = 422
    assert "Not done" in run("finance_transfer_write", {"op": "transfer_link", "args": PAIR}) and not cards


def test_a_card_freezes_the_arguments_and_the_revision_and_executes_only_on_approval(svc, monkeypatch):
    monkeypatch.setenv("FINANCE_CARD_SECRET", "test-card-secret")
    seen, _ = svc
    out = run("finance_transfer_write", {"op": "transfer_link", "args": PAIR})
    assert "needs the person's approval" in out and "NOTHING has been done" in out and "50.00" not in out
    assert [s["path"] for s in seen] == ["/app/view/v1/native/plan/prepare"]                     # only the prepare: nothing written yet
    assert seen[0]["body"]["via"] == "card" and seen[0]["user"] == "alice"
    c = cards[0]
    assert c["kind"] == "finance_write" and c["verb"] == "transfer_link" and "aaaaaaaaaaaa" not in c["title"]
    pl = json.loads(c["payload"])
    assert pl["args"] == {**PAIR, "rev": "r1"} and pl["owner"] == "alice" and "50.00" in c["body"]
    ok, title, text = asyncio.run(finance_writes.execute_approved({**c, "owner": "alice", "id": "ap0"}))
    assert ok and "linked" in text
    last = seen[-1]
    assert last["path"] == "/app/view/v1/native/plan/write" and last["body"] == {"operation": "transfer_link", "args": pl["args"], "via": "card"}
    # the approved card carries its proof (HMAC over person, operation and frozen args; recipe of the service's plan/cardproof.py)
    import hashlib, hmac
    ts, _, mac = last["proof"].partition(".")
    msg = f"v1\nalice\ntransfer_link\n{ts}\n" + json.dumps(pl["args"], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert hmac.compare_digest(mac, hmac.new(b"test-card-secret", msg.encode(), hashlib.sha256).hexdigest())


def test_a_card_of_another_owner_is_refused(svc):
    run("finance_plan_write", {"op": "limit_set", "args": {"name": "Food", "target": "400", "category_ids": ["food"]}})
    c = cards[-1]
    ok, title, text = asyncio.run(finance_writes.execute_approved({**c, "owner": "bob", "id": "ap0"}))
    assert not ok and "does not belong" in text


def test_screens_direct_routes_forward_as_the_person(svc, client):
    seen, _ = svc
    r = client.post("/v1/finance/view/plan/prepare", headers=A, json={"operation": "transfer_link", "args": PAIR})
    assert r.status_code == 200 and r.json()["rev"] == "r1"
    assert seen[-1]["body"]["via"] == "screen"
    assert client.post("/v1/finance/view/plan/prepare", headers=A, json={"operation": "nope", "args": {}}).status_code == 422
    r = client.post("/v1/finance/view/plan/write", headers=A, json={"operation": "transfer_link", "args": {**PAIR, "rev": "r1"}})
    assert r.status_code == 200 and seen[-1]["body"]["via"] == "screen"


def test_the_screens_read_the_plan_paths_and_nothing_else():
    for p in ("transfers", "envelopes", "daily-spend", "waterfall", "daily-spend/day", "affordability", "rules", "subscriptions", "native/plan/setting"):
        assert finance_view.PATH_RX.match(p), p
    assert not finance_view.PATH_RX.match("native/plan/write")


def test_screens_may_edit_the_cashflow_layer_but_the_card_and_agent_lists_do_not_grow(svc, client):
    seen, _ = svc
    assert set(finance_writes.CASHFLOW_OPS).isdisjoint(set(finance_writes.PLAN_OPS))
    r = client.post("/v1/finance/view/plan/prepare", headers=A, json={"operation": "role_set", "args": {"account": "a1", "roles": ["spending"]}})
    assert r.status_code == 200 and seen[-1]["body"]["operation"] == "role_set" and seen[-1]["body"]["via"] == "screen"
    r = client.post("/v1/finance/view/plan/write", headers=A, json={"operation": "occurrence_set", "args": {"sid": "x" * 12, "due": "2027-01-31", "action": "skip", "rev": "r1"}})
    assert r.status_code == 200 and seen[-1]["body"]["via"] == "screen"
    assert client.post("/v1/finance/view/plan/write", headers=A, json={"operation": "role_wipe", "args": {}}).status_code == 422
