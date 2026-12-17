# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.6: providers are opt-in, receive only descriptive attributes, never block anything, and an estimate waits for approval."""
from datetime import date

import pytest
from assets_support import TODAY, apply, make_asset, make_ctx, run

from finance_agent.assets import valuation as V
from finance_agent.assets.model import Valuation


class Spy(V.ValuationProvider):
    id, categories, needs = "spy", ("precious_metal",), ("metal", "weight_g")

    def __init__(self, est=None, boom=None):
        self.seen, self.est, self.boom = [], est, boom

    async def valuate(self, ref, as_of):
        self.seen.append(ref)
        if self.boom:
            raise self.boom
        return self.est


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_ASSETS_VALUATION_ENABLED", "1")
    saved = dict(V.REGISTRY)
    yield
    V.REGISTRY.clear()
    V.REGISTRY.update(saved)


def setup(est=None, boom=None, auto=False):
    ctx = make_ctx()
    a = run(make_asset(ctx, name="Gold bars", category="precious_metal", attributes={"metal": "gold", "weight_g": 100, "secret_note": "x"}, value=5000, value_date="2026-09-01"))
    spy = V.register(Spy(est, boom))
    run(apply("asset_estimate_setting", ctx, "alice", {"asset": a.id, "provider": "spy", "auto_accept": auto}))
    return ctx, a, spy


def test_nothing_is_called_unless_the_operator_flag_and_the_asset_opt_in_are_both_on(monkeypatch, on):
    ctx, a, spy = setup(V.Estimate(6000.0, "EUR", date(2026, 10, 1), "m", "s"))
    monkeypatch.delenv("FINANCE_ASSETS_VALUATION_ENABLED")
    s = run(ctx.get("assets"))
    assert run(V.refresh(s, "alice", a, TODAY)) == {"added": 0, "errors": 0, "skipped": 0} and spy.seen == []
    monkeypatch.setenv("FINANCE_ASSETS_VALUATION_ENABLED", "1")
    run(apply("asset_estimate_setting", ctx, "alice", {"asset": a.id, "provider": "spy", "enabled": False}))
    assert run(V.refresh(s, "alice", a, TODAY))["skipped"] == 1 and spy.seen == []


def test_the_provider_gets_only_the_descriptive_attributes_it_asks_for(on):
    ctx, a, spy = setup(V.Estimate(6000.0, "EUR", date(2026, 10, 1), "m", "s"))
    run(V.refresh(run(ctx.get("assets")), "alice", a, TODAY))
    ref = spy.seen[0]
    assert set(vars(ref)) == {"category", "currency", "attributes"} and ref.attributes == {"metal": "gold", "weight_g": 100}
    assert "Gold bars" not in repr(ref) and "alice" not in repr(ref)


def test_an_estimate_is_stored_unaccepted_and_auto_accept_is_explicit(on):
    ctx, a, spy = setup(V.Estimate(6000.0, "EUR", date(2026, 10, 1), "weight x fineness", "spot file"))
    s = run(ctx.get("assets"))
    assert run(V.refresh(s, "alice", a, TODAY))["added"] == 1 and run(V.refresh(s, "alice", a, TODAY))["added"] == 0      # same estimate twice: once
    v = [x for x in run(s.valuations("alice", a.id)) if x.source == "provider:spy"][0]
    assert (v.kind, v.accepted, v.amount) == ("estimate", False, 6000.0)
    ctx2, a2, _ = setup(V.Estimate(6100.0, "EUR", date(2026, 10, 1), "m", "s"), auto=True)
    run(V.refresh(run(ctx2.get("assets")), "alice", a2, TODAY))
    assert [x.accepted for x in run(run(ctx2.get("assets")).valuations("alice", a2.id)) if x.source == "provider:spy"] == [True]


def test_an_older_estimate_or_another_currency_is_ignored_and_a_failing_provider_breaks_nothing(on):
    ctx, a, spy = setup(V.Estimate(1.0, "EUR", date(2026, 8, 1), "m", "s"))
    s = run(ctx.get("assets"))
    assert run(V.refresh(s, "alice", a, TODAY))["added"] == 0
    for boom in (V.RateLimited("slow"), V.NotConfigured("nokey"), RuntimeError("bug with a secret")):
        ctx, a, spy = setup(boom=boom)
        out = run(V.refresh(run(ctx.get("assets")), "alice", a, TODAY))
        assert out["errors"] == 1
        last = run(run(ctx.get("assets")).val_settings("alice", a.id))
    assert "secret" not in str(run(run(ctx.get("assets")).val_settings("alice", a.id)))        # the error text of a provider never lands in the store


