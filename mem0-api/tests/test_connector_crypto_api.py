# SPDX-License-Identifier: AGPL-3.0-only
"""Connector secrets encrypted at rest, seen through the real routes.

What lands in the (fake) tables must be ciphertext; the listing routes never
return a plaintext secret, neither one's own nor someone else's; the internal
service view still hands the consumers the plaintext; a ciphertext moved to
another person's row is not decrypted, and a write that would lose it is
refused.
"""
import base64
import json

import pytest

pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead")

from conftest import CALLERS, FAKE_DB, T_SERVICE, bearer  # noqa: E402
from brain_core import connector_crypto as cc  # noqa: E402

K1 = "k1:" + base64.urlsafe_b64encode(b"\x11" * 32).decode()
K2 = "k2:" + base64.urlsafe_b64encode(b"\x22" * 32).decode()
BOB_TOK = "bob-mealie-token-0001"
ALICE_TOK = "alice-mealie-token-0002"
BOB_MAIL_PW = "bob mail app password"
PAPERLESS_TOK = "paperless-shared-token-03"
PLAINTEXTS = (BOB_TOK, ALICE_TOK, BOB_MAIL_PW, PAPERLESS_TOK)


class World:
    def __init__(self):
        self.services, self.shared = {}, {}

    def handler(self, sql, params):
        from conftest import REGISTRY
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
            return [(k, dict(c)) for k, c in self.shared.items()]
        if s.startswith("INSERT INTO brain_user_services"):
            uid, key, cfg = params
            self.services[(uid, key)] = json.loads(cfg)
            return []
        if s.startswith("DELETE FROM brain_user_services"):
            self.services.pop((params[0], params[1]), None)
            return []
        if s.startswith("INSERT INTO brain_service_config"):
            self.shared[params[0]] = json.loads(params[1])
            return []
        return None

    def dump(self):
        return json.dumps([sorted(self.services.items()), sorted(self.shared.items())])


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("CONNECTOR_KEY", K1)
    monkeypatch.delenv("CONNECTOR_KEY_FILE", raising=False)
    w = World()
    FAKE_DB.handler = w.handler
    yield w
    FAKE_DB.handler = None


def _seed(client):
    assert client.patch("/v1/users/bob/services/mealie", headers=CALLERS["oidc-bob"],
                        json={"config": {"url": "http://mealie:9000", "token": BOB_TOK}}).status_code == 200
    assert client.patch("/v1/users/alice/services/mealie", headers=CALLERS["oidc-alice"],
                        json={"config": {"url": "http://mealie:9000", "token": ALICE_TOK}}).status_code == 200
    assert client.patch("/v1/users/bob/services/email/instances/personale",
                        headers=CALLERS["oidc-bob"],
                        json={"config": {"address": "bob@example.com",
                                         "password": BOB_MAIL_PW}}).status_code == 200
    assert client.patch("/v1/services/paperless", headers=CALLERS["oidc-alice"],
                        json={"config": {"url": "http://paperless:8000",
                                         "token": PAPERLESS_TOK}}).status_code == 200


def test_rows_are_ciphertext_at_rest(client, world):
    _seed(client)
    dump = world.dump()
    for p in PLAINTEXTS:
        assert p not in dump
    row = world.services[("bob", "mealie")]
    assert row["url"] == "http://mealie:9000" and cc.is_sealed(row["token"])
    assert cc.is_sealed(world.services[("bob", "email:personale")]["password"])
    assert world.services[("bob", "email:personale")]["address"] == "bob@example.com"
    assert cc.is_sealed(world.shared["paperless"]["token"])


def test_listings_never_return_plaintext(client, world):
    _seed(client)
    bodies = [
        client.get("/v1/users/bob/services", headers=CALLERS["oidc-bob"]),
        client.get("/v1/users/alice/services", headers=CALLERS["oidc-alice"]),
        client.get("/v1/users/bob/services", headers=CALLERS["oidc-alice"]),      # admin view
        client.get("/v1/users/bob/services/email/instances", headers=CALLERS["oidc-bob"]),
        client.get("/v1/services/paperless", headers=CALLERS["oidc-alice"]),
    ]
    for r in bodies:
        assert r.status_code == 200, r.text
        for p in PLAINTEXTS:
            assert p not in r.text
        assert cc.PREFIX not in r.text                     # nor the ciphertext
    mine = bodies[0].json()["services"]["mealie"]
    assert mine["config"]["token"] == BOB_TOK[:4] + "…" and mine["configured"]
    # bob cannot read alice's connectors at all
    assert client.get("/v1/users/alice/services", headers=CALLERS["oidc-bob"]).status_code == 403


