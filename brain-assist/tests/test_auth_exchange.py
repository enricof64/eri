# SPDX-License-Identifier: MPL-2.0
"""«Accedi con Pocket ID» (SPEC §94): provider registry, id_token verification
against a fake JWKS, fail-closed mapping, and the exchange/logout routes."""
import base64
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from assist import auth_exchange, auth_providers

ISS = "https://idp.test"
CID = "eri-apps-client"
SUB_ERIN = "1b6c-erin"
SUB_STRANGER = "9f00-nobody"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _int(n: int) -> str:
    return _b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))


RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk_rsa(key, kid):
    n = key.public_key().public_numbers()
    return {"kty": "RSA", "kid": kid, "alg": "RS256", "use": "sig", "n": _int(n.n), "e": _int(n.e)}


def _jwk_ec(key, kid):
    n = key.public_key().public_numbers()
    return {"kty": "EC", "kid": kid, "crv": "P-256", "alg": "ES256",
            "x": _b64(n.x.to_bytes(32, "big")), "y": _b64(n.y.to_bytes(32, "big"))}


def sign(claims, key=RSA_KEY, kid="k1", alg="RS256", header=None):
    h = {"alg": alg, "typ": "JWT", "kid": kid, **(header or {})}
    si = f"{_b64(json.dumps(h).encode())}.{_b64(json.dumps(claims).encode())}".encode()
    if alg == "RS256":
        sig = key.sign(si, padding.PKCS1v15(), hashes.SHA256())
    elif alg == "ES256":
        r, s = decode_dss_signature(key.sign(si, ec.ECDSA(hashes.SHA256())))
        sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    else:
        sig = b""
    return f"{si.decode()}.{_b64(sig)}"


def claims(**over):
    now = int(time.time())
    c = {"iss": ISS, "aud": CID, "sub": SUB_ERIN, "iat": now, "exp": now + 300,
         "email": "erin@example.test", "email_verified": True}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


@pytest.fixture
def idp(fake, monkeypatch):
    """A fake OIDC provider at idp.test, the default (Pocket ID) provider
    configured through the env shortcut, erin mapped by sub."""
    state = {"keys": [_jwk_rsa(RSA_KEY, "k1"), _jwk_ec(EC_KEY, "e1")], "jwks_hits": 0}

    def disco(req):
        return httpx.Response(200, json={
            "issuer": ISS, "jwks_uri": f"{ISS}/jwks", "authorization_endpoint": f"{ISS}/authorize",
            "token_endpoint": f"{ISS}/token", "device_authorization_endpoint": f"{ISS}/device"})

    def jwks(req):
        state["jwks_hits"] += 1
        return httpx.Response(200, json={"keys": state["keys"]})

    fake.routes["GET idp.test/.well-known/openid-configuration"] = disco
    fake.routes["GET idp.test/jwks"] = jwks
    monkeypatch.delenv("ERI_AUTH_PROVIDERS", raising=False)
    monkeypatch.delenv("ERI_AUTH_PROVIDERS_FILE", raising=False)
    monkeypatch.setenv("ERI_APP_OIDC_CLIENT_ID", CID)
    monkeypatch.setenv("ERI_APP_OIDC_ISSUER", ISS)
    monkeypatch.setenv("OIDC_SUB_MAP", f"{SUB_ERIN}=erin+assistant,other-sub=cleo")
    auth_providers.reset()
    auth_exchange.reset()
    yield state
    auth_providers.reset()
    auth_exchange.reset()


@pytest.fixture
def mint(fake):
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append((req, body))
        return httpx.Response(200, json={"token": "sbmcp_" + "m" * 48, "id": 7, "name": body["name"],
                                         "user_scope": "erin+family", "expires_at": "2027-10-20T00:00:00+00:00"})

    fake.routes["POST mem0/v1/app-login/mint"] = handler
    return seen


def exchange(client, token, **body):
    return client.post("/v1/auth/exchange", json={
        "provider": "pocket-id", "id_token": token,
        "device": {"kind": "app", "name": "Pixel 9", "app": "brain"}, **body})


