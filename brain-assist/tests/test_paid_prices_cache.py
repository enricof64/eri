# SPDX-License-Identifier: AGPL-3.0-only
"""Live prices and prompt caching of the paid models (SPEC §373): price refresh from simulated sources, the
owner's override, the sanity check, budgets with cache tokens, `cache_control` only where it is useful, local models
untouched. Fictional models; the providers and LiteLLM are route stubs, no real key, no spend."""
import asyncio
import json

import httpx
import pytest

from assist import context, llm, paid_models, paid_prices, prompt_cache
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import WEB, _add_model, _add_provider, paid_env  # noqa: F401 (fixture)

KEY_OR = "sk-or-FAKE-000000000000000000000"
OR_URL = "http://prices.test/or.json"
LL_URL = "http://prices.test/ll.json"


def _sources(fake, monkeypatch, or_rows=None, ll_rows=None):
    monkeypatch.setenv("PAID_PRICES_OPENROUTER_URL", OR_URL)
    monkeypatch.setenv("PAID_PRICES_LITELLM_URL", LL_URL)
    fake.routes["GET prices.test/or.json"] = lambda req: httpx.Response(200, json={"data": or_rows or []})
    fake.routes["GET prices.test/ll.json"] = lambda req: httpx.Response(200, json=ll_rows or {})
    patched = []

    def patch(req):
        patched.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={})
    fake._patched = patched
    fake._patch = patch
    return patched


def _or(mid, p, c, rd=None, wr=None):
    pr = {"prompt": str(p / 1e6), "completion": str(c / 1e6)}
    if rd is not None:
        pr["input_cache_read"] = str(rd / 1e6)
    if wr is not None:
        pr["input_cache_write"] = str(wr / 1e6)
    return {"id": mid, "pricing": pr}


def _refresh():
    return asyncio.run(paid_prices.refresh())


def _openrouter_model(client, fake, upstream="vendor/model-a", cost=(3.0, 15.0)):
    pid = _add_provider(client, kind="openrouter", key=KEY_OR).json()["id"]
    r = _add_model(client, pid, upstream, cost, uses=("chat",))
    assert r.status_code == 200, r.text
    mid = f"{pid}/{upstream}"
    # the stub LiteLLM accepts the price PATCH of this deployment
    lid = paid_models.model(mid)["litellm_id"]
    fake.routes[f"PATCH llm/model/{lid}/update"] = fake._patch
    return pid, mid


# ── usage and cost ───────────────────────────────────────────────────────────

def test_split_usage_reads_litellm_anthropic_and_openrouter_shapes():
    s = paid_models.split_usage({"prompt_tokens": 1000, "completion_tokens": 50,
                                 "prompt_tokens_details": {"cached_tokens": 600, "cache_creation_tokens": 300}})
    assert s == {"input": 1000, "output": 50, "cache_read": 600, "cache_write": 300}
    s = paid_models.split_usage({"prompt_tokens": 10, "completion_tokens": 1, "cache_read_input_tokens": 500,
                                 "cache_creation_input_tokens": 0})
    assert s["input"] == 500 and s["cache_read"] == 500                # a prompt smaller than its cache is lifted
    s = paid_models.split_usage({"prompt_tokens": 200, "prompt_tokens_details": {"cached_tokens": 50,
                                                                              "cache_write_tokens": 20}})
    assert (s["cache_read"], s["cache_write"]) == (50, 20)
    assert paid_models.split_usage(None) == {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}


def test_cost_with_cache_prices_and_the_upper_bound_without():
    c = {"input_per_mtok": 2.0, "output_per_mtok": 10.0, "cache_read_per_mtok": 0.2, "cache_write_per_mtok": 2.5}
    # 1000 prompt = 100 plain + 700 read + 200 write ; 50 out
    assert paid_models.cost_of(c, 1000, 50, 700, 200) == pytest.approx((100 * 2 + 700 * 0.2 + 200 * 2.5 + 50 * 10) / 1e6)
    plain = {"input_per_mtok": 2.0, "output_per_mtok": 10.0}
    assert paid_models.cost_of(plain, 1000, 50) == pytest.approx((1000 * 2 + 50 * 10) / 1e6)       # as before
    # no cache price known: a read costs the plain input price, a write 1.25x it (never cheaper than reality)
    assert paid_models.cost_of(plain, 1000, 0, 700, 200) == pytest.approx((100 * 2 + 700 * 2 + 200 * 2.5) / 1e6)
    # a cache part larger than the prompt is clamped, never a negative cost
    assert paid_models.cost_of(c, 100, 0, 700, 200) >= 0