def test_internal_view_decrypts_for_consumers(client, world):
    _seed(client)
    d = client.get("/v1/internal/connections/mealie", headers=bearer(T_SERVICE)).json()
    assert d["users"]["bob"]["token"] == BOB_TOK
    assert d["users"]["alice"]["token"] == ALICE_TOK
    e = client.get("/v1/internal/connections/email", headers=bearer(T_SERVICE)).json()
    assert e["users"]["bob"]["instances"]["personale"]["password"] == BOB_MAIL_PW
    p = client.get("/v1/internal/connections/paperless", headers=bearer(T_SERVICE)).json()
    assert p["config"]["token"] == PAPERLESS_TOK


def test_patch_keeps_secret_and_reseals(client, world):
    _seed(client)
    before = world.services[("bob", "mealie")]["token"]
    assert client.patch("/v1/users/bob/services/mealie", headers=CALLERS["oidc-bob"],
                        json={"config": {"url": "http://mealie:9925"}}).status_code == 200
    row = world.services[("bob", "mealie")]
    assert row["url"] == "http://mealie:9925" and cc.is_sealed(row["token"])
    assert row["token"] != before                     # fresh nonce, same plaintext
    d = client.get("/v1/internal/connections/mealie", headers=bearer(T_SERVICE)).json()
    assert d["users"]["bob"]["token"] == BOB_TOK


def test_swapped_ciphertext_is_not_decrypted_and_not_overwritten(client, world):
    _seed(client)
    # Someone with database access copies bob's ciphertext into alice's row.
    world.services[("alice", "mealie")]["token"] = world.services[("bob", "mealie")]["token"]
    d = client.get("/v1/internal/connections/mealie", headers=bearer(T_SERVICE)).json()
    assert "token" not in d["users"].get("alice", {})
    assert BOB_TOK not in json.dumps(d["users"].get("alice", {}))
    r = client.get("/v1/users/alice/services", headers=CALLERS["oidc-alice"]).json()
    assert r["services"]["mealie"]["locked"] == ["token"]
    r = client.patch("/v1/users/alice/services/mealie", headers=CALLERS["oidc-alice"],
                     json={"config": {"url": "http://x:1"}})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "connector.secret_locked"
    # a full replace (re-entering the secret) is allowed
    assert client.put("/v1/users/alice/services/mealie", headers=CALLERS["oidc-alice"],
                      json={"config": {"url": "http://mealie:9000", "token": ALICE_TOK}}).status_code == 200
    d = client.get("/v1/internal/connections/mealie", headers=bearer(T_SERVICE)).json()
    assert d["users"]["alice"]["token"] == ALICE_TOK


def test_without_key_legacy_plaintext_then_mixed(client, world, monkeypatch):
    monkeypatch.delenv("CONNECTOR_KEY")
    assert client.patch("/v1/users/bob/services/mealie", headers=CALLERS["oidc-bob"],
                        json={"config": {"url": "http://m", "token": BOB_TOK}}).status_code == 200
    assert world.services[("bob", "mealie")]["token"] == BOB_TOK      # inert without a key
    monkeypatch.setenv("CONNECTOR_KEY", K1)
    assert client.patch("/v1/users/alice/services/mealie", headers=CALLERS["oidc-alice"],
                        json={"config": {"url": "http://m", "token": ALICE_TOK}}).status_code == 200
    d = client.get("/v1/internal/connections/mealie", headers=bearer(T_SERVICE)).json()
    assert d["users"]["bob"]["token"] == BOB_TOK                      # plaintext row still read
    assert d["users"]["alice"]["token"] == ALICE_TOK


def test_broken_key_refuses_secret_writes(client, world, monkeypatch, tmp_path):
    monkeypatch.delenv("CONNECTOR_KEY")
    monkeypatch.setenv("CONNECTOR_KEY_FILE", str(tmp_path / "missing.key"))
    r = client.patch("/v1/users/bob/services/mealie", headers=CALLERS["oidc-bob"],
                     json={"config": {"url": "http://m", "token": BOB_TOK}})
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "connector.key_unavailable"
    assert BOB_TOK not in world.dump()


def test_rotation_keeps_reads_working(client, world, monkeypatch):
    _seed(client)
    monkeypatch.setenv("CONNECTOR_KEY", K2 + "," + K1)       # k2 active, k1 still decrypts
    d = client.get("/v1/internal/connections/mealie", headers=bearer(T_SERVICE)).json()
    assert d["users"]["bob"]["token"] == BOB_TOK
    assert client.patch("/v1/users/bob/services/mealie", headers=CALLERS["oidc-bob"],
                        json={"config": {"token": BOB_TOK + "x"}}).status_code == 200
    assert cc.key_id(world.services[("bob", "mealie")]["token"]) == "k2"
