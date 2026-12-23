# SPDX-License-Identifier: MPL-2.0
"""Shared ownership over HTTP: flag off, consent end to end, per-person authorisation (404 for a stranger, never 403), the screen-only rule for consent,
the household block (no figure for a member who did not agree) and planted-marker leak scans. Invented people and money; stores in memory."""
import json

import pytest
from native_fixtures import CAROL
from test_household import DAVE, ERIN, P, SCOPES, consent, run, world

from finance_agent import scopes
from finance_agent.native.store import MemoryStore
from finance_agent.shares.store import MemoryShares

LABEL = "ZORBLAX EXTERNAL PARTNER"
FRANK = {"X-Brain-User": "frank", "X-Brain-Connectors": ""}


@pytest.fixture
def env(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(world(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "*")
    monkeypatch.setenv("FINANCE_SHARES_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps(SCOPES))
    appmod.app.state.native_store = store
    appmod.app.state.shares_store, appmod.app.state.shares_store_ready = MemoryShares(), True
    yield client
    appmod.app.state.native_store = None
    for k in ("shares_store", "shares_store_ready"):
        if hasattr(appmod.app.state, k):
            delattr(appmod.app.state, k)
    scopes.bind({})


def op(c, name, args, who=CAROL, status=200, via="screen"):
    r = c.post(f"{P}/shared/write", json={"operation": name, "args": args, "via": via}, headers=who)
    assert r.status_code == status, (name, r.status_code, r.text[:300])
    return r.json()


def items(c, who):
    r = c.get(P + "/shared", headers=who)
    assert r.status_code == 200, r.text[:300]
    return r.json()


def one(c, who, item_id, status=200):
    r = c.get(f"{P}/shared/{item_id}", headers=who)
    assert r.status_code == status, r.text[:300]
    return r.json()


def mortgage(c, **kw):
    op(c, "shared_item_create", {"label": "Family mortgage", "kind": "liability", "currency": "EUR", "percent": 50, "value": 200000, "value_date": "2026-10-01", **kw})
    return items(c, CAROL)["items"][0]["id"]


def test_it_is_off_by_default_and_the_status_does_not_change(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    for path in ("/shared", "/shared/summary", "/shared/household", "/shared/x"):
        assert client.get(P + path, headers=CAROL).status_code == 404
    assert client.post(P + "/shared/write", json={"operation": "shared_freeze", "args": {}}, headers=CAROL).status_code == 404


def test_the_status_declares_the_capability_only_when_the_flag_is_on(env, monkeypatch):
    assert env.get(P + "/status", headers=CAROL).json()["capabilities"]["shared_ownership"] is True
    monkeypatch.delenv("FINANCE_SHARES_ENABLED")
    assert "shared_ownership" not in env.get(P + "/status", headers=CAROL).json()["capabilities"]


def test_the_whole_consent_story_with_an_eri_counterpart(env):
    c = env
    iid = mortgage(c)
    sh = op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    assert sh["ok"]
    mine = one(c, CAROL, iid)["item"]
    sid = next(s["id"] for s in mine["shares"] if s.get("person") == "dave")
    inv = one(c, DAVE, iid)["item"]                                             # an invitation: the name and the proposed share
    assert inv["access"] == "invitation" and inv["total"] is None and inv["my_shares"][0]["percent"] == 50.0
    assert one(c, ERIN, iid, 404) and one(c, FRANK, iid, 404)                   # a stranger: 404, never 403
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    got = one(c, DAVE, iid)["item"]
    assert got["access"] == "own" and got["total"]["amount"] == 200000.0 and got["my_value"]["amount"] == 100000.0 and got["others_percent"] == 50.0
    op(c, "shared_flow_add", {"item": iid, "kind": "repayment", "amount": "1000.01"})
    assert one(c, DAVE, iid)["item"]["flows"][0]["my_part"] == 500.0            # 1000.01 over 50/50: the odd cent to the smaller key (carol)
    assert one(c, CAROL, iid)["item"]["flows"][0]["parts"] == {"p:carol": 500.01, "p:dave": 500.0}
    op(c, "shared_share_revoke", {"item": iid, "share": sid}, DAVE)             # he leaves
    after = one(c, DAVE, iid)["item"]
    assert after["access"] == "ended" and after["my_value"] is None
    owner = one(c, CAROL, iid)["item"]
    assert owner["flags"]["counterpart_left"] is True and owner["unlisted_percent"] == 50.0
    assert next(s for s in owner["shares"] if s.get("person") == "carol")["percent"] == 50.0       # nobody was moved to 100%


def test_consent_and_shares_are_screen_only_never_an_agent_card(env):
    c = env
    iid = mortgage(c)
    for name, args in (("shared_share_set", {"item": iid, "person": "dave", "percent": 10}), ("shared_share_respond", {"item": iid, "share": "x_1", "accept": True}),
                       ("shared_share_revoke", {"item": iid, "share": "x_1"}), ("shared_freeze", {"item": iid, "reason": "dispute"})):
        assert op(c, name, args, status=403, via="card")["detail"] == "finance.share_screen_only"
    op(c, "shared_value_set", {"item": iid, "amount": 190000, "on_date": "2026-10-05"}, via="card")        # a value is allowed
    r = c.post(P + "/shared/prepare", json={"operation": "shared_share_set", "args": {"item": iid, "person": "dave", "percent": 10}, "via": "card"}, headers=CAROL)
    assert r.status_code == 403


def test_a_stranger_cannot_write_to_an_item_and_gets_not_found(env):
    c = env
    iid = mortgage(c)
    for name, args in (("shared_value_set", {"item": iid, "amount": 1}), ("shared_share_set", {"item": iid, "label": "x", "percent": 10}),
                       ("shared_flow_add", {"item": iid, "kind": "cost", "amount": 5}), ("shared_freeze", {"item": iid, "reason": "dispute"}),
                       ("shared_share_revoke", {"item": iid, "share": "any_1"})):
        assert op(c, name, args, ERIN, status=404)["detail"] == "finance.share_not_found"
    assert items(c, ERIN)["items"] == []


def test_an_accepted_holder_cannot_write_the_owners_things_and_the_error_never_echoes_a_value(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    for name, args in (("shared_value_set", {"item": iid, "amount": 123456.78}), ("shared_share_set", {"item": iid, "label": LABEL, "percent": 7}),
                       ("shared_flow_add", {"item": iid, "kind": "cost", "amount": 123456.78})):
        r = op(c, name, args, DAVE, status=403)
        assert r["detail"] == "finance.share_forbidden" and "123456" not in json.dumps(r) and LABEL not in json.dumps(r)


def test_an_external_holder_is_asserted_flagged_and_never_visible_to_the_other_party(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 30})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    op(c, "shared_share_set", {"item": iid, "label": LABEL, "percent": 20})
    owner = one(c, CAROL, iid)["item"]
    ext = next(s for s in owner["shares"] if s.get("label") == LABEL)
    assert ext["third_party"] is True and ext["state"] == "asserted" and owner["flags"]["has_external"]
    for path in (f"/shared/{iid}", "/shared", "/shared/summary"):
        assert LABEL not in json.dumps(c.get(P + path, headers=DAVE).json())
    op(c, "shared_share_visibility", {"item": iid, "share": sid, "visibility": "all"})                 # only the owner can open it up
    assert LABEL in json.dumps(one(c, DAVE, iid))
    op(c, "shared_share_visibility", {"item": iid, "share": sid, "visibility": "own"}, DAVE, status=403)


def test_the_capacity_is_enforced_through_the_route(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "label": "a", "percent": 50})
    assert op(c, "shared_share_set", {"item": iid, "label": "b", "percent": 0.0001}, status=422)["detail"] == "finance.share_capacity"


def test_the_summary_counts_only_my_share_and_the_split_read_hides_the_others_parts(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    for who in (CAROL, DAVE):
        s = c.get(P + "/shared/summary", headers=who).json()
        assert s["totals"] == [{"currency": "EUR", "assets": 0.0, "liabilities": 100000.0, "net": -100000.0}]
    assert c.get(f"{P}/shared/{iid}/split?amount=100.01", headers=DAVE).json()["parts"] == {"mine": 50.0}
    assert c.get(f"{P}/shared/{iid}/split?amount=100.01", headers=CAROL).json()["parts"] == {"p:carol": 50.01, "p:dave": 50.0}
    assert c.get(f"{P}/shared/{iid}/split?amount=1", headers=ERIN).status_code == 404
    assert c.get(f"{P}/shared/{iid}/split?amount=abc", headers=CAROL).status_code == 422


def test_the_consolidated_family_view_has_no_figure_for_a_member_who_did_not_opt_in(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    r = c.get(P + "/shared/household", headers=CAROL).json()
    assert [m["shared"] for m in r["members"]] == [False, False] and [m["personal"] for m in r["members"]] == [None, None]
    assert [m["shared_items"] for m in r["members"]] == [None, None]                                  # nobody opted in: None, not zero
    assert r["consolidated"]["totals"] == [] and r["excludes"] == ["carol", "dave"]
    consent(c, CAROL, True)                                                                              # the SPEC 917 flag: one switch, default off
    r = c.get(P + "/shared/household", headers=CAROL).json()
    assert r["members"][0]["shared_items"][0]["liabilities"] == 100000.0 and r["members"][1]["personal"] is None
    assert r["consolidated"]["totals"][0]["liabilities"] == 190000.0                                    # carol's own 90000 loan + her half; dave's half is NOT in it
    consent(c, DAVE, True)
    r = c.get(P + "/shared/household", headers=DAVE).json()
    t = r["consolidated"]["totals"][0]
    assert t["liabilities"] == 90000.0 + 200000.0 and t["assets"] == 17500.0 + 5500.0        # the item once, as the sum of the two halves
    assert r["consolidated"]["trend"] and r["consolidated"]["allocation"]["by_class"] and r["excludes"] == []
    raw = json.dumps(r)
    assert "Family mortgage" not in raw and iid not in raw and "SECRET" not in raw.upper() and "dave-main" not in raw
    assert c.get(P + "/shared/household", headers=ERIN).status_code == 404       # not in that household
    assert c.get(P + "/shared/household", headers=FRANK).status_code == 404
    consent(c, DAVE, False)                                                                              # individually reversible, effective at once
    r = c.get(P + "/shared/household", headers=CAROL).json()
    assert r["members"][1]["shared_items"] is None and r["consolidated"]["totals"][0]["liabilities"] == 190000.0


def test_either_side_can_propose_the_total_and_a_share_and_the_other_answers(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    op(c, "shared_value_propose", {"item": iid, "amount": 150000, "on_date": "2026-10-05"}, DAVE)
    assert one(c, DAVE, iid)["item"]["total"]["amount"] == 200000.0                                      # the accepted value stays
    pend = one(c, CAROL, iid)["item"]["pending_total"]
    assert pend[0]["amount"] == 150000.0
    op(c, "shared_value_respond", {"item": iid, "proposal": pend[0]["id"], "accept": True}, DAVE, status=403)
    op(c, "shared_value_respond", {"item": iid, "proposal": pend[0]["id"], "accept": True})
    assert one(c, DAVE, iid)["item"]["total"]["amount"] == 150000.0
    op(c, "shared_share_request", {"item": iid, "percent": 40, "valid_from": "2026-10-20"}, DAVE)
    req = next(s for s in one(c, CAROL, iid)["item"]["shares"] if s["state"] == "proposed")
    op(c, "shared_share_respond", {"item": iid, "share": req["id"], "accept": True}, DAVE, status=404)    # not the proposer
    op(c, "shared_share_respond", {"item": iid, "share": req["id"], "accept": True})
    assert one(c, DAVE, iid)["item"]["my_shares"][-1]["percent"] == 40.0
    op(c, "shared_value_propose", {"item": iid, "amount": 1}, ERIN, status=404)


def test_an_external_counterpart_is_never_contacted_notified_or_exposed(env, monkeypatch):
    """The invariant: nothing outbound ever happens for a third-party label. Any network connection during the whole flow fails the test."""
    import socket
    def boom(*a, **k):
        raise AssertionError("a network connection was attempted")
    monkeypatch.setattr(socket.socket, "connect", boom)
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "label": LABEL, "percent": 30})
    op(c, "shared_flow_add", {"item": iid, "kind": "repayment", "amount": "10.01"})
    op(c, "shared_freeze", {"item": iid, "reason": "dispute"})
    op(c, "shared_unfreeze", {"item": iid})
    assert LABEL in json.dumps(one(c, CAROL, iid))
    for who in (DAVE, ERIN, FRANK):
        for path in ("/shared", "/shared/summary", "/shared/household"):
            r = c.get(P + path, headers=who)
            assert LABEL not in r.text
    consent(c, CAROL, True)
    assert LABEL not in c.get(P + "/shared/household", headers=CAROL).text                              # nothing meant for sharing carries the label


def test_freeze_blocks_writes_but_not_leaving(env):
    c = env
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    op(c, "shared_freeze", {"item": iid, "reason": "dispute"}, DAVE)
    assert op(c, "shared_value_set", {"item": iid, "amount": 5}, status=422)["detail"] == "finance.share_frozen"
    op(c, "shared_unfreeze", {"item": iid}, CAROL, status=403)
    op(c, "shared_share_revoke", {"item": iid, "share": sid}, DAVE)
    op(c, "shared_unfreeze", {"item": iid}, CAROL)
    op(c, "shared_value_set", {"item": iid, "amount": 5})


def test_prepare_gives_a_generic_preview_and_a_stale_write_is_refused(env):
    c = env
    iid = mortgage(c)
    r = c.post(P + "/shared/prepare", json={"operation": "shared_value_set", "args": {"item": iid, "amount": 190000.5}}, headers=CAROL).json()
    assert r["card"] == "Change the total of a shared item." and "190000" not in r["preview"] + r["card"]
    op(c, "shared_value_set", {"item": iid, "amount": 1, "on_date": "2026-10-05"})
    stale = c.post(P + "/shared/write", json={"operation": "shared_value_set", "args": {"item": iid, "amount": 190000.5, "rev": r["rev"]}}, headers=CAROL)
    assert stale.status_code == 409


def test_the_body_cannot_name_another_person_or_unknown_fields(env):
    c = env
    iid = mortgage(c)
    assert op(c, "shared_value_set", {"item": iid, "amount": 1, "person": "dave"}, status=422)
    assert c.post(P + "/shared/write", json={"operation": "shared_value_set", "args": {}, "person": "dave"}, headers=CAROL).status_code == 422
    assert c.post(P + "/shared/write", json={"operation": "nope", "args": {}}, headers=CAROL).status_code == 422


def test_nothing_is_added_to_the_existing_net_worth_or_household_bodies_yet(env):
    """Folding the shared lines into /net-worth and the household snapshot is the next slice. Until then the existing reads are byte-identical, so nothing counts twice."""
    c = env
    consent(c, CAROL, True)
    consent(c, DAVE, True)
    paths = ("/net-worth", "/overview", "/household", "/accounts")
    before = {p: c.get(P + p, headers=CAROL).json() for p in paths}
    iid = mortgage(c)
    op(c, "shared_share_set", {"item": iid, "person": "dave", "percent": 50})
    sid = next(s["id"] for s in one(c, CAROL, iid)["item"]["shares"] if s.get("person") == "dave")
    op(c, "shared_share_respond", {"item": iid, "share": sid, "accept": True}, DAVE)
    after = {p: c.get(P + p, headers=CAROL).json() for p in paths}
    assert after == before


def test_an_item_created_without_a_prepared_id_is_a_new_item_every_time(env):
    c = env
    a, b = mortgage(c), None
    op(c, "shared_item_create", {"label": "Family mortgage", "kind": "liability", "currency": "EUR", "percent": 50})
    assert len(items(c, CAROL)["items"]) == 2 and a
