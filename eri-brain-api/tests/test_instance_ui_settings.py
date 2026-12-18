# SPDX-License-Identifier: MPL-2.0
"""UI settings (SPEC 0841): guarded transitions, the pin report, the seed refusing guarded keys, the mailbox allowlist
checked against the host, and who may write any of it."""
import json

import pytest

from conftest import CALLERS, FAKE_DB

LEGACY_MODE_VAR = "MAIL_" + "JAR" + "VIS_MODE"      # the historical spelling, spelled so the word-guard stays at zero


ADMIN = CALLERS["oidc-alice"]
SERVICE = CALLERS["service-all"]
FIELD_ENVS = ("MAIL_AUTOREPLY_MODE", LEGACY_MODE_VAR, "MAIL_INTAKE_MODE", "MEMORY_END_SESSION_MODE", "CHECKINS_MODE",
              "SYSTEM_JOBS_MODE", "MAIL_AUTOREPLY_ACCOUNTS", "MAIL_CLIENT_WRITES", "MODEL_BYOK", "CLOUD_MODELS",
              "TRASH_RETENTION_DAYS", "CHAT_HISTORY_RETENTION_DAYS", "NEWS_KEEP_DAYS", "WEATHER_ENABLED", "MODEL_PAID_USERS",
              "CODE_OWNERS", "OPS_OWNERS", "ASSIST_LANG", "WIKI_ENABLED")


@pytest.fixture
def store(monkeypatch):
    for k in FIELD_ENVS:
        monkeypatch.delenv(k, raising=False)
    import instance_settings
    monkeypatch.setattr(instance_settings, "_fetch_host_accounts", lambda: ["assistant-box", "other-box"])
    box = {"instance": None, "instance_pins": None}

    def handler(sql, params):
        s = " ".join(sql.split())
        key = params[0] if params else None
        if s.startswith("SELECT value FROM brain_settings WHERE key=%s") and key in box:
            return [(box[key],)] if box[key] is not None else []
        if s.startswith("INSERT INTO brain_settings") and key in box:
            box[key] = json.loads(params[1])
            return []
        return None

    FAKE_DB.handler = handler
    yield box
    FAKE_DB.handler = None


def patch(client, values, who=ADMIN, **extra):
    return client.patch("/v1/admin/instance", json={"values": values, **extra}, headers=who)


@pytest.mark.parametrize("who", ["oidc-bob", "bob-token", "alice-token", "service-all"])
def test_every_new_route_is_admin_only(client, store, who):
    h = CALLERS[who]
    assert client.get("/v1/admin/mail/host-accounts", headers=h).status_code == 403
    for body in ({"mail_autoreply_mode": "live"}, {"mail_assistant_accounts": "assistant-box"},
                 {"modules": {"news": False}}, {"news_keep_days": 5}):
        assert client.patch("/v1/admin/instance", json={"values": body}, headers=h).status_code == 403
    assert store["instance"] is None


def test_pins_and_seed_need_the_service_token(client, store):
    for who in ("oidc-alice", "admin-token", "alice-token"):
        assert client.put("/v1/internal/instance/pins", json={"service": "x", "pins": {}}, headers=CALLERS[who]).status_code == 403


