# SPDX-License-Identifier: MPL-2.0
"""Batch approvals (SPEC «batch approvals»): one card, one decision call, every item verified alone.

Fictional people only: erin (owner), cleo (another person). The MCP executor and the phone are fakes."""
import asyncio
import json
import os
import time

import pytest
from pydantic import ValidationError

from assist import approval_batch as ab
from assist import approvals, notify, undo_log
from assist.auth import Principal
from assist.errors import ApiError

from assist import autoresume as _autoresume
_REAL_AFTER = _autoresume.after_approval
ERIN = Principal("erin", ("erin", "family"), "app-erin", "erin+family", display_name="Erin")
CLEO = Principal("cleo", ("cleo", "family"), "app-erin", "cleo+family", display_name="Cleo")
CONV = "conv-1"
BOOK = "media.request_book"


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None, **kw):
        self.sent.append({"user": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1", app=app or "brain")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin")
    monkeypatch.delenv("OPS_OWNERS", raising=False)
    monkeypatch.setenv("UNDO_LOG", "1")
    monkeypatch.setenv("UNDO_LOG_STORE", str(tmp_path / "undo.sqlite"))
    n = FakeNotify()
    monkeypatch.setattr(notify, "notify", n)
    ran = []

    async def executor(row):
        payload = json.loads(row["payload"])
        await asyncio.sleep(payload["args"].get("delay", 0))
        ran.append(row["id"])
        if payload["args"].get("fail"):
            return False, "Failed", "no luck"
        return True, "Done", json.dumps({"esito": "richiesto", "titolo": payload["args"].get("title", "")})
    monkeypatch.setitem(approvals.EXECUTORS, "mcp", executor)
    approvals._BATCH_CALLS.clear()
    notified = []

    async def after(row, title, summary, body):
        notified.append(row["id"])
        return "queued"
    from assist import autoresume
    monkeypatch.setattr(autoresume, "after_approval", after)
    return {"notify": n, "ran": ran, "tmp": tmp_path, "resume": notified}


def ask(arg=BOOK, i=0, p=ERIN, conv=CONV, agent="media", params=None, batch=None, label=None, delay=0):
    payload = {"server_id": "s1", "tool": arg.split(".")[-1], "args": {"title": f"Book {i}", "delay": delay}}
    res = asyncio.run(approvals.create_custom(
        p, {"conversation_id": conv, "agent": agent}, None, "mcp", "mcp", arg, label or f"Request book {i}",
        payload, "title", "body", "mcp", params=params if params is not None else {"title": f"Book {i}"},
        batch=batch or {"title": "Request book"}))
    return res


def batch(group, items, bid="batch-0001", p=ERIN):
    req = approvals.BatchIn(group_id=group, batch_id=bid, items=[approvals.BatchItemIn(**i) for i in items])
    async def go():
        out = await approvals.decide_batch(p, req)
        await approvals.drain()
        return out
    return asyncio.run(go())


def req(row, decision="approve", **kw):
    d = {"id": row["id"], "nonce": row["nonce"], "decision": decision, "fingerprint": row["fp"]}
    d.update(kw)
    return d


def fifteen():
    rows = [ask(i=i)["row"] for i in range(15)]
    return rows


def test_fifteen_requests_are_one_group_and_one_question(env):
    rows = fifteen()
    assert len({r["group_id"] for r in rows}) == 1 and rows[0]["group_id"]
    assert all(r["status"] == "pending" for r in rows)
    # MAX_PENDING is 3 questions: a group is ONE
    pushes = [m for m in env["notify"].sent if m["payload"].get("type") == "approval"]
    assert len(pushes) == 1                      # one push for the group, not fifteen
    card = approvals.card(rows[0], ERIN)
    assert card["group_id"] == rows[0]["group_id"] and card["group_title"] == "Request book"
    assert card["fingerprint"] and card["risk"] == "normal"


def test_approve_all_executes_each_once_with_audit_and_undo_rows(env):
    rows = fifteen()
    out = batch(rows[0]["group_id"], [req(r) for r in rows])
    assert out["counts"] == {"approved": 15}
    assert sorted(env["ran"]) == sorted(r["id"] for r in rows)
    with approvals._db() as c:
        assert c.execute("SELECT COUNT(*) FROM approval_audit").fetchone()[0] == 15
        assert {r["status"] for r in c.execute("SELECT status FROM approvals")} == {"executed"}
    import sqlite3
    c = sqlite3.connect(str(env["tmp"] / "undo.sqlite"))
    assert c.execute("SELECT COUNT(*), MIN(tool), MIN(status) FROM undo_log").fetchone() == (15, "mcp.media.request_book", "done")
    # batch: no per-item outcome push
    assert [x for x in env["notify"].sent if x["category"] == "approval" and
            x["payload"].get("type") == "approval_result"] == []
    # display of an executed row: requested, not done
    d = approvals.public(approvals.get(rows[0]["id"]))
    assert d["display"]["status"] == "requested" and d["display"]["fields"][0]["label"] == "Titolo"


def test_retry_with_same_batch_id_never_executes_twice(env):
    rows = [ask(i=i)["row"] for i in range(3)]
    items = [req(r) for r in rows]
    batch(rows[0]["group_id"], items, "batch-retry")
    out = batch(rows[0]["group_id"], items, "batch-retry")
    assert all(x["result"] == "approved" and x["replayed"] for x in out["results"])
    assert len(env["ran"]) == 3
    # another batch id on decided items: already_decided
    out = batch(rows[0]["group_id"], items, "batch-other")
    assert {x["result"] for x in out["results"]} == {"already_decided"}
    assert len(env["ran"]) == 3


def test_partial_failures_are_reported_per_item(env):
    rows = [ask(i=i)["row"] for i in range(5)]
    items = [req(rows[0]), req(rows[1], nonce="0" * 32), req(rows[2], fingerprint="deadbeef"),
             req(rows[3], "deny"), req(rows[4])]
    # an expired one
    approvals._write("UPDATE approvals SET expires=? WHERE id=?", (time.time() - 5, rows[4]["id"]))
    out = batch(rows[0]["group_id"], items)
    r = {x["id"]: x for x in out["results"]}
    assert r[rows[0]["id"]]["result"] == "approved"
    assert r[rows[1]["id"]] == {"id": rows[1]["id"], "result": "error", "code": "nonce"}
    assert r[rows[2]["id"]]["code"] == "changed"
    assert r[rows[3]["id"]]["result"] == "denied"
    assert r[rows[4]["id"]]["result"] == "expired"
    assert approvals.get(rows[2]["id"])["status"] == "pending"     # nothing happened to it
    assert env["ran"] == [rows[0]["id"]]


def test_isolation_other_person_other_group_unknown(env):
    mine = [ask(i=i)["row"] for i in range(2)]
    other = ask(i=9, conv="conv-2")["row"]
    cleo = ask(i=1, p=CLEO, conv=CONV)["row"]
    out = batch(mine[0]["group_id"], [req(mine[0]), req(other), req(cleo), {"id": "f" * 32, "nonce": "1", "decision": "approve"}])
    codes = [x.get("code") or x["result"] for x in out["results"]]
    assert codes == ["approved", "not_in_group", "not_found", "not_found"]
    assert approvals.get(other["id"])["status"] == "pending" and approvals.get(cleo["id"])["status"] == "pending"
    # cleo cannot decide erin's items either
    out = batch(mine[1]["group_id"], [req(mine[1])], "batch-cleo", p=CLEO)
    assert out["results"][0]["code"] == "not_found"


def test_other_agent_and_other_tool_never_share_a_group(env):
    a = ask(i=1)["row"]
    b = ask(i=2, agent="other")["row"]
    c = ask(arg="media.check_book", i=3)["row"]
    assert len({a["group_id"], b["group_id"], c["group_id"]}) == 3


@pytest.mark.parametrize("arg", ["pay.pay_invoice", "bank.transfer_funds", "files.delete_file", "mail.send_message",
                                 "mail.reply_to", "social.publish_post", "vault.get_credentials", "host.restart_service",
                                 "shop.checkout", "x.revoke_access", "git.push_branch"])
def test_no_batch_classes_never_get_a_group(env, arg):
    assert ab.no_batch_reason("mcp", "mcp", arg)
    row = ask(arg=arg)["row"]
    assert not row.get("group_id")
    out = batch(row.get("group_id") or "g" * 8, [req(row)])
    assert out["results"][0]["code"] in ("not_in_group",)


def test_no_batch_kinds_and_destructive_hint():
    for k in ("ops", "credential", "browser", "code_task", "code_project", "ui_action", "tickets"):
        assert ab.no_batch_reason(k, "v", "a")
    assert ab.no_batch_reason("mcp", "mcp", "media.request_book", destructive=True)
    # ERI Code approvals are not grouped (the runner blocks on each one)
    assert ab.no_batch_reason("code", "tool", "Edit", payload={"action": "tool"}) == "code:not_grouped"
    assert ab.no_batch_reason("code", "direct", "x", payload={"action": "direct"})


def test_the_media_book_tools_are_batchable():
    for name in ("media.request_book", "oapi.media_richiedi_libro", "media.confirm_download", "calendar.add_event",
                 "tasks.create_task"):
        assert not ab.no_batch_reason("mcp", "mcp", name), name


def test_higher_risk_needs_an_explicit_confirmation(env):
    rows = [ask(i=0)["row"], ask(i=1, params={"title": "x", "amount": 12})["row"]]
    assert rows[1]["risk"] == "higher" and approvals.card(rows[1], ERIN)["risk"] == "higher"
    out = batch(rows[0]["group_id"], [req(rows[0]), req(rows[1])])
    assert out["results"][1]["code"] == "individual_confirmation_required"
    assert approvals.get(rows[1]["id"])["status"] == "pending"
    out = batch(rows[0]["group_id"], [req(rows[1], confirm_higher=True)], "batch-confirm")
    assert out["results"][0]["result"] == "approved"


def test_caps_validation_and_rate(env):
    with pytest.raises(ValidationError):
        approvals.BatchIn(group_id="g", batch_id="batch-0001", items=[])
    items = [{"id": f"{i:032x}", "nonce": "1", "decision": "deny"} for i in range(ab.BATCH_MAX + 1)]
    with pytest.raises(ApiError) as e:
        asyncio.run(approvals.decide_batch(ERIN, approvals.BatchIn(group_id="g", batch_id="batch-0001", items=items)))
    assert e.value.status_code == 422
    dup = [{"id": "a" * 32, "nonce": "1", "decision": "deny"}] * 2
    with pytest.raises(ApiError) as e:
        asyncio.run(approvals.decide_batch(ERIN, approvals.BatchIn(group_id="g", batch_id="batch-0001", items=dup)))
    assert e.value.code == "approvals.batch_duplicate"
    one = [{"id": "a" * 32, "nonce": "1", "decision": "deny"}]
    for i in range(ab.BATCH_CALLS_PER_MIN):
        asyncio.run(approvals.decide_batch(ERIN, approvals.BatchIn(group_id="g", batch_id=f"batch-r{i:03d}", items=one)))
    with pytest.raises(ApiError) as e:
        asyncio.run(approvals.decide_batch(ERIN, approvals.BatchIn(group_id="g", batch_id="batch-rXXX", items=one)))
    assert e.value.status_code == 429


def test_group_size_cap(env):
    for i in range(ab.BATCH_MAX):
        assert ask(i=i)["status"] == "created"
    assert ask(i=999)["status"] == "too_many"


def test_deny_all_sends_no_push_per_item(env):
    rows = [ask(i=i)["row"] for i in range(4)]
    before = len(env["notify"].sent)
    out = batch(rows[0]["group_id"], [req(r, "deny") for r in rows])
    assert out["counts"] == {"denied": 4} and env["ran"] == []
    assert [x for x in env["notify"].sent[before:]] == []
    assert len(env["resume"]) == 4          # outcomes reach the (debounced) continuation: ONE turn for all


def test_old_single_path_keeps_working(env):
    row = ask(i=1)["row"]
    async def go():
        o = await approvals.decide(ERIN, row["id"], "approve", row["nonce"])
        await approvals.drain()
        return o
    out = asyncio.run(go())
    assert out["status"] == "approved" and env["ran"] == [row["id"]]


def test_batch_route_is_not_shadowed_by_the_single_route(env, client, fake):
    fake.add_token("sbmcp_app", "erin+family", ["erin", "family"], name="app-erin")
    h = {"Authorization": "Bearer sbmcp_app"}
    rows = [ask(i=i)["row"] for i in range(2)]
    r = client.post("/v1/app/approvals/batch", headers=h, json={
        "group_id": rows[0]["group_id"], "batch_id": "batch-http1",
        "items": [{"id": x["id"], "nonce": x["nonce"], "decision": "deny"} for x in rows]})
    assert r.status_code == 200, r.text
    assert r.json()["counts"] == {"denied": 2} and len(r.json()["results"]) == 2
    r = client.post("/v1/app/approvals/batch", headers=h, json={"group_id": "g", "batch_id": "batch-http2", "items": []})
    assert r.status_code == 422 and "items" in r.text


def test_the_stored_action_changed_after_the_card_is_never_approved(env):
    rows = [ask(i=i)["row"] for i in range(2)]
    approvals._write("UPDATE approvals SET payload=? WHERE id=?",
                     (json.dumps({"server_id": "s1", "tool": "request_book", "args": {"title": "OTHER"}}), rows[0]["id"]))
    out = batch(rows[0]["group_id"], [req(r) for r in rows])
    assert [x.get("code") or x["result"] for x in out["results"]] == ["changed", "approved"]
    assert env["ran"] == [rows[1]["id"]]


def test_group_push_is_one_also_when_the_viewer_leaves(env):
    rows = [ask(i=i)["row"] for i in range(5)]
    assert [approvals.get(r["id"])["pushed"] for r in rows] == [1] * 5
    assert len([m for m in env["notify"].sent if m["payload"].get("type") == "approval"]) == 1
    res = ask(i=6)
    assert res["grouped"] and "pushed" not in res


def test_slow_batch_still_gets_one_continuation(env, monkeypatch):
    """The real auto-resume: items finishing longer apart than the debounce must not
    start a second continuation (the batch's outcomes are held until the last one ends)."""
    from assist.history import service as history
    monkeypatch.setenv("AUTORESUME_DEBOUNCE_S", "0.05")
    monkeypatch.setattr(_autoresume, "after_approval", _REAL_AFTER)
    monkeypatch.setattr(history, "can_note", lambda cid, owner: True)
    flushes = []

    async def flush(cid, owner):
        flushes.append([r["id"] for r, _t, _s in _autoresume._PENDING.pop(cid, [])])
    monkeypatch.setattr(_autoresume, "_flush", flush)
    _autoresume.reset()

    rows = [ask(i=i, delay=0.0 if i == 0 else 0.25 * i)["row"] for i in range(3)]

    async def go():
        req_ = approvals.BatchIn(group_id=rows[0]["group_id"], batch_id="batch-slow1",
                                 items=[approvals.BatchItemIn(**req(r)) for r in rows])
        await approvals.decide_batch(ERIN, req_)
        await approvals.drain()
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert len(flushes) == 1 and sorted(flushes[0]) == sorted(r["id"] for r in rows)


def _real_resume(monkeypatch):
    from assist.history import service as history
    monkeypatch.setenv("AUTORESUME_DEBOUNCE_S", "0.05")
    monkeypatch.setattr(_autoresume, "after_approval", _REAL_AFTER)
    monkeypatch.setattr(history, "can_note", lambda cid, owner: True)
    flushes = []

    async def flush(cid, owner):
        flushes.append([r["id"] for r, _t, _s in _autoresume._PENDING.pop(cid, [])])
    monkeypatch.setattr(_autoresume, "_flush", flush)
    _autoresume.reset()
    return flushes


def test_mixed_deny_then_approve_is_one_continuation(env, monkeypatch):
    flushes = _real_resume(monkeypatch)
    a, b = ask(i=0)["row"], ask(i=1, delay=0.3)["row"]

    async def go():
        await approvals.decide_batch(ERIN, approvals.BatchIn(
            group_id=a["group_id"], batch_id="batch-mix01",
            items=[approvals.BatchItemIn(**req(a, "deny")), approvals.BatchItemIn(**req(b))]))
        await approvals.drain()
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert len(flushes) == 1 and sorted(flushes[0]) == sorted([a["id"], b["id"]])


def test_a_hung_item_does_not_swallow_the_held_outcomes(env, monkeypatch):
    flushes = _real_resume(monkeypatch)
    a, b = ask(i=0)["row"], ask(i=1)["row"]

    async def go():
        approvals._BATCH_OPEN.add("batch-hung1")
        approvals._write("UPDATE approvals SET status='approved', batch_id='batch-hung1' WHERE id=?", (b["id"],))
        await approvals.decide(ERIN, a["id"], "deny", a["nonce"], batch_id="batch-hung1")
        approvals._BATCH_OPEN.discard("batch-hung1")
        assert await approvals.release_held() == 0           # b is still `approved`: keep holding
        assert await approvals.release_held(time.time() + approvals.HOLD_MAX_S + 1) == 1
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert flushes == [[a["id"]]]


def test_history_outcome_event_carries_display_and_group(env):
    row = ask(i=1)["row"]
    approvals._write("UPDATE approvals SET status='executed', result=? WHERE id=?",
                     (json.dumps({"esito": "richiesto", "titolo": "Harbor Lights"}), row["id"]))
    ev = _autoresume._event(approvals.get(row["id"]), "Done: Request book", "queued")
    assert ev["display"]["status"] == "requested" and ev["group_id"] == row["group_id"]
    assert ev["result"]            # raw stays for technical details


def test_a_code_card_keeps_the_whole_command_in_its_body(env):
    cmd = "echo " + "a" * 3000 + " && tail-payload"
    res = asyncio.run(approvals.create_custom(
        ERIN, {"conversation_id": CONV}, None, "code", "tool", "bash", "label", {"action": "tool", "cat": "sandbox_risky"},
        "title", f"Session wants to run: {cmd}", "eri-code"))
    row = res["row"]
    assert row["body"].endswith("tail-payload") and len(row["body"]) > 3000
    res2 = asyncio.run(approvals.create_custom(
        ERIN, {"conversation_id": CONV}, None, "mcp", "mcp", BOOK, "l", {"server_id": "s1", "tool": "x", "args": {}},
        "title", "b" * 3000, "mcp"))
    assert len(res2["row"]["body"]) == 1000                 # other kinds keep their cap