# ── provider registry ───────────────────────────────────────────────────────

def test_default_provider_is_pocket_id_and_lists_no_secret(client, idp):
    r = client.get("/v1/auth/providers")
    assert r.status_code == 200
    d = r.json()
    assert d["default"] == "pocket-id"
    p = d["providers"][0]
    assert p["name"] == "Pocket ID" and p["client_id"] == CID and p["issuer"] == ISS
    assert p["flows"] == ["device", "pkce"]
    assert p["device_authorization_endpoint"] == f"{ISS}/device"
    assert "map" not in p and "OIDC_SUB_MAP" not in r.text and SUB_ERIN not in r.text


def test_other_providers_by_config_alone(client, idp, monkeypatch):
    monkeypatch.setenv("ERI_AUTH_PROVIDERS", json.dumps([
        {"id": "keycloak", "name": "Acme Care SSO", "issuer": "https://kc.example.test/realms/acme",
         "client_id": "eri", "flows": ["pkce"], "map": {"claim": "email", "registry": True}},
        {"id": "pocket-id", "issuer": ISS, "client_id": CID}]))
    r = client.get("/v1/auth/providers").json()
    assert [p["id"] for p in r["providers"]] == ["keycloak", "pocket-id"]
    assert r["providers"][0]["flows"] == ["pkce"]
    assert "device_authorization_endpoint" not in r["providers"][0]   # discovery unreachable


@pytest.mark.parametrize("bad", [
    [{"id": "x", "issuer": "http://plain.test", "client_id": "c"}],          # not https
    [{"id": "x", "issuer": ISS}],                                           # no client
    [{"id": "x", "issuer": ISS, "client_id": "c", "algorithms": ["HS256"]}],
    [{"id": "x", "issuer": ISS, "client_id": "c", "map": {"claim": "email"}}],  # e-mail w/o registry
    [{"id": "x", "issuer": ISS, "client_id": "c"}, {"id": "x", "issuer": ISS, "client_id": "d"}],
    [{"id": "x", "type": "ldap"}],                                          # no such plugin
    "{not json",
])
def test_broken_configuration_means_no_provider(client, idp, monkeypatch, bad):
    monkeypatch.setenv("ERI_AUTH_PROVIDERS", bad if isinstance(bad, str) else json.dumps(bad))
    assert client.get("/v1/auth/providers").json() == {"providers": [], "default": None}


def test_no_configuration_no_provider(client, idp, monkeypatch):
    monkeypatch.delenv("ERI_APP_OIDC_CLIENT_ID")
    assert client.get("/v1/auth/providers").json()["providers"] == []
    assert exchange(client, sign(claims())).status_code == 404


# ── exchange: the happy path ────────────────────────────────────────────────

def test_exchange_mints_the_device_token(client, idp, mint, caplog):
    tok = sign(claims())
    with caplog.at_level("INFO"):
        r = exchange(client, tok)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["token"].startswith("sbmcp_") and d["user_id"] == "erin"
    assert d["name"] == "app-erin-pixel-9" and d["label"] == "Erin · Pixel 9"
    assert r.headers["cache-control"] == "no-store"
    req, body = mint[0]
    assert req.headers["authorization"] == "Bearer svc"
    assert body == {"user_id": "erin", "name": "app-erin-pixel-9", "provider": "pocket-id",
                    "expires_days": 365, "label": "Pixel 9"}
    assert tok not in caplog.text and d["token"] not in caplog.text and SUB_ERIN not in caplog.text


def test_cli_device_name(client, idp, mint):
    r = client.post("/v1/auth/exchange", json={"provider": "pocket-id", "id_token": sign(claims()),
                                               "device": {"kind": "cli", "name": "pixel9.local"}})
    assert r.status_code == 200
    assert mint[0][1]["name"] == "app-erin-eri-cli-pixel9-local"


def test_es256_key_works_too(client, idp, mint):
    assert exchange(client, sign(claims(), key=EC_KEY, kid="e1", alg="ES256")).status_code == 200


