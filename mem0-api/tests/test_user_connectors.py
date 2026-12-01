# SPDX-License-Identifier: AGPL-3.0-only
"""Multi-account connectors (e-mail): per-person instances, who may touch them,
masking, the `default` exclusivity, the internal broker view, the test button.

The registry tables live in a small stateful double (`world`) behind FAKE_DB,
so `registry(force=True)` after a write sees what the route wrote.
"""
import asyncio
import json

import pytest

from conftest import CALLERS, FAKE_DB, REGISTRY, T_SERVICE, bearer, srv


class World:
    def __init__(self):
        self.services = {}          # (user, key) -> config

    def handler(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT user_id, display_name, kind, emails"):
            return [(u, d["display_name"], d["kind"], d["emails"], d["is_primary"],
                     d["persona_prompt"], d["active"], d["is_admin"], d.get("owner_id"))
                    for u, d in REGISTRY["users"].items()]
        if s.startswith("SELECT user_id, shared_id FROM brain_user_groups"):
            return [(u, g) for u, gs in REGISTRY["groups"].items() for g in gs]
        if s.startswith("SELECT subject, object, mode, granted_by"):
            return list(REGISTRY["grants"])
        if s.startswith("SELECT user_id, service, config FROM brain_user_services"):
            return [(u, k, dict(c)) for (u, k), c in self.services.items()]
        if s.startswith("SELECT service, config FROM brain_service_config"):
            return []
        if s.startswith("INSERT INTO brain_user_services"):
            uid, key, cfg = params
            self.services[(uid, key)] = json.loads(cfg)
            return []
        if s.startswith("DELETE FROM brain_user_services"):
            self.services.pop((params[0], params[1]), None)
            return []
        return None


@pytest.fixture
def world():
    w = World()
    FAKE_DB.handler = w.handler
    yield w
    FAKE_DB.handler = None


GMAIL = {"label": "personale", "address": "bob@gmail.com", "password": "abcd efgh ijkl mnop"}
URL = "/v1/users/{u}/services/email/instances/{i}"


def test_catalog_declares_multi(client):
    r = client.get("/v1/connectors", headers=CALLERS["oidc-bob"])
    c = r.json()["connectors"]["email"]
    assert c["multi"] is True and c["exclusive"] == ["default"] and c["scope"] == "per_user"


def test_owner_adds_two_accounts_masked(client, world):
    h = CALLERS["oidc-bob"]
    assert client.patch(URL.format(u="bob", i="personale"), headers=h,
                        json={"config": GMAIL}).status_code == 200
    assert client.patch(URL.format(u="bob", i="lavoro"), headers=h,
                        json={"config": {"address": "c@work.example", "password": "pw-secret-1",
                                         "imap_host": "imap.work.example", "imap_port": 993,
                                         "smtp_host": "smtp.work.example", "smtp_port": 587}}
                        ).status_code == 200
    assert ("bob", "email:personale") in world.services
    r = client.get("/v1/users/bob/services", headers=h).json()["services"]["email"]
    assert r["multi"] and set(r["instances"]) == {"lavoro", "personale"}
    assert r["instances"]["personale"]["config"]["password"] == "…"      # no leading characters of an app password
    assert "pw-secret-1" not in json.dumps(r)
    # instances never show up as orphan rows
    assert not any(k.startswith("email:") for k in
                   client.get("/v1/users/bob/services", headers=h).json()["services"])


def test_non_admin_cannot_touch_someone_else(client, world):
    world.services[("alice", "email:work")] = {"address": "e@x.example", "password": "secret"}
    h = CALLERS["oidc-bob"]
    assert client.get("/v1/users/alice/services/email/instances", headers=h).status_code == 403
    assert client.patch(URL.format(u="alice", i="evil"), headers=h,
                        json={"config": GMAIL}).status_code == 403
    assert client.delete(URL.format(u="alice", i="work"), headers=h).status_code == 403
    assert client.post(URL.format(u="alice", i="work") + "/test", headers=h).status_code == 403
    assert ("alice", "email:evil") not in world.services


def test_admin_may_not_create_a_members_mailbox_but_may_remove_it(client, world):
    h = CALLERS["oidc-alice"]
    r = client.patch(URL.format(u="bob", i="personale"), headers=h, json={"config": GMAIL})
    assert r.status_code == 403 and ("bob", "email:personale") not in world.services
    world.services[("bob", "email:personale")] = dict(GMAIL)
    assert client.delete(URL.format(u="bob", i="personale"), headers=h).status_code == 200
    assert ("bob", "email:personale") not in world.services


def test_default_is_exclusive(client, world):
    h = CALLERS["oidc-bob"]
    client.patch(URL.format(u="bob", i="a"), headers=h, json={"config": {**GMAIL, "default": "true"}})
    client.patch(URL.format(u="bob", i="b"), headers=h, json={"config": {**GMAIL, "default": "true"}})
    assert world.services[("bob", "email:b")]["default"] == "true"
    assert world.services[("bob", "email:a")]["default"] == "false"


def test_validation(client, world):
    h = CALLERS["oidc-bob"]
    assert client.patch(URL.format(u="bob", i="Bad Id"), headers=h,
                        json={"config": GMAIL}).status_code == 422
    assert client.patch(URL.format(u="bob", i="x"), headers=h,
                        json={"config": {**GMAIL, "imap_port": 22}}).status_code == 422
    assert client.patch(URL.format(u="bob", i="x"), headers=h,
                        json={"config": {**GMAIL, "address": "not-an-address"}}).status_code == 422
    assert client.patch(URL.format(u="bob", i="x"), headers=h,
                        json={"config": {**GMAIL, "bogus": 1}}).status_code == 422
    # single-row connectors are not multi
    assert client.patch("/v1/users/bob/services/mealie/instances/x", headers=h,
                        json={"config": {"token": "t"}}).status_code == 404
    assert world.services == {}


def test_max_instances(client, world, monkeypatch):
    monkeypatch.setitem(srv.conn_catalog.CONNECTORS["email"], "max_instances", 2)
    h = CALLERS["oidc-bob"]
    for i in ("a", "b"):
        assert client.patch(URL.format(u="bob", i=i), headers=h, json={"config": GMAIL}).status_code == 200
    r = client.patch(URL.format(u="bob", i="c"), headers=h, json={"config": GMAIL})
    assert r.status_code == 422 and r.headers.get("x-error-code") == "connector.too_many"
    # updating an existing one is still fine
    assert client.patch(URL.format(u="bob", i="a"), headers=h,
                        json={"config": {"label": "x"}}).status_code == 200


def test_delete(client, world):
    h = CALLERS["oidc-bob"]
    client.patch(URL.format(u="bob", i="a"), headers=h, json={"config": GMAIL})
    assert client.delete(URL.format(u="bob", i="a"), headers=h).status_code == 200
    assert world.services == {}
    assert client.delete(URL.format(u="bob", i="a"), headers=h).status_code == 404


def test_internal_view_is_per_user_resolved_and_service_only(client, world):
    world.services[("bob", "email:personale")] = dict(GMAIL)
    world.services[("alice", "email:work")] = {"address": "e@x.example", "password": "pw",
                                                "imap_host": "imap.x.example"}
    assert client.get("/v1/internal/connections/email",
                      headers=CALLERS["oidc-alice"]).status_code == 403
    assert client.get("/v1/internal/connections/email",
                      headers=CALLERS["bob-token"]).status_code == 403
    d = client.get("/v1/internal/connections/email", headers=bearer(T_SERVICE)).json()
    assert d["multi"] is True
    c = d["users"]["bob"]["instances"]["personale"]
    assert c["imap_host"] == "imap.gmail.com" and c["smtp_port"] == 465
    assert c["login"] == "bob@gmail.com" and c["password"] == GMAIL["password"]
    assert set(d["users"]["alice"]["instances"]) == {"work"}


def test_test_button_reports_outcome_only(client, world, monkeypatch):
    world.services[("bob", "email:personale")] = dict(GMAIL)
    srv.registry(force=True)
    seen = {}

    async def fake_check(self, cfg):
        seen.update(cfg)
        return {"ok": False, "reason": "rejected", "imap": "rejected", "smtp": "ok",
                "detail": "server said: password abcd efgh"}
    monkeypatch.setattr(srv.conn_catalog.connector("email"), "check", fake_check)
    r = client.post(URL.format(u="bob", i="personale") + "/test", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    assert r.json() == {"ok": False, "reason": "rejected", "imap": "rejected", "smtp": "ok"}
    assert seen["password"] == GMAIL["password"]
    assert client.post(URL.format(u="bob", i="nope") + "/test",
                       headers=CALLERS["oidc-bob"]).status_code == 404


def test_check_refuses_bad_ports_and_incomplete():
    from brain_core.connectors import registry
    inst = registry.instance("email")
    assert asyncio.run(inst.check({"address": "a@b.example"}))["reason"] == "incomplete"
    r = asyncio.run(inst.check({"address": "a@b.example", "password": "p"}))
    assert r == {"ok": False, "reason": "incomplete", "missing": "host", "hint": "incomplete"}
    r = asyncio.run(inst.check({"address": "a@b.example", "password": "p", "imap_host": "h.example",
                                "smtp_host": "h.example", "imap_port": 25}))
    assert r["reason"] == "bad_config"


# ── Single-row per-user connectors: environment and "ran" belong to the primary ──

@pytest.fixture
def nextcloud_from_env(monkeypatch):
    """The instance's Nextcloud is configured via environment and has run."""
    from mem0api import services
    monkeypatch.setenv("NEXTCLOUD_URL", "https://cloud.example.com")
    monkeypatch.setenv("NEXTCLOUD_USER", "alice")
    monkeypatch.setenv("NEXTCLOUD_PASSWORD", "app-pass-1")
    monkeypatch.setattr(services, "_sources_that_ran", lambda: {"nextcloud"})


def test_env_connector_is_active_for_the_primary(client, world, nextcloud_from_env):
    nc = client.get("/v1/users/alice/services",
                    headers=CALLERS["oidc-alice"]).json()["services"]["nextcloud"]
    assert nc["configured"] is True and nc["elsewhere"] is True and nc["missing"] == []
    assert set(nc["from_env"]) == {"url", "user", "password"}
    assert "app-pass-1" not in json.dumps(nc)


@pytest.mark.parametrize("caller", ["oidc-bob", "oidc-alice"])
def test_env_connector_is_not_configured_for_another_user(client, world, nextcloud_from_env, caller):
    """Bob (not the primary) must not see the primary's environment as his."""
    nc = client.get("/v1/users/bob/services", headers=CALLERS[caller]).json()["services"]["nextcloud"]
    assert nc["configured"] is False and nc["elsewhere"] is False
    assert nc["from_env"] == [] and nc["config"] == {}
    labels = {f["label"] for f in srv.conn_catalog.CONNECTORS["nextcloud"]["fields"] if f["required"]}
    assert labels and set(nc["missing"]) == labels
    assert "cloud.example.com" not in json.dumps(nc)


def test_another_users_own_row_still_counts(client, world, nextcloud_from_env):
    world.services[("bob", "nextcloud")] = {"url": "https://bob.example.com", "user": "bob",
                                            "password": "bob-pass"}
    nc = client.get("/v1/users/bob/services",
                    headers=CALLERS["oidc-bob"]).json()["services"]["nextcloud"]
    assert nc["configured"] is True and nc["elsewhere"] is False and nc["missing"] == []
    assert nc["from_env"] == []


def test_shared_connectors_are_not_listed_per_user(client, world):
    from mem0api import services
    shared = set(services.conn_catalog.catalog(services.conn_catalog.SCOPE_SHARED))
    assert shared, "catalog declares no shared connector"
    out = client.get("/v1/users/bob/services", headers=CALLERS["oidc-bob"]).json()["services"]
    assert not shared & set(out)
