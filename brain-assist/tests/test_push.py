# SPDX-License-Identifier: MPL-2.0
"""Notifiche UnifiedPush (assist/push.py): registrazione, invio, cifratura."""
import base64
import json

import httpx
import pytest

from conftest import bearer
from assist import push

EP = "https://ntfy.example.com/upAbC123xyz?up=1"


@pytest.fixture(autouse=True)
def _push_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.delenv("NTFY_INTERNAL_BASE", raising=False)
    monkeypatch.delenv("PUSH_ALLOWED_PREFIXES", raising=False)
    push.reset()
    yield
    push.reset()


def _tok(fake, tok="sbmcp_e", scope="erin+family", allowed=("erin", "family")):
    fake.add_token(tok, scope, list(allowed))
    return bearer(tok)


def _ntfy(fake, status=200):
    seen = []

    def h(req: httpx.Request):
        seen.append(req)
        return httpx.Response(status, json={"id": "x"})
    fake.routes["POST ntfy.example.com/upAbC123xyz"] = h
    return seen


def test_register_requires_auth(client):
    assert client.post("/v1/app/push/register", json={"endpoint": EP, "device_id": "d1"}).status_code == 401


def test_register_list_and_unregister(client, fake, tmp_path):
    h = _tok(fake)
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": EP, "device_id": "pixel9", "profile_label": "Erin", "instance": "p1"})
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == "erin"
    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    assert saved[0]["endpoint"] == EP and saved[0]["user_id"] == "erin"
    # Ri-registrare lo stesso (device, instance) aggiorna, non duplica.
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP, "device_id": "pixel9", "instance": "p1"})
    lst = client.get("/v1/app/push/register", headers=h).json()
    assert len(lst["registrations"]) == 1 and lst["configured"] is True
    assert lst["registrations"][0]["endpoint"].endswith("…")  # capability: mai intera
    r = client.request("DELETE", "/v1/app/push/register", headers=h, json={"device_id": "pixel9", "instance": "p1"})
    assert r.json() == {"ok": True, "removed": 1}
    assert client.get("/v1/app/push/register", headers=h).json()["registrations"] == []


