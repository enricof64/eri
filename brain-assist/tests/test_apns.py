# SPDX-License-Identifier: AGPL-3.0-only
"""APNs for the iOS apps (assist/apns.py, SPEC §460): registration, per-person isolation,
the provider token, the payload, the cleanup of dead tokens and the fan-out from
notify(), all against a fake Apple that records what it receives."""
import asyncio
import base64
import json
import logging
import os

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from assist import apns, notify, push, webpush
from conftest import bearer

SANDBOX = "apns.sandbox.test"
PROD = "apns.prod.test"
BUNDLE = "io.github.enricof64.eri.chat.ios"
TOKEN_A = "a1" * 32
TOKEN_B = "b2" * 32
TOKEN_C = "c3" * 32
SECRET = "the-lawyer-said-the-merger-is-off"


def run(c):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class FakeApple:
    """Stands for api.push.apple.com: records every request, answers per token."""

    def __init__(self):
        self.seen = []
        self.answers = {}            # token -> (status, json) or list of them (consumed in order)
        self.error = None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        token = req.url.path.rsplit("/", 1)[-1]
        self.seen.append(req)
        if self.error:
            raise self.error
        ans = self.answers.get(token, (200, None))
        if isinstance(ans, list):
            ans = ans.pop(0) if len(ans) > 1 else ans[0]
        status, body = ans
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status)

    def body(self, i=-1):
        return json.loads(self.seen[i].content)

    def to(self, token):
        return [r for r in self.seen if r.url.path.endswith("/" + token)]


@pytest.fixture
def p8(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    path = tmp_path / "AuthKey_TESTKEY123.p8"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    os.chmod(path, 0o600)
    return key, path


@pytest.fixture
def apple():
    return FakeApple()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, p8, apple):
    monkeypatch.setenv("APNS_KEY_FILE", str(p8[1]))
    monkeypatch.setenv("APNS_KEY_ID", "TESTKEY123")
    monkeypatch.setenv("APNS_TEAM_ID", "TEAM123456")
    monkeypatch.delenv("APNS_TOPIC_PREFIX", raising=False)
    monkeypatch.setenv("APNS_STORE", str(tmp_path / "apns.db"))
    monkeypatch.setenv("APNS_HOST_SANDBOX", SANDBOX)
    monkeypatch.setenv("APNS_HOST_PRODUCTION", PROD)
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("WEBPUSH_ENABLED", "0")
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(apns, "TRANSPORT", httpx.MockTransport(apple))
    apns.reset()
    push.reset()
    webpush.reset()
    yield
    apns.reset()
    push.reset()


def _tok(fake, user="erin"):
    t = f"sbmcp_{user}"
    fake.add_token(t, f"{user}+family", [user, "family"])
    return bearer(t)


def _body(token=TOKEN_A, **kw):
    return {"device_token": token, "bundle_id": BUNDLE, "environment": "sandbox", "app": "chat",
            "device_id": "iphone-erin", "locale": "it-IT", "preview": False, **kw}


def _register(client, fake, user="erin", **kw):
    r = client.post("/v1/app/push/apns/register", headers=_tok(fake, user), json=_body(**kw))
    assert r.status_code == 200, r.text
    return r.json()


def _send(user="erin", title="T", body="B", category="job", source="", app="chat", **extra):
    clean = {"type": "assist", "title": title, "body": body, "deep_link": None, **extra}
    return run(apns.send_to_user(user, clean, category=category, source=source, app=app))


# ── off unless configured ───────────────────────────────────────────────────

def test_not_configured_is_quiet_and_inert(client, fake, monkeypatch, caplog):
    for k in ("APNS_KEY_FILE", "APNS_KEY_ID", "APNS_TEAM_ID"):
        monkeypatch.delenv(k)
    h = _tok(fake)
    assert client.get("/v1/app/push/apns/config", headers=h).json() == {"enabled": False, "reason": "not_configured"}
    r = client.post("/v1/app/push/apns/register", headers=h, json=_body())
    assert r.status_code == 501 and r.json()["error"]["code"] == "apns.disabled"
    assert client.post("/v1/app/push/apns/test", headers=h).status_code == 501
    assert client.get("/v1/app/push/apns/register", headers=h).json()["devices"] == []
    assert not os.path.exists(os.environ["APNS_STORE"])           # nothing was created
    with caplog.at_level(logging.DEBUG, logger="brain-assist"):
        assert _send() is None
        res = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push"))
    assert "apns" not in res.channels["push"]
    assert not [r for r in caplog.records if "apns" in r.name and r.levelno >= logging.WARNING]


def test_delete_still_works_when_off(client, fake, monkeypatch):
    _register(client, fake)
    monkeypatch.delenv("APNS_KEY_FILE")
    r = client.request("DELETE", "/v1/app/push/apns/register", headers=_tok(fake), json={"device_token": TOKEN_A})
    assert r.status_code == 200 and r.json()["removed"] == 1


@pytest.mark.parametrize("unset,reason", [("APNS_KEY_FILE", "key_file_missing"), ("APNS_KEY_ID", "key_id_missing"),
                                          ("APNS_TEAM_ID", "team_id_missing")])
def test_partial_config_names_what_is_missing(client, fake, monkeypatch, unset, reason):
    monkeypatch.delenv(unset)
    assert client.get("/v1/app/push/apns/config", headers=_tok(fake)).json() == {"enabled": False, "reason": reason}


