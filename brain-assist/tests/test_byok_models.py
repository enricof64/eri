# SPDX-License-Identifier: MPL-2.0
"""Bring your own key (SPEC §73): cloud API models per person and per work space.

Fictional people only (`erin` the owner, `bob` another person) and fake keys.
The providers, LiteLLM and eri-brain-api are httpx MockTransport routes: no real
key, no network, no spend.
"""
import json

import httpx
import pytest

from assist import model_registry, orchestrator, paid_models, spaces
from assist.auth import Principal

from test_code import APP, code_env  # noqa: F401  (fixture)
from test_code_p3 import KEY, SECRET, WEB, _add_model, _add_provider, paid_env  # noqa: F401  (fixture)

BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
GKEY = "AIzaFAKE-gemini-0000000000000000"


@pytest.fixture
def people(fake, paid_env, monkeypatch):  # noqa: F811
    fake.routes["GET mem0/v1/users/by-email/bob@example.org"] = lambda req: httpx.Response(
        200, json={"user_id": "bob", "scopes": ["bob"]})
    monkeypatch.setenv("PAID_GEMINI_API", "http://gemini.test")
    seen = {"gemini_urls": []}

    def gemini(req):
        seen["gemini_urls"].append(str(req.url))
        if req.headers.get("x-goog-api-key") != GKEY:
            return httpx.Response(400, json={"error": {"message": "API key not valid"}})
        return httpx.Response(200, json={"models": [
            {"name": "models/gemini-test-pro", "displayName": "Gemini Test Pro", "inputTokenLimit": 1048576,
             "supportedGenerationMethods": ["generateContent", "countTokens"]},
            {"name": "models/text-embedding-test", "displayName": "Embedding",
             "supportedGenerationMethods": ["embedContent"]}]})

    fake.routes["GET gemini.test/v1beta/models"] = gemini
    return {**paid_env, **seen}


@pytest.fixture
def work(fake, monkeypatch):
    """A work space: erin is its owner, bob a member."""
    monkeypatch.setenv("SPACES_ENABLED", "1")
    spaces.reset_cache()

    def ctx(req):
        role = {"erin": "owner", "bob": "member"}.get(req.url.params.get("as_user"))
        if role is None:
            return httpx.Response(404, json={"detail": "space not found"})
        return httpx.Response(200, json={
            "personal": False, "role": role, "project_scope": "all", "projects": [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": SC + "-agents",
                      "name": "Lavoro", "instructions": "", "status": "active"},
            "readable": [SC, SC + "-agents"], "writable": [SC, SC + "-agents"]})

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    yield
    spaces.reset_cache()


def _chat_ids(client, headers):
    r = client.get("/v1/models/registry?use=chat", headers=headers)
    assert r.status_code == 200, r.text
    return {m["id"]: m for m in r.json()["results"] if m["paid"]}


def test_each_person_has_their_own_keys_and_models(client, code_env, people):  # noqa: F811
    p_erin = _add_provider(client).json()["id"]
    p_bob = client.post("/v1/models/paid/providers", headers=BOB, json={
        "kind": "anthropic", "api_key": KEY, "monthly_budget": 3, "currency": "EUR"}).json()["id"]
    # the same upstream model, once per person, each on their own key
    assert _add_model(client, p_erin).status_code == 200
    r = client.post("/v1/models/paid/models", headers=BOB, json={
        "provider_id": p_bob, "upstream": "claude-test-1",
        "cost": {"input_per_mtok": 3, "output_per_mtok": 15}})
    assert r.status_code == 200, r.text
    m_erin, m_bob = f"{p_erin}/claude-test-1", f"{p_bob}/claude-test-1"
    assert set(_chat_ids(client, WEB)) == {m_erin}
    assert set(_chat_ids(client, BOB)) == {m_bob}
    # listings: only one's own providers, never a key
    lst = client.get("/v1/models/paid", headers=BOB).json()
    assert [p["id"] for p in lst["providers"]] == [p_bob] and KEY not in json.dumps(lst)
    assert lst["providers"][0]["key_hint"] == "…0000" and lst["space"] is None
    # bob can neither use nor touch erin's
    bob = Principal(user_id="bob", scopes=("bob",), token_name="web:bob", declared_scope="bob")
    assert orchestrator._explicit_model_ok(m_erin, bob) is False
    assert orchestrator._explicit_model_ok(m_bob, bob) is True
    with pytest.raises(model_registry.RegistryError):
        model_registry.resolve_code("bob", m_erin, None, scope="bob")
    assert client.delete(f"/v1/models/paid/providers/{p_erin}", headers=BOB).status_code == 404
    assert client.patch(f"/v1/models/paid/models/{m_erin}", headers=BOB, json={"enabled": False}).status_code == 404
    assert client.get(f"/v1/models/paid/providers/{p_erin}/catalog", headers=BOB).status_code == 404
    # LiteLLM got two deployments, each with its owner's key and budget
    names = [x["model_name"] for x in people["litellm"]]
    assert names == [m_erin, m_bob]
    assert people["litellm"][1]["litellm_params"]["max_budget"] == 3.0


