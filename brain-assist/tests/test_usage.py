# SPDX-License-Identifier: MPL-2.0
"""SPEC §1007: GET /v1/usage folds stored chat answers and paid spend, per person; an administrator may ask for the
whole installation. Fictional people only."""
import time

import pytest

from conftest import bearer

from assist import brain, paid_models, usage
from assist.history import service as svc

A, E = bearer("sbmcp_alice"), bearer("sbmcp_erin")
NOW = time.time()
_INS = ("INSERT INTO paid_usage (ts, user_id, model, provider_id, source, ref, input, output, amount, currency) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)")


@pytest.fixture
def world(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PAID_MODELS_STORE", str(tmp_path / "paid.sqlite"))
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human", "is_admin": True},
                  {"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin")
    brain.reset_cache()
    usage._CACHE.clear()
    yield fake
    brain.reset_cache()
    usage._CACHE.clear()


def _answer(owner, model, tokens=None, agent=None, paid=False, ago_days=0.0, ms=2000):
    st = svc.store()
    cid = st.create_conversation(owner, "app", title="t", title_source="user", category="chat",
                                 meta={"agent_id": agent} if agent else None)["id"]
    um = st.add_message(cid, "user", "hi", None)
    t = {"total": 3000, "llm_total": ms, "steps": 1}
    if tokens:
        t["tokens"] = tokens
    if paid:
        t["paid"] = {"model": model}
    st.add_message(cid, "assistant", "ok", um["id"], model=model, meta={"timings": t},
                   created_at=NOW - ago_days * 86400)
    return cid


def _get(client, hdr=A, **params):
    r = client.get("/v1/usage", headers=hdr, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_tokens_of_sums_calls_and_is_none_when_unmeasured():
    assert usage.tokens_of([{"prompt_tokens": 10, "completion_tokens": 4, "cached_tokens": 6},
                            {"prompt_tokens": 5, "completion_tokens": 1}]) == {"in": 15, "out": 5, "cached": 6}
    assert usage.tokens_of([{"prompt_tokens": None}, {}]) is None and usage.tokens_of(None) is None


def test_by_day_model_and_agent_with_unmeasured_never_zero(client, world):
    _answer("alice", "local-a", {"in": 100, "out": 20, "cached": 60}, agent="ag_chef")
    _answer("alice", "local-a", None, ago_days=2)                        # older answer: no token counts
    _answer("alice", "local-b", {"in": 7, "out": 3, "cached": 0}, ago_days=2)
    day = _get(client, group="day", days=7)
    assert [r["messages"] for r in day["rows"]] == [2, 1]               # oldest day first
    assert day["total"]["messages"] == 3 and day["total"]["local_in"] == 107
    assert day["total"]["measured"] == 2 and day["total"]["unmeasured"] == 1
    assert day["rows"][0]["measured"] == 1 and day["rows"][0]["unmeasured"] == 1
    mod = {r["key"]: r for r in _get(client, group="model")["rows"]}
    assert mod["local-a"]["local_out"] == 20 and mod["local-b"]["local_in"] == 7
    ag = {r["key"]: r for r in _get(client, group="agent")["rows"]}
    assert ag["ag_chef"]["messages"] == 1 and ag["eri"]["messages"] == 2


def test_days_window_and_validation(client, world):
    _answer("alice", "local-a", {"in": 1, "out": 1, "cached": 0}, ago_days=40)
    assert _get(client, days=30)["total"]["messages"] == 0
    assert _get(client, days=90)["total"]["messages"] == 1
    assert client.get("/v1/usage", headers=A, params={"days": 91}).status_code == 422
    assert client.get("/v1/usage", headers=A, params={"group": "x"}).status_code == 400
    assert client.get("/v1/usage").status_code in (401, 403)


def test_paid_spend_is_exact_and_not_double_counted(client, world):
    cid = _answer("alice", "claude-test", {"in": 999, "out": 999, "cached": 0}, paid=True)
    paid_models._q("SELECT 1 FROM paid_usage LIMIT 1")
    paid_models._q(_INS, (NOW, "alice", "claude-test", "p1", "chat", cid, 1000, 200, 0.5, "USD"))
    paid_models._q(_INS, (NOW, "alice", "claude-test", "p1", "code", "s1", 10, 5, 0.25, "USD"))
    t = _get(client, group="model")["total"]
    assert t["local_in"] == 0 and t["paid_in"] == 1010 and t["paid_out"] == 205
    assert t["paid_cost"] == {"USD": 0.75} and t["messages"] == 1
    assert {r["key"] for r in _get(client, group="agent")["rows"]} == {"eri", "source:code"}


def test_scope_me_never_shows_others_and_system_is_admin_only(client, world):
    _answer("alice", "local-a", {"in": 5, "out": 5, "cached": 0})
    _answer("erin", "local-a", {"in": 50, "out": 50, "cached": 0})
    paid_models._q("SELECT 1 FROM paid_usage LIMIT 1")
    paid_models._q(_INS, (NOW, "erin", "claude-test", "p1", "chat", "", 9, 9, 1.0, "USD"))
    me = _get(client, A)
    assert me["total"]["local_in"] == 5 and me["total"]["paid_cost"] == {} and me["can_system"] is False
    assert client.get("/v1/usage", headers=A, params={"scope": "system"}).status_code == 403
    assert _get(client, E)["total"]["local_in"] == 50                   # an admin defaults to their own
    sysv = _get(client, E, scope="system")
    assert sysv["total"]["local_in"] == 55 and sysv["total"]["paid_cost"] == {"USD": 1.0} and sysv["can_system"] is True


def test_off_switch(client, world, monkeypatch):
    monkeypatch.setenv("USAGE_PAGE", "off")
    assert client.get("/v1/usage", headers=A).status_code == 404


def test_history_recorder_stores_the_turn_tokens(client, world):
    import types
    cid = svc.store().create_conversation("alice", "app", title="t", title_source="user", category="chat")["id"]
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={})
    b = svc.Binding(conversation_id=cid, owner="alice", channel="app")
    llm = [{"prompt_tokens": 40, "completion_tokens": 8, "cached_tokens": 30}, {"prompt_tokens": 2, "completion_tokens": 1}]
    assert svc.record_turn(b, sess, "q", "a", [], timings={"total": 10, "llm": llm}) is not None
    assert _get(client, group="model")["total"]["local_in"] == 42
    assert _get(client, group="model")["total"]["local_cached"] == 30


def test_agent_view_names_the_agent_and_shows_its_month_counter(client, world):
    from assist.agents import service as agents
    a = agents.store().create("alice", {"name": "Chef Luna", "visibility": "private", "tools": None})
    _answer("alice", "local-a", {"in": 5, "out": 5, "cached": 0}, agent=a["id"])
    row = {r["key"]: r for r in _get(client, group="agent")["rows"]}[a["id"]]
    assert row["label"] == "Chef Luna" and row["month_tokens"] == 0 and row["runs_today"] == 0