def test_key_problems_are_named_and_never_leak(client, fake, monkeypatch, tmp_path):
    h = _tok(fake)
    monkeypatch.setenv("APNS_KEY_FILE", str(tmp_path / "nope.p8"))
    assert client.get("/v1/app/push/apns/config", headers=h).json()["reason"] == "key_file_missing"
    bad = tmp_path / "bad.p8"
    # split so that no scanner mistakes this test fixture for a real key
    bad.write_text("-----BEGIN " + "PRIVATE KEY-----\nSUPERSECRETGARBAGE\n-----END " + "PRIVATE KEY-----\n")
    monkeypatch.setenv("APNS_KEY_FILE", str(bad))
    d = client.get("/v1/app/push/apns/config", headers=h).json()
    assert d == {"enabled": False, "reason": "key_invalid"} and "SUPERSECRET" not in json.dumps(d)
    rsa = tmp_path / "rsa.p8"
    from cryptography.hazmat.primitives.asymmetric import rsa as _rsa
    rsa.write_bytes(_rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setenv("APNS_KEY_FILE", str(rsa))
    assert client.get("/v1/app/push/apns/config", headers=h).json()["reason"] == "key_invalid"


def test_http2_missing_is_reported(client, fake, monkeypatch):
    monkeypatch.setattr(apns, "TRANSPORT", None)
    monkeypatch.setattr(apns, "_h2_available", lambda: False)
    assert client.get("/v1/app/push/apns/config", headers=_tok(fake)).json() == {"enabled": False, "reason": "http2_missing"}


def test_enabled_when_configured(client, fake):
    assert client.get("/v1/app/push/apns/config", headers=_tok(fake)).json() == {"enabled": True}


# ── registration ────────────────────────────────────────────────────────────

def test_register_list_and_unregister(client, fake):
    h = _tok(fake)
    d = _register(client, fake)["device"]
    assert d["token_tail"] == TOKEN_A[-6:] and d["environment"] == "sandbox" and d["app"] == "chat"
    assert d["locale"] == "it" and d["preview"] is False and "device_token" not in d and TOKEN_A not in json.dumps(d)
    listed = client.get("/v1/app/push/apns/register", headers=h).json()["devices"]
    assert [x["token_tail"] for x in listed] == [TOKEN_A[-6:]]
    r = client.request("DELETE", "/v1/app/push/apns/register", headers=h, json={"device_token": TOKEN_A})
    assert r.json() == {"ok": True, "removed": 1}
    assert client.get("/v1/app/push/apns/register", headers=h).json()["devices"] == []


def test_token_is_lowercased_and_reregistering_updates_not_duplicates(client, fake):
    _register(client, fake, token=TOKEN_A.upper(), preview=False)
    _register(client, fake, token=TOKEN_A, preview=True)
    devs = apns.devices_of("erin")
    assert len(devs) == 1 and devs[0]["token"] == TOKEN_A and devs[0]["preview"] == 1


@pytest.mark.parametrize("patch,code", [
    ({"device_token": "zz" * 32}, "apns.device_token"),
    ({"device_token": "ab" * 5}, "apns.device_token"),
    ({"bundle_id": "com.evil.app"}, "apns.bundle_id"),
    ({"bundle_id": "io.github.enricof64.eri.chat.ios/../x"}, "apns.bundle_id"),
    ({"environment": "staging"}, "apns.environment"),
    ({"app": "calculator"}, "push.app"),
    ({"device_id": "a b"}, "apns.device_id"),
])
def test_register_validation(client, fake, patch, code):
    r = client.post("/v1/app/push/apns/register", headers=_tok(fake), json=_body(**patch))
    assert r.status_code == 422 and r.json()["error"]["code"] == code
    assert apns.devices_of("erin") == []


def test_custom_topic_prefix(client, fake, monkeypatch):
    monkeypatch.setenv("APNS_TOPIC_PREFIX", "com.example.eri.")
    r = client.post("/v1/app/push/apns/register", headers=_tok(fake), json=_body())
    assert r.status_code == 422
    r = client.post("/v1/app/push/apns/register", headers=_tok(fake), json=_body(bundle_id="com.example.eri.chat"))
    assert r.status_code == 200


def test_requires_authentication(client):
    assert client.post("/v1/app/push/apns/register", json=_body()).status_code in (401, 403)


def test_people_are_isolated(client, fake, apple):
    _register(client, fake, "erin", token=TOKEN_A)
    _register(client, fake, "chiara", token=TOKEN_B, device_id="iphone-chiara")
    assert [d["token"] for d in apns.devices_of("erin")] == [TOKEN_A]
    assert [d["token"] for d in apns.devices_of("chiara")] == [TOKEN_B]
    # chiara cannot delete erin's token
    r = client.request("DELETE", "/v1/app/push/apns/register", headers=_tok(fake, "chiara"), json={"device_token": TOKEN_A})
    assert r.json()["removed"] == 0 and len(apns.devices_of("erin")) == 1
    # nor see it
    assert [d["token_tail"] for d in client.get("/v1/app/push/apns/register", headers=_tok(fake, "chiara")).json()["devices"]] == [TOKEN_B[-6:]]
    # a push for erin does not reach chiara's phone
    assert _send("erin")["sent"] == 1
    assert apple.to(TOKEN_A) and not apple.to(TOKEN_B)


def test_a_device_token_has_one_owner(client, fake, apple):
    _register(client, fake, "erin", token=TOKEN_A)
    _register(client, fake, "chiara", token=TOKEN_A)          # shared iPad: chiara signed in now
    assert apns.devices_of("erin") == [] and len(apns.devices_of("chiara")) == 1
    assert _send("erin") is None and _send("chiara")["sent"] == 1


def test_new_token_for_the_same_device_replaces_the_old_one(client, fake):
    _register(client, fake, token=TOKEN_A)
    _register(client, fake, token=TOKEN_B)                    # same device_id + app: APNs rotated the token
    assert [d["token"] for d in apns.devices_of("erin")] == [TOKEN_B]
    _register(client, fake, token=TOKEN_C, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    assert len(apns.devices_of("erin")) == 2                  # another app on the same phone is another record


def test_logout_removes_by_device_and_app(client, fake):
    h = _tok(fake)
    _register(client, fake, token=TOKEN_A)
    _register(client, fake, token=TOKEN_C, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    r = client.request("DELETE", "/v1/app/push/apns/register", headers=h, json={"device_id": "iphone-erin", "app": "chat"})
    assert r.json()["removed"] == 1 and [d["app"] for d in apns.devices_of("erin")] == ["brain"]
    assert client.request("DELETE", "/v1/app/push/apns/register", headers=h, json={}).status_code == 422


def test_max_devices_per_person_drops_the_oldest(client, fake, monkeypatch):
    monkeypatch.setenv("APNS_MAX_PER_USER", "2")
    t = iter(range(1000, 2000))
    monkeypatch.setattr(apns, "_now", lambda: next(t))
    for i, tok in enumerate((TOKEN_A, TOKEN_B, TOKEN_C)):
        _register(client, fake, token=tok, device_id=f"d{i}")
    assert sorted(d["token"] for d in apns.devices_of("erin")) == sorted([TOKEN_B, TOKEN_C])


def test_stale_tokens_expire(client, fake, monkeypatch):
    _register(client, fake)
    real = apns._now()
    monkeypatch.setattr(apns, "_now", lambda: real + 181 * 86400)
    assert apns.device_count("erin") == 0


# ── provider token ──────────────────────────────────────────────────────────

def test_provider_token_is_a_valid_es256_jwt(p8):
    tok = apns.provider_token()
    h, c, s = tok.split(".")
    assert json.loads(_unb64(h)) == {"alg": "ES256", "kid": "TESTKEY123"}
    claims = json.loads(_unb64(c))
    assert claims["iss"] == "TEAM123456" and abs(claims["iat"] - apns._now()) < 5 and set(claims) == {"iss", "iat"}
    raw = _unb64(s)
    assert len(raw) == 64
    sig = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    p8[0].public_key().verify(sig, f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))   # raises if wrong


def test_provider_token_is_reused_then_renewed_before_the_hour(monkeypatch):
    t0 = apns._now()
    now = [t0]
    monkeypatch.setattr(apns, "_now", lambda: now[0])
    first = apns.provider_token()
    now[0] = t0 + 25 * 60                                  # more than 20 min, still reused: Apple throttles renewals
    assert apns.provider_token() == first
    now[0] = t0 + 44 * 60
    assert apns.provider_token() == first
    now[0] = t0 + 46 * 60                                  # renewed well before Apple's 60 minutes
    second = apns.provider_token()
    assert second != first and json.loads(_unb64(second.split(".")[1]))["iat"] == int(t0 + 46 * 60)
    assert apns.provider_token(force=True) is not None


def test_provider_token_changes_with_the_key_id(monkeypatch):
    first = apns.provider_token()
    monkeypatch.setenv("APNS_KEY_ID", "OTHERKEY99")
    assert json.loads(_unb64(apns.provider_token().split(".")[0]))["kid"] == "OTHERKEY99" != first


def test_no_secret_in_logs(client, fake, apple, caplog, p8):
    caplog.set_level(logging.DEBUG)
    _register(client, fake)
    apple.answers[TOKEN_A] = (403, {"reason": "InvalidProviderToken"})
    _send()
    pem = p8[1].read_text().splitlines()[1]
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert pem not in text and TOKEN_A not in text and apns.provider_token() not in text


# ── what Apple receives ─────────────────────────────────────────────────────

def test_request_shape(client, fake, apple):
    _register(client, fake)
    res = _send(notification_id="n123", deep_link="brain://chat/abc123")
    assert res["ok"] and res["sent"] == 1
    req = apple.seen[0]
    assert req.url.scheme == "https" and req.url.host == SANDBOX and req.url.path == f"/3/device/{TOKEN_A}"
    h = req.headers
    assert h["authorization"] == f"bearer {apns.provider_token()}"
    assert h["apns-topic"] == BUNDLE and h["apns-push-type"] == "alert" and h["apns-priority"] == "10"
    assert h["apns-collapse-id"] == "n123"
    assert int(h["apns-expiration"]) > apns._now() and h["apns-id"]
    assert h["content-type"] == "application/json"


def test_production_tokens_go_to_the_production_host(client, fake, apple):
    _register(client, fake, environment="production")
    _send()
    assert apple.seen[0].url.host == PROD


def test_payload_is_generic_and_localised_by_default(client, fake, apple):
    _register(client, fake)                                           # it-IT
    _send(title="Contract", body=SECRET, category="job", deep_link="brain://chat/abc-123")
    raw = apple.seen[0].content.decode()
    assert SECRET not in raw and "Contract" not in raw               # no message text through Apple
    d = json.loads(raw)
    assert d["aps"]["alert"] == {"title": "ERI ha finito un lavoro", "body": "Apri ERI per vedere i dettagli."}
    assert d["aps"]["thread-id"] == "chat-abc-123" and d["aps"]["sound"] == "default"
    assert "interruption-level" not in d["aps"] and "category" not in d["aps"]
    assert d["eri"] == {"v": 1, "kind": "task", "link": "brain://chat/abc-123"}
    assert len(raw.encode()) < 4096


@pytest.mark.parametrize("loc,title", [("en-US", "ERI finished a task"), ("fr_FR", "ERI a terminé une tâche"),
                                       ("de", "ERI finished a task"), (None, "ERI finished a task")])
def test_locales(client, fake, apple, loc, title):
    _register(client, fake, locale=loc)
    _send()
    assert apple.body()["aps"]["alert"]["title"] == title


@pytest.mark.parametrize("category,source,kind,prio", [
    ("job", "", "task", "10"), ("reminder", "", "reminder", "10"), ("briefing", "job:briefing", "briefing", "5"),
    ("alert", "", "alert", "10"), ("message", "", "message", "10"), ("job", "needs_you:x", "needs_you", "10"),
    ("job", "agent:proposal:1", "proposal", "5")])
def test_kinds_and_priorities(client, fake, apple, category, source, kind, prio):
    _register(client, fake)
    _send(category=category, source=source)
    assert apple.body()["eri"]["kind"] == kind and apple.seen[0].headers["apns-priority"] == prio


def test_thread_ids(client, fake, apple):
    _register(client, fake)
    for link, thread in (("brain://code/s9", "code-s9"), ("brain://tasks", "task"), (None, "task"),
                         ("brain://chat/x?space=ws_1", "chat-x")):
        _send(deep_link=link)
        assert apple.body()["aps"]["thread-id"] == thread


def test_foreign_links_never_travel(client, fake, apple):
    _register(client, fake)
    _send(deep_link="https://evil.example/phish")
    assert "link" not in apple.body()["eri"]


def test_preview_opt_in_carries_short_text(client, fake, apple):
    _register(client, fake, preview=True)
    _send(title="T" * 100, body="B" * 500)
    a = apple.body()["aps"]["alert"]
    assert a["title"] == "T" * 60 and a["body"] == "B" * 140


def test_preview_never_for_work_spaces(client, fake, apple):
    _register(client, fake, preview=True)
    _send(title="Q3 layoffs", body=SECRET, space={"id": "ws_1", "name": "Work"})
    assert SECRET not in apple.seen[0].content.decode()


def test_control_characters_are_stripped_from_previews(client, fake, apple):
    _register(client, fake, preview=True)
    _send(title="a\x00b", body="line1\nline2\x07")
    a = apple.body()["aps"]["alert"]
    assert "\x00" not in a["title"] and "\x07" not in a["body"] and "\n" not in a["body"]


# ── approvals ───────────────────────────────────────────────────────────────

def _approval(**kw):
    return {"id": "ap123", "nonce": "nonce-XYZ_9", "verb": "restart", "arg": "plex", "text": SECRET, **kw}


def test_approval_is_time_sensitive_with_buttons_and_no_text(client, fake, apple):
    _register(client, fake)
    _send(category="approval", type="approval", approval=_approval(), deep_link="brain://approvals/ap123")
    raw = apple.seen[0].content.decode()
    assert SECRET not in raw and "plex" not in raw and "restart" not in raw
    d = json.loads(raw)
    assert d["aps"]["interruption-level"] == "time-sensitive" and d["aps"]["category"] == apns.APPROVAL_CATEGORY
    assert d["eri"]["approval"] == {"id": "ap123", "nonce": "nonce-XYZ_9"} and d["eri"]["kind"] == "approval"
    assert d["aps"]["alert"]["title"] == "ERI chiede la tua approvazione"
    h = apple.seen[0].headers
    assert h["apns-priority"] == "10" and h["apns-collapse-id"] == "ap-ap123"
    assert "_approval_expires" not in h


def test_only_approvals_are_time_sensitive(client, fake, apple):
    _register(client, fake)
    for cat in ("job", "alert", "message", "reminder", "briefing"):
        _send(category=cat)
        assert "interruption-level" not in apple.body()["aps"]


def test_approval_result_replaces_the_question_and_has_no_buttons(client, fake, apple):
    _register(client, fake)
    _send(category="approval", type="approval_result", approval=_approval(status="executed"))
    d = apple.body()
    assert d["eri"]["kind"] == "approval_result" and apple.seen[0].headers["apns-collapse-id"] == "ap-ap123"
    assert "category" not in d["aps"] and "interruption-level" not in d["aps"] and "nonce" not in d["eri"]["approval"]


def test_approval_without_a_valid_nonce_has_no_buttons(client, fake, apple):
    _register(client, fake)
    _send(category="approval", type="approval", approval=_approval(nonce="bad nonce!"))
    d = apple.body()
    assert "category" not in d["aps"] and "nonce" not in d["eri"]["approval"]


def test_malformed_approval_id_is_dropped(client, fake, apple):
    _register(client, fake)
    _send(category="approval", type="approval", approval=_approval(id="../../x"))
    assert "approval" not in apple.body()["eri"]


def test_expiration_follows_the_approval(client, fake, apple):
    _register(client, fake)
    soon = int(apns._now()) + 300
    _send(category="approval", type="approval", approval=_approval(expires=soon))
    assert int(apple.seen[0].headers["apns-expiration"]) == soon


def test_an_expired_approval_is_not_sent(client, fake, apple):
    _register(client, fake)
    res = _send(category="approval", type="approval", approval=_approval(expires=int(apns._now()) - 5))
    assert apple.seen == [] and not res["ok"] and res["error"] == "approval expired"


# ── Apple's answers ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,body", [(410, {"reason": "Unregistered"}), (400, {"reason": "BadDeviceToken"}),
                                          (400, {"reason": "DeviceTokenNotForTopic"})])
