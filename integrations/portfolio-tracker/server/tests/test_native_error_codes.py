# SPDX-License-Identifier: MPL-2.0
"""Provider failures are stored and shown as CODES, never as the provider's own free text (which may echo identifiers).
Every name, id and text here is invented."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from finance_agent.native.enable_banking import EnableBankingProvider
from finance_agent.native.model import Connection, StoredAccount
from finance_agent.native.powens import MemoryVault, PowensProvider
from finance_agent.native.providers import (AdoptionError, ConsentExpired, NotConfigured, ProviderError, RateLimited, error_code)
from finance_agent.native.store import MemoryStore
from finance_agent.native.sync import health_cards, sync_all

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
ECHO = "account uid ACC-777 for Nova Example failed"          # what an invented provider might echo back
NOW = datetime(2026, 10, 1, 8, 0, tzinfo=timezone.utc)
TODAY = date(2026, 10, 1)


def run(c):
    return asyncio.run(c)


def eb(status, key="error"):
    h = lambda req: httpx.Response(status, json={key: ECHO})  # noqa: E731
    return EnableBankingProvider("app", PEM, client=httpx.AsyncClient(transport=httpx.MockTransport(h)), clock=lambda: 1_800_000_000)


def test_error_code_is_a_stable_class_plus_the_status():
    assert error_code(ConsentExpired("x")) == "consent_expired" and error_code(RateLimited("x")) == "rate_limited"
    assert error_code(NotConfigured("needs FINANCE_X")) == "provider_unconfigured"
    assert error_code(AdoptionError("session_not_found", "free words")) == "session_not_found"
    assert error_code(ProviderError("anything")) == "provider_error"
    e = ProviderError("anything")
    e.status = 502
    assert error_code(e) == "provider_error:502"
    assert error_code(ValueError("x")) == "provider_error"


@pytest.mark.parametrize("status", [400, 404, 500, 502])
def test_enable_banking_never_puts_the_providers_text_in_the_error(status):
    with pytest.raises(ProviderError) as e:
        run(eb(status).institutions("FR"))
    assert ECHO not in str(e.value) and "ACC-777" not in str(e.value) and error_code(e.value) == f"provider_error:{status}"


def test_powens_never_puts_the_providers_text_in_the_error():
    h = lambda req: httpx.Response(500, json={"description": ECHO})  # noqa: E731
    p = PowensProvider("demo", "cid-1", "csecret-1", MemoryVault(), client=httpx.AsyncClient(transport=httpx.MockTransport(h)))
    with pytest.raises(ProviderError) as e:
        run(p.institutions("FR"))
    assert ECHO not in str(e.value) and error_code(e.value) == "provider_error:500"


def test_a_failed_sync_stores_the_code_in_the_connection_the_health_and_the_report_and_never_the_text():
    class Bad(EnableBankingProvider):
        pass
    prov = eb(500)

    async def go():
        st = MemoryStore()
        await st.save_connection(Connection(id="sess-1", provider="enable_banking", institution_id="FR:Example Bank",
                                            institution_name="Example Bank", person="nova", consent_expires_at=NOW + timedelta(days=30)))
        await st.save_account(StoredAccount(id="acc-1", person="nova", name="Current", connection_id="sess-1", source_uid="u1", titolari=("nova",)))
        rep = await sync_all(st, lambda pid: prov, TODAY, now=NOW)
        conn = (await st.connections())[0]
        h = await st.health(["acc-1"])
        cards = await health_cards(st, "nova", TODAY, NOW)
        return rep, conn, h, cards
    rep, conn, h, cards = run(go())
    everything = " ".join(rep.errors + [conn.last_error] + [x.note for x in h] + [c.detail for c in cards])
    assert "ACC-777" not in everything and "Nova Example" not in everything
    assert conn.last_error == "provider_error:500:transactions" and h[0].note == "provider_error:500:transactions"
    assert cards and "code 500" in cards[0].detail
