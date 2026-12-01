# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §480: the `eri` CLI's advisor and its budget view, on the relay.

The relay lists each model with its roles (`executor`, `advisor`) and the price the SERVER holds; an advisor is always
one of the models the relay already answers (nothing is widened); and `GET /v1/code/llm/v1/budget` reports the person's spend and the cap
from the same ledger the 402 reads. Fictional people only (erin owns the key, bob is a member).
"""
import pytest

from assist import paid_models
from assist.code import local_llm

from test_code import code_env  # noqa: F401  (fixture)
from test_code_cli_spend import BOB_CLI, CLI, _chat, _rows, env, paid  # noqa: F401  (fixtures)
from test_code_p3 import KEY, WEB, paid_env  # noqa: F401  (fixture)


def _listing(client, headers=CLI):
    r = client.get("/v1/code/llm/v1/models", headers=headers)
    assert r.status_code == 200
    return {m["id"]: m for m in r.json()["data"]}


def test_models_carry_roles_and_the_servers_price(client, env, paid):
    pid, mid = paid
    rows = _listing(client)
    assert rows[mid]["roles"] == ["executor", "advisor"] and rows[mid]["paid"] is True
    assert rows[mid]["cost"] == {"input": 3.0, "output": 15.0, "cacheRead": 3.0, "cacheWrite": 3.75}
    # a local model is an executor only and has no price
    assert rows["eri-nothink"]["roles"] == ["executor"] and "cost" not in rows["eri-nothink"]
    assert KEY not in client.get("/v1/code/llm/v1/models", headers=CLI).text


def test_a_key_that_is_not_theirs_offers_no_advisor(client, env, paid):
    rows = _listing(client, BOB_CLI)
    assert all("advisor" not in m["roles"] for m in rows.values())


def test_a_eur_key_shows_no_price_rather_than_a_wrong_sign(client, env, paid):
    import json
    pid, mid = paid
    row = paid_models.model(mid)
    paid_models._q("UPDATE paid_models SET cost=? WHERE id=?",
                   (json.dumps({**json.loads(row["cost"]), "currency": "EUR"}), mid))
    assert "cost" not in _listing(client)[mid]


def test_the_advisor_widens_nothing_a_model_the_relay_would_not_answer_is_not_an_advisor(client, env, paid, monkeypatch):
    pid, mid = paid
    assert _chat(client, mid).status_code == 200 and len(_rows()) == 1
    monkeypatch.setattr(local_llm, "_models", lambda p: [])        # the model has no Code executor role for this person
    assert _listing(client) == {}
    r = _chat(client, mid)
    assert r.status_code == 404 and len(env["relayed"]) == 1 and len(_rows()) == 1


def test_an_unknown_or_foreign_model_is_still_refused(client, env, paid):
    r = _chat(client, "no-such-model")
    assert r.status_code == 404 and env["relayed"] == []
    assert _chat(client, paid[1], headers=BOB_CLI).status_code == 404 and _rows() == []


def test_the_budget_is_empty_without_an_api_model(client, env, paid):
    r = client.get("/v1/code/llm/v1/budget", headers=BOB_CLI)
    assert r.status_code == 200 and r.json() == {"paid": False, "providers": [], "summary": None}


def test_the_budget_follows_the_ledger_and_the_cap(client, env, paid):
    pid, mid = paid
    first = client.get("/v1/code/llm/v1/budget", headers=CLI).json()
    assert first["paid"] is True and first["summary"]["limit"] == 5.0 and first["summary"]["today"] == 0
    assert _chat(client, mid).status_code == 200
    spent = (1000 * 3.0 + 200 * 15.0) / 1e6
    s = client.get("/v1/code/llm/v1/budget", headers=CLI).json()["summary"]
    assert s["today"] == pytest.approx(spent) and s["month"] == pytest.approx(spent)
    assert s["used"] == pytest.approx(spent) and s["limit"] == 5.0 and s["currency"] == "USD"
    # a call recorded by another person never shows on mine
    paid_models.record("bob", mid, "cli", "x", 1000, 1000)
    assert client.get("/v1/code/llm/v1/budget", headers=CLI).json()["summary"]["month"] == pytest.approx(spent)


def test_a_member_sees_their_own_share_as_the_cap(client, env, paid):
    pid, mid = paid
    assert client.put(f"/v1/models/paid/providers/{pid}/sharing", headers=WEB,
                      json={"shared_with": ["bob"], "per_user_monthly_budget": 0.01}).status_code == 200
    assert _chat(client, mid, headers=BOB_CLI).status_code == 200
    s = client.get("/v1/code/llm/v1/budget", headers=BOB_CLI).json()["summary"]
    assert s["limit"] == 0.01 and s["used"] == pytest.approx(0.006) and s["today"] == pytest.approx(0.006)


def test_the_budget_needs_a_token_and_the_relay_on(client, env, paid, monkeypatch):
    assert client.get("/v1/code/llm/v1/budget").status_code in (401, 403)
    monkeypatch.setenv("CODE_LOCAL_LLM", "")
    assert client.get("/v1/code/llm/v1/budget", headers=CLI).status_code == 404
