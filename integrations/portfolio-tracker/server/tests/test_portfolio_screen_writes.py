# SPDX-License-Identifier: MPL-2.0
"""docs/dev/eri-finance-app-writes.md: the person's own screen edits of the native ledger (record, correct, delete, restore ONE activity), on both store backends,
for two people. Synthetic data only."""
import pytest
from native_fixtures import CAROL as H_CAROL
from portfolio_store_support import make_backend
from portfolio_switch_support import ACC, CAROL, TODAY, on, run, seed

from finance_agent.native.portfolio import switch as SW
from finance_agent.native.portfolio.store_source import StorePortfolioSource

P = "/app/view/v1/native/portfolio/screen"
H_DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
BUY = {"account_id": ACC, "day": "2026-11-02", "type": "BUY", "instrument": "ins-atlw", "quantity": "3", "unit_price": "125.5",
       "currency": "EUR", "note": "top-up"}


@pytest.fixture(params=["memory", "pg"])
def w(request, client, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent import scopes
    on(monkeypatch)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_SCREEN_WRITES", "1")
    monkeypatch.setenv("FINANCE_TODAY", TODAY.isoformat())
    be = make_backend(request.param, monkeypatch)
    run(seed(be))
    ss = SW.MemorySwitchStore()
    run(ss.put(CAROL, "native", None, "active", False, "", ("switch", "wrapper", "native")))
    appmod.app.state.native_store = be.native if be.native is not None else __import__("finance_agent.native.store", fromlist=["x"]).MemoryStore()
    appmod.app.state.portfolio_store = be.store
    appmod.app.state.portfolio_switch = ss
    appmod.app.state.portfolio_source = StorePortfolioSource(be.store)
    appmod.app.state.portfolio_schema_ready = False
    scopes.bind({})
    yield client, be, ss
    for k in ("native_store", "portfolio_store", "portfolio_switch", "portfolio_source", "portfolio_schema_ready"):
        setattr(appmod.app.state, k, None)
    scopes.bind({})


def wr(c, op, args, who=H_CAROL, path="/write"):
    return c.post(P + path, headers=who, json={"operation": op, "args": args})


def acts(be, person=CAROL):
    return run(be.store.activities(person, [ACC]))


def test_hidden_and_off_without_the_flag(w, monkeypatch):
    c, be, ss = w
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "screen" in p]
    monkeypatch.delenv("FINANCE_PORTFOLIO_SCREEN_WRITES")
    for path in ("/check", "/write"):
        assert wr(c, "activity_create", BUY, path=path).status_code == 404
    monkeypatch.setenv("FINANCE_PORTFOLIO_SCREEN_WRITES", "1")
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    assert wr(c, "activity_create", BUY).status_code == 404


def test_a_wrapper_person_has_nothing_to_edit_here(w):
    c, be, ss = w
    assert wr(c, "activity_create", BUY, who=H_DAVE).status_code == 409
    assert wr(c, "activity_create", BUY, who=H_DAVE).json()["detail"] == "not_native"


def test_create_is_stamped_person_and_carries_its_inverse(w):
    c, be, ss = w
    n = len(acts(be))
    r = wr(c, "activity_create", BUY)
    assert r.status_code == 200
    b = r.json()
    assert b["undo"] == {"operation": "activity_void", "activity_id": b["activity_id"]}
    rows = acts(be)
    assert len(rows) == n + 1
    new = next(a for a in rows if a.id == b["activity_id"])
    assert new.source == "manual" and new.note == "top-up"
    # the same trade twice is refused with a stable token the screen reacts to (it may offer a higher rank)
    r2 = wr(c, "activity_create", BUY)
    assert r2.status_code == 409 and r2.json()["detail"] == "already_recorded"
    assert wr(c, "activity_create", {**BUY, "rank": 1}).status_code == 200