def test_rotated_key_is_fetched_again(client, idp, mint):
    assert exchange(client, sign(claims())).status_code == 200
    idp["keys"].append(_jwk_rsa(OTHER_KEY, "k2"))
    hits = idp["jwks_hits"]
    # the cache was fresh: an unknown kid forces one refetch... once a minute at most
    auth_providers._jwks[f"{ISS}/jwks"] = (time.time() + 3600, time.time() - 120,
                                           auth_providers._jwks[f"{ISS}/jwks"][2])
    assert exchange(client, sign(claims(), key=OTHER_KEY, kid="k2")).status_code == 200
    assert idp["jwks_hits"] == hits + 1


# ── exchange: everything that must fail ─────────────────────────────────────

@pytest.mark.parametrize("tok", [
    lambda: sign(claims(), key=OTHER_KEY),                    # not the provider's key
    lambda: sign(claims(iss="https://evil.test")),
    lambda: sign(claims(aud="another-client")),
    lambda: sign(claims(aud=["another", CID], azp="another")),
    lambda: sign(claims(exp=int(time.time()) - 120)),
    lambda: sign(claims(nbf=int(time.time()) + 600)),
    lambda: sign(claims(iat=int(time.time()) - 3600)),         # too old (max_age_s)
    lambda: sign(claims(sub="")),
    lambda: sign(claims(), alg="none"),
    lambda: sign(claims(), alg="HS256"),
    lambda: sign(claims())[:-4] + "AAAA",
    lambda: "not.a.jwt",
    lambda: "x" * 20,
])
def test_invalid_tokens_are_refused_and_nothing_is_minted(client, idp, mint, tok):
    r = exchange(client, tok())
    assert r.status_code == 401, r.text
    assert r.json()["error"]["code"] == "auth.idp_token_invalid"
    assert mint == []


def test_hmac_with_the_public_key_is_refused(client, idp, mint):
    import hmac as _h
    pem = RSA_KEY.public_key().public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo)
    h = _b64(json.dumps({"alg": "HS256", "kid": "k1"}).encode())
    p = _b64(json.dumps(claims()).encode())
    sig = _b64(_h.new(pem, f"{h}.{p}".encode(), "sha256").digest())
    assert exchange(client, f"{h}.{p}.{sig}").status_code == 401
    assert mint == []


def test_a_token_is_exchanged_once(client, idp, mint):
    tok = sign(claims())
    assert exchange(client, tok).status_code == 200
    r = exchange(client, tok)
    assert r.status_code == 401 and len(mint) == 1


def test_nonce_must_match_when_sent(client, idp, mint):
    assert exchange(client, sign(claims(nonce="n-1")), nonce="n-2").status_code == 401
    assert exchange(client, sign(claims(nonce="n-1")), nonce="n-1").status_code == 200


def test_unknown_sub_gets_nothing(client, idp, mint):
    r = exchange(client, sign(claims(sub=SUB_STRANGER)))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "auth.identity_unknown"
    assert mint == []


def test_sub_map_ignores_the_email(client, idp, mint, fake):
    """A matching, verified e-mail does not help an unmapped sub: one source per provider."""
    fake.routes["GET mem0/v1/users/by-email/erin@example.test"] = \
        lambda req: httpx.Response(200, json={"user_id": "erin"})
    assert exchange(client, sign(claims(sub=SUB_STRANGER))).status_code == 403
    assert mint == []


def test_email_mapping_needs_a_verified_address(client, idp, mint, fake, monkeypatch):
    monkeypatch.setenv("ERI_AUTH_PROVIDERS", json.dumps([
        {"id": "pocket-id", "issuer": ISS, "client_id": CID, "map": {"claim": "email", "registry": True}}]))
    looked = []
    fake.routes["GET mem0/v1/users/by-email/erin@example.test"] = \
        lambda req: looked.append(1) or httpx.Response(200, json={"user_id": "erin"})
    assert exchange(client, sign(claims(email_verified=False))).status_code == 403
    assert exchange(client, sign(claims(email_verified=None))).status_code == 403
    assert looked == [] and mint == []
    assert exchange(client, sign(claims(sub=SUB_STRANGER))).status_code == 200
    assert mint[0][1]["user_id"] == "erin"


