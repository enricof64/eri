# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §371: a PAID model used from the `eri` CLI relay is metered like every other path.

A fake provider behind code-egress answers with SSE (with or without `usage`), JSON, errors and cut
streams; the budget, the shared-key share of a person and the isolation between people are checked on
the real `paid_usage` store. Fictional people only (erin owns the key, bob is a member).
"""
import asyncio
import json

import httpx
import pytest

from assist import brain, model_registry, paid_models
from assist.code import local_llm

from conftest import bearer
from test_code import code_env  # noqa: F401  (fixture)
from test_code_p3 import SECRET, WEB, KEY, _add_model, _add_provider, paid_env  # noqa: F401  (fixture)

CLI = bearer("sbmcp_cli")
BOB_CLI = bearer("sbmcp_bobcli")
BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}


def _sse(*chunks, usage=None, done=True):
    out = b""
    for c in chunks:
        out += b"data: " + json.dumps({"choices": [{"delta": {"content": c}}]}).encode() + b"\n\n"
    if usage is not None:
        out += b"data: " + json.dumps({"choices": [], "usage": usage}).encode() + b"\n\n"
    if done:
        out += b"data: [DONE]\n\n"
    return out


@pytest.fixture
def env(fake, code_env, paid_env, monkeypatch):  # noqa: F811
    for k, v in {"CODE_LOCAL_LLM": "1", "CODE_EGRESS_URL": "http://code-egress:8080/v1"}.items():
        monkeypatch.setenv(k, v)
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.add_token("sbmcp_cli", "erin+family", ["erin", "family"], name="eri-cli-erin-mac")
    fake.add_token("sbmcp_bobcli", "bob+family", ["bob", "family"], name="eri-cli-bob-pc")
    fake.routes["GET mem0/v1/users/by-email/bob@example.org"] = (
        lambda req: httpx.Response(200, json={"user_id": "bob", "scopes": ["bob"]}))
    monkeypatch.setenv("CODE_OWNERS", "erin,bob")
    brain.reset_cache()
    local_llm.reset()
    st = {"relayed": [], "answer": lambda body: httpx.Response(
        200, content=_sse("Hi", " there", usage={"prompt_tokens": 1000, "completion_tokens": 200}),
        headers={"content-type": "text/event-stream"})}

    fake.routes["POST runner/egress-tokens"] = lambda req: httpx.Response(
        200, json={"token": "ecs1.tok.sig", "expires_in": 900})

    def egress(req):
        body = json.loads(req.content)
        st["relayed"].append(body)
        return st["answer"](body)

    fake.routes["POST code-egress/v1/chat/completions"] = egress
    yield st
    local_llm.reset()
    brain.reset_cache()


@pytest.fixture
def paid(client, env):
    pid = _add_provider(client, budget=5.0).json()["id"]
    assert _add_model(client, pid).status_code == 200
    return pid, f"{pid}/claude-test-1"


def _chat(client, mid, headers=CLI, **kw):
    body = {"model": mid, "stream": True, "messages": [{"role": "user", "content": "ciao"}], **kw}
    return client.post("/v1/code/llm/v1/chat/completions", json=body, headers=headers)


def _rows():
    return paid_models._q("SELECT * FROM paid_usage ORDER BY ts, rowid")


def test_a_streamed_paid_call_is_recorded_from_the_provider_usage(client, env, paid):
    pid, mid = paid
    r = _chat(client, mid)
    assert r.status_code == 200 and b"Hi" in r.content and b"[DONE]" in r.content
    rows = _rows()
    assert len(rows) == 1
    row = rows[0]
    assert (row["user_id"], row["model"], row["source"]) == ("erin", mid, "cli")
    assert (row["input"], row["output"]) == (1000, 200)
    assert row["amount"] == pytest.approx((1000 * 3.0 + 200 * 15.0) / 1e6)
    # the relay asked the provider for the usage and bounded the call
    sent = env["relayed"][0]
    assert sent["stream_options"]["include_usage"] is True and "n" not in sent and sent["max_tokens"] >= 1
    assert sent["model"] == mid
    assert paid_models.usage("erin")["month"]["amount"] == pytest.approx(row["amount"])


def test_a_stream_without_usage_is_estimated_and_flagged(client, env, paid):
    env["answer"] = lambda body: httpx.Response(200, content=_sse("a" * 300, "b" * 300),
                                                headers={"content-type": "text/event-stream"})
    r = _chat(client, paid[1], messages=[{"role": "user", "content": "x" * 3000}])
    assert r.status_code == 200
    (row,) = _rows()
    assert row["source"] == "cli_estimated"
    assert row["input"] >= 1000                      # 3000 chars / 3, never zero
    assert row["output"] >= 200                      # 600 chars / 3
    assert row["amount"] > 0


def test_a_cut_stream_and_a_vanished_client_still_cost(client, env, paid):
    class Cut(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield _sse("partial text " * 20, done=False)
            raise httpx.ReadError("upstream dropped")

    env["answer"] = lambda body: httpx.Response(200, stream=Cut(), headers={"content-type": "text/event-stream"})
    try:
        _chat(client, paid[1])
    except Exception:  # noqa: BLE001 - the client sees a broken stream
        pass
    (row,) = _rows()
    assert row["source"] == "cli_estimated" and row["input"] > 0 and row["output"] > 0


def test_a_json_answer_is_recorded_too(client, env, paid):
    env["answer"] = lambda body: httpx.Response(
        200, json={"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 50, "completion_tokens": 7}})
    r = _chat(client, paid[1], stream=False)
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "ok"
    (row,) = _rows()
    assert (row["input"], row["output"], row["source"]) == (50, 7, "cli")


def test_a_provider_refusal_costs_nothing_and_is_passed_on(client, env, paid):
    env["answer"] = lambda body: httpx.Response(429, json={"error": {"message": "rate limited"}})
    r = _chat(client, paid[1])
    assert r.status_code == 429
    assert _rows() == []
    assert local_llm._inflight == {}                  # nothing left reserved


def test_a_timeout_after_the_request_left_is_estimated_and_a_refused_connection_is_free(client, env, paid, fake):
    def slow(req):
        raise httpx.ReadTimeout("slow")
    fake.routes["POST code-egress/v1/chat/completions"] = slow
    assert _chat(client, paid[1]).status_code == 502
    (row,) = _rows()
    assert row["source"] == "cli_estimated" and row["output"] == 0 and row["input"] > 0

    def down(req):
        raise httpx.ConnectError("refused")
    fake.routes["POST code-egress/v1/chat/completions"] = down
    assert _chat(client, paid[1]).status_code == 502
    assert len(_rows()) == 1                          # the call that never connected is not billed
    assert local_llm._inflight == {}


def test_budget_is_checked_before_the_call(client, env, paid):
    pid, mid = paid
    paid_models.record("erin", mid, "chat", None, 1_000_000, 0)       # 3.00 of 5.00
    paid_models.record("erin", mid, "chat", None, 1_000_000, 0)       # 6.00: over
    r = _chat(client, mid)
    assert r.status_code == 402 and r.json()["error"]["code"] == "code.budget_exceeded"
    assert env["relayed"] == []                       # the provider was never called


def test_the_call_that_crosses_the_budget_is_recorded_and_the_next_is_refused(client, env, paid):
    pid, mid = paid
    paid_models.record("erin", mid, "chat", None, 1_500_000, 0)       # 4.50 of 5.00
    env["answer"] = lambda body: httpx.Response(
        200, content=_sse("x", usage={"prompt_tokens": 400_000, "completion_tokens": 10_000}),
        headers={"content-type": "text/event-stream"})
    assert _chat(client, mid).status_code == 200                      # 4.50 < 5.00: allowed ...
    assert paid_models.spent_month(pid) > 5.0                         # ... and charged in full
    assert _chat(client, mid).status_code == 402


def test_calls_in_flight_are_reserved_against_the_budget(client, env, paid):
    pid, mid = paid
    paid_models.record("erin", mid, "chat", None, 1_600_000, 0)       # 4.80 of 5.00
    rid = local_llm.check_and_reserve(mid, "erin", 100_000, 8000)     # a big call in flight: 0.30 + 0.12
    with pytest.raises(Exception) as e:
        local_llm.check_and_reserve(mid, "erin", 100_000, 8000)       # the burst behind it is refused
    assert getattr(e.value, "status_code", None) == 402
    local_llm.release(rid)
    local_llm.check_and_reserve(mid, "erin", 1, 1)                    # released: fine again


def test_a_stale_reservation_is_forgotten_never_charged(client, env, paid):
    pid, mid = paid
    local_llm.check_and_reserve(mid, "erin", 3000, 100)
    k = next(iter(local_llm._inflight))
    v = local_llm._inflight[k]
    local_llm._inflight[k] = (v[0], v[1], v[2], v[3] - local_llm.INFLIGHT_TTL_S - 1, v[4], v[5])
    local_llm._sweep()
    assert local_llm._inflight == {} and _rows() == []     # the holder of the call records it, once


@pytest.mark.parametrize("status,billed", [(400, False), (401, False), (403, False), (404, False), (422, False),
                                           (429, False), (500, False), (503, False), (408, True), (504, True)])
def test_which_failures_are_billed(client, env, paid, status, billed):
    env["answer"] = lambda body: httpx.Response(status, json={"error": {"message": "x"}})
    assert _chat(client, paid[1]).status_code == status
    rows = _rows()
    assert (len(rows) == 1) is billed
    if billed:
        assert rows[0]["source"] == "cli_estimated" and rows[0]["output"] == 0 and rows[0]["input"] > 0
    assert local_llm._inflight == {}


def test_a_cut_stream_with_an_early_usage_is_not_trusted(client, env, paid):
    class Cut(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield _sse("z" * 3000, usage={"prompt_tokens": 100, "completion_tokens": 1}, done=False)
            raise httpx.ReadError("dropped")

    env["answer"] = lambda body: httpx.Response(200, stream=Cut(), headers={"content-type": "text/event-stream"})
    try:
        _chat(client, paid[1])
    except Exception:  # noqa: BLE001
        pass
    (row,) = _rows()
    assert row["source"] == "cli_estimated" and row["input"] == 100 and row["output"] >= 1000


def test_a_client_that_leaves_mid_stream_is_charged_once(client, env, paid):
    pid, mid = paid
    rid = local_llm.check_and_reserve(mid, "erin", 500, 100)
    meter = local_llm.Meter(mid, "erin", "ref", 500, rid)

    class Resp:
        closed = False

        async def aiter_bytes(self):
            yield _sse("first " * 50, done=False)
            yield _sse("never read", usage={"prompt_tokens": 9, "completion_tokens": 9})

        async def aclose(self):
            self.closed = True

    resp = Resp()

    async def scenario():
        gen = local_llm._metered(resp, meter)
        await gen.__anext__()
        await gen.aclose()                                # the client is gone
        await local_llm._close(resp, meter)               # Starlette's background task, too

    asyncio.run(scenario())
    (row,) = _rows()
    assert row["source"] == "cli_estimated" and row["input"] == 500 and row["output"] > 0
    assert resp.closed and local_llm._inflight == {}


def test_client_bounds_cannot_inflate_the_bill(client, env, paid):
    r = _chat(client, paid[1], n=8, max_tokens=10_000_000, stream_options={"include_usage": False})
    assert r.status_code == 200
    sent = env["relayed"][0]
    assert "n" not in sent and sent["stream_options"]["include_usage"] is True
    m = model_registry.load().models[paid[1]]
    assert sent["max_tokens"] <= int(m.max_tokens)


def test_a_member_is_charged_on_their_own_share_of_a_shared_key(client, env, paid):
    pid, mid = paid
    assert client.put(f"/v1/models/paid/providers/{pid}/sharing", headers=WEB,
                      json={"shared_with": ["bob"], "per_user_monthly_budget": 0.01}).status_code == 200
    assert _chat(client, mid, headers=BOB_CLI).status_code == 200
    bob_rows = [r for r in _rows() if r["user_id"] == "bob"]
    assert len(bob_rows) == 1 and bob_rows[0]["source"] == "cli"
    # 0.01 used up by that one call (1000 in + 200 out = 0.006: not yet), a second goes over, the third is refused
    assert _chat(client, mid, headers=BOB_CLI).status_code == 200
    assert _chat(client, mid, headers=BOB_CLI).status_code == 402
    # the owner has no per-person cap and none of bob's spend is on their name
    assert _chat(client, mid, headers=CLI).status_code == 200
    assert paid_models.spent_by(pid, "erin") > 0 and all(r["user_id"] != "erin" for r in bob_rows)


def test_a_person_never_uses_a_key_that_is_not_theirs(client, env, paid):
    pid, mid = paid                                    # private to erin
    r = _chat(client, mid, headers=BOB_CLI)
    assert r.status_code == 404 and env["relayed"] == [] and _rows() == []


def test_no_key_or_token_in_the_answers_or_logs(client, env, paid, caplog):
    caplog.set_level("DEBUG")
    for r in (_chat(client, paid[1]), client.get("/v1/code/llm/v1/models", headers=CLI)):
        assert KEY not in r.text and "ecs1." not in r.text and "sbmcp_" not in r.text
    assert KEY not in caplog.text and "ecs1.tok" not in caplog.text


def test_local_models_are_not_metered(client, env, paid):
    r = _chat(client, "eri-nothink")
    assert r.status_code == 200
    assert _rows() == [] and "stream_options" not in env["relayed"][0]
