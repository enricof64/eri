# SPDX-License-Identifier: MPL-2.0
"""P9: /v1/internal/push/{rotta} (compatibile coi webhook di Hermes) e auth interna."""
import hashlib
import hmac
import json

import httpx
import pytest

from assist import internal, notify, push

SECRET = "s3gr3to-di-prova"
EP = "https://ntfy.example.com/upErin1?up=1"


@pytest.fixture(autouse=True)
def _p9(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("PUSH_ROUTE_SECRET_PUSH_ERIN", SECRET)
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    push.reset()
    notify.reset_stats()
    internal.reset_state()
    yield
    push.reset()


def _register(tmp_path):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "pixel9", "instance": "", "endpoint": EP,
         "updated": 1, "created": 1, "failures": 0}]}))


def _ntfy(fake, status=200):
    seen = []
    fake.routes["POST ntfy.example.com/upErin1"] = lambda req: (seen.append(req), httpx.Response(status))[1]
    return seen


def _signed(message, secret=SECRET, **extra):
    """Esattamente come firmano wealth-snapshot.py e health_insights.py."""
    body = json.dumps({"message": message, **extra}, ensure_ascii=False).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"}


def test_valid_signature_delivers_200(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _signed("😴 Stanotte: 7h 12m di sonno (efficienza 91%)")
    r = client.post("/v1/internal/push/push-erin", content=body, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "delivered" and d["delivered"] == 1 and d["route"] == "push-erin"
    sent = json.loads(seen[0].content)
    assert sent["body"].startswith("😴 Stanotte") and sent["title"] == "ERI" and sent["type"] == "system"


def test_legacy_push_route_shares_the_secret(client, fake, tmp_path):
    """`/webhooks/push` e' scritto a mano in due script: stessa firma di push-erin."""
    _register(tmp_path)
    _ntfy(fake)
    body, h = _signed("Proposte avatar Monica pronte")
    assert client.post("/v1/internal/push/push", content=body, headers=h).status_code == 200


def test_owner_route_name_and_secret_follow_the_owner_id(client, fake, tmp_path, monkeypatch):
    """Compat: an install whose owner id is a first name keeps the route and the
    secret it had on Hermes, `push-<id>` signed with PUSH_ROUTE_SECRET_PUSH_<ID>.
    Nothing in the source names the owner: both are derived from owner.user_id()."""
    monkeypatch.setenv("BRAIN_DEFAULT_USER", "giulia")
    monkeypatch.setenv("PUSH_ROUTE_SECRET_PUSH_GIULIA", "segreto-di-giulia")
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "giulia", "device_id": "pixel9", "instance": "", "endpoint": EP,
         "updated": 1, "created": 1, "failures": 0}]}))
    _ntfy(fake)
    body, h = _signed("backup ok", secret="segreto-di-giulia")
    r = client.post("/v1/internal/push/push-giulia", content=body, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["route"] == "push-giulia"
    # `push` (no suffix) shares the owner's secret, whoever the owner is.
    assert client.post("/v1/internal/push/push", content=body, headers=h).status_code == 200
    # The previous owner's route is not a route any more.
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code != 200


def test_nothing_delivered_is_502_not_200(client, fake):
    body, h = _signed("nessun dispositivo registrato")
    r = client.post("/v1/internal/push/push-erin", content=body, headers=h)
    assert r.status_code == 502
    d = r.json()
    assert d["status"] == "error" and d["error"] == "Delivery failed" and d["delivered"] == 0
    assert notify.STATS["failed"] == 1


@pytest.mark.parametrize("mutate", [
    lambda b, h: (b, {**h, "X-Hub-Signature-256": "sha256=" + "0" * 64}),   # firma sbagliata
    lambda b, h: (b + b" ", h),                                               # corpo alterato
    lambda b, h: (b, {"Content-Type": "application/json"}),                   # firma assente
    lambda b, h: (b, {**h, "X-Hub-Signature-256": h["X-Hub-Signature-256"][7:]}),  # senza prefisso
])
def test_bad_signature_401(client, fake, tmp_path, mutate):
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = mutate(*_signed("ciao"))
    r = client.post("/v1/internal/push/push-erin", content=body, headers=h)
    assert r.status_code == 401 and r.json() == {"error": "Invalid signature"}
    assert seen == []


def test_wrong_secret_401(client, fake):
    body, h = _signed("ciao", secret="altro")
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code == 401


def test_unknown_route_404_and_route_without_secret_403(client, fake, monkeypatch):
    body, h = _signed("x")
    assert client.post("/v1/internal/push/nonesiste", content=body, headers=h).status_code == 404
    # infra esiste ma senza segreto configurato resta chiusa
    assert client.post("/v1/internal/push/infra", content=body, headers=h).status_code == 403
    monkeypatch.delenv("PUSH_ROUTE_SECRET_PUSH_ERIN")
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code == 403


def test_secret_from_file(client, fake, tmp_path, monkeypatch):
    _register(tmp_path)
    _ntfy(fake)
    monkeypatch.delenv("PUSH_ROUTE_SECRET_PUSH_ERIN")
    f = tmp_path / "secrets.json"
    f.write_text(json.dumps({"push-erin": "dal-file"}))
    monkeypatch.setenv("PUSH_ROUTE_SECRETS_FILE", str(f))
    body, h = _signed("x", secret="dal-file")
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code == 200


def test_missing_message_422_and_extra_fields(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _signed("")
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code == 422
    body, h = _signed("Snapshot patrimonio", title="Patrimonio", category="reminder",
                      deep_link="brain://today")
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code == 200
    sent = json.loads(seen[-1].content)
    assert sent["title"] == "Patrimonio" and sent["type"] == "reminder" and sent["deep_link"] == "brain://today"


def test_duplicate_delivery_id(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _signed("una volta sola")
    h["X-Request-ID"] = "abc"
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).json()["status"] == "delivered"
    assert client.post("/v1/internal/push/push-erin", content=body, headers=h).json()["status"] == "duplicate"
    assert len(seen) == 1


def test_internal_token_fail_closed(client, fake, monkeypatch):
    assert client.post("/v1/internal/jobs/compleanni").status_code == 401
    assert client.post("/v1/internal/jobs/compleanni",
                       headers={"Authorization": "Bearer sbagliato"}).status_code == 401
    monkeypatch.setenv("INTERNAL_TOKEN", "")
    r = client.post("/v1/internal/jobs/compleanni", headers={"Authorization": "Bearer "})
    assert r.status_code == 503
    # un token sbmcp dell'app non apre gli endpoint interni
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    assert client.get("/v1/internal/status", headers={"Authorization": "Bearer sbmcp_e"}).status_code == 401


def test_status(client, fake):
    r = client.get("/v1/internal/status", headers={"Authorization": "Bearer int-tok"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["push_routes"]["push-erin"]["secret_configured"] is True
    assert "notify" in d and "jobs" in d and "background" in d
    assert SECRET not in r.text


def test_status_whatsapp_user_is_the_primary_user(client, fake):
    # B12: no hard-coded name; the registry's primary user
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    from assist import brain
    brain.reset_cache()
    d = client.get("/v1/internal/status", headers={"Authorization": "Bearer int-tok"}).json()
    assert d["whatsapp_user"] == "alice" and d["whatsapp_available"] is False
    assert "whatsapp_available_erin" not in d


def test_unknown_job_404(client, fake):
    r = client.post("/v1/internal/jobs/nope", headers={"Authorization": "Bearer int-tok"})
    assert r.status_code == 404


# ── rotta infra (ex /webhooks/infra di Hermes) ──────────────────────────────

INFRA = "infra-s3gr3to"


def _infra(payload, secret=INFRA):
    body = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"}


def test_infra_failure_from_cron_monitor_is_notified(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_INFRA", INFRA)
    _register(tmp_path)
    seen = _ntfy(fake)
    # corpo identico a /etc/second-brain/cron-monitor.sh (_cmon_hermes)
    body, h = _infra({"name": "sb_scripts_drift", "status": "failed", "source": "cron",
                      "priority_hint": "normal", "output": "Exit code 1, duration 3s", "error": "",
                      "timestamp": "2026-10-08T10:00:00Z"})
    r = client.post("/v1/internal/push/infra", content=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "delivered", r.text
    sent = json.loads(seen[0].content)
    assert "sb_scripts_drift" in sent["body"] and "Exit code 1" in sent["body"]
    assert sent["title"].startswith("Problema")
    # stesso avviso entro un'ora: una volta sola
    r = client.post("/v1/internal/push/infra", content=body, headers=h)
    assert r.json()["status"] == "duplicate" and len(seen) == 1


def test_infra_success_is_accepted_but_not_notified(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_INFRA", INFRA)
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _infra({"name": "backup-offsite", "status": "ok", "source": "cron", "output": "fatto"})
    r = client.post("/v1/internal/push/infra", content=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "ignored" and seen == []
    body, h = _infra({"event_type": "up", "job": "x"})
    assert client.post("/v1/internal/push/infra", content=body, headers=h).json()["status"] == "ignored"


def test_infra_healthchecks_down_and_diun_token_header(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_INFRA", INFRA)
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _infra({"event_type": "down", "job": "offsite-backup", "last_output": "restic: lock"})
    assert client.post("/v1/internal/push/infra", content=body, headers=h).status_code == 200
    assert "offsite-backup" in json.loads(seen[-1].content)["body"]
    # diun: token statico invece della firma (come notify-hermes.sh)
    diun = json.dumps({"name": "diun", "status": "ok", "source": "diun",
                       "output": "Nuova immagine disponibile: searxng/searxng:latest (update)"}).encode()
    r = client.post("/v1/internal/push/infra", content=diun,
                    headers={"Content-Type": "application/json", "X-Gitlab-Token": INFRA})
    assert r.status_code == 200 and r.json()["status"] == "delivered", r.text
    assert "searxng" in json.loads(seen[-1].content)["body"]
    bad = client.post("/v1/internal/push/infra", content=diun,
                      headers={"Content-Type": "application/json", "X-Gitlab-Token": "sbagliato"})
    assert bad.status_code == 401


def test_token_header_is_refused_on_other_routes(client, fake, tmp_path):
    _register(tmp_path)
    _ntfy(fake)
    r = client.post("/v1/internal/push/push-erin", content=json.dumps({"message": "x"}).encode(),
                    headers={"Content-Type": "application/json", "X-Gitlab-Token": SECRET})
    assert r.status_code == 401


# ── POST /v1/internal/notify (one person; Google mirror, SPEC §310) ─────────

def test_notify_person_needs_the_internal_token(client, fake, tmp_path):
    body = {"user_id": "erin", "title": "t", "body": "Google needs to be reconnected"}
    assert client.post("/v1/internal/notify", json=body).status_code == 401
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    assert client.post("/v1/internal/notify", json=body,
                       headers={"Authorization": "Bearer sbmcp_e"}).status_code == 401


def test_notify_person_delivers_to_that_person_only(client, fake, tmp_path):
    _register(tmp_path)
    seen = _ntfy(fake)
    h = {"Authorization": "Bearer int-tok"}
    r = client.post("/v1/internal/notify", headers=h, json={
        "user_id": "erin", "title": "Google", "body": "Reconnect your Google account", "deep_link": "/?settings=x"})
    assert r.status_code == 200 and r.json()["delivered"] == 1
    assert json.loads(seen[0].content)["body"] == "Reconnect your Google account"
    # nobody else's registration is used, and bad input is refused
    assert client.post("/v1/internal/notify", headers=h, json={"user_id": "../x", "body": "b"}).status_code == 422
    assert client.post("/v1/internal/notify", headers=h, json={"user_id": "erin", "body": ""}).status_code == 422
    r = client.post("/v1/internal/notify", headers=h, json={"user_id": "mallory", "body": "b"})
    assert r.status_code == 502 and len(seen) == 1


def test_an_empty_or_old_name_title_becomes_the_receivers_assistant_name(client, fake, tmp_path, monkeypatch):
    from assist import config
    _register(tmp_path)
    seen = _ntfy(fake)
    monkeypatch.setenv("ASSISTANT_NAME", "Nova")
    config.reset()
    for given in ("", "   ", "ERI", "eri", None):
        extra = {} if given is None else {"title": given}
        body, h = _signed("Backup finito", **extra)
        assert client.post("/v1/internal/push/push-erin", content=body, headers=h).status_code == 200
        assert json.loads(seen[-1].content)["title"] == "Nova", given
    body, h = _signed("Snapshot", title="Patrimonio")
    client.post("/v1/internal/push/push-erin", content=body, headers=h)
    assert json.loads(seen[-1].content)["title"] == "Patrimonio"


# ── share-events: ERI Files tells the owner of a public link ───────────────────────────────

SHARE_SECRET = "share-secret-for-tests"


def _share_event(secret=SHARE_SECRET, **ev):
    body = json.dumps({"kind": "share_reported", "to": "erin", "title": "Nova docs", "held": True, **ev}).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"}


def test_a_reported_link_becomes_a_low_priority_push_to_its_owner(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_SHARE_EVENTS", SHARE_SECRET)
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _share_event()
    r = client.post("/v1/internal/share-events", content=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "delivered", r.text
    sent = json.loads(seen[0].content)
    assert "Nova docs" in sent["body"] and "on hold" in sent["body"]
    assert "http" not in sent["body"], "never a link, an id or a password"
    # the same event again (a retry) arrives once
    assert client.post("/v1/internal/share-events", content=body, headers=h).json()["status"] == "duplicate"


def test_an_extended_link_says_who_and_until_when(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_SHARE_EVENTS", SHARE_SECRET)
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _share_event(kind="share_extended", by="Nova", expires=1_800_000_000, held=None)
    assert client.post("/v1/internal/share-events", content=body, headers=h).status_code == 200
    assert json.loads(seen[0].content)["body"] == "Nova extended your public link «Nova docs» until 2027-01-15."


def test_share_events_need_the_secret_and_a_known_kind(client, fake, tmp_path, monkeypatch):
    body, h = _share_event()
    assert client.post("/v1/internal/share-events", content=body, headers=h).status_code == 403, "no secret configured: closed"
    monkeypatch.setenv("PUSH_ROUTE_SECRET_SHARE_EVENTS", SHARE_SECRET)
    bad = {**h, "X-Hub-Signature-256": "sha256=" + "0" * 64}
    assert client.post("/v1/internal/share-events", content=body, headers=bad).status_code == 401
    assert client.post("/v1/internal/share-events", content=body, headers={"Content-Type": "application/json"}).status_code == 401
    # the bearer form (what ERI Files sends next to its signature) is accepted, a wrong one is not
    ok = {"Content-Type": "application/json", "Authorization": f"Bearer {SHARE_SECRET}"}
    _register(tmp_path)
    _ntfy(fake)
    assert client.post("/v1/internal/share-events", content=body, headers=ok).status_code == 200
    assert client.post("/v1/internal/share-events", content=body, headers={**ok, "Authorization": "Bearer nope"}).status_code == 401
    other, h2 = _share_event(kind="something_else")
    assert client.post("/v1/internal/share-events", content=other, headers=h2).status_code == 422
    nobody, h3 = _share_event(to="../x")
    assert client.post("/v1/internal/share-events", content=nobody, headers=h3).status_code == 422


def test_hostile_text_in_a_title_cannot_shape_the_notification(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_SHARE_EVENTS", SHARE_SECRET)
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _share_event(title="Q3\n" + chr(0x202E) + "gnp.exe " + "x" * 500)
    assert client.post("/v1/internal/share-events", content=body, headers=h).status_code == 200
    text = json.loads(seen[0].content)["body"]
    assert "\n" not in text and chr(0x202E) not in text and len(text) < 300


# ── finance-notify: the finance agent's own, notify-only route ─────────────────────────────

BIDI = chr(0x202E)
FIN_SECRET = "finance-notify-secret-for-tests"


def _fin(secret=FIN_SECRET, **kw):
    body = json.dumps({"user_id": "erin", "title": "Bank link", "body": "The Nova Bank link ends in 7 days.", **kw}).encode()
    return body, {"Content-Type": "application/json", "Authorization": f"Bearer {secret}"}


def test_finance_notify_delivers_with_its_own_secret(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_FINANCE_NOTIFY", FIN_SECRET)
    _register(tmp_path)
    seen = _ntfy(fake)
    body, h = _fin(severity="critical")
    r = client.post("/v1/internal/finance-notify", content=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "delivered", r.text
    sent = json.loads(seen[0].content)
    assert sent["title"] == "Bank link" and "7 days" in sent["body"] and sent["priority_hint"] == "critical"
    # the HMAC form works too
    sig = hmac.new(FIN_SECRET.encode(), body, hashlib.sha256).hexdigest()
    r = client.post("/v1/internal/finance-notify", content=body,
                    headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"})
    assert r.status_code == 200


def test_finance_notify_is_closed_without_secret_and_rejects_wrong_ones(client, fake, tmp_path, monkeypatch):
    body, h = _fin()
    assert client.post("/v1/internal/finance-notify", content=body, headers=h).status_code == 403
    monkeypatch.setenv("PUSH_ROUTE_SECRET_FINANCE_NOTIFY", FIN_SECRET)
    assert client.post("/v1/internal/finance-notify", content=body,
                       headers={**h, "Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/v1/internal/finance-notify", content=body,
                       headers={"Content-Type": "application/json"}).status_code == 401
    # the INTERNAL token (erase/export/jobs) must NOT open this route, and this secret must NOT open the internal ones
    assert client.post("/v1/internal/finance-notify", content=body,
                       headers={**h, "Authorization": "Bearer int-tok"}).status_code == 401
    assert client.get("/v1/internal/status", headers={"Authorization": f"Bearer {FIN_SECRET}"}).status_code == 401
    assert client.post("/v1/internal/notify", content=body, headers=h).status_code == 401
    assert client.post("/v1/internal/jobs/anything", content=b"{}", headers=h).status_code == 401


def test_finance_notify_validates_and_caps_input(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_FINANCE_NOTIFY", FIN_SECRET)
    _register(tmp_path)
    seen = _ntfy(fake)
    for bad in ({"user_id": "../x"}, {"body": ""}, {"severity": "panic"}):
        body, h = _fin(**bad)
        assert client.post("/v1/internal/finance-notify", content=body, headers=h).status_code == 422, bad
    body, h = _fin(body="x" * 3000, title="T" + BIDI + "y" * 300)
    assert client.post("/v1/internal/finance-notify", content=body, headers=h).status_code == 200
    sent = json.loads(seen[-1].content)
    assert len(sent["body"]) <= 500 and len(sent["title"]) <= 80 and BIDI not in sent["title"]
    assert client.post("/v1/internal/finance-notify", content=b"x" * 5000, headers=h).status_code == 413
    assert client.post("/v1/internal/finance-notify", content=b"[1]", headers=h).status_code == 400


def test_finance_notify_is_rate_limited(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_ROUTE_SECRET_FINANCE_NOTIFY", FIN_SECRET)
    _register(tmp_path)
    _ntfy(fake)
    body, h = _fin()
    codes = [client.post("/v1/internal/finance-notify", content=body, headers=h).status_code
             for _ in range(internal.FINANCE_NOTIFY_RATE_PER_MIN + 2)]
    assert codes[:internal.FINANCE_NOTIFY_RATE_PER_MIN] == [200] * internal.FINANCE_NOTIFY_RATE_PER_MIN
    assert codes[-1] == 429