def test_dead_tokens_are_deleted(client, fake, apple, status, body):
    _register(client, fake, token=TOKEN_A, device_id="d1")
    _register(client, fake, token=TOKEN_B, device_id="d2")
    apple.answers[TOKEN_A] = (status, body)
    res = _send()
    assert res["sent"] == 1 and res["failed"] == 1 and res["ok"]
    assert [d["token"] for d in apns.devices_of("erin")] == [TOKEN_B]
    assert res["results"][0].get("gone") is None and "token gone" in json.dumps(res)


def test_410_after_a_newer_registration_keeps_the_token(client, fake, apple):
    _register(client, fake)
    stamp = int((apns._now() - 3600) * 1000)               # Apple says: dead an hour ago; we registered after
    apple.answers[TOKEN_A] = (410, {"reason": "Unregistered", "timestamp": stamp})
    res = _send()
    assert not res["ok"] and len(apns.devices_of("erin")) == 1


def test_410_older_than_the_registration_deletes(client, fake, apple):
    _register(client, fake)
    apple.answers[TOKEN_A] = (410, {"reason": "Unregistered", "timestamp": int((apns._now() + 60) * 1000)})
    _send()
    assert apns.devices_of("erin") == []


def test_expired_provider_token_is_renewed_and_retried(client, fake, apple):
    _register(client, fake)
    apple.answers[TOKEN_A] = [(403, {"reason": "ExpiredProviderToken"}), (200, None)]
    first = apns.provider_token()
    orig = apns._now
    apns._now = lambda: orig() + 1                            # a new `iat`, so a new token
    try:
        res = _send()
    finally:
        apns._now = orig
    assert res["ok"] and len(apple.seen) == 2
    assert apple.seen[0].headers["authorization"] != apple.seen[1].headers["authorization"]
    assert apple.seen[0].headers["authorization"] == f"bearer {first}"


