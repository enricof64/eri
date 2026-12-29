# SPDX-License-Identifier: MPL-2.0
"""The properties operator batch (`accounts_cli asset`): dry run by default, idempotent, revert. Invented data only."""
import asyncio
import json
import os

from finance_agent.assets import model as M
from finance_agent.assets.store import MemoryAssets
from finance_agent.native import accounts_cli as C
from finance_agent.native.model import StoredAccount
from finance_agent.native.store import MemoryStore


def run(c):
    return asyncio.run(c)


def setup():
    st, au = MemoryStore(), MemoryAssets()
    run(st.save_account(StoredAccount(id="ln_1", person="nova", name="Loan", kind="loan")))
    run(au.save_asset("nova", M.AssetRec(id="ast_flat", scope="person:nova", person="nova", name="Flat", category="real_estate", currency="EUR",
                                         subtype="residence_primary", owners=(M.Owner("nova", 100.0),))))
    run(au.add_valuation("nova", M.Valuation("ast_flat", M.day("2026-01-01", "d"), 100.0, "EUR")))
    return st, au


PLAN = {"assets": [
    {"asset": "ast_flat", "update": {"owners": [{"person": "nova", "share_percent": 60}, {"person": "luna", "share_percent": 40}],
                                      "purchase": {"price": 90000, "date": "2020-05-01", "lines": [{"kind": "notary", "amount": 1500, "date": "2020-05-01"}]}},
     "value": {"amount": 150, "date": "2026-12-01"}, "lines": [{"section": "cost", "kind": "condominium", "amount": 50, "date": "2026-01-01", "every": "month"}],
     "liabilities": [{"liability": "ln_1", "allocation_percent": 100}]},
    {"create": {"id": "ast_gar", "name": "Garage", "category": "real_estate", "currency": "EUR", "subtype": "garage", "value": 10,
                "value_date": "2026-12-01", "attributes": {"appurtenance_of": "@ast_flat"}}}]}


def go(st, au, tmp, apply, cmd="asset", plan=PLAN):
    pf, rf = tmp / "p.json", str(tmp / "r.json")
    pf.write_text(json.dumps(plan))
    out = []
    code = run(C.run([cmd, "--person", "nova", "--plan-file", str(pf), "--revert-file", rf] + (["--apply"] if apply else []), store=st, assets=au, out=out.append))
    return code, out, rf


def test_dry_run_changes_nothing_and_apply_is_idempotent_and_revert_restores(tmp_path):
    st, au = setup()
    code, out, rf = go(st, au, tmp_path, False)
    assert code == 0 and "dry run" in out[0], out
    assert not os.path.exists(rf)
    assert run(au.asset("nova", "ast_gar")) is None and len(run(au.asset("nova", "ast_flat")).owners) == 1
    code, out, rf = go(st, au, tmp_path, True)
    assert code == 0 and out[-1] == "applied"
    flat, gar = run(au.asset("nova", "ast_flat")), run(au.asset("nova", "ast_gar"))
    assert {o.person: o.share_percent for o in flat.owners} == {"nova": 60.0, "luna": 40.0}
    assert flat.purchase["price"] == 90000 and flat.purchase["lines"][0]["kind"] == "notary"
    assert gar.subtype == "garage" and gar.attributes["appurtenance_of"] == "ast_flat"
    assert [v.amount for v in run(au.valuations("nova", "ast_flat"))][-1] == 150
    assert len(run(au.lines("nova", "ast_flat"))) == 1 and len(run(au.links("nova", "ast_flat", "liability"))) == 1
    assert oct(os.stat(rf).st_mode & 0o777) == "0o600"
    code, out, _ = go(st, au, tmp_path, True)
    assert "0 change(s)" in out[0] and len(run(au.lines("nova", "ast_flat"))) == 1 and len(run(au.valuations("nova", "ast_flat"))) == 2
    code, out, _ = go(st, au, tmp_path, True, "asset-revert")
    assert out[-1].startswith("restored")
    flat = run(au.asset("nova", "ast_flat"))
    assert len(flat.owners) == 1 and flat.purchase is None and run(au.asset("nova", "ast_gar")) is None
    assert not run(au.lines("nova", "ast_flat")) and not run(au.links("nova", "ast_flat", "liability"))
    assert [v.amount for v in run(au.valuations("nova", "ast_flat"))][-1] == 100


def test_refusals(tmp_path):
    st, au = setup()
    assert go(st, au, tmp_path, False, plan={"assets": [{"asset": "ast_nope"}]})[0] == 2
    bad = {"assets": [{"asset": "ast_flat", "liabilities": [{"liability": "acc_other", "allocation_percent": 100}]}]}
    assert go(st, au, tmp_path, True, plan=bad)[0] == 2
    over = {"assets": [{"asset": "ast_flat", "update": {"owners": [{"person": "nova", "share_percent": 70}, {"person": "luna", "share_percent": 40}]}}]}
    assert go(st, au, tmp_path, True, plan=over)[0] == 2
    furn = {"assets": [{"asset": "ast_flat", "lines": [{"section": "cost", "kind": "furniture", "amount": 5, "date": "2026-01-01"}]}]}
    assert go(st, au, tmp_path, True, plan=furn)[0] == 2