def test_group_gate(client, idp, mint, monkeypatch):
    monkeypatch.setenv("ERI_AUTH_PROVIDERS", json.dumps([
        {"id": "pocket-id", "issuer": ISS, "client_id": CID, "require_groups": ["eri"]}]))
    r = exchange(client, sign(claims(groups=["staff"])))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.group_denied"
    assert exchange(client, sign(claims(groups=["staff", "eri"]))).status_code == 200


def test_mem0_refusing_the_user_is_identity_unknown(client, idp, fake):
    fake.routes["POST mem0/v1/app-login/mint"] = lambda req: httpx.Response(403)
    r = exchange(client, sign(claims()))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.identity_unknown"


def test_idp_unreachable_fails_closed(client, idp, mint, fake):
    fake.routes["GET idp.test/jwks"] = lambda req: httpx.Response(500)
    r = exchange(client, sign(claims()))
    assert r.status_code == 503 and mint == []


def test_bad_device_and_missing_token(client, idp, mint):
    assert client.post("/v1/auth/exchange", json={"provider": "pocket-id", "id_token": sign(claims()),
                                                  "device": {"kind": "tv"}}).status_code == 400
    assert client.post("/v1/auth/exchange", json={"provider": "pocket-id"}).status_code == 400
    assert client.post("/v1/auth/exchange", json={"provider": "nope", "id_token": "a.b.c"}).status_code == 404
    assert mint == []


def test_rate_limited(client, idp, mint):
    codes = [exchange(client, "x.y.z").status_code for _ in range(auth_exchange.PER_IP + 1)]
    assert codes[-1] == 429 and codes[0] == 401


# ── non-OIDC plugin ─────────────────────────────────────────────────────────

def test_plugin_type_goes_through_the_same_mapping(client, idp, mint, monkeypatch):
    class Magic:
        def __init__(self, p):
            self.p = p

        async def verify(self, body):
            if body.get("nonce") != "open-sesame":
                from assist.errors import ApiError
                raise ApiError(401, "auth.idp_token_invalid", "no")
            return {"sub": SUB_ERIN}

    auth_providers.register_type("magic", Magic)
    try:
        monkeypatch.setenv("ERI_AUTH_PROVIDERS", json.dumps([
            {"id": "lab", "type": "magic", "map": {"claim": "sub", "env": "OIDC_SUB_MAP"}}]))
        assert client.get("/v1/auth/providers").json()["providers"][0]["type"] == "magic"
        body = {"provider": "lab", "device": {"name": "lab-pc"}}
        assert client.post("/v1/auth/exchange", json={**body, "nonce": "x"}).status_code == 401
        assert client.post("/v1/auth/exchange", json={**body, "nonce": "open-sesame"}).status_code == 200
    finally:
        auth_providers._TYPES.pop("magic", None)


# ── logout ──────────────────────────────────────────────────────────────────