@pytest.mark.parametrize("bad", [
    "http://192.168.0.10:2586/upX?up=1",          # host non ammesso
    "https://evil.example/upX",
    "https://ntfy.example.com/up/../admin",           # piu' di un segmento
    "https://ntfy.example.com/upX?up=1&x=2",          # query inattesa
    "https://ntfy.example.com.evil.example/upX",      # prefisso ingannevole
    "https://user:pw@ntfy.example.com/upX",
])
def test_register_rejects_foreign_endpoints(client, fake, bad):
    h = _tok(fake)
    r = client.post("/v1/app/push/register", headers=h, json={"endpoint": bad, "device_id": "d1"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "push.endpoint_not_allowed"


def test_no_ntfy_configured_refuses_every_endpoint(client, fake, monkeypatch):
    """Nessun server ntfy cablato: senza NTFY_PUBLIC_BASE (né prefissi
    espliciti) le push sono spente e nessun endpoint è ammesso (fail-closed)."""
    monkeypatch.setenv("NTFY_PUBLIC_BASE", "")
    h = _tok(fake)
    r = client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "push.endpoint_not_allowed"


def test_allowed_prefixes_default_to_public_base(monkeypatch):
    monkeypatch.setenv("NTFY_PUBLIC_BASE", "https://push.example.org/")
    assert push._cfg()["prefixes"] == ["https://push.example.org/"]
    monkeypatch.setenv("PUSH_ALLOWED_PREFIXES", "https://a.example/,https://b.example")
    assert push._cfg()["prefixes"] == ["https://a.example/", "https://b.example/"]


def test_send_plaintext_with_ntfy_token(client, fake):
    h = _tok(fake)
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    r = client.post("/v1/app/push/test", headers=h, json={})
    assert r.status_code == 200, r.text
    assert r.json()["sent"] == 1
    req = seen[0]
    assert req.headers["authorization"] == "Bearer tk_test"
    assert req.url.params.get("up") == "1"
    body = json.loads(req.content)
    assert body["type"] == "test" and body["deep_link"] == "brain://eri" and body["title"]


def test_internal_base_rewrites_url(client, fake, monkeypatch):
    monkeypatch.setenv("NTFY_INTERNAL_BASE", "http://ntfy-lan:2586")
    h = _tok(fake)
    seen = []
    fake.routes["POST ntfy-lan/upAbC123xyz"] = lambda req: (seen.append(req), httpx.Response(200))[1]
    client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    assert client.post("/v1/app/push/test", headers=h).json()["sent"] == 1
    assert seen and seen[0].headers["authorization"] == "Bearer tk_test"


def test_send_only_to_own_user_and_dedupes_device(client, fake):
    he = _tok(fake)
    hc = _tok(fake, "sbmcp_c", "cleo", ("cleo",))
    seen = _ntfy(fake)
    fake.routes["POST ntfy.example.com/upCleo"] = lambda req: (seen.append(req), httpx.Response(200))[1]
    client.post("/v1/app/push/register", headers=hc,
                json={"endpoint": "https://ntfy.example.com/upCleo?up=1", "device_id": "c"})
    # stesso telefono, due profili di erin: un solo invio
    client.post("/v1/app/push/register", headers=he, json={"endpoint": EP, "device_id": "d1", "instance": "a"})
    client.post("/v1/app/push/register", headers=he,
                json={"endpoint": "https://ntfy.example.com/upAbC123xyz?up=1", "device_id": "d1", "instance": "b"})
    res = client.post("/v1/app/push/test", headers=he).json()
    assert res["sent"] == 1 and len(seen) == 1
    assert seen[0].url.path == "/upAbC123xyz"


def test_test_without_devices_404(client, fake):
    h = _tok(fake)
    r = client.post("/v1/app/push/test", headers=h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "push.no_devices"


def test_gone_endpoint_is_removed(client, fake):
    h = _tok(fake)
    _ntfy(fake, status=410)
    client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 0 and res["results"][0].get("gone")
    assert client.get("/v1/app/push/register", headers=h).json()["registrations"] == []


def test_auth_error_is_reported_not_dropped(client, fake):
    h = _tok(fake)
    _ntfy(fake, status=403)
    client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 0 and "credentials" in res["results"][0]["error"]
    regs = client.get("/v1/app/push/register", headers=h).json()["registrations"]
    assert len(regs) == 1 and regs[0]["failures"] == 1


def test_send_push_internal_api_sanitises_payload(fake):
    import asyncio
    seen = _ntfy(fake)
    st = push.store()
    st.save([{"user_id": "erin", "device_id": "d1", "instance": "", "endpoint": EP, "updated": 1}])
    res = asyncio.run(push.send_push("erin", {"type": "weird", "title": "T", "body": "B",
                                                 "deep_link": "https://phish.example"}))
    assert res["sent"] == 1
    body = json.loads(seen[0].content)
    assert body["type"] == "system" and body["deep_link"] is None
    assert asyncio.run(push.send_push("cleo", {"title": "x"}))["results"] == []


# ── cifratura Web Push ──────────────────────────────────────────────────────

needs_crypto = pytest.mark.skipif(not push._crypto_available(), reason="cryptography non installata")


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _ua_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import os
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)
    return priv, _b64u(pub), _b64u(os.urandom(16))


def _decrypt(sealed: bytes, ua_priv, p256dh: str, auth: str) -> bytes:
    """Decifratura RFC 8291 scritta in modo indipendente dal codice sotto test."""
    import hmac
    from hashlib import sha256
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, rs, idlen = sealed[:16], int.from_bytes(sealed[16:20], "big"), sealed[20]
    as_pub = sealed[21:21 + idlen]
    ct = sealed[21 + idlen:]
    assert rs == 4096 and idlen == 65
    shared = ua_priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ua_pub = push._b64url_decode(p256dh)

    def ext(prk, info, n):
        return hmac.new(prk, info + b"\x01", sha256).digest()[:n]
    prk_key = hmac.new(push._b64url_decode(auth), shared, sha256).digest()
    ikm = ext(prk_key, b"WebPush: info\x00" + ua_pub + as_pub, 32)
    prk = hmac.new(salt, ikm, sha256).digest()
    pt = AESGCM(ext(prk, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(
        ext(prk, b"Content-Encoding: nonce\x00", 12), ct, None)
    assert pt.endswith(b"\x02")
    return pt[:-1]


@needs_crypto
def test_encrypt_roundtrip():
    priv, p256dh, auth = _ua_keys()
    msg = json.dumps({"title": "Ciao", "body": "è arrivato"}).encode()
    assert _decrypt(push.encrypt_webpush(msg, p256dh, auth), priv, p256dh, auth) == msg


@needs_crypto
def test_encrypt_matches_http_ece_if_installed():
    ece = pytest.importorskip("http_ece")
    priv, p256dh, auth = _ua_keys()
    sealed = push.encrypt_webpush(b'{"t":1}', p256dh, auth)
    out = ece.decrypt(sealed, private_key=priv, auth_secret=push._b64url_decode(auth), version="aes128gcm")
    assert out == b'{"t":1}'


@needs_crypto
def test_send_encrypted_when_keys_present(client, fake):
    priv, p256dh, auth = _ua_keys()
    h = _tok(fake)
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP, "device_id": "d1", "p256dh": p256dh, "auth": auth})
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 1 and res["results"][0]["encrypted"] is True
    req = seen[0]
    assert req.headers["content-encoding"] == "aes128gcm"
    body = json.loads(_decrypt(req.content, priv, p256dh, auth))
    assert body["type"] == "test"


def test_keys_but_no_crypto_fails_instead_of_sending_in_clear(client, fake, monkeypatch):
    # keys of the right shape (65 and 16 bytes); they are never used because encryption is unavailable
    p256dh = base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("=")
    auth = base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")
    h = _tok(fake)
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP, "device_id": "d1", "p256dh": p256dh, "auth": auth})
    monkeypatch.setattr(push, "_crypto_available", lambda: False)
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 0 and res["failed"] == 1
    assert "encryption unavailable" in res["results"][0]["error"]
    assert seen == []   # nothing reached ntfy


