# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""SPEC 942.8.2 and 942.11: the five approved portfolio writes, the investment-source switch card and the export, on the brain-assist
side. The finance service is mocked; people, instruments and figures are invented."""
import asyncio
import base64
import copy
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from conftest import bearer
from test_finance_writes import cards, world  # noqa: F401  (the fixture: finance service mocked, cards captured)

from assist import llm, tools
from assist.finance import portfolio_switch as fps, portfolio_tools as fpt, writes as finance_writes
from assist.auth import Principal
from assist.tools import ToolContext

A = bearer("sbmcp_alice")
ALICE = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
SVC = Principal(user_id="all", scopes=("all",), token_name="internal-services", declared_scope="all", unrestricted=True)
NATIVE = "finance/app/view/v1/native"
OPS = ("finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map", "finance_cost_basis_set")
STATUS_ON = {"enabled": True, "source": "wrapper", "portfolio": "wrapper", "override": False,
             "can_switch": {"native": {"ok": False, "overridable": True, "reason": "the probation is not over: 12 of 30 clean days"},
                            "wrapper": {"ok": True, "overridable": False, "reason": ""}}}
CREATE = {"account_id": "acc-inv", "day": "2026-12-02", "type": "buy", "instrument": "ins-atlw", "quantity": "2", "unit_price": "130.25"}


def ctx(p=ALICE):
    sess = SimpleNamespace(id="s1", ephemeral=False, client="chat", token_name=p.token_name, attachments=[], attachments_at=time.time())
    return ToolContext(principal=p, session=sess, turn_id="t1", channel={})


def run(name, args, p=ALICE):
    return asyncio.run(tools.REGISTRY[name].handler(ctx(p), args))


def approve(card, owner="alice"):
    return asyncio.run(finance_writes.execute_approved({**card, "owner": owner, "id": "ap0"}))


def rec(seen, answer):
    def h(r):
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "method": r.method, "body": r.content, "query": dict(r.url.params)})
        return answer(r)
    return h


@pytest.fixture
def svc(world, fake):
    seen, _ = world
    state = {"status": copy.deepcopy(STATUS_ON)}
    fake.routes[f"GET {NATIVE}/portfolio/status"] = rec(seen, lambda r: httpx.Response(200, json=state["status"]))
    fake.routes[f"POST {NATIVE}/portfolio/write"] = rec(seen, lambda r: httpx.Response(200, json={"activity_id": "act-1"}))
    fake.routes[f"POST {NATIVE}/portfolio/source"] = rec(seen, lambda r: httpx.Response(200, json={"source": json.loads(r.content)["source"],
                                                                                                    "changed": True, "override": "override_reason" in json.loads(r.content)}))
    fake.routes[f"POST {NATIVE}/portfolio/export"] = rec(seen, lambda r: httpx.Response(200, json={"format": "eri.finance.portfolio.export/v1",
                                                                                                    "zip_base64": base64.b64encode(b"zip").decode(), "files": {}}))
    return seen, state


# ── the tools ────────────────────────────────────────────────────────────────

def test_the_five_tools_exist_declare_themselves_and_stay_local_only(world, monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "cloud-big")
    for n in OPS:
        t = tools.REGISTRY[n]
        assert t.idempotency == "natural" and t.owner_only is False and t.source == "finance"
        assert llm.sensitive_tool(n) and llm.tool_blocked_for_model(n, "cloud-big") and not llm.tool_blocked_for_model(n, "local-small")


def test_off_by_default_for_spaces_unrestricted_tokens_and_a_server_without_the_portfolio(svc, monkeypatch):
    seen, state = svc
    sec = Principal(user_id="secretary", scopes=("alice",), token_name="channel:wa", declared_scope="alice")
    assert "own session" in run("finance_activity_create", CREATE, p=SVC) and "own session" in run("finance_activity_create", CREATE, p=sec)
    state["status"] = {"enabled": False}
    assert "portfolio is not enabled" in run("finance_activity_create", CREATE) and not cards
    state["status"] = copy.deepcopy(STATUS_ON)
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert "not enabled" in run("finance_activity_create", CREATE) and not cards


def test_an_activity_waits_for_the_card_with_frozen_strings_and_the_answer_names_no_figure(svc):
    seen, _ = svc
    out = run("finance_activity_create", {**CREATE, "note": "monthly\nplan"})
    assert "needs the person's approval" in out and "NOTHING has been done" in out
    assert "130.25" not in out and "ins-atlw" not in out
    assert [s["path"] for s in seen] == ["/app/view/v1/native/portfolio/status"]                      # only the read: nothing written yet
    c = cards[0]
    assert c["kind"] == "finance_write" and c["verb"] == "finance_activity_create"
    assert "ins-atlw" not in c["title"] and "130.25" not in c["title"] and "130.25" in c["body"]            # the title names nothing, the body shows what
    pl = json.loads(c["payload"])
    assert pl["op"] == "finance_activity_create" and pl["owner"] == "alice"
    assert pl["args"] == {"account_id": "acc-inv", "day": "2026-12-02", "type": "BUY", "instrument": "ins-atlw", "quantity": "2",
                          "unit_price": "130.25", "note": "monthly plan"}
    ok, title, text = approve(c)
    assert ok and "recorded" in text
    last = seen[-1]
    assert last["path"] == "/app/view/v1/native/portfolio/write" and last["user"] == "alice"
    assert json.loads(last["body"]) == {"operation": "finance_activity_create", "args": pl["args"]}


def test_the_other_four_operations_reach_the_service_with_their_frozen_arguments(svc):
    seen, _ = svc
    run("finance_activity_supersede", {**CREATE, "unit_price": "131", "replaces": "act-abc"})
    run("finance_quote_set", {"instrument": "ins-art", "day": "2026-12-03", "close": "340.5", "currency": "eur"})
    run("finance_instrument_map", {"instrument": "ins-atlw", "scheme": "ISIN", "value": "XX0000000000", "exchange_mic": "xams"})
    run("finance_cost_basis_set", {"account_id": "acc-inv", "method": "HIFO"})
    assert [c["verb"] for c in cards] == ["finance_activity_supersede", "finance_quote_set", "finance_instrument_map", "finance_cost_basis_set"]
    for c in cards:
        assert approve(c)[0]
    bodies = [json.loads(s["body"]) for s in seen if s["path"].endswith("/portfolio/write")]
    assert [b["operation"] for b in bodies] == [c["verb"] for c in cards]
    assert bodies[0]["args"]["replaces"] == "act-abc" and bodies[0]["args"]["unit_price"] == "131"
    assert bodies[1]["args"] == {"instrument": "ins-art", "day": "2026-12-03", "close": "340.5", "currency": "EUR"}
    assert bodies[2]["args"] == {"instrument": "ins-atlw", "scheme": "isin", "value": "XX0000000000", "exchange_mic": "XAMS"}
    assert bodies[3]["args"] == {"account_id": "acc-inv", "method": "hifo"}


@pytest.mark.parametrize("name,args,why", [
    ("finance_activity_create", {**CREATE, "quantity": "1e3"}, "plain decimal"),
    ("finance_activity_create", {**CREATE, "unit_price": -5}, "magnitude"),
    ("finance_activity_create", {**CREATE, "unit_price": 0.1 + 0.2}, "plain decimal"),
    ("finance_activity_create", {**CREATE, "fee": "1.123456789"}, "plain decimal"),
    ("finance_activity_create", {**CREATE, "day": "02/12/2026"}, "YYYY-MM-DD"),
    ("finance_activity_create", {**CREATE, "type": "GIFT"}, "type is one of"),
    ("finance_activity_create", {**CREATE, "account_id": "../x"}, "account_id"),
    ("finance_activity_create", {**CREATE, "currency": "EURO"}, "currency"),
    ("finance_activity_create", {**CREATE, "rank": "x"}, "rank"),
    ("finance_activity_supersede", {**CREATE, "replaces": ""}, "replaces"),
    ("finance_quote_set", {"instrument": "ins-art", "day": "2026-12-03", "close": "abc"}, "close"),
    ("finance_quote_set", {"instrument": "", "day": "2026-12-03", "close": "1"}, "instrument"),
    ("finance_instrument_map", {"instrument": "ins-a", "scheme": "Bad Scheme", "value": "x"}, "scheme"),
    ("finance_cost_basis_set", {"account_id": "acc-inv", "method": "lucky"}, "method"),
])
def test_bad_arguments_are_refused_before_any_card(svc, name, args, why):
    out = run(name, args)
    assert out.startswith("Not done") and why in out and not cards


def test_a_float_without_noise_and_an_integer_are_accepted_and_frozen_as_strings(svc):
    run("finance_activity_create", {**CREATE, "quantity": 2, "unit_price": 130.5})
    pl = json.loads(cards[0]["payload"])["args"]
    assert pl["quantity"] == "2" and pl["unit_price"] == "130.5" and all(isinstance(v, (str, int)) for v in pl.values())
    run("finance_activity_create", {"account_id": "acc-inv", "day": "2026-12-04", "type": "ADJUSTMENT", "subtype": "cash", "amount": "-15"})
    assert json.loads(cards[1]["payload"])["args"]["amount"] == "-15"                  # a signed amount only where the type says so


def test_a_card_of_somebody_else_or_a_broken_one_does_nothing(svc):
    seen, _ = svc
    run("finance_activity_create", CREATE)
    c = {**cards[0], "owner": "alice"}
    pl = json.loads(c["payload"])
    n = len(seen)
    for bad in ({**c, "owner": "bob"}, {**c, "payload": json.dumps({**pl, "owner": "bob"})}, {**c, "payload": json.dumps({**pl, "args": "x"})},
                {**c, "payload": json.dumps({**pl, "op": "finance_nope"})}, {**c, "payload": "not json"}):
        assert not approve(bad, owner=bad["owner"])[0]
    assert len(seen) == n


def test_a_refusal_of_the_finance_service_is_a_clean_not_done(svc, fake):
    seen, _ = svc
    fake.routes[f"POST {NATIVE}/portfolio/write"] = rec(seen, lambda r: httpx.Response(422, json={"detail": "unknown account"}))
    run("finance_activity_create", CREATE)
    ok, title, text = approve(cards[0])
    assert not ok and title.startswith("Not done") and "unknown account" in text


def test_the_same_request_twice_is_one_card_and_the_hourly_limit_holds(svc, monkeypatch):
    monkeypatch.setenv("FINANCE_WRITES_PER_HOUR", "2")
    out = [run("finance_cost_basis_set", {"account_id": "acc-inv", "method": m}) for m in ("fifo", "lifo", "hifo")]
    assert "needs the person's approval" in out[0] and "needs the person's approval" in out[1] and "too many" in out[2]
    assert len(cards) == 2


# ── the switch card ──────────────────────────────────────────────────────────

def test_the_switch_is_refused_while_the_probation_lasts_and_asks_no_card(client, svc):
    seen, _ = svc
    r = client.post("/v1/finance/portfolio/source", json={"source": "native"}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "finance.switch_not_ready" and "12 of 30" in r.json()["error"]["message"]
    assert not cards and not [s for s in seen if s["method"] == "POST"]


def test_the_switch_card_after_the_probation_then_only_the_approval_flips_it(client, svc):
    seen, state = svc
    state["status"]["can_switch"]["native"] = {"ok": True, "overridable": True, "reason": ""}
    r = client.post("/v1/finance/portfolio/source", json={"source": "native"}, headers=A)
    assert r.status_code == 202 and r.json()["status"] == "approval_pending" and r.json()["override"] is False
    c = cards[0]
    assert c["kind"] == "finance_portfolio_switch" and "Nothing is copied, moved or deleted" in c["body"]
    assert not [s for s in seen if s["path"].endswith("/portfolio/source")]                       # nothing before «Approve»
    ok, title, text = asyncio.run(fps.execute_approved({**c, "owner": "alice"}))
    assert ok and "ERI's own portfolio" in title and "now read it" in text
    last = seen[-1]
    assert last["path"].endswith("/portfolio/source") and last["user"] == "alice" and json.loads(last["body"]) == {"source": "native"}
    assert fps.KIND in __import__("assist.approval_batch", fromlist=["x"]).NO_BATCH_KINDS


def test_an_override_needs_a_reason_and_is_loud_on_the_card(client, svc):
    seen, _ = svc
    assert client.post("/v1/finance/portfolio/source", json={"source": "native", "override_reason": "tiny"}, headers=A).status_code == 422
    r = client.post("/v1/finance/portfolio/source", json={"source": "native", "override_reason": "checked every figure against my statements"}, headers=A)
    assert r.status_code == 202 and r.json()["override"] is True
    c = cards[0]
    assert "WITHOUT" in c["title"] and "audit trail" in c["body"] and "12 of 30" in c["body"] and "checked every figure" in c["body"]
    assert json.loads(c["payload"])["override_reason"].startswith("checked")
    ok, title, text = asyncio.run(fps.execute_approved({**c, "owner": "alice"}))
    assert ok and "override was recorded" in text
    assert json.loads(seen[-1]["body"]) == {"source": "native", "override_reason": "checked every figure against my statements"}


def test_back_to_the_wrapper_needs_no_reason_and_no_change_is_no_card(client, svc):
    seen, state = svc
    assert client.post("/v1/finance/portfolio/source", json={"source": "wrapper"}, headers=A).json() == {"status": "no_change", "current": "wrapper"}
    state["status"]["source"] = "native"
    r = client.post("/v1/finance/portfolio/source", json={"source": "wrapper"}, headers=A)
    assert r.status_code == 202 and "Go back" in cards[0]["title"]
    assert json.loads(cards[0]["payload"]) == {"op": "set_portfolio_source", "owner": "alice", "source": "wrapper", "from": "native"}


def test_the_switch_route_is_the_persons_own_names_nobody_and_needs_the_portfolio(client, svc, monkeypatch):
    seen, state = svc
    assert client.post("/v1/finance/portfolio/source", json={"source": "native", "person": "bob"}, headers=A).status_code == 422
    assert client.post("/v1/finance/portfolio/source", json={"source": "sideways"}, headers=A).status_code == 422
    state["status"] = {"enabled": False}
    assert client.post("/v1/finance/portfolio/source", json={"source": "native"}, headers=A).status_code == 404
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert client.post("/v1/finance/portfolio/source", json={"source": "native"}, headers=A).status_code == 404
    assert not cards


def test_a_switch_card_of_somebody_else_or_a_broken_one_does_nothing(client, svc):
    seen, state = svc
    state["status"]["can_switch"]["native"] = {"ok": True, "overridable": True, "reason": ""}
    client.post("/v1/finance/portfolio/source", json={"source": "native"}, headers=A)
    c = {**cards[0], "owner": "alice"}
    n = len(seen)
    pl = json.loads(c["payload"])
    for bad in ({**c, "owner": "bob"}, {**c, "payload": json.dumps({**pl, "owner": "bob"})}, {**c, "payload": json.dumps({**pl, "source": "x"})},
                {**c, "payload": "nope"}):
        assert not asyncio.run(fps.execute_approved(bad))[0]
    assert len(seen) == n


# ── status read and export ───────────────────────────────────────────────────

def test_the_status_is_a_read_the_view_forwards(client, svc):
    seen, _ = svc
    r = client.get("/v1/finance/view/native/portfolio/status", headers=A)
    assert r.status_code == 200 and r.json()["source"] == "wrapper" and seen[-1]["path"] == "/app/view/v1/native/portfolio/status"
    assert client.get("/v1/finance/view/native/portfolio/export", headers=A).status_code == 404          # no other portfolio path is forwarded


def test_the_export_is_the_persons_own_no_card_and_forwarded_as_is(client, svc):
    seen, _ = svc
    r = client.post("/v1/finance/portfolio/export", headers=A)
    assert r.status_code == 200 and r.json()["format"] == "eri.finance.portfolio.export/v1" and base64.b64decode(r.json()["zip_base64"]) == b"zip"
    assert seen[-1]["path"].endswith("/portfolio/export") and seen[-1]["user"] == "alice" and not cards
    client.post("/v1/finance/portfolio/export?include_provider_prices=true", headers=A)
    assert seen[-1]["query"] == {"provider_prices": "true"}
