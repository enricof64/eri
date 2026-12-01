# SPDX-License-Identifier: AGPL-3.0-only
"""Shared API keys (SPEC §200): an administrator shares a Personal key with everybody or with chosen
people, with a monthly budget per person.

Fictional people only: `erin` (administrator, owns the key), `bob` and `cleo` (members). The providers,
LiteLLM and mem0-api are httpx MockTransport routes: no real key, no network, no spend.
"""
import ast
import json
import pathlib
import re
from types import SimpleNamespace

import httpx
import pytest

from assist import busy_offer, brain, model_registry, orchestrator, paid_models
from assist.auth import Principal
from assist.errors import ApiError

from test_code import code_env  # noqa: F401  (fixture)
from test_code_p3 import KEY, SECRET, WEB, _add_model, _add_provider, paid_env  # noqa: F401  (fixture)

BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
CLEO = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "cleo@example.org"}


@pytest.fixture
def team(fake, code_env, paid_env):  # noqa: F811
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"},
                  {"user_id": "cleo", "display_name": "Cleo", "kind": "human"},
                  {"user_id": "gone", "display_name": "Gone", "kind": "human", "active": False},
                  {"user_id": "team", "display_name": "Team", "kind": "shared"}]
    for u in ("bob", "cleo"):
        fake.routes[f"GET mem0/v1/users/by-email/{u}@example.org"] = (
            lambda req, u=u: httpx.Response(200, json={"user_id": u, "scopes": [u]}))
    brain.reset_cache()
    yield paid_env
    brain.reset_cache()


def _setup(client, budget=5.0):
    pid = _add_provider(client, budget=budget).json()["id"]
    assert _add_model(client, pid).status_code == 200
    return pid, f"{pid}/claude-test-1"


def _share(client, pid, who, per_user=None, headers=WEB):
    return client.put(f"/v1/models/paid/providers/{pid}/sharing", headers=headers,
                      json={"shared_with": who, "per_user_monthly_budget": per_user})


def _chat_ids(client, headers):
    r = client.get("/v1/models/registry?use=chat", headers=headers)
    assert r.status_code == 200, r.text
    return {m["id"]: m for m in r.json()["results"] if m["paid"]}


def _principal(uid):
    return Principal(user_id=uid, scopes=(uid,), token_name=f"web:{uid}", declared_scope=uid)


def test_private_until_shared_and_only_an_admin_shares(client, team):
    pid, mid = _setup(client)
    assert _chat_ids(client, BOB) == {}                       # explicit opt-in: private by default
    r = _share(client, pid, "all", headers=BOB)               # a member has no such key (404) ...
    assert r.status_code in (403, 404)
    assert _share(client, pid, "all", headers=WEB).status_code == 200
    assert set(_chat_ids(client, BOB)) == {mid} and _chat_ids(client, BOB)[mid]["key"] == "shared"
    # ... and a non-admin owner cannot share their own key either
    pb = client.post("/v1/models/paid/providers", headers=BOB, json={
        "kind": "anthropic", "api_key": KEY, "monthly_budget": 3, "currency": "USD"}).json()["id"]
    r = _share(client, pb, "all", headers=BOB)
    assert r.status_code == 403 and r.json()["error"]["code"] == "models.share_admin_only"


def test_share_with_chosen_people_and_unshare(client, team):
    pid, mid = _setup(client)
    bad = _share(client, pid, ["bob", "nobody"])
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "models.share_unknown_person"
    assert _share(client, pid, ["gone"]).status_code == 422          # inactive
    assert _share(client, pid, ["team"]).status_code == 422          # not a person
    assert _share(client, pid, ["bob"]).status_code == 200
    assert set(_chat_ids(client, BOB)) == {mid} and _chat_ids(client, CLEO) == {}
    bob = _principal("bob")
    assert orchestrator._explicit_model_ok(mid, bob) is True
    assert model_registry.resolve_code("bob", mid, None, scope="bob")[0].id == mid
    assert _share(client, pid, None).status_code == 200              # unshare: gone at once
    assert _chat_ids(client, BOB) == {} and orchestrator._explicit_model_ok(mid, bob) is False
    with pytest.raises(model_registry.RegistryError):
        model_registry.resolve_code("bob", mid, None, scope="bob")


