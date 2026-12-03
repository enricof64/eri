# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §838.6: the CLI's secure setup card. A CLI token mints a card, the terminal posts the typed values, the model's tool
gets only the closed outcome. Canary typed in: it reaches the mem0-api connect call and nothing else."""
import json
import logging

import httpx
import pytest

from assist import brain, secret_card
from assist.code import cli_secret

from conftest import bearer
from test_code_cli_spend import BOB_CLI, CLI, env  # noqa: F401  (fixture)
from test_code import code_env  # noqa: F401
from test_code_p3 import paid_env  # noqa: F401

CANARY = "cnry-2d8e41b07c5a39f6e1b0a4c7d93f5e26"
CATALOG = {"connectors": {
    "mealie": {"key": "mealie", "label": "Mealie", "scope": "per_user",
               "fields": [{"key": "url", "label": "URL", "type": "url", "required": True, "secret": False},
                          {"key": "token", "label": "Token", "type": "secret", "required": True, "secret": True}]},
    "paperless": {"key": "paperless", "label": "Paperless-ngx", "scope": "shared",
                  "fields": [{"key": "token", "label": "Token", "type": "secret", "required": True, "secret": True}]}}}


@pytest.fixture
def w(client, env, fake, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("SECRET_CARD", "1")
    monkeypatch.setenv("CODE_CLI_SECRET", "1")
    monkeypatch.setenv("SECRET_CARD_STORE", str(tmp_path / "sc.sqlite"))
    cli_secret.reset()
    secret_card.reset_memory()
    brain.reset_cache()
    fake.add_token("sbmcp_agent", "erin", ["erin"], name="hermes")
    fake.routes["GET mem0/v1/connectors"] = lambda r: httpx.Response(200, json=CATALOG)
    fake.sent = []

    def connect(req):
        fake.sent.append(json.loads(req.content))
        return httpx.Response(200, json={"status": "connected", "count": 7})
    fake.routes["POST mem0/v1/users/erin/services/mealie/connect"] = connect
    return fake


def _mint(client, connector="mealie", hdr=None, **kw):
    return client.post("/v1/code/cli/secret/cards", headers=hdr or CLI, json={"connector": connector, **kw})


def test_mint_save_and_only_the_outcome_comes_back(client, w, caplog):
    caplog.set_level(logging.DEBUG)
    r = _mint(client, prefill={"url": "https://mealie.example"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert [f["key"] for f in d["card"]["fields"]] == ["url", "token"] and d["nonce"]
    assert d["card"]["fields"][0]["value"] == "https://mealie.example"
    s = client.post(f"/v1/code/cli/secret/cards/{d['id']}/save", headers=CLI,
                    json={"nonce": d["nonce"], "values": {"url": "https://mealie.example", "token": CANARY}})
    assert s.status_code == 200, s.text
    assert s.json()["card"]["outcome"] == {"status": "connected", "count": 7} and CANARY not in s.text
    assert w.sent == [{"config": {"url": "https://mealie.example", "token": CANARY}}]
    assert CANARY not in caplog.text and CANARY not in json.dumps([str(c.url) for c in w.calls])
    # single use
    assert client.post(f"/v1/code/cli/secret/cards/{d['id']}/save", headers=CLI,
                       json={"nonce": d["nonce"], "values": {"token": CANARY}}).status_code in (403, 409)


def test_only_the_persons_cli_token_and_the_flag(client, w, monkeypatch):
    assert _mint(client, hdr=bearer("sbmcp_agent")).status_code == 403          # an agent's token, same person
    assert _mint(client, hdr=bearer("sbmcp_bobcli")).status_code in (200, 403)  # bob's own CLI is bob's (no connector for him: fine)
    assert client.post("/v1/code/cli/secret/cards", json={"connector": "mealie"}).status_code == 401
    monkeypatch.setenv("CODE_CLI_SECRET", "")
    assert _mint(client).status_code == 404
    monkeypatch.setenv("CODE_CLI_SECRET", "1")
    monkeypatch.setenv("SECRET_CARD", "")
    assert _mint(client).status_code == 404


def test_a_shared_connector_is_refused_and_a_card_is_the_persons_own(client, w):
    r = _mint(client, "paperless")
    assert r.status_code == 422 and "administrator" in r.text
    d = _mint(client).json()
    # bob cannot touch erin's card
    assert client.post(f"/v1/code/cli/secret/cards/{d['id']}/save", headers=BOB_CLI,
                       json={"nonce": d["nonce"], "values": {"token": CANARY}}).status_code == 404
    assert not w.sent


def test_rate_limit_and_no_echo_on_bad_input(client, w):
    d = _mint(client).json()
    r = client.post(f"/v1/code/cli/secret/cards/{d['id']}/save", headers=CLI, content=CANARY)
    assert r.status_code == 422 and CANARY not in r.text
    for _ in range(12):
        last = _mint(client)
    assert last.status_code == 429