def test_edit_then_undo_restores_the_old_row_and_a_stale_id_is_a_409(w):
    c, be, ss = w
    old = wr(c, "activity_create", BUY).json()["activity_id"]
    r = wr(c, "activity_edit", {"quantity": "4", "replaces": old})
    assert r.status_code == 200 and r.json()["replaces"] == old
    new = r.json()["activity_id"]
    eff = lambda: {a.id for a in __import__("finance_agent.native.portfolio.lots", fromlist=["x"]).effective(acts(be))}   # noqa: E731
    assert new in eff() and old not in eff()
    # the screen still holds the OLD id: correcting it again or voiding it is stale, not a second live successor
    assert wr(c, "activity_edit", {"quantity": "5", "replaces": old}).status_code == 409
    assert wr(c, "activity_void", {"activity_id": old}).status_code == 409
    # the undo of a correction: void the new row, the old one is effective again
    u = r.json()["undo"]
    assert wr(c, u["operation"], {"activity_id": u["activity_id"]}).status_code == 200
    assert old in eff() and new not in eff()


def test_void_then_restore_and_the_restore_guard(w):
    c, be, ss = w
    a = wr(c, "activity_create", BUY).json()["activity_id"]
    r = wr(c, "activity_void", {"activity_id": a})
    assert r.status_code == 200 and r.json()["undo"] == {"operation": "activity_restore", "activity_id": a}
    assert next(x for x in acts(be) if x.id == a).voided
    assert wr(c, "activity_edit", {"note": "x", "replaces": a}).status_code == 409           # a voided row is not corrected
    assert wr(c, "activity_restore", {"activity_id": a}).status_code == 200
    assert not next(x for x in acts(be) if x.id == a).voided
    assert wr(c, "activity_restore", {"activity_id": a}).status_code == 409           # not voided any more
    # a correction voided, the old row corrected again, then the first correction restored = two live successors: refused
    n1 = wr(c, "activity_edit", {"quantity": "4", "replaces": a}).json()["activity_id"]
    wr(c, "activity_void", {"activity_id": n1})
    n2 = wr(c, "activity_edit", {"quantity": "6", "replaces": a})
    assert n2.status_code == 200
    assert wr(c, "activity_restore", {"activity_id": n1}).status_code == 409


def test_another_person_cannot_see_or_touch_it_and_the_body_names_nobody(w):
    c, be, ss = w
    run(ss.put("dave", "native", None, "active", False, "", ("switch", "wrapper", "native")))
    a = wr(c, "activity_create", BUY).json()["activity_id"]
    for op, args in (("activity_void", {"activity_id": a}), ("activity_restore", {"activity_id": a}),
                     ("activity_edit", {"note": "x", "replaces": a}), ("activity_create", BUY)):
        r = wr(c, op, args, who=H_DAVE)
        assert r.status_code == 404, (op, r.text)                      # his account / his activity: unknown, never "forbidden"
        assert a not in r.text
    assert wr(c, "activity_void", {"activity_id": "act-" + "0" * 24}).status_code == 404
    assert not next(x for x in acts(be) if x.id == a).voided
    assert wr(c, "activity_create", {**BUY, "person": "dave"}).status_code == 422
    assert wr(c, "activity_void", {"activity_id": a, "person": "dave"}).status_code == 422


def test_validation_names_the_field_never_the_value(w):
    c, be, ss = w
    for bad in ({**BUY, "quantity": 3.5}, {**BUY, "quantity": "-3"}, {**BUY, "quantity": "0"}, {**BUY, "currency": "EURO"},
                {**BUY, "type": "SPLIT", "split_ratio": "2"}, {**BUY, "type": "TRANSFER_IN"}, {**BUY, "instrument": "ins-nope"},
                {**BUY, "unit_price": "1e400"}, {**BUY, "unknown_field": "x"}):
        r = wr(c, "activity_create", bad)
        assert r.status_code in (404, 422), (list(bad.items())[3:], r.status_code)
        assert "125.5" not in r.text and "top-up" not in r.text
    assert wr(c, "activity_create", BUY, path="/check").json()["valid"] is True
    assert wr(c, "activity_nope", BUY).status_code == 422


def test_check_writes_nothing_and_shows_the_row_as_it_is(w):
    c, be, ss = w
    a = wr(c, "activity_create", BUY).json()["activity_id"]
    n = len(acts(be))
    r = wr(c, "activity_edit", {"quantity": "9", "replaces": a}, path="/check")
    assert r.status_code == 200 and __import__("decimal").Decimal(r.json()["before"]["quantity"]) == 3 and r.json()["before"]["id"] == a
    assert len(acts(be)) == n
    assert wr(c, "activity_void", {"activity_id": a}, who=H_DAVE, path="/check").status_code in (404, 409)


