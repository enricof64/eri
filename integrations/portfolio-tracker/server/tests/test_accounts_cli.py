# SPDX-License-Identifier: MPL-2.0
"""The accounts operator CLI: a generic name is replaced, a chosen one never; dry run by default. Invented accounts."""
import asyncio

from finance_agent.native import accounts_cli as C
from finance_agent.native.model import StoredAccount
from finance_agent.native.store import MemoryStore


def run(c):
    return asyncio.run(c)


def test_set_replaces_only_generic_names_and_fills_an_empty_institution():
    st = MemoryStore()
    run(st.save_account(StoredAccount(id="a1", person="nova", name="Account", kind="bank")))
    run(st.save_account(StoredAccount(id="a2", person="nova", name="My daily", kind="bank", institution="Old Bank")))
    out = []
    assert run(C.run(["set", "--person", "nova", "--account", "a1", "--name", "Example Bank 1", "--institution", "Example Bank"], store=st, out=out.append)) == 0
    assert "dry run" in out[0] and run(st.accounts("nova"))[0].name == "Account"
    run(C.run(["set", "--person", "nova", "--account", "a1", "--name", "Example Bank 1", "--institution", "Example Bank", "--apply"], store=st, out=out.append))
    run(C.run(["set", "--person", "nova", "--account", "a2", "--name", "Other", "--institution", "Other Bank", "--apply"], store=st, out=out.append))
    got = {a.id: a for a in run(st.accounts("nova"))}
    assert (got["a1"].name, got["a1"].institution) == ("Example Bank 1", "Example Bank")
    assert (got["a2"].name, got["a2"].institution) == ("My daily", "Old Bank")          # the person's choices stay
    assert any("nothing to change" in l for l in out)


def test_unknown_account_and_other_person_are_refused():
    st = MemoryStore()
    run(st.save_account(StoredAccount(id="a1", person="luna", name="Account")))
    out = []
    assert run(C.run(["set", "--person", "nova", "--account", "a1", "--name", "X"], store=st, out=out.append)) == 2


def test_plan_applies_fields_flags_and_rental_link_and_revert_restores(tmp_path):
    from finance_agent.assets import model as M
    from finance_agent.assets.store import MemoryAssets
    from finance_agent.books.store_a import MemorySecurity
    st, sec, au = MemoryStore(), MemorySecurity(), MemoryAssets()
    run(st.save_account(StoredAccount(id="a1", person="nova", name="Account", kind="bank", institution="Example Bank", titolari=("nova",))))
    run(st.save_account(StoredAccount(id="a2", person="nova", name="Account", kind="bank", titolari=("nova",))))
    run(st.save_account(StoredAccount(id="a3", person="nova", name="Kept name", kind="bank", titolari=("nova",))))
    run(au.save_asset("nova", M.AssetRec(id="ast_1", scope="person:nova", person="nova", name="Flat", category="real_estate", currency="EUR",
                                         owners=(M.Owner("nova", 100.0),))))
    plan = {"accounts": [{"account": "a1", "name": "Example Rent", "is_card": True},
                         {"account": "a2", "name": "Example Shared", "tipo": "cointestato", "titolari": ["nova", "luna"]},
                         {"account": "a3", "name": "Overwrite attempt"}],
            "rentals": [{"account": "a1", "asset": "ast_1"}]}
    import json
    pf, rf, out = tmp_path / "p.json", tmp_path / "r.json", []
    pf.write_text(json.dumps(plan))
    kw = dict(store=st, security=sec, assets=au, out=out.append)
    assert run(C.run(["plan", "--person", "nova", "--plan-file", str(pf), "--revert-file", str(rf)], **kw)) == 0
    assert "dry run" in out[-1] and not rf.exists()
    assert run(C.run(["plan", "--person", "nova", "--plan-file", str(pf), "--revert-file", str(rf), "--apply"], **kw)) == 0
    got = {a.id: a for a in run(st.accounts("nova"))}
    assert got["a1"].name == "Example Rent" and got["a3"].name == "Kept name"
    assert (got["a2"].tipo, got["a2"].titolari) == ("cointestato", ("nova", "luna"))
    assert run(sec.account_flags("nova"))["a1"][0] is True
    rec = run(au.assets("nova"))[0]
    assert rec.subtype == "rental" and rec.rental == {"rent_account": "a1"}
    assert [l.target_id for l in run(au.links("nova", "ast_1", "account"))] == ["a1"]
    assert oct(rf.stat().st_mode & 0o777) == "0o600"
    assert run(C.run(["plan", "--person", "nova", "--plan-file", str(pf), "--revert-file", str(rf)], **kw)) == 0 and "0 change" in out[-1]   # idempotent
    assert run(C.run(["revert", "--person", "nova", "--revert-file", str(rf), "--apply"], **kw)) == 0
    got = {a.id: a for a in run(st.accounts("nova"))}
    assert got["a1"].name == "Account" and got["a2"].tipo == "personale"
    assert run(au.assets("nova"))[0].subtype is None and run(au.links("nova", "ast_1", "account")) == []


def test_terms_fill_only_empty_fields():
    from finance_agent.assets.store import MemoryAssets
    st, au = MemoryStore(), MemoryAssets()
    run(st.save_account(StoredAccount(id="ln_1", person="nova", name="Loan", kind="loan")))
    from finance_agent.assets import model as M
    run(au.put_terms("nova", M.Terms("ln_1", "nova", principal_residual=100.0, rate_annual=1.5)))
    import json, tempfile, os
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump({"principal_initial": 1000, "rate_annual": 9.9, "instalment": 50, "instalment_every": "month", "maturity_date": "2040-01-05"}, f)
    f.close()
    out = []
    kw = dict(store=st, assets=au, out=out.append)
    assert run(C.run(["terms", "--person", "nova", "--account", "ln_1", "--plan-file", f.name, "--apply"], **kw)) == 0
    t = run(au.terms("nova"))["ln_1"]
    assert (t.principal_initial, t.rate_annual, t.instalment, str(t.maturity_date)) == (1000, 1.5, 50, "2040-01-05")   # the typed rate stays
    os.unlink(f.name)
