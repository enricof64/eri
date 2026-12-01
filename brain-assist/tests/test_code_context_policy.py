# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §372: ERI Code's window stays the provider's, but its automatic-compaction threshold is the
chat's «Finestra di contesto» setting (default 80%), handed to the runner at every start, message
and model change."""
import pytest

from assist import context, model_registry
from assist.code import model_choice as mc
from assist.code import service as svc
from test_code import APP, _create, code_env  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def _clean():
    context.reset()
    yield
    context.reset()


def _calls(env, path):
    return [b for m, p, b in env["runner"].calls if m == "POST" and p == path]


def test_default_policy_is_80_percent_with_the_chat_margins(monkeypatch):
    for k in ("CONTEXT_CONDENSE_AT", "CONTEXT_MARGIN", "CONTEXT_MARGIN_CLOUD"):
        monkeypatch.delenv(k, raising=False)
    assert svc.context_policy() == {"condense_at": 0.8, "margin_local": 0.15, "margin_cloud": 0.0}


def test_policy_follows_the_web_settings():
    context._WEB.update(context.web_overrides({"condense_at_pct": 65, "margin_pct": 10, "margin_cloud_pct": 3}))
    assert svc.context_policy() == {"condense_at": 0.65, "margin_local": 0.1, "margin_cloud": 0.03}


def test_session_start_message_and_model_change_carry_the_policy(client, code_env):  # noqa: F811
    r = _create(client)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    start = [b for m, p, b in code_env["runner"].calls if m == "POST" and p == "/sessions"][-1]
    assert start["meta"]["context_policy"]["condense_at"] == 0.8
    # the owner changes the setting in the dashboard: the next message tells the runner
    context._WEB.update(context.web_overrides({"condense_at_pct": 70}))
    client.post(f"/v1/code/sessions/{sid}/message", json={"text": "go on"}, headers=APP)
    msg = _calls(code_env, f"/sessions/{sid}/message")[-1]
    assert msg["context_policy"]["condense_at"] == 0.7
    code_env["runner"].route("POST", f"/sessions/{sid}/model")
    client.post(f"/v1/code/sessions/{sid}/model", json={"reasoning": "low"}, headers=APP)
    mod = _calls(code_env, f"/sessions/{sid}/model")
    if mod:     # a model without reasoning options refuses before calling the runner
        assert mod[-1]["context_policy"]["condense_at"] == 0.7


def test_the_window_is_the_providers_and_a_paid_model_is_marked_cloud():
    local = model_registry.Model(id="loc", provider="litellm", upstream="loc", label="Loc", context_window=98304)
    paid = model_registry.Model(id="api", provider="litellm", upstream="api", label="Api", context_window=1_000_000, paid=True)
    e_local, e_paid = mc.entry(local, None, None), mc.entry(paid, None, None)
    assert e_local["context_window"] == 98304 and "cloud" not in e_local
    assert e_paid["context_window"] == 1_000_000 and e_paid["cloud"] is True
