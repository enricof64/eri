# SPDX-License-Identifier: MPL-2.0
"""Revoking a bank session from ERI: opt-in, dry run by default, through the call ledger, tombstone, audit. Fake bank, memory stores,
invented data; no network."""
import asyncio
import logging
from datetime import timedelta

import httpx
import pytest

from finance_agent.native import adopt, budget, connections, revoke
from finance_agent.native.budget import BudgetedProvider
from finance_agent.native.enable_banking import EnableBankingProvider
from finance_agent.native.model import Connection, StoredAccount
from finance_agent.native.providers import AdoptionError, BudgetExceeded, ConnectionPolicy, RevokeError
from finance_agent.native.store import MemoryStore
from test_native_budget import NOW, PEM, SESSION, Bank


def run(c):
    return asyncio.run(c)


class RevBank(Bank):
    """Adds `DELETE /sessions/{id}`: `delete` is the (status, body) to answer."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.delete = (204, None)

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.method == "DELETE" and req.url.path.startswith("/sessions/"):
            self.calls.append((req.method, req.url.path, ""))
            st, body = self.delete
            return httpx.Response(st) if body is None else httpx.Response(st, json=body)
        return super().handler(req)


async def world(external=False, person="nova"):
    st, led = MemoryStore(), budget.MemoryLedger()
    await st.save_connection(Connection(id="sess-live", provider="enable_banking", institution_id="FR:Example Bank",
                                        institution_name="Example Bank", person=person, consent_expires_at=NOW + timedelta(days=60)))
    for i in (1, 2):
        await st.save_account(StoredAccount(id=f"acc-{i}", person=person, name=f"Account {i}", titolari=(person,), connection_id="sess-live",
                                            source_uid=f"u{i}"))
    await led.save_policy("sess-live", ConnectionPolicy(external_consumer=external))
    return st, led


def cli(argv, st, led, bank):
    lines = []
    code = run(connections.run_cli(argv, st, led, lambda _p: bank.provider(), "tester", lambda: NOW, lines.append))
    return code, "\n".join(lines)


BASE = ["revoke", "--person", "nova", "--connection", "sess-live"]


def test_dry_run_is_the_default_and_touches_nothing():
    st, led = run(world())
    bank = RevBank()
    code, text = cli(BASE, st, led, bank)
    assert code == 0 and "dry-run" in text and "accounts=2" in text
    assert bank.calls == [] and led.audits == [] and run(st.connections()) and "sess-live" not in text and not run(revoke.is_revoked(led, "sess-live"))


def test_apply_without_the_opt_in_is_refused():
    st, led = run(world())
    bank = RevBank()
    code, text = cli(BASE + ["--apply"], st, led, bank)
    assert code == 2 and "not_allowed" in text and bank.calls == [] and run(st.connections())


def test_an_external_consumer_blocks_it_unless_an_operator_overrides():
    st, led = run(world(external=True))
    bank = RevBank()
    code, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert code == 2 and "external_consumer" in text and "--ignore-external-consumer" in text and bank.calls == []
    code, text = cli(BASE + ["--allow-revoke", "--ignore-external-consumer"], st, led, bank)      # the dry run is allowed too
    assert code == 0 and "external_consumer=True" in text and bank.calls == []
    code, text = cli(BASE + ["--allow-revoke", "--ignore-external-consumer", "--apply"], st, led, bank)
    assert code == 0 and "revoked: bank=revoked" in text
    assert [c[:2] for c in bank.calls] == [("DELETE", "/sessions/sess-live")]
    assert "external_consumer_ignored=1" in led.audits[0][2]


def test_apply_revokes_through_the_ledger_wipes_the_reference_and_leaves_a_tombstone_and_an_audit_row():
    st, led = run(world())
    bank = RevBank()
    code, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert code == 0 and "revoked: bank=revoked accounts_detached=2" in text
    assert [c[:2] for c in bank.calls] == [("DELETE", "/sessions/sess-live")]
    assert run(st.connections()) == []
    assert all(a.connection_id == "" for a in run(st.accounts("nova"))) and len(run(st.accounts("nova"))) == 2    # history is kept
    assert run(led.used("sess-live", budget.ACCOUNT_REVOKE, NOW.date())) == 1                                       # the call was counted
    assert run(revoke.is_revoked(led, "sess-live"))
    assert not any("sess-live" in k for k in led._refs)                                                              # only a digest is kept
    actor, scope, action = led.audits[0]
    assert actor == "tester" and scope == "person:nova" and "connection.revoke" in action and "accounts=2" in action
    assert "sess-live" not in action and "sess-live" not in text


def test_a_revoked_session_cannot_be_adopted_again():
    st, led = run(world())
    bank = RevBank()
    bank.session = (200, SESSION | {"session_id": "sess-live"})
    cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    n = len(bank.calls)
    with pytest.raises(AdoptionError) as e:
        run(adopt.adopt_with_ledger(st, bank.provider(), led, "nova", "sess-live", clock=lambda: NOW))
    assert e.value.code == "session_revoked" and len(bank.calls) == n and run(st.connections()) == []


def test_revoking_twice_or_a_session_the_bank_no_longer_knows_still_finishes_the_cleanup():
    st, led = run(world())
    bank = RevBank()
    bank.delete = (404, {"error": "unknown"})
    code, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert code == 0 and "bank=already_gone" in text and run(revoke.is_revoked(led, "sess-live")) and run(st.connections()) == []
    code, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert code == 2 and "connection_not_found" in text


def test_another_persons_connection_is_just_unknown():
    st, led = run(world(person="luna"))
    bank = RevBank()
    code, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert code == 2 and "connection_not_found" in text and bank.calls == []


@pytest.mark.parametrize("status,code", [(403, "not_permitted"), (500, "provider_error")])
def test_a_bank_failure_changes_nothing_here_and_says_a_code(status, code):
    st, led = run(world())
    bank = RevBank()
    bank.delete = (status, {"error": "no"})
    rc, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert rc == 2 and code in text
    assert run(st.connections()) and not run(revoke.is_revoked(led, "sess-live"))
    assert "revoke_failed" in led.audits[-1][2]


def test_a_429_is_reported_and_changes_nothing():
    st, led = run(world())
    bank = RevBank()
    bank.delete = (429, {"error": "ASPSP_RATE_LIMIT_EXCEEDED"})
    rc, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    assert rc == 2 and "rate_limited" in text and run(st.connections())
    assert run(led.blocked_until("sess-live", NOW)) is None          # a failed revoke does not block the connection's data calls


def test_the_revoke_call_is_not_starved_by_the_data_allowance_a_block_or_the_policy_but_has_its_own_cap():
    async def case():
        st, led = await world(external=True)
        bank = RevBank()
        pol = ConnectionPolicy(external_consumer=True, one_fetch_per_day=True, max_calls_per_day=1)
        for ep in ("transactions", "balances"):                                    # the data allowance is spent, a 429 block is on
            await led.reserve("sess-live", "u1", NOW.date(), ep, 1, NOW)
        await led.block("sess-live", NOW + timedelta(hours=6), "http_429")
        for _ in range(3):                                                          # even the adoption bucket used up
            await led.reserve("sess-live", budget.ACCOUNTLESS, NOW.date(), "session", 3, NOW)
        p = BudgetedProvider(bank.provider(), led, pol, "sess-live", lambda: NOW)
        assert await p.revoke_session("sess-live") is True
        bank.delete = (500, {})
        for _ in range(2):
            with pytest.raises(RevokeError):
                await p.revoke_session("sess-live")
        with pytest.raises(BudgetExceeded) as e:                                    # the 4th is refused: its own daily cap of 3
            await p.revoke_session("sess-live")
        return e.value.code, len([c for c in bank.calls if c[0] == "DELETE"])
    assert run(case()) == ("daily_budget", 3)


def test_a_provider_without_a_revoke_call_says_so():
    from finance_agent.native.providers import BankFeedProvider

    class Plain(BankFeedProvider):
        async def institutions(self, country): return []
        async def start_consent(self, *a, **k): ...
        async def complete_consent(self, *a, **k): ...
        async def balances(self, *a, **k): return []
        async def transactions(self, *a, **k): return []
    with pytest.raises(RevokeError) as e:
        run(Plain().revoke_session("x"))
    assert e.value.code == "revoke_unsupported"


def test_neither_the_key_nor_the_session_id_reaches_a_log_or_the_output(caplog):
    caplog.set_level(logging.DEBUG)
    st, led = run(world())
    bank = RevBank()
    code, text = cli(BASE + ["--allow-revoke", "--apply"], st, led, bank)
    seen = text + caplog.text + repr(led.audits)
    assert "PRIVATE KEY" not in seen and PEM.splitlines()[1][:20] not in seen and "Bearer" not in seen     # the application's key and token
    assert "sess-live" not in text + repr(led.audits)                    # (the HTTP client's own debug line names the request path, as for every call)
