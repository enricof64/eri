# SPDX-License-Identifier: MPL-2.0
"""SPEC §910: the Powens adapter of the neutral bank feed (fake transport, invented data)."""
import asyncio
import json
import os
import stat
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from finance_agent.native import providers
from finance_agent.native.model import Connection
from finance_agent.native.powens import FileVault, MemoryVault, PowensProvider
from finance_agent.native.providers import ConsentExpired, NotConfigured, ProviderError

BASE = "https://demo.biapi.pro/2.0"


def run(coro):
    return asyncio.run(coro)


class Fake:
    def __init__(self):
        self.calls = []
        self.conn_state = None
        self.expire = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path, q = request.url.path, dict(request.url.params)
        auth = request.headers.get("Authorization", "")
        if path == "/2.0/connectors":
            return httpx.Response(200, json={"connectors": [
                {"uuid": "c-1", "name": "Example Bank", "country_codes": ["FR"], "logo": "https://logos.example/p.png"},
                {"uuid": "c-2", "name": "Elsewhere Bank", "country_codes": ["DE"]},
                {"uuid": "c-3", "name": "Hidden", "country_codes": ["FR"], "hidden": True},
                {"uuid": "", "name": "No id", "country_codes": ["FR"]}]})
        if path == "/2.0/auth/token/access":
            body = json.loads(request.content)
            if body.get("code") != "good-code":
                return httpx.Response(400, json={"code": "invalid_grant", "description": "bad code"})
            return httpx.Response(200, json={"access_token": "tok-secret-1", "id_user": 77})
        if path == "/2.0/auth/init":
            body = json.loads(request.content)
            if body.get("client_secret") != "csecret-1":
                return httpx.Response(401, json={"code": "unauthorized"})
            return httpx.Response(200, json={"auth_token": "tok-secret-1", "type": "permanent", "id_user": 77})
        if not auth.startswith("Bearer tok-secret-"):
            return httpx.Response(401, json={"code": "unauthorized"})
        if path == "/2.0/auth/token/code":
            return httpx.Response(200, json={"code": "webview-code-1", "type": "singleAccess"})
        if path == "/2.0/users/me/connections":
            return httpx.Response(200, json={"connections": [
                {"id": 5, "connector": {"uuid": "c-1", "name": "Example Bank", "country": "FR"},
                 "expire": "2027-02-01T00:00:00Z"}]})
        if path == "/2.0/users/me/connections/5":
            return httpx.Response(200, json={"id": 5, "state": self.conn_state, "expire": self.expire})
        if path == "/2.0/users/me/connections/5/accounts":
            return httpx.Response(200, json={"accounts": [
                {"id": 11, "name": "Current", "iban": "FR7600000000000000000001234", "currency": {"id": "EUR"}, "type": "checking"},
                {"id": 12, "name": "Saver", "number": "SAV-0042", "currency": {"id": "EUR"}, "type": "savings"},
                {"id": 13, "name": "Old", "disabled": "2020-01-01", "type": "checking"},
                {"id": 14, "name": "Brokerage", "type": "market", "currency": {"id": "USD"}}]})
        if path in ("/2.0/users/me/accounts/11", "/2.0/users/me/accounts/14"):
            cur = "EUR" if path.endswith("11") else "USD"
            return httpx.Response(200, json={"id": 11, "balance": 1234.56, "currency": {"id": cur},
                                             "last_update": "2026-10-11 07:30:00"})
        if path == "/2.0/users/me/accounts/11/transactions":
            if q.get("page") == "2":
                return httpx.Response(200, json={"transactions": [
                    {"id": 3, "date": "2026-10-01", "value": 3000.0, "wording": "ACME SALARY", "original_wording": "VIR ACME SALARY"},
                    {"id": 4, "date": "2026-10-01", "value": "x", "wording": "bad"}]})
            return httpx.Response(200, json={"transactions": [
                {"id": 1, "date": "2026-10-02", "value": -12.5, "simplified_wording": "Cafe", "original_wording": "CARD CAFE 02/10"},
                {"id": 2, "date": "2026-10-03", "value": -5, "wording": "pending", "coming": True},
                {"id": 9, "date": "2026-10-03", "value": -5, "wording": "gone", "deleted": "2026-10-04"}],
                "_links": {"next": {"href": BASE + "/users/me/accounts/11/transactions?page=2"}}})
        return httpx.Response(404, json={"code": "nope"})


def make(fake, vault=None):
    c = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return PowensProvider("demo", "cid-1", "csecret-1", vault if vault is not None else MemoryVault(), client=c)


def conn(user="77"):
    return Connection(f"{user}:5", "powens", "FR:c-1", "Example Bank", "carol")


def test_institutions_use_the_connector_uuid_and_keep_the_logo_url_of_the_provider():
    out = run(make(Fake()).institutions("fr"))
    assert [(i.id, i.name, i.country, i.logo_url) for i in out] == [("FR:c-1", "Example Bank", "FR", "https://logos.example/p.png")]