def test_rejected_credentials_are_loud_but_keep_the_token(client, fake, apple, caplog):
    _register(client, fake)
    apple.answers[TOKEN_A] = (403, {"reason": "InvalidProviderToken"})
    res = _send()
    assert not res["ok"] and res["error"] == "apns rejected the provider credentials"
    assert len(apns.devices_of("erin")) == 1
    assert any("provider credentials" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)


@pytest.mark.parametrize("status,reason", [(429, "TooManyRequests"), (500, "InternalServerError"), (503, "ServiceUnavailable"),
                                           (400, "PayloadTooLarge")])
def test_transient_errors_keep_the_token_and_count_failures(client, fake, apple, status, reason):
    _register(client, fake)
    apple.answers[TOKEN_A] = (status, {"reason": reason})
    res = _send()
    assert not res["ok"] and res["error"] == reason and res["failed"] == 1
    assert apns.devices_of("erin")[0]["failures"] == 1
    apple.answers[TOKEN_A] = (200, None)
    assert _send()["ok"] and apns.devices_of("erin")[0]["failures"] == 0 and apns.devices_of("erin")[0]["last_ok"] > 0


def test_network_error_is_reported_not_raised(client, fake, apple):
    _register(client, fake)
    apple.error = httpx.ConnectError("boom")
    res = _send()
    assert not res["ok"] and res["error"] == "ConnectError" and len(apns.devices_of("erin")) == 1


