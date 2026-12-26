# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.12: flags and the person's switch gate every plan route (404 = today's behaviour), the write family validates, freezes a
revision and refuses stale arguments, the screens' direct edits honour `require_cards`. Invented data."""
import pytest
from planwrite import pw

from finance_agent import app as appmod
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks

P = "/app/view/v1"
BODY = {"operation": "transfer_unlink", "args": {"link_id": 1}}


@pytest.fixture
def plan(client, monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_PLAN_ENABLED", "FINANCE_PLAN_TRANSFERS"):
        monkeypatch.setenv(k, "1")
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    st.native_store = MemoryStore()
    st.plan_settings, st.plan_links = MemorySettings(), MemoryLinks()
    st.plan_settings_ready = st.plan_links_ready = True
    yield client, st
    for k in ("native_store", "plan_settings", "plan_links", "plan_settings_ready", "plan_links_ready"):
        setattr(st, k, None)


def test_routes_are_hidden_from_openapi_and_404_when_off(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert not [p for p in client.get("/openapi.json").json()["paths"] if ("native/plan" in p and p.rsplit("/", 1)[-1] not in ("budget-status", "can-i-afford")) or p.endswith("/transfers")]
    for path in ("/transfers", "/native/plan/setting"):
        assert client.get(P + path).status_code == 404
    assert client.post(P + "/native/plan/prepare", json=BODY).status_code == 404
    assert client.get(P + "/status").json()["capabilities"].get("transfer_links") is None        # byte-identical status while off


def test_the_person_switch_gates_everything_and_turns_on_from_their_own_screen(plan):
    c, st = plan
    assert c.get(P + "/transfers").status_code == 404                                            # master on, the person's switch off
    assert c.post(P + "/native/plan/prepare", json=BODY).status_code == 404
    caps = c.get(P + "/status").json()["capabilities"]
    assert caps["transfer_links"] is False
    r = c.put(P + "/native/plan/setting", json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert c.get(P + "/status").json()["capabilities"]["transfer_links"] is True
    assert c.get(P + "/transfers").status_code == 200
    assert c.put(P + "/native/plan/setting", json={"enabled": "x"}).status_code == 422
    assert c.put(P + "/native/plan/setting", json={"bogus": True}).status_code == 422


def test_prepare_and_write_validate_and_refuse_stale_and_cards_only(plan, monkeypatch):
    c, st = plan
    monkeypatch.setenv("FINANCE_CARD_SECRET", "test-card-secret")
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.post(P + "/native/plan/prepare", json={"operation": "nope", "args": {}}).status_code == 422
    assert c.post(P + "/native/plan/prepare", json={"operation": "transfer_unlink", "args": {"link_id": "x"}}).status_code == 422
    assert c.post(P + "/native/plan/prepare", json=BODY).status_code == 409                       # nothing linked: stale, not a 500
    assert pw(c, "transfer_rule_set", {"account_a": "a", "account_b": "b"}).status_code == 200
    c.put(P + "/native/plan/setting", json={"require_cards": True})
    assert pw(c, "transfer_rule_set", {"account_a": "a", "account_b": "c"}).status_code == 403
    from finance_agent.plan import cardproof
    args = {"account_a": "a", "account_b": "c"}
    rev = c.post(P + "/native/plan/prepare", json={"operation": "transfer_rule_set", "args": args}).json()["rev"]
    args = {**args, "rev": rev}                                                                   # what the card froze
    r = c.post(P + "/native/plan/write", json={"operation": "transfer_rule_set", "args": args, "via": "card"},
               headers={"X-Finance-Card-Proof": cardproof.sign(b"test-card-secret", "alice", "transfer_rule_set", args)})
    assert r.status_code == 200 and "saved" in r.json()["message"]
    assert [a[2] for a in st.plan_settings.audits if a[2].startswith("transfer_rule_set")]       # audited


def test_the_transfers_view_has_a_basis_and_scopes_to_the_caller(plan):
    c, st = plan
    c.put(P + "/native/plan/setting", json={"enabled": True})
    d = c.get(P + "/transfers").json()
    assert d["basis"] and set(d) >= {"linked", "queue", "rules", "unallocated_card_settlements", "counts", "auto_link"}
    assert d["auto_link"] is False


def test_visible_reads_are_listed_only_while_the_plan_is_on(client, monkeypatch):
    """The agent's tool surface (the OpenAPI document) is unchanged with the plan off; with it on the five reads are listed."""
    from finance_agent.app import app
    ids = {"native_transfers_review", "native_budget_status", "native_can_i_afford", "native_subscriptions", "native_merchant_lookup"}

    def listed():
        app.openapi_schema = None
        try:
            return {op["operationId"] for item in app.openapi()["paths"].values() for op in item.values()} & ids
        finally:
            app.openapi_schema = None
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED"):
        monkeypatch.setenv(k, "1")
    assert listed() == set()
    monkeypatch.setenv("FINANCE_PLAN_ENABLED", "1")
    assert listed() == ids


def test_the_revision_is_scoped_to_what_the_op_touches():
    import asyncio
    from finance_agent.plan.store_links import MemoryLinks
    from finance_agent.plan.types import Link
    st = MemoryLinks()
    r0 = asyncio.run(st.rev("p", txs=["aaaaaaaaaaaa", "bbbbbbbbbbbb"]))
    asyncio.run(st.save_link("p", Link(0, "p", "cccccccccccc", "dddddddddddd", None, "internal", "auto", 0.9)))     # an unrelated matcher run
    assert asyncio.run(st.rev("p", txs=["aaaaaaaaaaaa", "bbbbbbbbbbbb"])) == r0
    asyncio.run(st.save_link("p", Link(0, "p", "aaaaaaaaaaaa", "eeeeeeeeeeee", None, "internal", "auto", 0.9)))     # one of OUR movements got linked
    assert asyncio.run(st.rev("p", txs=["aaaaaaaaaaaa", "bbbbbbbbbbbb"])) != r0