def test_start_consent_creates_the_user_binds_it_to_the_state_and_hands_the_webview_a_code():
    f, v = Fake(), MemoryVault()
    st = run(make(f, v).start_consent("FR:c-1", "FR", "https://eri.example/cb", "st-1", 90))
    u = urlparse(st.url)
    q = parse_qs(u.query)
    assert u.netloc == "webview.powens.com" and q["client_id"] == ["cid-1"] and q["state"] == ["st-1"]
    assert q["redirect_uri"] == ["https://eri.example/cb"] and q["connector_uuids"] == ["c-1"] and q["domain"] == ["demo.biapi.pro"]
    assert q["code"] == ["webview-code-1"] and st.valid_until is None
    assert "csecret-1" not in st.url and "tok-secret-1" not in st.url           # the user token never travels in the address
    assert [c.url.path for c in f.calls] == ["/2.0/auth/init", "/2.0/auth/token/code"]
    assert v.get("77") == "tok-secret-1" and v.get("link:st-1") == "77"


def test_a_refused_user_creation_is_a_clean_provider_error():
    class Bad(Fake):
        def handler(self, request):
            return httpx.Response(500, json={"code": "boom"})
    with pytest.raises(ProviderError):
        run(make(Bad()).start_consent("FR:c-1", "FR", "https://eri.example/cb", "st-1", 90))


# The callback shapes (never observed live): `connection_id` alone, `connection_id` + `state`, a `code` (anonymous user).
def test_callback_with_only_a_connection_id_finishes_from_the_user_bound_at_start():
    f, v = Fake(), MemoryVault()
    p = make(f, v)
    run(p.start_consent("FR:c-1", "FR", "https://eri.example/cb", "st-1", 90))
    c, accs = run(p.complete_callback("", "5", "st-1", "carol"))
    assert c.id == "77:5" and c.provider == "powens" and c.person == "carol" and len(accs) == 3
    assert v.get("link:st-1") == ""                                             # single use
    with pytest.raises(ProviderError):
        run(p.complete_callback("", "5", "st-1", "carol"))                      # replay: nothing bound any more


def test_callback_naming_another_connection_than_the_user_has_is_refused():
    f, v = Fake(), MemoryVault()
    p = make(f, v)
    run(p.start_consent("FR:c-1", "FR", "https://eri.example/cb", "st-1", 90))
    with pytest.raises(ProviderError):
        run(p.complete_callback("", "999", "st-1", "carol"))


def test_callback_with_a_code_and_no_bound_user_still_exchanges_it():
    f, v = Fake(), MemoryVault()
    c, _ = run(make(f, v).complete_callback("good-code", "5", "st-unbound", "carol"))
    assert c.id == "77:5" and v.get("77") == "tok-secret-1"


def test_callback_with_nothing_usable_is_an_error():
    with pytest.raises(ProviderError):
        run(make(Fake()).complete_callback("", "", "st-x", "carol"))


def test_complete_consent_exchanges_the_code_vaults_the_token_and_keeps_four_characters():
    f, v = Fake(), MemoryVault()
    c, accs = run(make(f, v).complete_consent("good-code", "carol"))
    assert c.id == "77:5" and c.person == "carol" and c.institution_name == "Example Bank" and c.consent_expires_at.year == 2027
    assert [(a.uid, a.mask, a.kind, a.currency) for a in accs] == [
        ("11", "1234", "bank", "EUR"), ("12", "0042", "savings", "EUR"), ("14", "", "investment", "USD")]
    assert v.get("77") == "tok-secret-1"
    assert "tok-secret-1" not in repr(c) + repr(accs) and "FR7600" not in repr(accs)


def test_a_bad_code_is_a_provider_error_not_a_lapsed_consent_and_leaks_nothing():
    with pytest.raises(ProviderError) as e:
        run(make(Fake()).complete_consent("nope", "carol"))
    assert not isinstance(e.value, ConsentExpired) and "csecret-1" not in str(e.value)


def test_balances_read_the_account_and_date_it():
    f, v = Fake(), MemoryVault()
    v.put("77", "tok-secret-1")
    b = run(make(f, v).balances(conn(), "11"))
    assert [(x.amount, x.currency, x.as_of) for x in b] == [(1234.56, "EUR", date(2026, 10, 11))]


def test_transactions_follow_the_next_link_skip_pending_and_deleted_and_use_the_account_currency():
    f, v = Fake(), MemoryVault()
    v.put("77", "tok-secret-1")
    out = run(make(f, v).transactions(conn(), "11", date(2026, 9, 1), date(2026, 10, 12)))
    assert [(t.uid, t.amount, t.booked_at, t.description, t.currency) for t in out] == [
        ("1", -12.5, date(2026, 10, 2), "CARD CAFE 02/10", "EUR"),
        ("3", 3000.0, date(2026, 10, 1), "VIR ACME SALARY", "EUR")]
    first = [c for c in f.calls if c.url.path.endswith("/transactions")][0]
    assert dict(first.url.params)["min_date"] == "2026-09-01" and dict(first.url.params)["max_date"] == "2026-10-12"


