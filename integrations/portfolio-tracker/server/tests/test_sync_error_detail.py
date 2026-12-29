# SPDX-License-Identifier: MPL-2.0
"""A failed bank call is stored with its real class: HTTP status, the call that failed and the provider's documented error enum,
never the provider's own text. A neutral pass (deferred) does not erase it. Invented data, fake transport."""
import asyncio
from datetime import date, datetime, timezone

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from finance_agent.native import syncjob
from finance_agent.native.enable_banking import EnableBankingProvider
from finance_agent.native.model import Connection
from finance_agent.native.providers import BudgetExceeded, ProviderError, error_code
from finance_agent.native.sync import SyncReport, _words

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
CANARY = "ZX-CANARY-4417"


def run(c):
    return asyncio.run(c)


def _provider(status, body):
    t = httpx.MockTransport(lambda req: httpx.Response(status, json=body))
    return EnableBankingProvider("app", PEM, client=httpx.AsyncClient(transport=t), clock=lambda: 1_800_000_000)


def _tx_error(status, body):
    p = _provider(status, body)
    conn = Connection(id="s", provider="enable_banking", institution_id="FR:X", institution_name="X", person="carol")
    with pytest.raises(ProviderError) as ei:
        run(p.transactions(conn, "u1", date(2026, 12, 1), date(2026, 12, 2)))
    return ei.value


def test_enable_banking_error_carries_status_endpoint_and_the_documented_enum():
    e = _tx_error(400, {"code": 400, "error": "WRONG_TRANSACTIONS_PERIOD", "message": CANARY})
    assert error_code(e) == "provider_error:400:transactions:WRONG_TRANSACTIONS_PERIOD"
    assert CANARY not in error_code(e) and CANARY not in str(e)


def test_a_free_text_error_field_is_not_kept():
    e = _tx_error(400, {"error": "bad key " + CANARY})
    assert error_code(e) == "provider_error:400:transactions"
    e = _tx_error(502, {"error": "lower_case_enum"})
    assert error_code(e) == "provider_error:502:transactions"


def test_a_body_that_is_not_an_object_still_gives_status_and_endpoint():
    e = _tx_error(400, ["x"])
    assert error_code(e) == "provider_error:400:transactions"


def test_old_codes_are_unchanged():
    e = ProviderError("x")
    e.status = 500
    assert error_code(e) == "provider_error:500"
    assert error_code(ProviderError("x")) == "provider_error"


def test_the_card_text_reads_the_longer_code():
    w = _words("provider_error:400:transactions:WRONG_TRANSACTIONS_PERIOD")
    assert "400, transactions, WRONG_TRANSACTIONS_PERIOD" in w


def test_classify_keeps_the_detail_but_stays_a_failure():
    rep = SyncReport()
    rep.errors.append("Example Bank: provider_error:400:transactions:WRONG_TRANSACTIONS_PERIOD")
    code, cls = syncjob.classify(rep, None)
    assert code == "provider_error" and code in syncjob.FAILURES
    assert cls == "provider_error:400:transactions:WRONG_TRANSACTIONS_PERIOD"
    rep.errors[:] = ["Example Bank: boom"]
    assert syncjob.classify(rep, None) == ("provider_error", "provider_error")


def test_a_deferred_pass_does_not_erase_the_stored_class_and_a_success_clears_it():
    from test_syncjob import Bank, Notices, NOW, TODAY, passer, world
    from datetime import timedelta
    from finance_agent.native.budget import MemoryLedger

    async def go():
        st, ss, led, n = await world(), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        e = ProviderError("x")
        e.status, e.endpoint = 400, "transactions"
        Bank.fail = e
        await passer(st, ss, led, n, NOW, force=True)
        first = dict(await ss.get("sess-1"))
        Bank.fail = BudgetExceeded("daily_budget")                                  # the guard refuses: a deferred pass
        await passer(st, ss, led, n, NOW + timedelta(hours=1), force=True)
        Bank.fail = None
        second = dict(await ss.get("sess-1"))
        await passer(st, ss, led, n, NOW + timedelta(days=1), force=True)
        return first, second, dict(await ss.get("sess-1"))
    first, second, third = run(go())
    assert first["last_error_class"] == "provider_error:400:transactions"
    assert second["last_result"] == "deferred" and second["last_error_class"] == "provider_error:400:transactions"
    assert third["last_result"] == "ok" and third["last_error_class"] == ""