def test_no_keys_still_sends_in_clear(client, fake, monkeypatch):
    h = _tok(fake)
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    monkeypatch.setattr(push, "_crypto_available", lambda: False)
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 1 and res["results"][0]["encrypted"] is False
    assert len(seen) == 1


# ── registrazioni stantie (token revocato) e ri-registrazione ──────────────

def _revoke(fake, tok):
    import hashlib
    fake.tokens.pop(hashlib.sha256(tok.encode()).hexdigest(), None)
    push.reset_token_cache()


def test_revoked_token_marks_registration_stale_and_not_delivered(client, fake):
    old = _tok(fake, "sbmcp_old")
    new = _tok(fake, "sbmcp_new")
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=old, json={"endpoint": EP, "device_id": "d1"})
    _revoke(fake, "sbmcp_old")
    res = client.post("/v1/app/push/test", headers=new).json()
    assert res["sent"] == 0 and res["failed"] == 1
    assert res["results"][0]["stale"] is True
    assert seen == []                       # niente POST verso ntfy
    st = client.get("/v1/app/push/status", headers=new, params={"device_id": "d1"}).json()
    assert st["registered"] is True and st["healthy"] is False and st["reason"] == "token_revoked"
    lst = client.get("/v1/app/push/register", headers=new).json()["registrations"]
    assert lst[0]["stale"] is True and lst[0]["healthy"] is False


def test_reregister_with_new_token_replaces_old_entry(client, fake, tmp_path):
    old = _tok(fake, "sbmcp_old")
    new = _tok(fake, "sbmcp_new")
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=old,
                json={"endpoint": EP, "device_id": "d1", "instance": "p-old"})
    _revoke(fake, "sbmcp_old")
    r = client.post("/v1/app/push/register", headers=new,
                    json={"endpoint": EP, "device_id": "d1", "instance": "p-new"}).json()
    assert r["replaced"] == 1 and r["registration"]["healthy"] is True
    assert r["registration"]["current_token"] is True
    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    assert len(saved) == 1 and saved[0]["instance"] == "p-new"
    assert "sbmcp_new" not in json.dumps(saved)          # solo l'hash, mai il token
    res = client.post("/v1/app/push/test", headers=new).json()
    assert res["sent"] == 1 and len(seen) == 1


def test_status_reports_different_token_and_missing(client, fake):
    a = _tok(fake, "sbmcp_a")
    b = _tok(fake, "sbmcp_b")
    client.post("/v1/app/push/register", headers=a, json={"endpoint": EP, "device_id": "d1"})
    st = client.get("/v1/app/push/status", headers=b, params={"device_id": "d1"}).json()
    assert st["healthy"] is False and st["reason"] == "different_token"
    assert client.get("/v1/app/push/status", headers=a,
                      params={"device_id": "d1"}).json()["healthy"] is True
    st = client.get("/v1/app/push/status", headers=a, params={"device_id": "other"}).json()
    assert st == {"registered": False, "healthy": False, "reason": "not_registered",
                  "configured": True}