def test_a_relative_next_link_works_and_a_connection_needing_the_person_reads_no_rows():
    f, v = Fake(), MemoryVault()
    v.put("77", "tok-secret-1")
    orig = f.handler

    def rel(request):
        r = orig(request)
        if request.url.path.endswith("/transactions") and not request.url.params.get("page"):
            d = json.loads(r.content)
            d["_links"]["next"]["href"] = "/2.0/users/me/accounts/11/transactions?page=2"
            return httpx.Response(200, json=d)
        return r
    p = PowensProvider("demo", "cid-1", "csecret-1", v, client=httpx.AsyncClient(transport=httpx.MockTransport(rel)))
    assert len(run(p.transactions(conn(), "11", date(2026, 9, 1), date(2026, 10, 12)))) == 2
    f.conn_state = "SCARequired"
    with pytest.raises(ConsentExpired):
        run(p.transactions(conn(), "11", date(2026, 9, 1), date(2026, 10, 12)))


def test_a_pagination_link_to_another_domain_is_refused():
    f, v = Fake(), MemoryVault()
    v.put("77", "tok-secret-1")
    orig = f.handler

    def evil(request):
        if request.url.path.endswith("/transactions"):
            return httpx.Response(200, json={"transactions": [], "_links": {"next": {"href": "https://evil.example/steal"}}})
        return orig(request)
    p = PowensProvider("demo", "cid-1", "csecret-1", v, client=httpx.AsyncClient(transport=httpx.MockTransport(evil)))
    with pytest.raises(ProviderError):
        run(p.transactions(conn(), "11", date(2026, 9, 1), date(2026, 10, 12)))
    assert all(c.url.host != "evil.example" for c in f.calls)


@pytest.mark.parametrize("state", ["SCARequired", "webauthRequired", "wrongpass", "actionNeeded"])
def test_a_connection_that_needs_the_person_is_an_expired_consent(state):
    f, v = Fake(), MemoryVault()
    v.put("77", "tok-secret-1")
    f.conn_state = state
    with pytest.raises(ConsentExpired):
        run(make(f, v).balances(conn(), "11"))


def test_a_past_expiry_date_is_an_expired_consent():
    f, v = Fake(), MemoryVault()
    v.put("77", "tok-secret-1")
    f.expire = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with pytest.raises(ConsentExpired):
        run(make(f, v).balances(conn(), "11"))


def test_an_unknown_user_token_or_a_401_means_link_again():
    with pytest.raises(ConsentExpired):
        run(make(Fake()).balances(conn("99"), "11"))
    v = MemoryVault()
    v.put("77", "wrong")
    with pytest.raises(ConsentExpired):
        run(make(Fake(), v).transactions(conn(), "11", date(2026, 9, 1), date(2026, 10, 1)))


def test_an_unreachable_service_is_a_provider_error():
    def boom(request):
        raise httpx.ConnectError("no route", request=request)
    p = PowensProvider("demo", "c", "s", MemoryVault(), client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(ProviderError):
        run(p.institutions("FR"))


def test_the_file_vault_is_private_and_atomic(tmp_path):
    path = tmp_path / "vault.json"
    v = FileVault(str(path))
    assert v.get("1") == ""
    v.put("1", "a")
    v.put("2", "b")
    assert v.get("1") == "a" and v.get("2") == "b"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and not [p for p in os.listdir(tmp_path) if p.startswith(".powens-")]


def test_the_registry_builds_powens_from_files_and_refuses_without_credentials(tmp_path):
    cid, sec = tmp_path / "id", tmp_path / "sec"
    cid.write_text("cid-file\n")
    sec.write_text("sec-file\n")
    env = {"FINANCE_POWENS_DOMAIN": "demo", "FINANCE_POWENS_CLIENT_ID_FILE": str(cid),
           "FINANCE_POWENS_CLIENT_SECRET_FILE": str(sec), "FINANCE_POWENS_TOKEN_FILE": str(tmp_path / "t.json")}
    p = providers.build("powens", env)
    assert isinstance(p, PowensProvider) and p.client_id == "cid-file" and "powens" in providers.available()
    assert p.base == "https://demo.biapi.pro/2.0"
    for missing in ("FINANCE_POWENS_DOMAIN", "FINANCE_POWENS_CLIENT_ID_FILE", "FINANCE_POWENS_CLIENT_SECRET_FILE",
                    "FINANCE_POWENS_TOKEN_FILE"):
        with pytest.raises(NotConfigured):
            providers.build("powens", {k: v for k, v in env.items() if k != missing})
