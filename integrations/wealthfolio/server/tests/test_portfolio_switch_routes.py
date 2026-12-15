# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.11, slice P6: the hidden routes of the native portfolio (status, switch, the five approved writes, export), with the flag on
and off, for two people, on both store backends. Synthetic data only."""
import base64
import json

import pytest
from native_fixtures import CAROL as H_CAROL
from portfolio_store_support import make_backend
from portfolio_switch_support import ACC, CAROL, TODAY, on, probation, run, seed

from finance_agent.native.portfolio import export as X
from finance_agent.native.portfolio import parity, switch as SW, wf_import
from finance_agent.native.portfolio.store import PortfolioAccount

P = "/app/view/v1/native/portfolio"
H_DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
ALL = ("/status", "/source", "/write", "/export")


@pytest.fixture(params=["memory", "pg"])
def w(request, client, monkeypatch, tmp_path):
    from finance_agent import app as appmod
    from finance_agent import scopes
    on(monkeypatch)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_TODAY", TODAY.isoformat())
    monkeypatch.setenv(wf_import.ENV_BOUNDARIES, str(tmp_path / "boundaries.json"))
    monkeypatch.setenv(parity.ENV_STATE, str(tmp_path / "parity.json"))
    be = make_backend(request.param, monkeypatch)
    run(seed(be))
    sstore = SW.MemorySwitchStore()
    appmod.app.state.native_store = be.native if be.native is not None else __import__("finance_agent.native.store", fromlist=["x"]).MemoryStore()
    appmod.app.state.portfolio_store = be.store
    appmod.app.state.portfolio_switch = sstore
    appmod.app.state.portfolio_schema_ready = False
    scopes.bind({})
    yield client, be, sstore, tmp_path
    for k in ("native_store", "portfolio_store", "portfolio_switch", "portfolio_schema_ready", "portfolio_source"):
        setattr(appmod.app.state, k, None)
    scopes.bind({})


def finish(tmp_path, **kw):
    wf_import.record_boundary(ACC, __import__("datetime").date(2026, 6, 1), {wf_import.ENV_BOUNDARIES: str(tmp_path / "boundaries.json")})
    (tmp_path / "parity.json").write_text(json.dumps({"people": {CAROL: probation(**kw)}}))


def test_every_route_is_hidden_from_the_openapi_document(w):
    c = w[0]
    paths = c.get("/openapi.json").json()["paths"]
    assert not [p for p in paths if p.startswith("/app/view") or "native/portfolio" in p]


@pytest.mark.parametrize("path", ALL)
def test_flag_off_every_route_is_a_404(w, monkeypatch, path):
    c = w[0]
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    r = c.get(P + path, headers=H_CAROL) if path == "/status" else c.post(P + path, headers=H_CAROL, json={})
    assert r.status_code == 404


def test_the_status_route_answers_for_the_caller_only(w):
    c, be, ss, tmp = w
    st = c.get(P + "/status", headers=H_CAROL).json()
    assert st["enabled"] and st["source"] == "wrapper" and st["accounts"] == 1
    st2 = c.get(P + "/status", headers=H_DAVE).json()
    assert st2["accounts"] == 0 and st2["source"] == "wrapper"


def test_the_switch_is_refused_in_probation_allowed_after_and_flips_back_for_that_person_only(w):
    c, be, ss, tmp = w
    r = c.post(P + "/source", headers=H_CAROL, json={"source": "native"})
    assert r.status_code == 409 and "history" in r.json()["detail"]
    finish(tmp, days=3)
    r = c.post(P + "/source", headers=H_CAROL, json={"source": "native"})
    assert r.status_code == 409 and "3 of 30" in r.json()["detail"]
    finish(tmp)
    r = c.post(P + "/source", headers=H_CAROL, json={"source": "native"})
    assert r.status_code == 200 and r.json()["source"] == "native" and r.json()["override"] is False
    assert c.get(P + "/status", headers=H_CAROL).json()["source"] == "native"
    assert c.get(P + "/status", headers=H_DAVE).json()["source"] == "wrapper"
    assert c.post(P + "/source", headers=H_DAVE, json={"source": "native"}).status_code == 409        # Dave is not Carol
    assert c.post(P + "/source", headers=H_CAROL, json={"source": "wrapper"}).json()["source"] == "wrapper"
    assert c.post(P + "/source", headers=H_CAROL, json={"source": "wrapper"}).json()["changed"] is False


def test_the_audited_override_goes_through_the_route(w):
    c, be, ss, tmp = w
    assert c.post(P + "/source", headers=H_CAROL, json={"source": "native", "override_reason": "tiny"}).status_code == 409
    r = c.post(P + "/source", headers=H_CAROL, json={"source": "native", "override_reason": "verified by hand against my statements"})
    assert r.status_code == 200 and r.json()["override"] is True
    assert [a["kind"] for a in run(ss.audit(CAROL))] == ["override"]
    assert c.post(P + "/source", headers=H_CAROL, json={"source": "native", "who": "dave"}).status_code == 422     # a body names nobody
    assert c.post(P + "/source", headers=H_CAROL, json={"source": "sideways"}).status_code == 422


def test_the_status_of_the_app_reports_portfolio_once_the_person_chose(w):
    c, be, ss, tmp = w
    assert "portfolio" not in c.get("/app/view/v1/status", headers=H_CAROL).json()                  # never chose: the body is the old one
    c.post(P + "/source", headers=H_CAROL, json={"source": "native", "override_reason": "verified by hand against my statements"})
    assert c.get("/app/view/v1/status", headers=H_CAROL).json()["portfolio"] == "native"
    assert "portfolio" not in c.get("/app/view/v1/status", headers=H_DAVE).json()
    c.post(P + "/source", headers=H_CAROL, json={"source": "wrapper"})
    assert c.get("/app/view/v1/status", headers=H_CAROL).json()["portfolio"] == "wrapper"


def test_the_five_approved_writes_run_as_the_caller_on_both_backends(w):
    c, be, ss, tmp = w
    w_ = lambda op, args, who=H_CAROL: c.post(P + "/write", headers=who, json={"operation": op, "args": args})   # noqa: E731
    r = w_("finance_activity_create", {"account_id": ACC, "day": "2026-12-02", "type": "BUY", "instrument": "ins-atlw",
                                       "quantity": "2", "unit_price": "130"})
    assert r.status_code == 200 and r.json()["activity_id"].startswith("act-")
    aid = r.json()["activity_id"]
    r = w_("finance_activity_supersede", {"account_id": ACC, "day": "2026-12-02", "type": "BUY", "instrument": "ins-atlw",
                                          "quantity": "2", "unit_price": "130.5", "replaces": aid})
    assert r.status_code == 200 and r.json()["replaces"] == aid
    assert w_("finance_quote_set", {"instrument": "ins-art", "day": "2026-12-03", "close": "350"}).status_code == 200
    assert w_("finance_instrument_map", {"instrument": "ins-atlw", "scheme": "wealthfolio", "value": "wf-9"}).status_code == 200
    assert w_("finance_cost_basis_set", {"account_id": ACC, "method": "fifo"}).json() == {"account_id": ACC, "method": "fifo"}
    assert run(be.store.account(CAROL, ACC)).cost_basis_method.value == "fifo"
    assert run(be.store.find_alias(CAROL, "wealthfolio", "wf-9")) == "ins-atlw"
    acts = run(be.store.activities(CAROL))
    assert any(a.id == aid for a in acts) and any(a.supersedes == aid for a in acts)


def test_the_writes_refuse_what_is_not_the_callers_or_not_valid_and_say_no_value(w):
    c, be, ss, tmp = w
    post = lambda op, args, who=H_CAROL: c.post(P + "/write", headers=who, json={"operation": op, "args": args})      # noqa: E731
    assert post("finance_activity_create", {"account_id": ACC, "day": "2026-12-02", "type": "BUY", "instrument": "ins-atlw",
                                            "quantity": "2", "unit_price": "130"}, H_DAVE).status_code == 422       # not Dave's account
    assert post("not_an_operation", {}).status_code == 422
    r = post("finance_quote_set", {"instrument": "ins-art", "day": "2026-12-03", "close": 350.5})                        # a float
    assert r.status_code == 422 and "close" in r.json()["detail"] and "350" not in r.json()["detail"]
    r = post("finance_quote_set", {"instrument": "ins-art", "day": "2026-12-03", "close": "350", "extra": "x"})
    assert r.status_code == 422
    assert c.post(P + "/write", headers=H_CAROL, json={"operation": "finance_quote_set", "args": {}, "more": 1}).status_code == 422


def test_the_export_route_is_audited_the_caller_s_own_and_round_trips(w):
    c, be, ss, tmp = w
    r = c.post(P + "/export", headers=H_CAROL)
    assert r.status_code == 200 and r.json()["format"] == X.FORMAT
    files = X.from_zip(base64.b64decode(r.json()["zip_base64"]))
    assert len(X.validate(files, CAROL).activities) == 8 and set(files) == set(X.FILES)
    assert [a["kind"] for a in run(ss.audit(CAROL))] == ["export"]
    assert run(ss.audit("dave")) == []
    dave = c.post(P + "/export", headers=H_DAVE).json()
    rows = X.from_zip(base64.b64decode(dave["zip_base64"]))["activities.ndjson"]
    assert rows == b""                                                                                  # Dave has nothing: Carol's rows never leak


def test_an_export_that_cannot_be_audited_is_refused(w):
    c, be, ss, tmp = w
    ss.down = True
    r = c.post(P + "/export", headers=H_CAROL)
    assert r.status_code == 503 and "zip_base64" not in r.text