def test_legacy_registration_checked_by_token_name(client, fake, tmp_path):
    """Registrazioni fatte prima dell'hash: si controlla il nome del token
    fra quelli ancora attivi dell'utente (eri-brain-api /mcp-tokens/owned)."""
    h = _tok(fake)
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "d1", "instance": "", "endpoint": EP,
         "token_name": "old-phone", "updated": 1, "failures": 0}]}))
    fake.routes["GET mem0/v1/mcp-tokens/owned/erin"] = lambda req: httpx.Response(
        200, json={"user_id": "erin", "tokens": [{"name": "app-erin-new"}]})
    seen = _ntfy(fake)
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 0 and res["results"][0]["stale"] is True and not seen
    # il token torna fra quelli attivi -> di nuovo sana
    fake.routes["GET mem0/v1/mcp-tokens/owned/erin"] = lambda req: httpx.Response(
        200, json={"user_id": "erin", "tokens": [{"name": "old-phone"}]})
    push.reset_token_cache()
    assert client.post("/v1/app/push/test", headers=h).json()["sent"] == 1


def test_mem0_down_does_not_silence_push(client, fake):
    h = _tok(fake)
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "d1"})
    # il principal resta in cache (60 s); la verifica della registrazione no
    client.get("/v1/app/push/register", headers=h)
    push.reset_token_cache()
    fake.verify_down = True
    res = client.post("/v1/app/push/test", headers=h).json()
    assert res["sent"] == 1 and len(seen) == 1


# ── no silent downgrade to plaintext ───────────────────────────────────────

def test_reregister_without_keys_same_endpoint_keeps_keys(client, fake, tmp_path):
    priv, p256dh, auth = _ua_keys()
    old = _tok(fake, "sbmcp_old")
    new = _tok(fake, "sbmcp_new")
    seen = _ntfy(fake)
    client.post("/v1/app/push/register", headers=old,
                json={"endpoint": EP, "device_id": "d1", "instance": "a", "p256dh": p256dh, "auth": auth})
    r = client.post("/v1/app/push/register", headers=new,
                    json={"endpoint": EP, "device_id": "d1", "instance": "b"})
    assert r.status_code == 200 and r.json()["registration"]["encrypted"] is True
    res = client.post("/v1/app/push/test", headers=new).json()
    assert res["results"][0]["encrypted"] is True
    assert json.loads(_decrypt(seen[0].content, priv, p256dh, auth))["type"] == "test"


def test_new_endpoint_without_keys_refused_when_device_was_encrypted(client, fake, tmp_path):
    _, p256dh, auth = _ua_keys()
    h = _tok(fake)
    client.post("/v1/app/push/register", headers=h,
                json={"endpoint": EP, "device_id": "d1", "p256dh": p256dh, "auth": auth})
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": "https://ntfy.example.com/upOther?up=1", "device_id": "d1"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "push.keys_required"
    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    assert len(saved) == 1 and saved[0]["endpoint"] == EP and saved[0]["p256dh"] == p256dh
    # with fresh keys the new endpoint is accepted
    _, k2, a2 = _ua_keys()
    r = client.post("/v1/app/push/register", headers=h,
                    json={"endpoint": "https://ntfy.example.com/upOther?up=1", "device_id": "d1",
                          "p256dh": k2, "auth": a2})
    assert r.status_code == 200 and r.json()["registration"]["encrypted"] is True


def test_mail_is_a_push_app_of_its_own(client, fake):
    """ERI Mail registers with `app = "mail"` (not a 422, not a silent Second Brain), and the aliases map to it."""
    assert push.norm_app("mail", strict=True) == "mail" and push.norm_app("ERI-Mail") == "mail"
    h = _tok(fake)
    r = client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "pixel9", "instance": "p1", "app": "mail"})
    assert r.status_code == 200, r.text
    assert client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "pixel9", "instance": "p1", "app": "mails"}).status_code == 422


def test_finance_is_a_push_app_of_its_own(client, fake):
    """ERI Finance registers with `app = "finance"` (not a 422, not a silent Second Brain), and the aliases map to it."""
    assert push.norm_app("finance", strict=True) == "finance" and push.norm_app("ERI-Finance") == "finance"
    h = _tok(fake)
    r = client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "pixel9", "instance": "p1", "app": "finance"})
    assert r.status_code == 200, r.text
    assert client.post("/v1/app/push/register", headers=h, json={"endpoint": EP, "device_id": "pixel9", "instance": "p1", "app": "finances"}).status_code == 422