def test_a_shared_key_never_reaches_a_member(client, team):
    pid, mid = _setup(client)
    _share(client, pid, "all", per_user=2)
    for h in (BOB, CLEO):
        body = json.dumps([client.get("/v1/models/paid", headers=h).json(),
                           client.get("/v1/models/paid/usage", headers=h).json(),
                           client.get("/v1/models/registry?use=chat", headers=h).json()])
        assert KEY not in body and "\"key_hint\"" not in body and "…0000" not in body
    mine = client.get("/v1/models/paid", headers=BOB).json()
    assert mine["providers"] == [] and mine["can_share"] is False and mine["people"] == []
    assert [x["id"] for x in mine["shared_with_me"]] == [pid]
    assert mine["shared_with_me"][0]["per_user_monthly_budget"] == 2
    # a member cannot touch the owner's key or its sharing
    assert client.delete(f"/v1/models/paid/providers/{pid}", headers=BOB).status_code in (403, 404)
    assert _share(client, pid, None, headers=BOB).status_code in (403, 404)
    assert client.get(f"/v1/models/paid/providers/{pid}/catalog", headers=BOB).status_code in (403, 404)


def test_per_user_budget_trips_for_the_member_only(client, team):
    pid, mid = _setup(client, budget=100)
    _share(client, pid, "all", per_user=3)
    paid_models.ensure_budget(mid, "bob")
    paid_models.record("bob", mid, "chat", "c1", 1_000_000, 0)       # 3.0 = Bob's whole share
    with pytest.raises(ApiError) as e:
        paid_models.ensure_budget(mid, "bob")
    assert e.value.status_code == 402 and e.value.code == "models.budget_exceeded"
    assert "your monthly budget" in e.value.message
    paid_models.ensure_budget(mid, "cleo")                            # Cleo's share is untouched
    paid_models.record("erin", mid, "chat", "c2", 5_000_000, 0)       # the owner has no per-person cap
    paid_models.ensure_budget(mid, "erin")


def test_provider_cap_still_binds_everybody(client, team):
    pid, mid = _setup(client, budget=4)
    _share(client, pid, "all", per_user=3)
    paid_models.record("bob", mid, "chat", "c1", 1_000_000, 0)
    paid_models.record("cleo", mid, "chat", "c2", 1_000_000, 0)       # 6 >= 4 together
    for who in ("bob", "cleo", "erin"):
        with pytest.raises(ApiError) as e:
            paid_models.ensure_budget(mid, who)
        assert e.value.code == "models.budget_exceeded" and "monthly budget of" in e.value.message


def test_no_per_user_budget_means_the_provider_cap_only(client, team):
    pid, mid = _setup(client, budget=100)
    _share(client, pid, "all")
    paid_models.record("bob", mid, "chat", "c1", 10_000_000, 0)
    paid_models.ensure_budget(mid, "bob")


def test_usage_per_person_for_the_owner_and_own_month_for_members(client, team):
    pid, mid = _setup(client, budget=100)
    _share(client, pid, ["bob", "cleo"], per_user=10)
    paid_models.record("bob", mid, "chat", "c1", 1_000_000, 0)
    paid_models.record("cleo", mid, "chat", "c2", 500_000, 0)
    u = client.get("/v1/models/paid/usage", headers=WEB).json()
    assert u["by_person"] == [{"provider_id": pid, "label": "Anthropic", "currency": "USD", "budget": 10.0,
                               "people": [{"user": "bob", "amount": 3.0}, {"user": "cleo", "amount": 1.5}]}]
    prov = client.get("/v1/models/paid", headers=WEB).json()["providers"][0]
    assert prov["shared_with"] == ["bob", "cleo"] and prov["per_user_monthly_budget"] == 10.0
    assert prov["spent_by_person"][0] == {"user": "bob", "amount": 3.0}
    mine = client.get("/v1/models/paid/usage", headers=BOB).json()
    assert mine["month"]["amount"] == 3.0 and mine["by_person"] == []      # no one else's spend
    assert mine["shared_with_me"] == [{"provider_id": pid, "label": "Anthropic", "currency": "USD",
                                       "spent_month": 3.0, "budget": 10.0}]