def test_one_dead_device_does_not_stop_the_others(client, fake, apple):
    for i, tok in enumerate((TOKEN_A, TOKEN_B, TOKEN_C)):
        _register(client, fake, token=tok, device_id=f"d{i}")
    apple.answers[TOKEN_B] = (500, {"reason": "InternalServerError"})
    res = _send()
    assert res["sent"] == 2 and res["failed"] == 1 and res["ok"]


# ── which devices ───────────────────────────────────────────────────────────

def test_goes_to_the_app_the_notification_belongs_to(client, fake, apple):
    _register(client, fake, token=TOKEN_A)
    _register(client, fake, token=TOKEN_B, app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios", device_id="t")
    _send(app="tasks")
    assert [r.url.path[-64:] for r in apple.seen] == [TOKEN_B]


def test_falls_back_to_second_brain_like_unifiedpush(client, fake, apple):
    _register(client, fake, token=TOKEN_A, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    res = _send(app="chat")
    assert res["ok"] and res["app_fallback"] and apple.seen[0].url.path.endswith(TOKEN_A)
    assert apple.seen[0].headers["apns-topic"] == "io.github.enricof64.eri.brain.ios"


def test_no_device_means_none(client, fake):
    assert _send() is None


# ── notify() ────────────────────────────────────────────────────────────────

def test_notify_reaches_an_iphone(client, fake, apple):
    _register(client, fake)
    res = run(notify.notify("erin", {"title": "Done", "body": SECRET, "deep_link": "brain://chat/c1"}, channel="push"))
    assert res.delivered and not res.fallback_used and res.channels["push"]["ok"]
    assert res.channels["push"]["apns"]["sent"] == 1 and res.channels["push"]["sent"] == 1
    assert "no push registration" in res.channels["push"]["unifiedpush_error"]
    d = apple.body()
    assert d["eri"]["nid"] == res.notification_id and SECRET not in json.dumps(d)
    assert apple.seen[0].headers["apns-topic"] == BUNDLE                       # chat link -> ERI Chat


def test_notify_approval_end_to_end(client, fake, apple):
    _register(client, fake, token=TOKEN_A, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    res = run(notify.notify("erin", {"title": "Approve?", "body": "restart plex", "type": "approval",
                                     "approval": {"id": "ap9", "nonce": "n0nce"}}, channel="push", category="approval"))
    assert res.delivered
    d = apple.body()
    assert d["aps"]["interruption-level"] == "time-sensitive" and d["eri"]["approval"] == {"id": "ap9", "nonce": "n0nce"}
    assert "plex" not in json.dumps(d)


def test_notify_respects_the_category_preference(client, fake, apple):
    _register(client, fake, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")

    class WA:
        async def available(self, u): return True

        async def send_text(self, u, t): return {"ok": True}
    notify.set_whatsapp_sender(WA())
    try:
        run(notify.set_user_prefs("erin", {"job": "whatsapp"}))
        res = run(notify.notify("erin", {"title": "T", "body": "B"}))
    finally:
        notify.set_whatsapp_sender(None)
    assert res.delivered and apple.seen == []                 # WhatsApp-only: no iOS push


def test_apns_alone_blocks_the_whatsapp_fallback(client, fake, apple):
    _register(client, fake, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")

    class WA:
        sent = []

        async def available(self, u): return True

        async def send_text(self, u, t):
            self.sent.append(t)
            return {"ok": True}
    wa = WA()
    notify.set_whatsapp_sender(wa)
    try:
        res = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push"))
    finally:
        notify.set_whatsapp_sender(None)
    assert res.delivered and wa.sent == []


def test_apns_failure_falls_back_to_the_other_channel(client, fake, apple):
    _register(client, fake, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    apple.answers[TOKEN_A] = (500, {"reason": "InternalServerError"})

    class WA:
        async def available(self, u): return True

        async def send_text(self, u, t): return {"ok": True}
    notify.set_whatsapp_sender(WA())
    try:
        res = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push"))
    finally:
        notify.set_whatsapp_sender(None)
    assert res.delivered and res.fallback_used and res.channels["push"]["apns"]["error"] == "InternalServerError"


def test_a_crash_in_apns_does_not_break_notify(client, fake, monkeypatch):
    async def boom(*a, **k):
        raise ValueError("kaboom")
    monkeypatch.setattr(apns, "send_to_user", boom)
    res = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push"))
    assert not res.delivered and res.channels["push"]["apns"]["error"] == "ValueError"


def test_other_people_get_nothing(client, fake, apple):
    _register(client, fake, "erin")
    res = run(notify.notify("chiara", {"title": "T", "body": "B"}, channel="push"))
    assert apple.seen == [] and "apns" not in res.channels["push"]


def test_web_push_is_untouched(client, fake, apple, monkeypatch):
    """Web Push (SPEC §434) keeps working next to APNs: a PWA person gets it, an iPhone person gets APNs."""
    _register(client, fake, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    called = []

    async def fake_wp(user_id, **kw):
        called.append(user_id)
        return {"ok": True, "sent": 1}
    monkeypatch.setattr(webpush, "send_to_user", fake_wp)
    res = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push"))
    assert called == ["erin"] and res.channels["push"]["webpush"]["sent"] == 1 and res.channels["push"]["apns"]["sent"] == 1


def test_prefs_view_counts_iphones(client, fake):
    h = _tok(fake)
    assert client.get("/v1/app/notify/prefs", headers=h).json()["available"]["push"] is False
    _register(client, fake)
    d = client.get("/v1/app/notify/prefs", headers=h).json()
    assert d["apns_devices"] == 1 and d["available"]["push"] is True


# ── test endpoint ───────────────────────────────────────────────────────────

def test_test_endpoint(client, fake, apple):
    h = _tok(fake)
    assert client.post("/v1/app/push/apns/test", headers=h).status_code == 404
    _register(client, fake, token=TOKEN_A)
    _register(client, fake, token=TOKEN_B, app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios", device_id="t")
    r = client.post("/v1/app/push/apns/test", headers=h, json={})
    assert r.status_code == 200 and r.json()["sent"] == 2                   # every app of the person
    assert apple.body()["eri"]["kind"] == "test" and apple.body()["aps"]["alert"]["title"] in (
        "Le notifiche funzionano", "Notifications are working")
    r = client.post("/v1/app/push/apns/test", headers=h, json={"app": "tasks"})
    assert r.json()["sent"] == 1


# ── short text by default, open_link, other senders ─────────────────────────

def test_the_text_does_not_travel_unless_the_device_asks(client, fake, apple):
    """Audit P-13: the server default is NO preview (the text would go to Apple in the clear)."""
    body = _body()
    del body["preview"]                                            # the app does not say: server default
    r = client.post("/v1/app/push/apns/register", headers=_tok(fake), json=body)
    assert r.json()["device"]["preview"] is False
    _send(title="Casa: pane", body="Alice ha aggiunto «Pane»", category="message")
    assert apple.body()["aps"]["alert"] != {"title": "Casa: pane", "body": "Alice ha aggiunto «Pane»"}
    body["preview"] = True                                         # the explicit opt-in still works
    client.post("/v1/app/push/apns/register", headers=_tok(fake), json=body)
    apple.reset() if hasattr(apple, "reset") else None
    _send(title="Casa: pane", body="Alice ha aggiunto «Pane»", category="message")
    a = apple.body()["aps"]["alert"]
    assert a == {"title": "Casa: pane", "body": "Alice ha aggiunto «Pane»"}


def test_a_device_can_ask_for_hidden_previews(client, fake, apple):
    _register(client, fake, preview=False)
    _send(title="Casa: pane", body="Alice ha aggiunto «Pane»")
    assert "Pane" not in apple.seen[0].content.decode()


def test_approval_preview_never_carries_the_request_parameters(client, fake, apple):
    _register(client, fake, preview=True)
    _send(category="approval", type="approval", title="ERI vuole riavviare un container", body="ok?",
          approval=_approval())
    raw = apple.seen[0].content.decode()
    assert "plex" not in raw and "restart" not in raw and SECRET not in raw and "ERI vuole riavviare" in raw


def test_approval_open_link_is_where_a_tap_leads(client, fake, apple):
    _register(client, fake)
    _send(category="approval", type="approval", deep_link="brain://approvals/ap123",
          approval=_approval(open_link="brain://chat/conv-9"))
    d = apple.body()
    assert d["eri"]["link"] == "brain://chat/conv-9" and d["aps"]["thread-id"] == "approvals"
    _send(category="approval", type="approval", deep_link="brain://approvals/ap123",
          approval=_approval(open_link="https://evil.example"))
    assert apple.body()["eri"]["link"] == "brain://approvals/ap123"


def test_shared_list_changes_have_their_own_kind(client, fake, apple):
    _register(client, fake, app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios")
    _send(app="tasks", category="message", source="tasks:shared", deep_link="brain://tasks/list/casa")
    assert apple.body()["eri"]["kind"] == "list"
    _register(client, fake, token=TOKEN_B, device_id="d2", app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios",
              preview=False)
    apple.seen.clear()
    _send(app="tasks", category="message", source="tasks:shared")
    assert apple.body(0)["aps"]["alert"]["title"] in ("A shared list changed", "Una lista condivisa è cambiata")


def test_safe_send_never_raises_and_is_quiet_when_off(client, fake, apple, monkeypatch):
    _register(client, fake)
    assert run(apns.safe_send("erin", {"title": "T", "body": "B"}, category="message", source="x", app="chat"))["ok"]
    assert run(apns.safe_send("nobody", {"title": "T", "body": "B"}, category="message", source="x", app="chat")) is None
    monkeypatch.delenv("APNS_KEY_FILE")
    assert run(apns.safe_send("erin", {"title": "T", "body": "B"}, category="message", source="x", app="chat")) is None

    async def boom(*a, **k):
        raise ValueError("x")
    monkeypatch.setattr(apns, "send_to_user", boom)
    assert run(apns.safe_send("erin", {}, category="message", source="x", app="chat"))["error"] == "ValueError"


def test_checkin_reminder_reaches_an_iphone_only_person(client, fake, apple):
    """check-ins and shared lists talk to push.send_push directly: an iPhone-only person is a valid route."""
    from assist import checkins
    _register(client, fake, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    route = run(checkins._push_route("erin"))
    assert route.channel == "push" and "1 dispositiv" in route.masked
    out = run(checkins._deliver(route, {"id": "ck1"}, "Prendi la pillola"))
    assert out["ok"] is True
    d = apple.body()
    assert d["eri"]["kind"] == "checkin" and d["eri"]["link"] == "brain://checkin/ck1"
    assert d["aps"]["category"] == "ERI_CHECKIN" and d["eri"]["checkin"] == {"id": "ck1"}   # SPEC §792: Yes / Snooze on the lock screen


def test_a_person_without_any_device_is_still_refused_by_checkins(client, fake):
    from assist import checkins
    with pytest.raises(checkins.Refused):
        run(checkins._push_route("erin"))


def test_http2_client_is_used_for_real(monkeypatch):
    pytest.importorskip("h2")
    monkeypatch.setattr(apns, "TRANSPORT", None)
    apns.reset()
    c = apns._http()
    assert c._transport._pool._http2 is True          # the real client negotiates h2 with Apple


def test_shared_list_flush_reaches_an_iphone_only_person(client, fake, apple):
    from assist.tasks import shared
    _register(client, fake, app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios")
    shared.set_notify("erin", "casa", True)
    run(shared.record_event("casa", "Casa", "erin", "alice", "added", "Pane"))      # first event of a list: flushed at once
    assert len(apple.seen) == 1
    d = apple.body()
    assert d["eri"]["kind"] == "list" and d["eri"]["link"].startswith("brain://tasks/list/casa")
    assert apple.seen[0].headers["apns-topic"] == "io.github.enricof64.eri.tasks.ios"


# ── SPEC §792: check-in actions, badge, background dismiss, per-platform measure ──

def _wake_on(monkeypatch):
    monkeypatch.delenv("APNS_WAKE", raising=False)


def test_checkin_carries_its_category_and_only_its_id(client, fake, apple):
    _register(client, fake, app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios")
    res = run(notify.notify("erin", {"title": "Hai preso la pillola?", "body": SECRET, "deep_link": "brain://checkin/ck7",
                                     "checkin": {"id": "ck7", "actions": [{"id": "yes", "label": "Sì"}]}},
                            channel="push", category="reminder", source="checkin", app="tasks", fallback=False))
    assert res.delivered
    d = apple.body()
    assert d["aps"]["category"] == "ERI_CHECKIN" and d["eri"]["kind"] == "checkin"
    assert d["eri"]["checkin"] == {"id": "ck7"} and d["eri"]["link"] == "brain://checkin/ck7"
    assert SECRET not in json.dumps(d) and "label" not in json.dumps(d["eri"])
    assert d["aps"]["thread-id"] == "checkins"


def test_checkin_in_a_work_space_has_no_actions(client, fake, apple):
    _register(client, fake)
    clean = {"type": "system", "title": "T", "body": "B", "deep_link": "brain://checkin/ck7",
             "checkin": {"id": "ck7"}, "space": {"id": "ws_1", "name": "x"}}
    run(apns.send_to_user("erin", clean, category="reminder", source="checkin", app="chat"))
    assert "category" not in apple.body()["aps"]


def test_alert_wakes_the_app_for_the_ack_and_carries_the_badge(client, fake, apple, monkeypatch):
    _register(client, fake)
    run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push", category="message", app="chat"))
    d = apple.body()
    assert d["aps"]["content-available"] == 1
    assert d["aps"]["badge"] >= 1                         # the unread rows of ERI Chat, +1 for this one
    monkeypatch.setenv("APNS_WAKE", "0")
    run(notify.notify("erin", {"title": "T2", "body": "B"}, channel="push", category="message", app="chat"))
    assert "content-available" not in apple.body()["aps"]


def test_approval_carries_its_expiry_for_the_client(client, fake, apple):
    _register(client, fake, app="brain", bundle_id="io.github.enricof64.eri.brain.ios")
    exp = int(apns._now()) + 600
    run(notify.notify("erin", {"title": "Approve?", "body": "x", "type": "approval",
                               "approval": {"id": "ap9", "nonce": "n0nce", "expires": exp}}, channel="push", category="approval"))
    d = apple.body()
    assert d["eri"]["approval"]["exp"] == exp and d["aps"]["category"] == "ERI_APPROVAL"
    assert int(apple.seen[-1].headers["apns-expiration"]) <= exp


def test_dismiss_reaches_an_iphone_only_person_with_a_silent_push_and_a_badge(client, fake, apple):
    _register(client, fake, app="tasks", bundle_id="io.github.enricof64.eri.tasks.ios")   # no Android phone at all
    sent = run(notify.dismiss("erin", ["n1", "n2"]))
    assert sent == 2
    bg = [r for r in apple.seen if r.headers["apns-push-type"] == "background"]
    badge = [r for r in apple.seen if r.headers["apns-push-type"] == "alert"]
    assert len(bg) == 1 and len(badge) == 1
    body = json.loads(bg[0].content)
    assert body == {"aps": {"content-available": 1}, "eri": {"v": 1, "type": "dismiss", "ids": ["n1", "n2"]}}
    assert bg[0].headers["apns-priority"] == "5"
    assert set(json.loads(badge[0].content)) == {"aps"} and set(json.loads(badge[0].content)["aps"]) == {"badge"}


def test_dismiss_leaves_the_android_payload_byte_identical(client, fake, apple, monkeypatch):
    sent = []

    async def fake_send(uid, payload, device_id=None, app=None, fallback=True):
        sent.append((app, dict(payload)))
        return {"sent": 1, "failed": 0, "results": [{"ok": True}], "app": app, "app_fallback": False}
    monkeypatch.setattr(push, "send_push", fake_send)
    import json as _j
    st = push.store()
    run(_seed_android(st))
    run(notify.dismiss("erin", ["n1", "n2"]))
    assert sent == [("brain", {"type": "dismiss", "title": "ERI", "body": "n1,n2"})]


async def _seed_android(st):
    async with st.lock:
        st.save([{"user_id": "erin", "device_id": "pixel", "endpoint": "https://ntfy.example.com/upX?up=1",
                  "updated": 1, "created": 1, "failures": 0}])


def test_a_retry_skips_the_devices_that_already_have_it(client, fake, apple):
    _register(client, fake, token=TOKEN_A, device_id="iphone-1")
    _register(client, fake, token=TOKEN_B, device_id="iphone-2", app="chat")
    first = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push", category="message", app="chat"))
    assert len(apple.seen) == 2
    apple.seen.clear()
    again = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push", category="message", app="chat",
                              notification_id=first.notification_id))
    assert again.delivered and apple.seen == []                 # both iPhones already had it: nothing sent twice
    assert again.channels["push"].get("already") is True or again.channels["push"]["apns"]["skipped"] == 2


def test_delivery_measure_is_per_platform(client, fake, apple):
    from assist import inbox
    _register(client, fake)
    r = run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push", category="message", app="chat"))
    h = _tok(fake)
    row = inbox.get(r.notification_id)
    assert "ios:iphone-erin" in row["sent_devices"]
    # an ack without platform means Android (older apps); an iOS ack is its own data point
    client.post("/v1/app/notifications/ack", headers=h, json={"ids": [r.notification_id], "shown_at": row["sent_at"] + 4})
    client.post("/v1/app/notifications/ack", headers=h, json={"ids": [r.notification_id], "platform": "ios", "shown_at": row["sent_at"] + 1})
    client.post("/v1/app/notifications/ack", headers=h, json={"ids": [r.notification_id], "platform": "desktop", "shown_at": row["sent_at"] + 31})
    pl = inbox.delivery_stats(1)["platforms"]
    assert pl["ios"]["sent"] >= 1 and pl["ios"]["shown"] >= 1 and pl["ios"]["median_s"] is not None
    assert pl["android"]["shown"] >= 1 and pl["desktop"]["shown"] >= 1
    assert pl["desktop"]["sent"] == 0 and pl["desktop"]["shown_rate"] is None     # the desktop polls: no «sent»
    st = client.get("/v1/internal/status", headers={"x-internal-secret": os.environ.get("INTERNAL_SECRET", "")})
    if st.status_code == 200:
        assert "platforms" in st.json()["delivery"]


def test_the_archive_row_tells_the_desktop_which_check_in_it_is(client, fake):
    from assist import inbox
    nid = inbox.record("erin", "reminder", "Pillola?", "x", "brain://checkin/ck7", "checkin")
    row = inbox.public(inbox.get(nid))
    assert row["kind"] == "checkin" and row["checkin_id"] == "ck7"
    other = inbox.public(inbox.get(inbox.record("erin", "reminder", "t", "x", "brain://checkin/ck7", "job:x")))
    assert "kind" not in other                                  # only the check-in sender's rows
    bad = inbox.public(inbox.get(inbox.record("erin", "reminder", "t", "x", "brain://checkin/../x", "checkin")))
    assert "kind" not in bad


def test_alert_is_mutable_for_the_notification_service_extension(client, fake, apple, monkeypatch):
    _register(client, fake)
    run(notify.notify("erin", {"title": "T", "body": "B"}, channel="push", category="message", app="chat"))
    assert apple.body()["aps"]["mutable-content"] == 1
    monkeypatch.setenv("APNS_NSE", "0")
    run(notify.notify("erin", {"title": "T2", "body": "B"}, channel="push", category="message", app="chat"))
    assert "mutable-content" not in apple.body()["aps"]


def test_a_checkin_card_is_readable_by_its_owner_only(client, fake):
    import time
    from assist import checkins
    series = checkins.create_series("erin", "medication", "Pillola", [{"due_at": time.time() + 3600, "text": "Hai preso la pillola?"}])
    cid = checkins.items_of("erin", series["id"])[0]["id"]
    r = client.get(f"/v1/checkins/{cid}", headers=_tok(fake, "erin"))
    assert r.status_code == 200 and r.json()["id"] == cid and r.json()["text"] == "Hai preso la pillola?"
    assert client.get(f"/v1/checkins/{cid}", headers=_tok(fake, "mallory")).status_code == 404
    assert client.get("/v1/checkins/nope", headers=_tok(fake, "erin")).status_code == 404