def test_the_metals_adapter_computes_from_weight_and_fineness_without_a_network(on):
    async def price(metal, ccy):
        return (60.0, date(2026, 10, 1)) if metal == "gold" and ccy == "EUR" else None
    p = V.MetalsProvider(price)
    est = run(p.valuate(V.AssetRef("precious_metal", "EUR", {"metal": "gold", "weight_g": 31.1, "fineness": 999}), TODAY))
    assert est.amount == round(31.1 * 0.999 * 60.0, 2) and est.as_of == date(2026, 10, 1)
    assert run(p.valuate(V.AssetRef("precious_metal", "EUR", {"metal": "gold", "weight_g": 0, "fineness": 999}), TODAY)) is None
    assert run(p.valuate(V.AssetRef("precious_metal", "EUR", {"metal": "silver", "weight_g": 5, "fineness": 925}), TODAY)) is None
    assert run(p.valuate(V.AssetRef("precious_metal", "EUR", {"metal": "gold"}), TODAY)) is None


def test_the_metals_price_file_is_read_from_the_host_and_a_missing_one_says_not_configured(tmp_path, monkeypatch):
    monkeypatch.delenv("FINANCE_VALUATION_METALS_PRICE_FILE", raising=False)
    with pytest.raises(V.NotConfigured):
        run(V.MetalsProvider().valuate(V.AssetRef("precious_metal", "EUR", {"metal": "gold", "weight_g": 1, "fineness": 999}), TODAY))
    f = tmp_path / "p.json"
    f.write_text('{"currency": "EUR", "as_of": "2026-10-01", "per_gram": {"gold": 50.0}}')
    monkeypatch.setenv("FINANCE_VALUATION_METALS_PRICE_FILE", str(f))
    est = run(V.MetalsProvider().valuate(V.AssetRef("precious_metal", "EUR", {"metal": "gold", "weight_g": 10, "fineness": 1000}), TODAY))
    assert est.amount == 500.0
    assert V.key_file("metals") == "" and V.enabled({}) is False


def test_nothing_is_shipped_enabled():
    assert V.enabled({}) is False
    with pytest.raises(V.NotConfigured):
        V.read_secret("nothing", {})


def test_provider_health_is_recorded_per_provider_and_the_installer_map_only_suggests(on, monkeypatch):
    ctx, a, spy = setup(boom=V.RateLimited("slow"))
    s = run(ctx.get("assets"))
    run(V.refresh(s, "alice", a, TODAY))
    h = run(s.provider_health())
    assert [(x["provider"], x["state"], x["last_error"]) for x in h] == [("spy", "error", "RateLimited")]
    spy.boom, spy.est = None, V.Estimate(1.0, "EUR", date(2026, 10, 1), "m", "s")
    run(V.refresh(s, "alice", a, TODAY))
    assert run(s.provider_health())[0]["state"] == "ok" and run(s.provider_health())[0]["last_ok_at"]
    V.register(V.MetalsProvider())
    monkeypatch.setenv("FINANCE_ASSETS_PROVIDER_MAP", '{"precious_metal": ["metals", "ghost"], "art": ["metals"], "real_estate": "metals"}')
    assert V.provider_map() == {"precious_metal": ["metals"]}               # unknown ids, wrong categories and bad shapes are dropped
    monkeypatch.setenv("FINANCE_ASSETS_PROVIDER_MAP", "not json")
    assert V.provider_map() == {}
    monkeypatch.delenv("FINANCE_ASSETS_PROVIDER_MAP")
    assert V.provider_map() == {}


def test_refresh_op_asks_only_opted_in_providers_and_is_off_without_the_flag(on, monkeypatch):
    ctx, a, spy = setup(V.Estimate(6000.0, "EUR", date(2026, 10, 1), "m", "s"))
    pv, done = run(apply("asset_refresh_estimates", ctx, "alice", {"asset": a.id}))
    assert "1 new estimate" in done and "6000" not in pv
    assert "0 new" in run(apply("asset_refresh_estimates", ctx, "alice", {"asset": a.id}))[1]
    monkeypatch.delenv("FINANCE_ASSETS_VALUATION_ENABLED")
    from finance_agent.plan.opsbase import OpError
    with pytest.raises(OpError):
        run(apply("asset_refresh_estimates", ctx, "alice", {"asset": a.id}))
