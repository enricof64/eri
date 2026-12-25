# SPDX-License-Identifier: MPL-2.0
"""`native/plan/write` does not trust the client: `via: card` needs the proof of an approved card (HMAC of brain-assist), a write needs the
`rev` of its `prepare`, and a card can never flip the person's own switches. Hostile requests, invented data."""
import pytest
from planwrite import pw

from finance_agent import app as appmod
from finance_agent.plan import cardproof
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks

P = "/app/view/v1"
KEY = b"test-card-secret"
ARGS = {"account_a": "a", "account_b": "b"}
OP = "transfer_rule_set"


@pytest.fixture
def plan(client, monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_PLAN_ENABLED", "FINANCE_PLAN_TRANSFERS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("FINANCE_CARD_SECRET", KEY.decode())
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    st.native_store = MemoryStore()
    st.plan_settings, st.plan_links = MemorySettings(), MemoryLinks()
    st.plan_settings_ready = st.plan_links_ready = True
    client.put(P + "/native/plan/setting", json={"enabled": True})
    yield client, st
    for k in ("native_store", "plan_settings", "plan_links", "plan_settings_ready", "plan_links_ready"):
        setattr(st, k, None)


def _frozen(c, op=OP, args=ARGS):
    return {**args, "rev": c.post(P + "/native/plan/prepare", json={"operation": op, "args": args}).json()["rev"]}


def _card(c, args, proof, op=OP):
    return c.post(P + "/native/plan/write", json={"operation": op, "args": args, "via": "card"}, headers={"X-Finance-Card-Proof": proof} if proof else {})


def test_a_card_claim_without_the_proof_is_refused_even_when_cards_are_not_required(plan):
    c, st = plan
    frozen = _frozen(c)
    assert _card(c, frozen, "").status_code == 403
    assert _card(c, frozen, "123.deadbeef").status_code == 403
    assert not [a for a in st.plan_settings.audits if a[2].startswith(OP)]                       # nothing was written or audited


def test_a_card_claim_cannot_skip_require_cards(plan):
    c, _ = plan
    c.put(P + "/native/plan/setting", json={"require_cards": True})
    frozen = _frozen(c)
    assert pw(c, OP, ARGS).status_code == 403                                                    # the screen is refused
    assert _card(c, frozen, "").status_code == 403                                               # a forged card too
    assert _card(c, frozen, cardproof.sign(KEY, "alice", OP, frozen)).status_code == 200         # the approved one passes


@pytest.mark.parametrize("mutate", ["args", "operation", "person", "old", "other_key"])
def test_a_proof_is_bound_to_the_person_the_operation_the_arguments_and_the_time(plan, mutate):
    c, _ = plan
    frozen = _frozen(c)
    key = KEY
    if mutate == "args":
        sent = {**frozen, "account_b": "z"}                                                       # signed for one thing, sent another
        proof = cardproof.sign(key, "alice", OP, frozen)
    elif mutate == "operation":
        sent, proof = frozen, cardproof.sign(key, "alice", "transfer_unlink", frozen)
    elif mutate == "person":
        sent, proof = frozen, cardproof.sign(key, "bob", OP, frozen)
    elif mutate == "old":
        import time
        sent, proof = frozen, cardproof.sign(key, "alice", OP, frozen, now=time.time() - cardproof.MAX_AGE_S - 60)
    else:
        sent, proof = frozen, cardproof.sign(b"another-key", "alice", OP, frozen)
    assert _card(c, sent, proof).status_code == 403


def test_no_key_on_the_service_means_no_card_at_all(plan, monkeypatch):
    c, _ = plan
    frozen = _frozen(c)
    proof = cardproof.sign(KEY, "alice", OP, frozen)
    monkeypatch.delenv("FINANCE_CARD_SECRET")
    assert _card(c, frozen, proof).status_code == 403
    assert pw(c, OP, ARGS).status_code == 200                                                    # the person's own screen keeps working


@pytest.mark.parametrize("rev", [None, "", "   ", 7, ["x"]])
def test_a_write_without_a_usable_rev_is_refused(plan, rev):
    c, _ = plan
    args = dict(ARGS) if rev is None else {**ARGS, "rev": rev}
    r = c.post(P + "/native/plan/write", json={"operation": OP, "args": args})
    assert r.status_code == 422 and "rev" in r.json()["detail"]
    assert c.get(P + "/transfers").json()["rules"] == []                                         # nothing was saved


def test_a_card_cannot_flip_the_persons_own_switches(plan):
    c, _ = plan
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": False, "require_cards": True})
    for key, val in (("cashflow_enabled", True), ("require_cards", False), ("enabled", False), ("lookup_allowed", True), ("transfers_auto", True)):
        args = {key: val}
        prep = c.post(P + "/native/plan/prepare", json={"operation": "plan_setting_set", "args": args, "via": "card"})
        assert prep.status_code == 422, key
        frozen = {**args, "rev": "whatever"}
        r = _card(c, frozen, cardproof.sign(KEY, "alice", "plan_setting_set", frozen), op="plan_setting_set")
        assert r.status_code in (403, 422), key                                                  # even a genuine proof cannot reach them
    now = c.get(P + "/native/plan/setting").json()
    assert now["cashflow_enabled"] is False and now["require_cards"] is True


def test_a_card_may_still_change_the_plan_knobs(plan):
    c, _ = plan
    args = {"buffer_mode": "months", "buffer_value": 2}
    frozen = _frozen(c, "plan_setting_set", args)
    r = _card(c, frozen, cardproof.sign(KEY, "alice", "plan_setting_set", frozen), op="plan_setting_set")
    assert r.status_code == 200, r.text
