# SPDX-License-Identifier: AGPL-3.0-only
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


# ── SPEC §203: the crash offer ("the local model keeps failing: ask an API advisor?") ─────────────────────────

CONSENT = "context ... is sent OUT of the server"
RID = "e" * 32


def _offer(sid, rid=RID):
    ev = {"seq": 9, "type": "approval_pending", "request_id": rid, "tool": "advisor_crash",
          "reason": "the local model is struggling: 3 failed edits", "args": CONSENT}
    asyncio.run(svc.handle(sid, ev))


def _answers(code_env, sid, rid=RID):  # noqa: F811
    return [c[2] for c in code_env["runner"].calls if c[1] == f"/sessions/{sid}/approvals/{rid}"]


def test_the_offer_is_a_card_that_names_the_model_and_says_the_context_leaves(client, sess, code_env):  # noqa: F811
    code_env["runner"].allow_approval(sess["sid"], RID)
    _offer(sess["sid"])
    aid = json.loads(svc.row(sess["sid"])["approvals"])[RID]
    push = code_env["notify"].sent[-1]
    assert "claude-test-1" in push["payload"]["title"]
    assert "LEAVES the server" in push["payload"]["body"] or "ESCE dal server" in push["payload"]["body"]
    assert svc.row(sess["sid"])["advisor_on"] == 0                    # nothing is on before the person says yes
    assert aid and _answers(code_env, sess["sid"]) == []              # and the runner is still waiting


def test_yes_turns_the_advisor_on_like_the_menu_does_then_answers_the_runner(client, sess, code_env):  # noqa: F811
    from test_code import _approve, _wait
    code_env["runner"].allow_approval(sess["sid"], RID)
    _offer(sess["sid"])
    aid = json.loads(svc.row(sess["sid"])["approvals"])[RID]
    assert _approve(client, aid).status_code == 200
    assert _wait(lambda: _answers(code_env, sess["sid"]))
    assert _answers(code_env, sess["sid"])[0]["approved"] is True
    assert sess["seen"][-1]["enabled"] is True and sess["seen"][-1]["model"]["id"] == sess["mid"]
    got = client.get(f"/v1/code/sessions/{sess['sid']}", headers=APP).json()
    assert got["advisor"]["enabled"] is True and got["advisor"]["model"] == sess["mid"] and got["paid"] is True


def test_no_is_no_and_nothing_is_turned_on(client, sess, code_env):  # noqa: F811
    from test_code import _approve, _wait
    code_env["runner"].allow_approval(sess["sid"], RID)
    _offer(sess["sid"])
    aid = json.loads(svc.row(sess["sid"])["approvals"])[RID]
    assert _approve(client, aid, "deny").status_code == 200
    assert _wait(lambda: _answers(code_env, sess["sid"]))
    assert _answers(code_env, sess["sid"])[0]["approved"] is False
    assert sess["seen"] == [] and svc.row(sess["sid"])["advisor_on"] == 0


def test_a_budget_used_up_between_the_card_and_the_yes_answers_no(client, sess, code_env):  # noqa: F811
    from assist import paid_models
    from test_code import _approve, _wait
    code_env["runner"].allow_approval(sess["sid"], RID)
    _offer(sess["sid"])
    aid = json.loads(svc.row(sess["sid"])["approvals"])[RID]
    paid_models._q("INSERT INTO paid_usage (ts, user_id, model, provider_id, source, ref, input, output, amount, "
                   "currency) VALUES (strftime('%s','now'),'erin',?,?,?,?,0,0,999,'USD')",
                   (sess["mid"], sess["pid"], "test", "x"))
    _approve(client, aid)
    assert _wait(lambda: _answers(code_env, sess["sid"]))
    out = _answers(code_env, sess["sid"])[0]
    assert out["approved"] is False and "advisor not turned on" in out["reason"]
    assert sess["seen"] == [] and svc.row(sess["sid"])["advisor_on"] == 0


def test_a_person_without_an_api_model_gets_no_card_and_the_runner_hears_it(client, code_env, paid_env):  # noqa: F811
    sid = _create(client).json()["id"]               # no paid provider at all
    code_env["runner"].allow_approval(sid, RID)
    before = len(code_env["notify"].sent)
    _offer(sid)
    ans = _answers(code_env, sid)
    assert len(ans) == 1 and ans[0]["approved"] is False and ans[0]["reason"].startswith("no_advisor_model")
    assert len(code_env["notify"].sent) == before and not json.loads(svc.row(sid).get("approvals") or "{}")


def test_another_persons_api_model_is_never_offered(client, sess):
    """The model is erin's own (BYOK): a second person (cleo) is offered nothing, and cannot enable it."""
    from assist.auth import Principal
    cleo = Principal("cleo", ("cleo", "family"), "app-cleo", "", False, "")
    r = svc.row(sess["sid"])
    assert svc.advisor_offer_model(cleo, r) == ""
    assert svc.advisor_offer_model(cleo, {**r, "advisor_model": sess["mid"]}) == ""
    with pytest.raises(svc.ApiError) as e:
        asyncio.run(svc.set_advisor(cleo, r, True, sess["mid"]))
    assert e.value.code == "code.advisor_model" and sess["seen"] == []


def test_the_model_already_picked_for_the_advisor_is_the_one_offered(client, sess):
    from assist import model_registry
    r = svc.row(sess["sid"])
    p = svc.principal_of(r)
    assert svc.advisor_offer_model(p, r) == sess["mid"]
    _post(client, sess["sid"], enabled=True, model=sess["mid"])
    _post(client, sess["sid"], enabled=False)
    assert svc.advisor_offer_model(p, svc.row(sess["sid"])) == sess["mid"]
    assert model_registry.load().models[sess["mid"]].paid


def test_a_late_tap_on_the_card_does_not_override_the_model_picked_in_the_menu(client, sess, code_env):  # noqa: F811
    from test_code import _approve, _wait
    code_env["runner"].allow_approval(sess["sid"], RID)
    _offer(sess["sid"])
    aid = json.loads(svc.row(sess["sid"])["approvals"])[RID]
    _post(client, sess["sid"], enabled=True, model=sess["mid"])          # the menu
    n = len(sess["seen"])
    _approve(client, aid)
    assert _wait(lambda: _answers(code_env, sess["sid"]))
    assert len(sess["seen"]) == n                                         # set_advisor was not run a second time
    assert _answers(code_env, sess["sid"])[0]["approved"] is True


def test_the_code_screen_route_resolves_the_offer_too(client, sess, code_env):  # noqa: F811
    """The in-app Code screen answers through /v1/code/sessions/{sid}/approvals/{rid}, not the generic route."""
    from test_code import _wait
    code_env["runner"].allow_approval(sess["sid"], RID)
    _offer(sess["sid"])
    aid = json.loads(svc.row(sess["sid"])["approvals"])[RID]
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=APP).json()["nonce"]
    r = client.post(f"/v1/code/sessions/{sess['sid']}/approvals/{RID}", json={"decision": "approve", "nonce": nonce},
                    headers=APP)
    assert r.status_code == 200, r.text
    assert _wait(lambda: _answers(code_env, sess["sid"]))
    assert sess["seen"][-1]["enabled"] is True and svc.row(sess["sid"])["advisor_on"] == 1
