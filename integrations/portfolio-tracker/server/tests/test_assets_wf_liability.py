# SPDX-License-Identifier: MPL-2.0
"""The wrapper -> native liability migration: invented loans (Nova, Luna), in-memory stores, a fake read-only wrapper."""
import json
import os
import stat
from datetime import date

from assets_support import run

from finance_agent.assets import wf_liability as L
from finance_agent.assets.store import MemoryAssets
from finance_agent.native.store import MemoryStore

ENV = {"FINANCE_ASSETS_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1"}


class FakeWf:
    def __init__(self):
        self._assets = [
            {"id": "w-loan", "kind": "LIABILITY", "name": "Nova Mortgage", "quoteCcy": "EUR", "isActive": True},
            {"id": "w-old", "kind": "LIABILITY", "name": "Luna Loan", "quoteCcy": "EUR", "isActive": False},
            {"id": "w-novalue", "kind": "LIABILITY", "name": "Empty", "quoteCcy": "EUR"},
            {"id": "w-house", "kind": "PROPERTY", "name": "Nova House", "quoteCcy": "EUR"},
        ]
        self.q = {
            "w-loan": [{"timestamp": "2026-01-01T00:00:00Z", "close": "150000", "currency": "EUR"},
                       {"timestamp": "2026-11-01T00:00:00Z", "close": "-141234.567", "currency": "EUR"},
                       {"timestamp": "2026-12-01T00:00:00Z", "close": "1", "currency": "USD"}],
            "w-old": [{"timestamp": "2026-03-01T00:00:00Z", "close": "9000", "currency": "EUR"}],
        }

    async def assets(self):
        return self._assets

    async def quote_history(self, asset_id):
        return self.q.get(asset_id, [])


def cli(*argv, src=None, nat=None, ast=None):
    lines = []
    code = run(L.run(list(argv), source=src, native=nat, assets=ast, env=ENV, out=lines.append))
    return code, lines


def test_preview_counts_only_and_writes_nothing():
    src, nat, ast = FakeWf(), MemoryStore(), MemoryAssets()
    code, lines = cli("preview", "--person", "alice", src=src, nat=nat, ast=ast)
    assert code == 0 and "liabilities_new=2" in lines[0] and "skipped_no_value=1" in lines[0] and "quotes_in_another_currency_ignored=1" in lines[0]
    assert "Nova" not in lines[0] and "141" not in lines[0]
    assert run(nat.accounts("alice")) == []


def test_commit_creates_loan_accounts_with_terms_and_is_idempotent(tmp_path):
    src, nat, ast, rf = FakeWf(), MemoryStore(), MemoryAssets(), str(tmp_path / "r.json")
    code, lines = cli("commit", "--person", "alice", "--expect-liabilities", "2", "--revert-file", rf, src=src, nat=nat, ast=ast)
    assert code == 0 and json.loads(lines[0]) == {"liabilities_added": 2}
    accs = {a.name: a for a in run(nat.accounts("alice"))}
    loan = accs["Nova Mortgage"]
    assert (loan.kind, loan.currency, loan.manual, loan.active, loan.balance, loan.balance_at) == ("loan", "EUR", True, True, -141234.57, date(2026, 11, 1))
    assert loan.source_uid.startswith(L.PREFIX) and "w-loan" not in loan.source_uid and not accs["Luna Loan"].active
    t = run(ast.terms("alice"))[loan.id]
    assert (t.principal_residual, t.residual_as_of, t.rate_annual, t.instalment, t.source) == (141234.57, date(2026, 11, 1), None, None, "manual")
    assert stat.S_IMODE(os.stat(rf).st_mode) == 0o600
    code, lines = cli("commit", "--person", "alice", "--expect-liabilities", "0", "--revert-file", rf, src=src, nat=nat, ast=ast)
    assert code == 0 and json.loads(lines[0]) == {"liabilities_added": 0} and len(run(nat.accounts("alice"))) == 2


def test_commit_refuses_other_numbers_and_never_overwrites(tmp_path):
    src, nat, ast, rf = FakeWf(), MemoryStore(), MemoryAssets(), str(tmp_path / "r.json")
    code, lines = cli("commit", "--person", "alice", "--expect-liabilities", "5", "--revert-file", rf, src=src, nat=nat, ast=ast)
    assert code == 2 and "preview again" in lines[0] and run(nat.accounts("alice")) == []
    assert cli("commit", "--person", "alice", src=src, nat=nat, ast=ast)[0] == 2
    cli("commit", "--person", "alice", "--expect-liabilities", "2", "--revert-file", rf, src=src, nat=nat, ast=ast)
    a = next(x for x in run(nat.accounts("alice")) if x.name == "Nova Mortgage")
    a.name = "Renamed by the person"
    run(nat.save_account(a))
    cli("commit", "--person", "alice", "--expect-liabilities", "0", "--revert-file", rf, src=src, nat=nat, ast=ast)
    assert any(x.name == "Renamed by the person" for x in run(nat.accounts("alice")))


def test_verify_match_then_mismatch_and_revert_switches_off(tmp_path):
    src, nat, ast, rf = FakeWf(), MemoryStore(), MemoryAssets(), str(tmp_path / "r.json")
    assert cli("verify", "--person", "alice", src=src, nat=nat, ast=ast)[0] == 1
    cli("commit", "--person", "alice", "--expect-liabilities", "2", "--revert-file", rf, src=src, nat=nat, ast=ast)
    code, lines = cli("verify", "--person", "alice", "--json", src=src, nat=nat, ast=ast)
    assert code == 0 and json.loads(lines[0])["ok"] is True
    run(nat.set_balance(next(a.id for a in run(nat.accounts("alice")) if a.name == "Nova Mortgage"), -1.0, date(2026, 11, 1), True))
    code, lines = cli("verify", "--person", "alice", "--json", src=src, nat=nat, ast=ast)
    assert code == 1 and json.loads(lines[0])["residual_and_day"] == "MISMATCH"
    code, lines = cli("revert", "--person", "alice", "--revert-file", rf, src=src, nat=nat, ast=ast)
    assert json.loads(lines[0]) == {"would_switch_off": 1, "already_off": 1}
    assert all(a.active or a.name == "Luna Loan" for a in run(nat.accounts("alice")))
    code, lines = cli("revert", "--person", "alice", "--revert-file", rf, "--apply", src=src, nat=nat, ast=ast)
    assert json.loads(lines[0]) == {"switched_off": 1, "already_off": 1} and not any(a.active for a in run(nat.accounts("alice")))


def test_off_when_flags_are_off():
    lines = []
    assert run(L.run(["preview", "--person", "alice"], env={}, out=lines.append)) == 2