def test_budget_counts_the_cache_tokens_at_their_price(client, code_env, paid_env):  # noqa: F811
    pid = _add_provider(client, budget=0.001).json()["id"]
    mid = f"{pid}/claude-test-1"
    r = client.post("/v1/models/paid/models", headers=WEB, json={
        "provider_id": pid, "upstream": "claude-test-1", "uses": ["chat"],
        "cost": {"input_per_mtok": 1.0, "output_per_mtok": 5.0, "cache_read_per_mtok": 0.1,
                 "cache_write_per_mtok": 1.25}})
    assert r.status_code == 200 and r.json()["cost"]["cache_read_per_mtok"] == 0.1
    # 5000 prompt tokens, 4900 of them cache reads: 100*1 + 4900*0.1 = 590 µ$, far under the 1000 µ$ cap
    rec = paid_models.record("erin", mid, "chat", "c1", 5000, 0, 4900, 0)
    assert rec["cost"] == pytest.approx(0.00059) and rec["cache_read"] == 4900
    paid_models.ensure_budget(mid, "erin")                                       # still within the budget
    # the same tokens WITHOUT the cache split are the old, higher bound: 5000 µ$ > cap
    paid_models.record("erin", mid, "chat", "c2", 5000, 0)
    with pytest.raises(Exception) as e:
        paid_models.ensure_budget(mid, "erin")
    assert getattr(e.value, "code", "") == "models.budget_exceeded"
    u = paid_models.usage("erin", ref="c1")
    assert u["by_model"][0]["cache_read"] == 4900


def test_a_chat_turn_records_the_cache_split_and_the_real_cost(client, code_env, paid_env, fake):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    r = client.post("/v1/models/paid/models", headers=WEB, json={
        "provider_id": pid, "upstream": "claude-test-1", "uses": ["chat"],
        "cost": {"input_per_mtok": 2.0, "output_per_mtok": 10.0, "cache_read_per_mtok": 0.2,
                 "cache_write_per_mtok": 2.5}})
    mid = f"{pid}/claude-test-1"
    assert r.status_code == 200
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                           "usage": {"prompt_tokens": 1000, "completion_tokens": 50,
                                     "prompt_tokens_details": {"cached_tokens": 700, "cache_creation_tokens": 200}}})
    r = client.post("/v1/assist", json={"text": "ciao", "model": mid}, headers=APP)
    paid = r.json()["timings"]["paid"]
    assert (paid["cache_read"], paid["cache_write"], paid["input"]) == (700, 200, 1000)
    assert paid["cost"] == pytest.approx((100 * 2 + 700 * 0.2 + 200 * 2.5 + 50 * 10) / 1e6)
    assert paid_models.cache_stats()[mid]["hit_rate"] == pytest.approx(0.7)


# ── price refresh ────────────────────────────────────────────────────────────