def test_status_capability_only_for_a_native_person(w):
    c, be, ss = w
    assert c.get("/app/view/v1/status", headers=H_CAROL).json()["capabilities"].get("app_portfolio_writes") is True
    assert not c.get("/app/view/v1/status", headers=H_DAVE).json()["capabilities"].get("app_portfolio_writes")


def test_the_log_carries_the_operation_only(w, caplog):
    c, be, ss = w
    with caplog.at_level("INFO"):
        wr(c, "activity_create", BUY)
    text = "\n".join(r.getMessage() for r in caplog.records if "portfolio-screen" in r.name)
    assert "activity_create" in text and "125.5" not in text and "top-up" not in text and CAROL not in text


def test_an_edit_names_only_what_changes_and_keeps_account_kind_and_instrument(w):
    c, be, ss = w
    a = wr(c, "activity_create", {**BUY, "amount": "999"}).json()["activity_id"]
    r = wr(c, "activity_edit", {"replaces": a, "unit_price": "130"})
    assert r.status_code == 200
    new = next(x for x in acts(be) if x.id == r.json()["activity_id"])
    assert (new.account_id, new.type.value, new.instrument, new.note) == (ACC, "BUY", "ins-atlw", "top-up")
    assert new.unit_price == 130 and new.quantity == 3 and new.amount == 0              # the stale stored total is dropped
    assert new.source == "manual" and new.supersedes == a
    chk = wr(c, "activity_edit", {"replaces": r.json()["activity_id"], "note": "second thoughts"}, path="/check").json()
    assert chk["after"]["note"] == "second thoughts" and chk["before"]["note"] == "top-up"
    for bad in ({"replaces": a, "account_id": "acc-x"}, {"replaces": a, "type": "SELL"}, {"replaces": a, "instrument": "ins-art"},
                {"replaces": a, "quantity": 2.5}, {"replaces": a, "person": "dave"}):
        assert wr(c, "activity_edit", bad).status_code == 422


def test_an_edit_that_changes_nothing_is_already_recorded(w):
    c, be, ss = w
    a = wr(c, "activity_create", BUY).json()["activity_id"]
    r = wr(c, "activity_edit", {"replaces": a, "quantity": "3"})
    assert r.status_code == 409 and r.json()["detail"] == "already_recorded"


def test_a_row_of_a_kind_the_app_does_not_edit_is_left_to_the_chat(w):
    c, be, ss = w
    from finance_agent.native.portfolio import entry as ent
    from finance_agent.native.portfolio.types import ActivityType
    from datetime import date
    from decimal import Decimal
    r = run(ent.create_activity(be.store, CAROL, ent.ActivityArgs(account_id=ACC, day=date(2026, 11, 3), type=ActivityType.ADJUSTMENT,
                                                                   subtype="cash", amount=Decimal("5"))))
    out = wr(c, "activity_edit", {"replaces": r["activity_id"], "note": "x"})
    assert out.status_code == 422 and "chat" in out.json()["detail"]


def test_a_holding_is_named_by_its_symbol_and_resolves_only_among_the_callers_own(w):
    c, be, ss = w
    r = wr(c, "activity_create", {**BUY, "instrument": "atlw"})                          # the ticker as the screen shows it, any case
    assert r.status_code == 200
    assert next(x for x in acts(be) if x.id == r.json()["activity_id"]).instrument == "ins-atlw"
    assert wr(c, "activity_create", {**BUY, "instrument": "NOPE", "rank": 3}).status_code == 404
    run(be.store.save_instrument(__import__("finance_agent.native.portfolio.store", fromlist=["x"]).Instrument(
        id="ins-dave", person="dave", currency="EUR", kind="etf", name="Dave Only", ticker="DAVEONLY")))
    assert wr(c, "activity_create", {**BUY, "instrument": "daveonly", "rank": 4}).status_code == 404     # somebody else's instrument is unknown


def test_a_native_person_cannot_write_while_the_read_path_is_not_wired(w):
    """The screens would keep showing the wrapper: the write is refused (409 read_path_off), nothing is recorded."""
    from finance_agent import app as appmod
    c, be, ss = w
    before = len(acts(be))
    appmod.app.state.portfolio_source = None
    r = wr(c, "activity_create", BUY)
    assert r.status_code == 409 and "read_path_off" in r.text and len(acts(be)) == before
