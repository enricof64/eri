# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §904: the neutral bank-feed interface and the Enable Banking adapter (fake transport, invented data)."""
import asyncio
import base64
import json
from datetime import date

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from finance_agent.native import providers
from finance_agent.native.enable_banking import EnableBankingProvider, make_jwt
from finance_agent.native.model import Connection
from finance_agent.native.providers import ConsentExpired, NotConfigured, ProviderError

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()


def run(coro):
    return asyncio.run(coro)


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Fake:
    def __init__(self):
        self.calls = []
        self.pages = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path, q = request.url.path, dict(request.url.params)
        body = json.loads(request.content) if request.content else {}
        if path == "/aspsps":
            return httpx.Response(200, json={"aspsps": [
                {"name": "Example Bank", "country": "FR", "logo": "https://logos.example/eb.png",
                 "maximum_consent_validity": 15552000}, {"name": "", "country": "FR"}]})
        if path == "/auth":
            return httpx.Response(200, json={"url": "https://bank.example/consent?x=1", "authorization_id": "a1"})
        if path == "/sessions":
            return httpx.Response(200, json={
                "session_id": "sess-9", "aspsp": {"name": "Example Bank", "country": "FR"},
                "access": {"valid_until": "2027-01-10T08:00:00Z"},
                "accounts": [{"uid": "u1", "account_id": {"iban": "FR7600000000000000000001234"}, "name": "Current",
                              "currency": "EUR"},
                             {"uid": "u2", "account_id": {"other": "SAV-0042"}, "product": "Saver", "currency": "EUR",
                              "cash_account_type": "SVGS"}, {"name": "no uid"}]})
        if path.endswith("/balances"):
            return httpx.Response(200, json={"balances": [
                {"balance_type": "ITAV", "balance_amount": {"amount": "99.00", "currency": "EUR"}},
                {"balance_type": "CLBD", "balance_amount": {"amount": "1234.56", "currency": "EUR"},
                 "reference_date": "2026-10-11"}]})
        if path.endswith("/transactions"):
            key = q.get("continuation_key", "")
            return httpx.Response(200, json=self.pages[key])
        return httpx.Response(404, json={"error": "nope"})


def provider(fake):
    c = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return EnableBankingProvider("app-id-1", PEM, client=c, clock=lambda: 1_800_000_000)


def test_jwt_is_rs256_with_the_application_id_as_kid_and_verifies():
    tok = make_jwt("app-id-1", PEM, 1_800_000_000)
    h, p, s = tok.split(".")
    assert json.loads(b64d(h)) == {"typ": "JWT", "alg": "RS256", "kid": "app-id-1"}
    pl = json.loads(b64d(p))
    assert pl["iss"] == "enablebanking.com" and pl["aud"] == "api.enablebanking.com" and pl["exp"] - pl["iat"] == 3600
    KEY.public_key().verify(b64d(s), (h + "." + p).encode(), padding.PKCS1v15(), hashes.SHA256())   # raises if wrong


def test_a_bad_key_is_refused_without_echoing_it():
    with pytest.raises(NotConfigured) as e:
        make_jwt("a", "not a key: " + "".join(["n", "o", "t", "a", "k", "e", "y"]), 1)
    assert "notakey" not in str(e.value)


def test_institutions_carry_the_logo_url_of_the_provider_and_skip_nameless_rows():
    f = Fake()
    out = run(provider(f).institutions("fr"))
    assert [(i.id, i.name, i.country, i.logo_url, i.max_consent_days) for i in out] == [
        ("FR:Example Bank", "Example Bank", "FR", "https://logos.example/eb.png", 180)]
    req = f.calls[0]
    assert req.headers["Authorization"].startswith("Bearer ") and req.url.params["country"] == "FR"


def test_start_consent_asks_for_a_personal_consent_with_a_state_and_a_cap_of_180_days():
    f = Fake()
    st = run(provider(f).start_consent("FR:Example Bank", "FR", "https://eri.example/cb", "state-1", 400))
    body = json.loads(f.calls[0].content)
    assert st.url.startswith("https://bank.example/") and st.state == "state-1"
    assert body["aspsp"] == {"name": "Example Bank", "country": "FR"} and body["psu_type"] == "personal"
    assert body["state"] == "state-1" and body["redirect_url"] == "https://eri.example/cb"
    assert (st.valid_until - __import__("datetime").datetime.now(__import__("datetime").timezone.utc)).days in (179, 180)


