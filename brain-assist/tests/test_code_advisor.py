"""The advisor of ERI Code (SPEC §193), the brain-assist side: per session, on or off, with an API model the person
picked; it takes effect from the next run (the runner loads Pi's advisor tool then), the session becomes a paid one
and the consultation is the advisor model's usage (recorded with the session's cost). Fictional data only."""
import asyncio
import json

import httpx
import pytest

from assist.code import service as svc
from test_code import APP, _create, code_env  # noqa: F401 (fixture)
from test_code_p3 import _add_model, _add_provider, paid_env  # noqa: F401 (fixtures)


@pytest.fixture
def sess(client, code_env, paid_env, fake):  # noqa: F811
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid).status_code == 200
    mid = f"{pid}/claude-test-1"
    sid = _create(client).json()["id"]
    seen = []

    def advisor(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"enabled": True})

    fake.routes[f"POST runner/sessions/{sid}/advisor"] = advisor
    return {"sid": sid, "mid": mid, "pid": pid, "seen": seen}


def _post(client, sid, **body):
    return client.post(f"/v1/code/sessions/{sid}/advisor", json=body, headers=APP)


def test_turning_it_on_sends_the_api_model_to_the_runner(client, sess):
    assert client.get(f"/v1/code/sessions/{sess['sid']}", headers=APP).json()["advisor"] == {
        "enabled": False, "model": None, "label": None}
    r = _post(client, sess["sid"], enabled=True, model=sess["mid"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["enabled"] is True and out["model"] == sess["mid"] and out["label"] == "claude-test-1"
    body = sess["seen"][-1]
    assert body["enabled"] is True and body["max_uses"] == 3
    assert body["model"]["id"] == sess["mid"] and body["model"]["context_window"] > 0
    got = client.get(f"/v1/code/sessions/{sess['sid']}", headers=APP).json()
    assert got["advisor"]["enabled"] is True and got["paid"] is True          # the session is a paid one now


def test_off_keeps_the_model_chosen(client, sess):
    _post(client, sess["sid"], enabled=True, model=sess["mid"])
    r = _post(client, sess["sid"], enabled=False)
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["model"] == sess["mid"]
    assert sess["seen"][-1] == {"enabled": False}
    # back on without naming the model again: the one chosen before
    again = _post(client, sess["sid"], enabled=True)
    assert again.status_code == 200 and again.json()["enabled"] is True
    assert sess["seen"][-1]["model"]["id"] == sess["mid"]


def test_the_advisor_is_an_api_model_never_a_local_one(client, sess):
    r = _post(client, sess["sid"], enabled=True, model="eri-nothink")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.advisor_model"
    r = _post(client, sess["sid"], enabled=True, model="no-such-model")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.advisor_model"
    r = _post(client, sess["sid"], enabled=True)                                 # nothing chosen yet
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.advisor_model"
    assert sess["seen"] == []                                                    # the runner was never asked


def test_a_used_up_budget_stops_it_before_the_runner(client, sess):
    from assist import paid_models
    paid_models._q("INSERT INTO paid_usage (ts, user_id, model, provider_id, source, ref, input, output, amount, "
                   "currency) VALUES (strftime('%s','now'),'erin',?,?,?,?,0,0,999,'USD')",
                   (sess["mid"], sess["pid"], "test", "x"))
    r = _post(client, sess["sid"], enabled=True, model=sess["mid"])
    assert r.status_code == 402 and r.json()["error"]["code"] == "code.budget_exceeded"
    assert sess["seen"] == []


def test_a_consultation_is_recorded_as_the_sessions_paid_usage(client, sess):
    _post(client, sess["sid"], enabled=True, model=sess["mid"])
    ubm = {sess["mid"]: {"llm_calls": 1, "input": 1_000_000, "output": 100_000, "cache_read": 0}}
    asyncio.run(svc.handle(sess["sid"], {"seq": 5, "type": "done", "status": "ok", "text": "ok", "files": [],
                                         "usage": {}, "usage_by_model": ubm}))
    got = client.get(f"/v1/code/sessions/{sess['sid']}", headers=APP).json()
    # 1M in * 3 + 0.1M out * 15 = 4.5 USD (the model's price in the fixture)
    assert got["cost"] == {"amount": 4.5, "currency": "USD", "estimated": True}


def test_only_the_owner_drives_it(client, sess):
    from conftest import bearer
    r = client.post(f"/v1/code/sessions/{sess['sid']}/advisor", json={"enabled": True, "model": sess["mid"]},
                    headers=bearer("sbmcp_cleo"))
    assert r.status_code in (403, 404)
    assert sess["seen"] == []