def test_logout_revokes_the_calling_token(client, fake):
    tok = "sbmcp_" + "z" * 48
    fake.add_token(tok, "erin+family", ["erin", "family"], name="app-erin-pixel9")
    seen = []
    fake.routes["POST mem0/v1/app-login/revoke"] = \
        lambda req: seen.append(json.loads(req.content)) or httpx.Response(200, json={"revoked": "app-erin-pixel9"})
    r = client.post("/v1/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and r.json() == {"revoked": "app-erin-pixel9"}
    import hashlib
    assert seen == [{"token_hash": hashlib.sha256(tok.encode()).hexdigest()}]


def test_logout_needs_a_valid_token(client, fake):
    assert client.post("/v1/auth/logout").status_code == 401
    assert client.post("/v1/auth/logout", headers={"Authorization": "Bearer sbmcp_unknown"}).status_code == 401


def test_finance_app_signs_in_and_an_unknown_app_does_not(client, idp, mint):
    """ERI Finance registers its own app id (redirect eri://oauth/callback/finance): same exchange, same token, nothing new."""
    r = exchange(client, sign(claims()), device={"kind": "app", "name": "Pixel 9", "app": "finance"})
    assert r.status_code == 200, r.text
    assert r.json()["token"].startswith("sbmcp_") and r.json()["user_id"] == "erin"
    assert len(mint) == 1 and mint[0][1]["name"] == "app-erin-pixel-9"
    # an app that is not registered is still refused before anything is minted
    r = exchange(client, sign(claims(), ), device={"kind": "app", "name": "Pixel 9", "app": "finances"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "auth.bad_request" and "finance" in r.json()["error"]["message"]
    assert len(mint) == 1


def test_mail_app_signs_in_with_a_device_token_the_mail_routes_accept(client, idp, mint):
    """ERI Mail has its own app id (redirect eri://oauth/callback/mail): the token it gets is named `app-<user>-<device>`,
    the name the mail routes' own-session check (`mail_card.interactive`) accepts."""
    from assist import mail_card
    from assist.auth import Principal
    r = exchange(client, sign(claims()), device={"kind": "app", "name": "Pixel 9", "app": "mail"})
    assert r.status_code == 200, r.text
    assert len(mint) == 1 and mint[0][1]["name"] == "app-erin-pixel-9"
    p = Principal(user_id="erin", scopes=("erin",), token_name=mint[0][1]["name"], declared_scope="@me")
    assert mail_card.interactive(p)


def test_slug_and_names():
    assert auth_exchange.slug("Pixel 9 (Alice)") == "pixel-9-alice"
    assert auth_exchange.slug("???") == "device"
    n = auth_exchange.token_name("erin", "cli", "x" * 200)
    assert n.startswith("app-erin-eri-cli-") and len(n) <= 60


# ── second factor (docs/dev/auth-second-factor.md): the gate, default off ──────

def _gate(fake, answer, seen=None):
    def handler(req):
        if seen is not None:
            seen.append(json.loads(req.content))
        return httpx.Response(200, json=answer)
    fake.routes["POST mem0/v1/internal/2fa/gate"] = handler


def test_gate_not_required_mints(client, idp, mint, fake):
    seen = []
    _gate(fake, {"allowed": True, "reason": "not_required", "enrolled": False}, seen)
    r = exchange(client, sign(claims()))
    assert r.status_code == 200 and seen[0]["idp_strong"] is False and seen[0]["user_id"] == "erin"


def test_a_verified_strong_amr_is_passed_on_and_a_missing_claim_is_not(client, idp, mint, fake):
    seen = []
    _gate(fake, {"allowed": True, "reason": "idp_factor", "enrolled": False}, seen)
    assert exchange(client, sign(claims(amr=["pwd", "hwk"]))).status_code == 200
    assert seen[-1]["idp_strong"] is True
    auth_exchange.reset()
    assert exchange(client, sign(claims(amr=["pwd"], acr="x"))).status_code == 200
    assert seen[-1]["idp_strong"] is False


def test_refused_when_enrolment_or_code_is_needed_and_nothing_is_minted(client, idp, mint, fake):
    _gate(fake, {"allowed": False, "reason": "enrol_required", "enrolled": False})
    r = exchange(client, sign(claims()))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.second_factor_enrol" and not mint
    auth_exchange.reset()
    _gate(fake, {"allowed": False, "reason": "code_required", "enrolled": True})
    r = exchange(client, sign(claims(nonce="second-try")))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.second_factor_required" and not mint


def test_the_code_is_forwarded_and_never_logged(client, idp, mint, fake, caplog):
    seen = []
    _gate(fake, {"allowed": True, "reason": "code", "enrolled": True}, seen)
    with caplog.at_level("DEBUG"):
        r = exchange(client, sign(claims()), second_factor="123456")
    assert r.status_code == 200 and seen[0]["code"] == "123456" and "123456" not in caplog.text


def test_lockout_is_429(client, idp, mint, fake):
    _gate(fake, {"allowed": False, "reason": "locked", "enrolled": True})
    assert exchange(client, sign(claims())).status_code == 429