def test_spend_is_per_person(client, code_env, people):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    paid_models.record("erin", f"{pid}/claude-test-1", "chat", "c1", 1_000_000, 0)
    assert client.get("/v1/models/paid/usage", headers=WEB).json()["month"]["amount"] == 3.0
    assert client.get("/v1/models/paid/usage", headers=BOB).json()["month"]["amount"] == 0
    prov = client.get("/v1/models/paid", headers=WEB).json()["providers"][0]
    assert prov["spent_month"] == 3.0 and prov["monthly_budget"] == 5.0


def test_gemini_key_in_a_header_and_text_models_only(client, code_env, people):  # noqa: F811
    bad = _add_provider(client, kind="gemini", key="AIzaWRONG-00000000000000")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "models.key_invalid"
    pid = _add_provider(client, kind="gemini", key=GKEY).json()["id"]
    cat = client.get(f"/v1/models/paid/providers/{pid}/catalog", headers=WEB).json()["results"]
    assert cat == [{"upstream": "gemini-test-pro", "label": "Gemini Test Pro", "context_window": 1048576}]
    assert all(GKEY not in u for u in people["gemini_urls"])          # never `?key=`
    assert _add_model(client, pid, upstream="gemini-test-pro", cost=(1.25, 10)).status_code == 200
    lp = people["litellm"][-1]["litellm_params"]
    assert lp["model"] == "gemini/gemini-test-pro" and lp["api_key"] == GKEY
    assert _chat_ids(client, WEB)[f"{pid}/gemini-test-pro"]["vendor"] == "gemini"


def test_anthropic_catalog_price_hint_and_window(client, code_env, people, fake):  # noqa: F811
    fake.routes["GET anthropic.test/v1/models"] = lambda req: httpx.Response(200, json={"data": [
        {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "max_input_tokens": 1000000},
        {"id": "claude-unknown-9", "display_name": "Claude Unknown"}]})
    pid = _add_provider(client).json()["id"]
    cat = client.get(f"/v1/models/paid/providers/{pid}/catalog", headers=WEB).json()["results"]
    assert cat[0] == {"upstream": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "context_window": 1000000,
                      "cost": {"input_per_mtok": 2.0, "output_per_mtok": 10.0, "currency": "USD", "hint": True},
                      "recommended": True, "reasoning": True}                            # SPEC §194: the seeded models are suggested
    assert "cost" not in cat[1]                                       # no hint: the person types it