def test_complete_consent_keeps_only_the_last_four_characters_of_the_iban():
    f = Fake()
    conn, accs = run(provider(f).complete_consent("code-1", "carol"))
    assert conn.id == "sess-9" and conn.person == "carol" and conn.institution_name == "Example Bank"
    assert conn.consent_expires_at.year == 2027
    assert [(a.uid, a.mask, a.kind) for a in accs] == [("u1", "1234", "bank"), ("u2", "0042", "savings")]
    assert "FR7600000000000000000001234" not in repr(accs) and "FR7600" not in repr(conn)


def test_balances_prefer_the_closing_booked_balance():
    f = Fake()
    b = run(provider(f).balances(Connection("s", "enable_banking", "", "", "carol"), "u1"))
    assert b[0].amount == 1234.56 and b[0].as_of == date(2026, 10, 11) and b[1].amount == 99.0


def test_transactions_follow_the_continuation_key_and_sign_debits_negative():
    f = Fake()
    f.pages = {
        "": {"transactions": [
            {"entry_reference": "e1", "transaction_amount": {"amount": "12.50", "currency": "EUR"},
             "credit_debit_indicator": "DBIT", "booking_date": "2026-10-02", "creditor": {"name": "Cafe"},
             "remittance_information": ["CARD", "CAFE"], "status": "BOOK"},
            {"transaction_amount": {"amount": "5", "currency": "EUR"}, "credit_debit_indicator": "DBIT",
             "booking_date": "2026-10-03", "status": "PDNG"}], "continuation_key": "k2"},
        "k2": {"transactions": [
            {"entry_reference": "e2", "transaction_amount": {"amount": "3000.00", "currency": "EUR"},
             "credit_debit_indicator": "CRDT", "value_date": "2026-10-01", "debtor": {"name": "ACME"},
             "note": "salary", "status": "BOOK"},
            {"transaction_amount": {"amount": "x"}, "credit_debit_indicator": "CRDT", "booking_date": "2026-10-01"}]}}
    out = run(provider(f).transactions(Connection("s", "enable_banking", "", "", "carol"), "u1", date(2026, 9, 1),
                                       date(2026, 10, 12)))
    assert [(t.uid, t.amount, t.counterparty, t.description, t.booked_at) for t in out] == [
        ("e1", -12.5, "Cafe", "CARD CAFE", date(2026, 10, 2)), ("e2", 3000.0, "ACME", "salary", date(2026, 10, 1))]
    q = dict(f.calls[0].url.params)
    assert q["date_from"] == "2026-09-01" and q["transaction_status"] == "BOOK" and "continuation_key" not in q
    assert dict(f.calls[1].url.params)["continuation_key"] == "k2"


@pytest.mark.parametrize("status,body,exc", [(401, {"error": "EXPIRED_SESSION"}, ConsentExpired),
                                             (403, {"message": "session closed"}, ConsentExpired),
                                             (429, {}, ProviderError), (500, {"error": "boom"}, ProviderError)])
def test_errors_are_classified_and_never_carry_the_credentials(status, body, exc):
    c = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))
    p = EnableBankingProvider("app-id-1", PEM, client=c)
    with pytest.raises(exc) as e:
        run(p.balances(Connection("s", "enable_banking", "", "", "carol"), "u1"))
    assert "app-id-1" not in str(e.value) and "Bearer" not in str(e.value)


def test_an_unreachable_service_is_a_provider_error():
    def boom(request):
        raise httpx.ConnectError("no route", request=request)
    p = EnableBankingProvider("a", PEM, client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(ProviderError):
        run(p.institutions("FR"))


def test_the_registry_builds_a_provider_from_files_and_knows_the_others_are_missing(tmp_path):
    kf = tmp_path / "key.pem"
    kf.write_text(PEM)
    idf = tmp_path / "id"
    idf.write_text("app-from-file\n")
    p = providers.build("enable_banking", {"FINANCE_EB_APP_ID_FILE": str(idf), "FINANCE_EB_KEY_FILE": str(kf)})
    assert isinstance(p, EnableBankingProvider) and p.app_id == "app-from-file" and p.id in providers.available()
    with pytest.raises(NotConfigured):
        providers.build("enable_banking", {})                       # no credentials
    with pytest.raises(NotConfigured) as e:
        providers.build("powens", {})                               # not implemented: the place is kept
    assert "enable_banking" in str(e.value)


def test_the_provider_interface_is_what_a_second_provider_must_implement():
    missing = providers.BankFeedProvider.__abstractmethods__
    assert missing == {"institutions", "start_consent", "complete_consent", "balances", "transactions"}
