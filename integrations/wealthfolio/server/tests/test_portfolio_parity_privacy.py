# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.9/942.12, slice P5: the parity report never prints a name, a ticker, an ISIN, an account name or id, a Wealthfolio id, a
comment or an absolute value. Sentinels are seeded in EVERY input and searched for in the serialised JSON and the text report."""
import json
import re
from decimal import Decimal

import pytest
from portfolio_parity_support import (ASSET, CAROL, ISIN_A, NATIVE, REF, SENTINEL_AMOUNT, SENTINEL_NAME, SENTINEL_TICKER, TODAY,
                                      clean_world, row)
from portfolio_store_support import make_backend, run

from finance_agent.native.portfolio import parity as PAR

D = Decimal


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


@pytest.fixture(autouse=True)
def on(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_BOUNDARIES_FILE", str(tmp_path / "boundaries.json"))


FORBIDDEN = [SENTINEL_NAME, SENTINEL_TICKER, ISIN_A, ASSET, REF, NATIVE, "Quokka", "salary", "a-1", "a-2", "a-3", "a-5", "n-1", "wf-asset",
             "XETR", SENTINEL_AMOUNT, "98765", "Brokerage"]
ABSOLUTE = ["1351.25", "1351", "8604.9", "8604", "10167", "1562.5", "147.75", "8.4", "1101", "1001"]
ALLOWED_KEYS = {"id", "layer", "kind", "account", "instrument", "day", "field", "delta", "delta_pct", "magnitude", "blocking", "signed_off"}


def test_no_private_value_appears_in_the_json_or_the_text_report_whatever_the_defect(be):
    async def go():
        w = await clean_world(be)
        f = w.fake
        f.acts[REF].append(row("n-1", "2026-05-01", "DEPOSIT", amount=SENTINEL_AMOUNT, comment="Quokka rent"))     # missing, huge amount
        f.acts[REF].remove(next(r for r in f.acts[REF] if r["id"] == "a-7"))                                         # extra
        next(r for r in f.acts[REF] if r["id"] == "a-2").update(quantity=11, unitPrice="101.55", fxRate="0.91")
        next(r for r in f.acts[REF] if r["id"] == "a-5").update(amount=12)
        f.hold[REF][0] = PAR.WfHolding(f.hold[REF][0].ident, False, "EUR", D("37.5"), D("1400"), D("2343.75"))
        f.hold[REF][1] = PAR.WfHolding(f.hold[REF][1].ident, True, "EUR", D("8700"), None, D("8700"))
        f.hold[REF].append(PAR.WfHolding(PAR.WI.Identity(asset_id="wf-asset-ghost", ticker="QKKB", isin=ISIN_A), False, "EUR", D(3), D(30), D(33)))
        f.val[REF] = PAR.WfValuation(D("11000.77"), TODAY)
        f.quote[ASSET][__import__("datetime").date(2026, 6, 30)] = D("99.99")
        f.real[REF] = {2026: D("200.5")}
        f.alloc[REF] = {"region": {SENTINEL_NAME: D("1")}}
        return await PAR.compare(f, w.store, w.aliases, CAROL, PAR.WI.Boundary(PAR.WI.Boundary.parse("2026-07-01").day), [REF], to=TODAY,
                                 today=TODAY)
    rep = run(go())
    assert len(rep.differences) >= 8
    as_json = json.dumps(rep.as_dict(), sort_keys=True)
    as_text = PAR.render_text(rep)
    for blob in (as_json, as_text):
        for secret in FORBIDDEN:
            assert secret.lower() not in blob.lower(), secret
        for number in ABSOLUTE:
            assert not re.search(r"(?<![\d.])" + re.escape(number) + r"(?![\d])", blob), number
    for d in rep.as_dict()["differences"]:
        assert set(d) == ALLOWED_KEYS
        assert re.fullmatch(r"[0-9a-f]{10}(\.\d+)?", d["id"]) and re.fullmatch(r"acct-[0-9a-f]{6}", d["account"])
        assert d["instrument"] == "" or re.fullmatch(r"pos-[0-9a-f]{6}", d["instrument"])
        if d["kind"] in ("missing", "extra"):
            assert d["delta"] is None and d["delta_pct"] is None


def test_the_not_comparable_reasons_are_fixed_phrases_without_row_content(be):
    async def go():
        w = await clean_world(be)
        w.fake.quote[ASSET] = None
        w.fake.hold[REF][1] = PAR.WfHolding(w.fake.hold[REF][1].ident, True, "EUR", D("8700"), None, D("8700"))
        return await PAR.compare(w.fake, w.store, w.aliases, CAROL, PAR.WI.Boundary.parse("2026-07-01"), [REF], to=TODAY, today=TODAY)
    rep = run(go())
    assert rep.notes
    for n in rep.notes:
        assert not any(s.lower() in n.reason.lower() for s in FORBIDDEN) and n.account.startswith("acct-")
        assert not re.search(r"\d{3,}", n.reason)


def test_an_opaque_handle_is_not_a_bare_hash_of_an_identifier():
    import hashlib
    for ident in (ISIN_A, SENTINEL_TICKER, ASSET, NATIVE, REF):
        for algo in ("sha256", "sha1", "md5"):
            digest = hashlib.new(algo, ident.encode()).hexdigest()
            assert PAR.account_handle(NATIVE)[5:] != digest[:6]
            assert PAR.instrument_handle("acct-x", ident)[4:] != digest[:6]
    assert PAR.instrument_handle("acct-a", "ins-1") != PAR.instrument_handle("acct-b", "ins-1")      # the same instrument, two accounts


def test_the_cli_text_output_has_the_same_guarantee_and_show_accounts_is_the_only_door_to_an_id(be, tmp_path):
    env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", "FINANCE_PORTFOLIO_BOUNDARIES_FILE": str(tmp_path / "boundaries.json")}
    out = []

    async def go():
        w = await clean_world(be)
        w.fake.acts[REF].append(row("n-1", "2026-05-01", "DEPOSIT", amount=SENTINEL_AMOUNT))
        base = ["--person", CAROL, "--boundary", "2026-07-01", "--account", REF]
        await PAR.run(base, source=w.fake, store=w.store, aliases=w.aliases, env=env, out=out.append, today=TODAY)
        plain = "\n".join(out)
        out.clear()
        await PAR.run([*base, "--show-accounts", "--json"], source=w.fake, store=w.store, aliases=w.aliases, env=env, out=out.append, today=TODAY)
        return plain, "\n".join(out)
    plain, shown = run(go())
    for secret in FORBIDDEN:
        assert secret.lower() not in plain.lower(), secret
    assert REF in shown and SENTINEL_NAME not in shown and SENTINEL_AMOUNT not in shown
