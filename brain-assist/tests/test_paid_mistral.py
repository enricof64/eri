# SPDX-License-Identifier: AGPL-3.0-only
"""Mistral as a paid provider (SPEC §773): fake keys, MockTransport routes, no network."""
import httpx

from assist import paid_models

from test_code import code_env  # noqa: F401  (fixture)
from test_code_p3 import WEB, _add_model, _add_provider, paid_env  # noqa: F401  (fixture)

MKEY = "mistral-FAKE-key-0000000000000000"
CATALOG = {"object": "list", "data": [
    {"id": "mistral-large-latest", "name": "mistral-large-latest", "max_context_length": 262144, "type": "base",
     "capabilities": {"completion_chat": True, "function_calling": True, "reasoning": False, "vision": True}},
    {"id": "magistral-medium-latest", "name": "magistral-medium-latest", "max_context_length": 131072, "type": "base",
     "capabilities": {"completion_chat": True, "function_calling": True, "reasoning": True}},
    {"id": "codestral-latest", "name": "codestral-latest", "max_context_length": 256000, "type": "base",
     "capabilities": {"completion_chat": True, "function_calling": False}},
    {"id": "mistral-embed", "max_context_length": 8192, "type": "base", "capabilities": {"completion_chat": False, "embedding": True}},
    {"id": "ft:mistral-small:acme:abc", "type": "fine-tuned", "capabilities": {"completion_chat": True}},
]}


def _mistral(fake, seen):
    def route(req):
        seen.append((str(req.url), req.headers.get("authorization")))
        if req.headers.get("authorization") != f"Bearer {MKEY}":
            return httpx.Response(401, json={"message": "Unauthorized"})
        return httpx.Response(200, json=CATALOG)
    fake.routes["GET mistral.test/v1/models"] = route


def test_mistral_key_catalog_and_deployment(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PAID_MISTRAL_API", "http://mistral.test")
    seen = []
    _mistral(fake, seen)
    bad = _add_provider(client, kind="mistral", key="wrong-key-000000000000")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "models.key_invalid"
    pid = _add_provider(client, kind="mistral", key=MKEY).json()["id"]
    assert all("key=" not in u for u, _ in seen)                      # the key is a Bearer header, never in the URL
    cat = {r["upstream"]: r for r in client.get(f"/v1/models/paid/providers/{pid}/catalog", headers=WEB).json()["results"]}
    assert set(cat) == {"mistral-large-latest", "magistral-medium-latest", "codestral-latest"}   # chat models only
    big = cat["mistral-large-latest"]
    assert big["context_window"] == 262144 and big["tools"] is True and not big.get("reasoning")
    assert big["cost"] == {"input_per_mtok": 0.7, "output_per_mtok": 2.1, "currency": "USD", "hint": True}
    assert cat["magistral-medium-latest"]["reasoning"] is True and "cost" not in cat["magistral-medium-latest"]
    assert cat["codestral-latest"]["tools"] is False
    assert _add_model(client, pid, upstream="mistral-large-latest", cost=(0.7, 2.1)).status_code == 200
    lp = paid_env["litellm"][-1]["litellm_params"]
    assert lp["model"] == "mistral/mistral-large-latest" and lp["api_key"] == MKEY
    assert "api_base" not in lp                                       # LiteLLM's mistral/ default is api.mistral.ai
    assert paid_models.KINDS["mistral"]["base"] == "https://api.mistral.ai"
    assert "mistral" not in paid_models.CACHE_KINDS                   # caching is automatic: no marker to send
    prov = client.get("/v1/models/paid", headers=WEB).json()["providers"][0]
    assert prov["kind"] == "mistral" and prov["prompt_cache_supported"] is False


def test_mistral_bare_list_and_reasoning_levels():
    rows = paid_models._mistral_rows([CATALOG["data"][1]])
    assert rows[0]["reasoning"] is True and rows[0]["max_input_tokens"] == 131072
    assert paid_models._mistral_rows({"data": None}) == [] and paid_models._mistral_rows("x") == []
    cfg = paid_models.thinking_config("p/magistral-medium-latest", "magistral-medium-latest")
    assert cfg["levels"]["high"] == {"reasoning_effort": "high"} and cfg["off"] == {}