def test_a_chat_turn_names_whose_budget(client, team):
    pid, mid = _setup(client, budget=100)
    _share(client, pid, "all", per_user=1)
    paid_models.record("bob", mid, "chat", "c1", 1_000_000, 0)
    bob = _principal("bob")
    with pytest.raises(ApiError) as e:
        orchestrator._pick_model(mid, SimpleNamespace(deep=False), bob)
    assert e.value.code == "models.budget_exceeded" and "your monthly budget" in e.value.message


def test_work_space_keys_cannot_be_shared_and_a_space_never_uses_a_shared_key(client, team):
    pid, mid = _setup(client)
    _share(client, pid, "all")
    m = model_registry.load().models[mid]
    assert model_registry.may_use(m, "bob", "bob") is True
    assert model_registry.may_use(m, "bob", "w-7k2m9q4z") is False     # a work scope: not the personal key
    assert model_registry.may_use(m, "bob", None) is True


def test_sharing_survives_byok_owners_and_off(client, team, monkeypatch):
    pid, mid = _setup(client)
    _share(client, pid, "all")
    monkeypatch.setenv("MODEL_BYOK", "owners")
    m = model_registry.load().models[mid]
    assert model_registry.may_use(m, "bob", "bob") is True            # the grant is the permission
    assert client.get("/v1/models/paid", headers=BOB).json()["shared_with_me"][0]["id"] == pid
    monkeypatch.setenv("MODEL_BYOK", "off")
    assert model_registry.may_use(m, "bob", "bob") is False


def test_busy_offer_reads_the_sharing_without_the_env_list(client, team, monkeypatch):
    pid, mid = _setup(client)
    monkeypatch.setenv("BUSY_FALLBACK_MODEL", mid)
    monkeypatch.delenv("BUSY_FALLBACK_USERS", raising=False)
    assert busy_offer.permitted("bob", "bob") is False                 # private
    _share(client, pid, ["bob"])
    assert busy_offer.permitted("bob", "bob") is True and busy_offer.permitted("cleo", "cleo") is False
    assert busy_offer.eligible("bob", "bob", True, "local") is True
    monkeypatch.setenv("BUSY_FALLBACK_USERS", "cleo")                  # the legacy list keeps working
    assert busy_offer.permitted("cleo", "cleo") is True


def test_every_ensure_budget_call_names_the_person():
    """A one-argument call would skip the per-person budget silently: fail on it."""
    root = pathlib.Path(__file__).resolve().parents[1] / "assist"
    bad, seen = [], 0
    for f in root.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "ensure_budget":
                seen += 1
                if len(n.args) + len(n.keywords) < 2:
                    bad.append(f"{f.name}:{n.lineno}")
    assert seen >= 10 and not bad, bad


def test_busy_offer_is_not_offered_to_a_person_without_budget_left(client, team, monkeypatch):
    pid, mid = _setup(client, budget=100)
    monkeypatch.setenv("BUSY_FALLBACK_MODEL", mid)
    _share(client, pid, ["bob"], per_user=1)
    assert busy_offer.eligible("bob", "bob", True, "local") is True
    paid_models.record("bob", mid, "chat", "c1", 1_000_000, 0)
    assert busy_offer.eligible("bob", "bob", True, "local") is False


def test_everybody_means_people_not_shared_accounts_or_agents(client, team):
    pid, mid = _setup(client)
    _share(client, pid, "all")
    m = model_registry.load().models[mid]
    assert model_registry.may_use(m, "bob", "bob") is True
    assert model_registry.may_use(m, "team", "team") is False          # a shared account (kind shared)
    assert paid_models.shared_with_me("team") == []