def test_a_work_space_has_its_own_keys(client, code_env, people, work):  # noqa: F811
    erin_ws = {**WEB, "X-Brain-Space": WS}
    bob_ws = {**BOB, "X-Brain-Space": WS}
    p_mine = _add_provider(client).json()["id"]
    _add_model(client, p_mine)
    # an owner of the space adds the space's key, from the dashboard
    r = client.post("/v1/models/paid/providers", headers=erin_ws, json={
        "kind": "anthropic", "api_key": KEY, "monthly_budget": 50, "currency": "EUR", "label": "Acme"})
    assert r.status_code == 200, r.text
    p_ws = r.json()["id"]
    assert r.json()["space_id"] == WS
    r = client.post("/v1/models/paid/models", headers=erin_ws, json={
        "provider_id": p_ws, "upstream": "claude-test-1", "cost": {"input_per_mtok": 3, "output_per_mtok": 15}})
    assert r.status_code == 200, r.text
    m_ws, m_mine = f"{p_ws}/claude-test-1", f"{p_mine}/claude-test-1"
    # in the space: only the space's models, for every member; never a personal key
    assert set(_chat_ids(client, erin_ws)) == {m_ws}
    row = _chat_ids(client, bob_ws)[m_ws]
    assert row["key"] == "space" and row["cloud"] is True
    # in Personal: only one's own; the space's key does not follow the person home
    assert set(_chat_ids(client, WEB)) == {m_mine}
    assert set(_chat_ids(client, BOB)) == set()
    # the registry says which list it is, so the pickers can explain a missing personal cloud model (§73.2)
    assert client.get("/v1/models/registry?use=chat", headers=erin_ws).json()["space_scoped"] is True
    assert client.get("/v1/models/registry?use=chat", headers=WEB).json()["space_scoped"] is False
    # a member uses the space's models but does not manage its keys
    lst = client.get("/v1/models/paid", headers=bob_ws).json()
    assert lst["can_manage"] is False and lst["space"] == {"id": WS, "name": "Lavoro"}
    assert [p["id"] for p in lst["providers"]] == [p_ws] and KEY not in json.dumps(lst)
    r = client.post("/v1/models/paid/providers", headers=bob_ws, json={
        "kind": "anthropic", "api_key": KEY, "monthly_budget": 5})
    assert r.status_code == 403 and r.json()["error"]["code"] == "models.space_manager"
    assert client.delete(f"/v1/models/paid/providers/{p_ws}", headers=bob_ws).status_code == 403
    # the space's key is managed only inside the space
    assert client.delete(f"/v1/models/paid/providers/{p_ws}", headers=WEB).status_code == 404


def test_byok_switch(client, code_env, people, monkeypatch):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    mid = f"{pid}/claude-test-1"
    monkeypatch.setenv("MODEL_BYOK", "off")
    assert client.get("/v1/models/paid", headers=WEB).status_code == 403
    assert _chat_ids(client, WEB) == {}
    assert model_registry.chat_model_ok("erin", mid) is False
    monkeypatch.setenv("MODEL_BYOK", "typo")                         # unknown = off, never wider
    assert model_registry.byok_mode() == "off"
    monkeypatch.setenv("MODEL_BYOK", "all")
    assert model_registry.chat_model_ok("erin", mid) is True


def test_limits(client, code_env, people, monkeypatch):  # noqa: F811
    monkeypatch.setattr(paid_models, "MAX_PROVIDERS", 1)
    monkeypatch.setattr(paid_models, "MAX_MODELS_PER_PROVIDER", 1)
    pid = _add_provider(client).json()["id"]
    r = _add_provider(client)
    assert r.status_code == 409 and r.json()["error"]["code"] == "models.too_many"
    assert _add_model(client, pid).status_code == 200
    r = _add_model(client, pid, upstream="claude-test-2")
    assert r.status_code == 409 and r.json()["error"]["code"] == "models.too_many"


def test_subscription_style_kinds_are_refused(client, code_env, people):  # noqa: F811
    r = client.post("/v1/models/paid/providers", headers=WEB, json={
        "kind": "claude-max", "api_key": "x" * 20, "monthly_budget": 5})
    assert r.status_code == 422


def test_chat_registry_carries_the_attachment_limits(client, code_env, people, monkeypatch):  # noqa: F811
    """SPEC §839.3: the chat registry says how many files and how big, so clients need no copy of the server default."""
    monkeypatch.setenv("FILE_MAX_COUNT", "7")
    monkeypatch.setenv("FILE_MAX_BYTES", "1048576")
    reg = client.get("/v1/models/registry?use=chat", headers=WEB).json()
    assert reg["attachments"] == {"max_files": 7, "max_bytes": 1048576}
    # one catalog: Code's answer has the same top-level keys (model_catalog.py)
    assert client.get("/v1/models/registry?use=code", headers=WEB).json()["attachments"] == {"max_files": 7, "max_bytes": 1048576}