def test_refresh_updates_the_price_from_openrouter_with_source_and_date(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    patched = _sources(fake, monkeypatch, or_rows=[_or("vendor/model-a", 0.5, 2.0, 0.05, 0.6)])
    pid, mid = _openrouter_model(client, fake, cost=(0.4, 1.0))                  # 2x: within the sanity bound
    res = _refresh()
    assert res["counts"] == {"updated": 1}
    m = paid_models.public_model(paid_models.model(mid))
    assert m["cost"]["input_per_mtok"] == 0.5 and m["cost"]["output_per_mtok"] == 2.0
    assert m["cost"]["cache_read_per_mtok"] == 0.05 and m["cost"]["cache_write_per_mtok"] == 0.6
    assert m["price"]["source"] == "openrouter" and m["price"]["updated"] > 0 and not m["price"]["manual"]
    # LiteLLM got the price keys only (a merge: its api_key stays), the cache costs included
    path, body = patched[-1]
    assert path.endswith("/update") and set(body) == {"litellm_params"}
    assert body["litellm_params"]["input_cost_per_token"] == pytest.approx(0.5e-6)
    assert body["litellm_params"]["cache_read_input_token_cost"] == pytest.approx(0.05e-6)
    assert "api_key" not in body["litellm_params"]
    # a second pass with the same figures changes nothing and does not touch LiteLLM again
    n = len(patched)
    assert _refresh()["counts"] == {"unchanged": 1} and len(patched) == n
    # the registry (what the budgets read) sees the new price
    from assist import model_registry
    model_registry.reset()
    assert model_registry.load().models[mid].cost["output_per_mtok"] == 2.0


def test_anthropic_and_gemini_prices_come_from_the_litellm_file(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    _sources(fake, monkeypatch, ll_rows={
        "claude-test-1": {"mode": "chat", "input_cost_per_token": 3.5e-6, "output_cost_per_token": 17e-6,
                          "cache_read_input_token_cost": 0.35e-6, "cache_creation_input_token_cost": 4.375e-6},
        "claude-other": {"mode": "chat", "input_cost_per_token": 1e-6, "output_cost_per_token": 5e-6}})
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid, "claude-test-1", (3.0, 15.0), uses=("chat",)).status_code == 200
    assert _add_model(client, pid, "claude-unlisted", (3.0, 15.0), uses=("chat",)).status_code == 200
    res = _refresh()
    assert res["counts"] == {"updated": 1, "not_listed": 1}
    m = paid_models.public_model(paid_models.model(f"{pid}/claude-test-1"))
    assert m["cost"]["input_per_mtok"] == 3.5 and m["price"]["source"] == "litellm-file"
    other = paid_models.public_model(paid_models.model(f"{pid}/claude-unlisted"))
    assert other["cost"]["input_per_mtok"] == 3.0 and other["price"]["source"] is None   # kept, never zero
    assert paid_prices.lookup("gemini", "g-1", {"litellm": {"gemini/g-1": {"input_per_mtok": 1, "output_per_mtok": 2}}})


def test_a_manual_price_wins_and_the_way_back_is_explicit(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    _sources(fake, monkeypatch, or_rows=[_or("vendor/model-a", 0.5, 2.0)])
    pid, mid = _openrouter_model(client, fake, cost=(0.4, 1.0))
    r = client.patch(f"/v1/models/paid/models/{mid}", headers=WEB,
                     json={"cost": {"input_per_mtok": 9.0, "output_per_mtok": 18.0}})
    assert r.status_code == 200 and r.json()["price"]["manual"] is True and r.json()["price"]["source"] == "manual"
    assert _refresh()["counts"] == {"manual": 1}
    m = paid_models.public_model(paid_models.model(mid))
    assert m["cost"]["input_per_mtok"] == 9.0                                     # untouched
    assert m["price"]["seen"]["price"]["input_per_mtok"] == 0.5                   # what the source says, shown beside
    back = client.patch(f"/v1/models/paid/models/{mid}", headers=WEB, json={"price_action": "auto"})
    assert back.json()["price"]["manual"] is False
    assert back.json()["cost"]["input_per_mtok"] == 0.5 and back.json()["price"]["source"] == "openrouter"


def test_an_absurd_change_waits_for_a_confirmation(client, code_env, paid_env, fake, monkeypatch, caplog):  # noqa: F811
    _sources(fake, monkeypatch, or_rows=[_or("vendor/model-a", 40.0, 2.0)])      # 40x the stored input price
    pid, mid = _openrouter_model(client, fake, cost=(1.0, 2.0))
    with caplog.at_level("WARNING"):
        assert _refresh()["counts"] == {"pending": 1}
    assert "needs confirmation" in caplog.text
    m = paid_models.public_model(paid_models.model(mid))
    assert m["cost"]["input_per_mtok"] == 1.0                                     # NOT applied
    assert m["price"]["pending"]["price"]["input_per_mtok"] == 40.0
    ok = client.patch(f"/v1/models/paid/models/{mid}", headers=WEB, json={"price_action": "confirm"})
    assert ok.json()["cost"]["input_per_mtok"] == 40.0 and ok.json()["price"]["pending"] is None
    # and a rejected one stays rejected until the source changes again
    _sources(fake, monkeypatch, or_rows=[_or("vendor/model-a", 1.0, 0.0)])       # free output: absurd too
    assert _refresh()["counts"] == {"pending": 1}
    rej = client.patch(f"/v1/models/paid/models/{mid}", headers=WEB, json={"price_action": "reject"})
    assert rej.json()["cost"]["output_per_mtok"] == 2.0 and rej.json()["price"]["pending"] is None


def test_plan_sanity_rules():
    c = {"input_per_mtok": 1.0, "output_per_mtok": 4.6, "currency": "USD"}
    assert paid_prices.plan(c, {"input_per_mtok": 1.0, "output_per_mtok": 21.0}, False, 10)["action"] == "apply"   # 4.6x ok
    assert paid_prices.plan(c, {"input_per_mtok": 1.0, "output_per_mtok": 100.0}, False, 10)["action"] == "pending"
    assert paid_prices.plan(c, {"input_per_mtok": 0.05, "output_per_mtok": 4.6}, False, 10)["action"] == "pending"
    assert paid_prices.plan(c, {"input_per_mtok": 0.0, "output_per_mtok": 4.6}, False, 10)["action"] == "pending"
    assert paid_prices.plan(c, {"input_per_mtok": 9.0, "output_per_mtok": 9.0}, True, 10)["action"] == "skip"
    # a source without cache prices drops the stale ones: the upper bound applies again
    d = paid_prices.plan({**c, "cache_read_per_mtok": 0.1}, {"input_per_mtok": 1.0, "output_per_mtok": 4.6}, False, 10)
    assert "cache_read_per_mtok" not in d["cost"]


def test_a_eur_provider_is_not_refreshed_with_usd_prices(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    _sources(fake, monkeypatch, or_rows=[_or("vendor/model-a", 0.5, 2.0)])
    pid = client.post("/v1/models/paid/providers", headers=WEB,
                      json={"kind": "openrouter", "api_key": KEY_OR, "monthly_budget": 5, "currency": "EUR"}).json()["id"]
    assert _add_model(client, pid, "vendor/model-a", (0.4, 1.0), uses=("chat",)).status_code == 200
    assert _refresh()["counts"] == {"skipped": 1}
    assert paid_models.public_model(paid_models.model(f"{pid}/vendor/model-a"))["cost"]["input_per_mtok"] == 0.4


def test_a_source_down_changes_nothing(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    _sources(fake, monkeypatch)
    fake.routes["GET prices.test/or.json"] = lambda req: httpx.Response(503)
    pid, mid = _openrouter_model(client, fake, cost=(0.4, 1.0))
    res = _refresh()
    assert "openrouter" in res["errors"] and res["counts"] == {"not_listed": 1}
    assert paid_models.public_model(paid_models.model(mid))["cost"]["input_per_mtok"] == 0.4


def test_the_worker_beats_every_minute_and_is_supervised(monkeypatch):
    from assist import workers
    async def go():
        paid_prices._state.update(task=None, at=0.0)
        paid_prices.start()
        assert "paid_prices" in workers.status()
        paid_prices._state["task"].cancel()
    asyncio.run(go())
    assert paid_prices.LOOP_TICK_S <= 60 and paid_prices.refresh_s() == 21600
    monkeypatch.setenv("PAID_PRICES_REFRESH_S", "5")
    assert paid_prices.refresh_s() == 600                                          # floor: never hammer the sources


# ── prompt caching ───────────────────────────────────────────────────────────

TOOLS = [{"type": "function", "function": {"name": "a", "parameters": {}}},
         {"type": "function", "function": {"name": "b", "parameters": {}}}]


def _msgs():
    return [{"role": "system", "content": "SYSTEM " * 50},
            {"role": "user", "content": context.SUMMARY_OPEN + "earlier]", "_ctx": "summary"},
            {"role": "assistant", "content": "ack", "_ctx": "summary"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function",
                                                                 "function": {"name": "a", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "result"}]


def _marked(msgs):
    return [i for i, m in enumerate(msgs) if isinstance(m.get("content"), list)
            and any("cache_control" in b for b in m["content"])]


def test_mark_places_at_most_four_breakpoints_and_copies():
    payload = {"model": "m", "messages": _msgs(), "tools": TOOLS}
    orig_msgs, orig_tools = payload["messages"], payload["tools"]
    snapshot = json.dumps([orig_msgs, orig_tools])
    n = prompt_cache.mark(payload, tools_too=True)
    assert n == 4 and _marked(payload["messages"]) == [0, 1, 5]                    # system, summary, last tool result
    assert "cache_control" in payload["tools"][-1] and "cache_control" not in payload["tools"][0]
    assert json.dumps([orig_msgs, orig_tools]) == snapshot                          # the caller's data is untouched
    assert payload["messages"][2]["role"] == "assistant" and isinstance(payload["messages"][2]["content"], str)
    assert isinstance(payload["messages"][4]["content"], str)                       # never an assistant message
    assert prompt_cache.SUMMARY_PREFIX in context.SUMMARY_OPEN and context.SUMMARY_OPEN.startswith(prompt_cache.SUMMARY_PREFIX)


def test_mark_without_tools_for_openrouter_and_with_images_last():
    payload = {"messages": _msgs(), "tools": TOOLS}
    assert prompt_cache.mark(payload, tools_too=False) == 3 and "cache_control" not in json.dumps(payload["tools"])
    img = {"messages": [{"role": "system", "content": "S"},
                        {"role": "user", "content": [{"type": "text", "text": "look"},
                                                     {"type": "image_url", "image_url": {"url": "data:x"}}]}]}
    prompt_cache.mark(img, tools_too=False)
    assert _marked(img["messages"]) == [0]                                          # an image last cannot carry it


def test_markers_only_for_the_providers_that_need_them(client, code_env, paid_env, fake):  # noqa: F811
    apid = _add_provider(client).json()["id"]
    assert _add_model(client, apid, "claude-test-1", uses=("chat",)).status_code == 200
    opid = _add_provider(client, kind="openrouter", key=KEY_OR).json()["id"]
    for up in ("anthropic/claude-x", "deepseek/deepseek-x"):
        assert _add_model(client, opid, up, uses=("chat",)).status_code == 200
    base = [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}]

    def sent(mid):
        return llm._payload([dict(m) for m in base], TOOLS, mid, 100)

    a = sent(f"{apid}/claude-test-1")
    assert _marked(a["messages"]) == [0, 1] and "cache_control" in a["tools"][-1]           # Anthropic direct: tools too
    o = sent(f"{opid}/anthropic/claude-x")
    assert _marked(o["messages"]) == [0, 1] and "cache_control" not in json.dumps(o["tools"])
    d = sent(f"{opid}/deepseek/deepseek-x")                                          # automatic caching: nothing sent
    assert "cache_control" not in json.dumps(d)
    assert "cache_control" not in json.dumps(sent("eri-nothink"))                    # a local model: never


def test_gemini_and_openai_never_get_markers(client, code_env, paid_env, monkeypatch):  # noqa: F811
    from assist import paid_models as pm
    monkeypatch.setitem(pm.KINDS, "gemini", {**pm.KINDS["gemini"], "base": "http://anthropic.test"})
    # no key check route for gemini in the stub: decide by the pure rule instead
    assert "gemini" not in pm.CACHE_KINDS and "openai" not in pm.CACHE_KINDS


def test_the_switch_per_key_and_the_global_kill_switch(client, code_env, paid_env, monkeypatch):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    mid = f"{pid}/claude-test-1"
    assert _add_model(client, pid, "claude-test-1", uses=("chat",)).status_code == 200
    plain = [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}]
    assert paid_models.cache_markers_for(mid) is True                                # on by default
    off = client.patch(f"/v1/models/paid/providers/{pid}/cache", headers=WEB, json={"prompt_cache": False})
    assert off.status_code == 200 and off.json()["prompt_cache"] is False
    assert paid_models.cache_markers_for(mid) is False
    assert "cache_control" not in json.dumps(llm._payload([dict(m) for m in plain], TOOLS, mid, 10))
    client.patch(f"/v1/models/paid/providers/{pid}/cache", headers=WEB, json={"prompt_cache": True})
    assert paid_models.cache_markers_for(mid) is True
    monkeypatch.setenv("PAID_PROMPT_CACHE", "off")
    assert paid_models.cache_markers_for(mid) is False
    assert client.patch(f"/v1/models/paid/providers/{pid}/cache", headers=APP, json={"prompt_cache": False}).status_code == 403


def test_a_paid_turn_sends_the_markers_and_a_local_turn_does_not(client, code_env, paid_env, fake):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid, "claude-test-1", uses=("chat",)).status_code == 200
    fake.llm_reply("ok")
    assert client.post("/v1/assist", json={"text": "ciao", "model": f"{pid}/claude-test-1"}, headers=APP).status_code == 200
    sent = json.dumps(fake.llm_requests[-1])
    assert '"cache_control": {"type": "ephemeral"}' in sent
    fake.llm_reply("ok")
    assert client.post("/v1/assist", json={"text": "ciao"}, headers=APP).status_code == 200
    assert "cache_control" not in json.dumps(fake.llm_requests[-1])


# ── the price the pickers show (web, Android, iOS read it from the registry row) ──────────────────────────

def test_the_registry_row_carries_the_applied_price_with_its_currency(client, code_env, paid_env, fake, monkeypatch):  # noqa: F811
    _sources(fake, monkeypatch, or_rows=[_or("vendor/model-a", 0.5, 2.0, 0.05, 0.6)])
    _pid, mid = _openrouter_model(client, fake, upstream="vendor/model-b", cost=(0.4, 1.0))
    rows = client.get("/v1/models/registry?use=chat", headers=WEB).json()["results"]
    row = next(m for m in rows if m["id"] == mid)
    # no `currency` was typed with the price: the row names the provider's (USD by default)
    assert row["cost"]["input_per_mtok"] == 0.4 and row["cost"]["output_per_mtok"] == 1.0
    assert row["cost"]["currency"] == "USD"
    # a model that has no price in the registry gets no invented one
    local = [m for m in rows if not m["paid"]]
    assert all("cost" not in m for m in local)