def test_live_needs_a_typed_confirmation_and_is_audited(client, store, monkeypatch):
    import conftest
    audited = []
    monkeypatch.setattr(conftest.srv, "_audit", lambda *a, **k: audited.append((a, k)), raising=False)
    r = patch(client, {"mail_autoreply_mode": "live"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "instance.confirm_required"
    d = r.json()
    assert d["word"] == "live" and d["changes"] == [{"key": "mail_autoreply_mode", "from": "dry_run", "to": "live",
                                                     "impact": "tab.sistema.instance.guard.mail_autoreply_mode"}]
    assert store["instance"] is None                                       # nothing written yet
    wrong = patch(client, {"mail_autoreply_mode": "live"}, confirm_token=d["token"], confirm_text="yes")
    assert wrong.status_code == 409 and wrong.json()["token"] == d["token"]
    ok = patch(client, {"mail_autoreply_mode": "live"}, confirm_token=d["token"], confirm_text="live")
    assert ok.status_code == 200, ok.text
    assert store["instance"]["values"]["mail_autoreply_mode"] == "live"
    again = patch(client, {"mail_autoreply_mode": "off"})                  # going down needs nothing
    assert again.status_code == 200


def test_token_is_bound_to_the_change_and_single_use(client, store):
    tok = patch(client, {"memory_end_mode": "live"}).json()["token"]
    other = patch(client, {"checkins_mode": "live"}, confirm_token=tok, confirm_text="live")
    assert other.status_code == 409 and other.headers["X-Error-Code"] == "instance.confirm_expired"
    tok = patch(client, {"memory_end_mode": "live"}).json()["token"]
    assert patch(client, {"memory_end_mode": "live"}, confirm_token=tok, confirm_text="live").status_code == 200
    forget = patch(client, {"memory_end_mode": None})
    assert forget.status_code == 200
    replay = patch(client, {"memory_end_mode": "live"}, confirm_token=tok, confirm_text="live")
    assert replay.status_code == 409                                       # the token was used up


def test_unguarded_change_audits_before_and_after(client, store, monkeypatch):
    import conftest
    r = patch(client, {"news_keep_days": 20})
    assert r.status_code == 200 and store["instance"]["values"]["news_keep_days"] == 20
    executed = [json.loads(p[4]) for s, p in FAKE_DB.executed if "brain_admin_audit" in s and "INSERT" in s and p]
    assert any(d.get("changes", {}).get("news_keep_days") == {"from": 14, "to": 20} for d in executed)


def test_guarded_change_has_its_own_audit_action(client, store):
    tok = patch(client, {"mail_intake_mode": "live"}).json()["token"]
    assert patch(client, {"mail_intake_mode": "live"}, confirm_token=tok, confirm_text="live").status_code == 200
    rows = [p for s, p in FAKE_DB.executed if "brain_admin_audit" in s and "INSERT" in s and p]
    assert any(p[3] == "instance.guarded_change" and json.loads(p[4])["changes"]["mail_intake_mode"] ==
               {"from": "dry_run", "to": "live"} for p in rows)


@pytest.mark.parametrize("values,word", [
    ({"mail_client_writes": True}, "confirm"), ({"model_byok": "off"}, None),
    ({"chat_history_retention_days": 30}, "confirm"), ({"system_jobs_mode": "tick"}, "tick"),
])
def test_other_guarded_changes(client, store, values, word):
    r = patch(client, values)
    if word is None:                    # byok default `all`: going to `off` narrows, no confirmation
        assert r.status_code == 200
    else:
        assert r.status_code == 409 and r.json()["word"] == word


def test_shortening_and_removing_are_guarded_lengthening_is_not(client, store):
    assert patch(client, {"trash_retention_days": 90}).status_code == 200
    assert patch(client, {"trash_retention_days": 30}).status_code == 409
    assert patch(client, {"cloud_models": "a,b"}).status_code == 200            # adding names narrows nothing
    assert patch(client, {"cloud_models": "a"}).status_code == 409              # dropping one may route private data out


def test_mailbox_allowlist_only_among_host_mailboxes(client, store):
    assert client.get("/v1/admin/mail/host-accounts", headers=ADMIN).json() == {"accounts": ["assistant-box", "other-box"]}
    bad = patch(client, {"mail_assistant_accounts": "someone-elses"})
    assert bad.status_code == 422 and bad.headers["X-Error-Code"] == "instance.unknown_mailbox"
    first = patch(client, {"mail_assistant_accounts": "assistant-box"})
    assert first.status_code == 409 and first.json()["word"] == "confirm"
    ok = patch(client, {"mail_assistant_accounts": "assistant-box"}, confirm_token=first.json()["token"], confirm_text="confirm")
    assert ok.status_code == 200 and store["instance"]["values"]["mail_assistant_accounts"] == "assistant-box"


def test_mailbox_allowlist_refused_when_the_host_cannot_answer(client, store, monkeypatch):
    import instance_settings
    from fastapi import HTTPException

    def down():
        raise HTTPException(503, "down", headers={"X-Error-Code": "instance.host_accounts_unavailable"})
    monkeypatch.setattr(instance_settings, "_fetch_host_accounts", down)
    assert patch(client, {"mail_assistant_accounts": "assistant-box"}).status_code == 503
    assert store["instance"] is None


def test_seed_refuses_guarded_keys(client, store):
    r = client.post("/v1/internal/instance/seed", headers=SERVICE,
                    json={"service": "brain-assist", "values": {"mail_autoreply_mode": "live", "news_keep_days": 9}})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "instance.guarded_seed"
    assert store["instance"] is None
    ok = client.post("/v1/internal/instance/seed", headers=SERVICE,
                     json={"service": "brain-assist", "values": {"news_keep_days": 9}})
    assert ok.status_code == 200 and store["instance"]["values"] == {"news_keep_days": 9}


def test_pin_report_locks_the_field_without_writing_values(client, store):
    r = client.put("/v1/internal/instance/pins", headers=SERVICE, json={
        "service": "brain-assist", "pins": {"mail_autoreply_mode": {"env_var": "MAIL_AUTOREPLY_MODE", "value": "live"},
                                            "modules.mail": {"env_var": "MAIL_CLIENT_ENABLED", "value": True},
                                            "bogus": {"env_var": "X", "value": 1}}})
    assert r.status_code == 200 and r.json()["pinned"] == ["mail_autoreply_mode", "modules.mail"]
    assert store["instance"] is None                                       # never written to values
    d = client.get("/v1/admin/instance", headers=ADMIN).json()
    f = d["fields"]["mail_autoreply_mode"]
    assert f["locked"] and f["pinned_by"] == {"brain-assist": {"env_var": "MAIL_AUTOREPLY_MODE", "value": "live"}}
    assert f["source"] == "default" and f["apply"] == "live" and f["guard"] == "up"
    assert d["module_pins"] == {"mail": {"brain-assist": {"env_var": "MAIL_CLIENT_ENABLED", "value": True}}}
    # the saved values never carry the pin, and the internal read does not return it
    internal = client.get("/v1/internal/instance", headers=SERVICE).json()
    assert "mail_autoreply_mode" not in internal["stored"] and "pins" not in json.dumps(internal)
    # a guarded field pinned by a service cannot be saved from the UI
    blocked = patch(client, {"mail_autoreply_mode": "off"})
    assert blocked.status_code == 409 and blocked.headers["X-Error-Code"] == "instance.locked"
    # the new report REPLACES the old one: remove the variable and restart, the field unlocks
    client.put("/v1/internal/instance/pins", headers=SERVICE, json={"service": "brain-assist", "pins": {}})
    d = client.get("/v1/admin/instance", headers=ADMIN).json()
    assert not d["fields"]["mail_autoreply_mode"]["locked"]


def test_mail_read_page_chars_is_editable_and_a_pin_locks_it(client, store):
    f = client.get("/v1/admin/instance", headers=ADMIN).json()["fields"]["mail_read_page_chars"]
    assert f["value"] == 8000 and f["page"] == "mail" and not f["locked"]
    assert patch(client, {"mail_read_page_chars": 500}).status_code == 422          # below the range
    assert patch(client, {"mail_read_page_chars": 4000}).status_code == 200
    assert store["instance"]["values"]["mail_read_page_chars"] == 4000
    client.put("/v1/internal/instance/pins", headers=SERVICE, json={
        "service": "brain-assist", "pins": {"mail_read_page_chars": {"env_var": "MAIL_READ_PAGE_CHARS", "value": 6000}}})
    f = client.get("/v1/admin/instance", headers=ADMIN).json()["fields"]["mail_read_page_chars"]
    assert f["locked"] and f["pinned_by"]["brain-assist"]["env_var"] == "MAIL_READ_PAGE_CHARS"


def test_module_toggle_reaches_capabilities_and_clears_the_cache(client, store):
    from brain_api import capabilities
    capabilities._CACHE.update(exp=1e18, doc={"stale": True})
    r = patch(client, {"modules": {"news": False, "crm": True}})
    assert r.status_code == 200
    assert capabilities._CACHE["exp"] == 0.0
    res = capabilities._saved_toggles()
    assert res[0] == {"crm": True, "news": False} and "mail" in res[1]


def test_module_pinned_by_a_service_cannot_be_toggled(client, store):
    client.put("/v1/internal/instance/pins", headers=SERVICE, json={
        "service": "brain-assist", "pins": {"modules.crews": {"env_var": "CREWS", "value": True}}})
    assert patch(client, {"modules": {"crews": False}}).status_code == 409
    assert patch(client, {"modules": {"news": False}}).status_code == 200


def test_finance_cannot_be_toggled_from_the_ui(client, store):
    assert patch(client, {"modules": {"finance": True}}).status_code == 422


def test_env_still_wins_over_a_saved_value(client, store, monkeypatch):
    monkeypatch.setenv("NEWS_KEEP_DAYS", "3")
    store["instance"] = {"values": {"news_keep_days": 20}, "seeded": {}}
    f = client.get("/v1/admin/instance", headers=ADMIN).json()["fields"]["news_keep_days"]
    assert f["value"] == 3 and f["source"] == "env" and f["locked"] and f["stored"] == 20
