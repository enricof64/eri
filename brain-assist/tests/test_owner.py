# SPDX-License-Identifier: AGPL-3.0-only
"""Il proprietario dell'installazione non ha piu' un nome nel sorgente:
registro (cache) > ambiente (bootstrap) > ripiego neutro. Stessa regola per le rotte push,
gli owner degli strumenti, i testi, il meteo di casa e i nomi del router."""
import pytest

from assist import brain, internal, owner, router, services_app
from assist.tools import ops


@pytest.fixture
def no_env(monkeypatch):
    for k in ("BRAIN_DEFAULT_USER", "BRAIN_OWNER_NAME"):
        monkeypatch.delenv(k, raising=False)
    brain.reset_cache()
    yield
    brain.reset_cache()


def test_neutral_fallback(no_env):
    assert owner.user_id() == "owner"
    assert owner.name() == "il proprietario"
    assert owner.with_prep("a", owner.name()) == "al proprietario"
    assert owner.with_prep("di", owner.name()) == "del proprietario"


def test_registry_primary_and_display_name(no_env):
    brain._REG.update({"primary": "alice",
                       "users": {"alice": {"user_id": "alice", "display_name": "Alice Rossi",
                                           "kind": "human"}}})
    assert owner.user_id() == "alice"
    assert owner.name() == "Alice Rossi"
    assert owner.with_prep("a", owner.name()) == "a Alice Rossi"


def test_registry_wins_env_is_only_bootstrap(no_env, monkeypatch):
    """SPEC §39.5: the registry is the source of truth for the primary user;
    BRAIN_DEFAULT_USER only fills in while the registry names nobody."""
    monkeypatch.setenv("BRAIN_DEFAULT_USER", "Bob")
    monkeypatch.setenv("BRAIN_OWNER_NAME", "Roberto")
    assert owner.user_id() == "bob"                      # cold cache: the bootstrap
    brain._REG.update({"primary": "alice", "users": {}})
    assert owner.user_id() == "alice"                    # the registry decides
    assert owner.name() == "Roberto"                     # the display name is still env > registry
    assert owner.users_from_env("MAIL_OWNERS") == ["alice"]
    monkeypatch.setenv("MAIL_OWNERS", "bob, carla")
    assert owner.users_from_env("MAIL_OWNERS") == ["bob", "carla"]


def test_push_route_follows_owner(monkeypatch):
    monkeypatch.setenv("BRAIN_DEFAULT_USER", "bob")
    r = internal.routes()
    assert r["push-bob"]["user"] == "bob"
    assert r["push"]["user"] == "bob" and r["push"]["secret_route"] == "push-bob"
    assert r["infra"]["user"] == "bob"
    monkeypatch.setenv("PUSH_ROUTE_SECRET_PUSH_BOB", "s3cret")
    assert internal.route_secret("push") == "s3cret"
    assert internal.route_secret("push-bob") == "s3cret"


def test_ops_target_has_no_default(monkeypatch, tmp_path):
    key = tmp_path / "k"
    key.write_text("x")
    monkeypatch.setenv("OPS_SSH_KEY", str(key))
    monkeypatch.setenv("OPS_SSH_BIN", "sh")
    monkeypatch.delenv("OPS_SSH_TARGET", raising=False)
    assert ops.target() == "" and not ops.configured()
    monkeypatch.setenv("OPS_SSH_TARGET", "root@192.0.2.10")
    assert ops.configured()
    assert ops.ssh_argv("status x")[-2] == "root@192.0.2.10"


def test_weather_home_needs_coordinates(monkeypatch):
    for k in ("WEATHER_HOME_NAME", "WEATHER_HOME_LAT", "WEATHER_HOME_LON"):
        monkeypatch.delenv(k, raising=False)
    assert services_app.home() is None
    monkeypatch.setenv("WEATHER_HOME_NAME", "Torino")
    monkeypatch.setenv("WEATHER_HOME_LAT", "45.07")
    monkeypatch.setenv("WEATHER_HOME_LON", "7.69")
    assert services_app.home() == {"name": "Torino", "lat": 45.07, "lon": 7.69}


def test_router_person_names_from_registry(no_env, monkeypatch):
    monkeypatch.delenv("BRAIN_HOUSEHOLD_NAMES", raising=False)
    brain._REG.update({"users": {
        "giulia": {"user_id": "giulia", "display_name": "Giulia Bianchi", "kind": "human"},
        "family": {"user_id": "family", "display_name": "Family", "kind": "shared"}}})
    assert "giulia" in router.person_names() and "family" not in router.person_names()
    assert router.person_rx().search("che fa Giulia domani")
    monkeypatch.setenv("BRAIN_HOUSEHOLD_NAMES", "Nonna Pina")
    assert "nonna pina" in router.person_names()
