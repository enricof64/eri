# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §218: an approved card action runs through the SAME dispatcher as a model call
(`orchestrator._exec_tool`), never `handler(...)` directly. Replays run once, the tool log
line is written, and a structural guard fails if code calls a registered handler directly.
Fictional data only."""
import ast
import asyncio
import json
import logging
import pathlib

import pytest

from assist import approvals, card_actions, idempotency
from assist.errors import ApiError
from assist.tools import REGISTRY
from test_card_actions import A, card, env, tap, wait_executed  # noqa: F401  (`env` is a fixture)

ASSIST = pathlib.Path(card_actions.__file__).parent
# Files allowed to call `<tool>.handler(...)`: the dispatcher itself, and the agenda brief
# (read-only sources, no write, no idempotency to keep).
HANDLER_CALLERS = {"orchestration/tooling.py", "agenda/brief.py"}


def row(rid, tool, args, owner="alice"):
    payload = {"tool": tool, "args": args, "artifact_id": "art1", "version": 1, "action_id": "a1",
               "conversation_id": None, "agent_id": "", "card": rid}
    return {"id": rid, "owner": owner, "requested_by": owner, "space_id": None, "token_name": "card",
            "label": "Fai", "payload": json.dumps(payload)}


class Count:
    def __init__(self, text):
        self.calls, self.text = [], text

    async def __call__(self, ctx, args):
        self.calls.append(dict(args))
        return self.text


@pytest.fixture
def tools(monkeypatch):
    out = {"task_add": Count("Task creato: Pagare."), "task_update": Count("Task completato: Pagare.")}
    for n, c in out.items():
        monkeypatch.setattr(REGISTRY[n], "handler", c)
    monkeypatch.setattr(card_actions, "tool_ok", lambda p, t: True)
    monkeypatch.setenv("IDEMPOTENCY", "1")
    return out


def run(r):
    return asyncio.run(card_actions.execute_approved(r))


def test_every_card_tool_is_declared_and_effectful_ones_are_keyed():
    for name in card_actions.CARD_TOOLS:
        decl = REGISTRY[name].idempotency
        assert decl in (idempotency.KEY, idempotency.NATURAL), (name, decl)
    assert REGISTRY["task_add"].idempotency == idempotency.KEY      # the only card write that repeats badly


def test_replay_of_the_same_approval_runs_task_add_once(tools):
    r = row("11111111-aaaa", "task_add", {"title": "Pagare la bolletta"})
    ok1, title1, out1 = run(r)
    ok2, title2, out2 = run(r)                        # a flaky client / re-sent decide
    assert tools["task_add"].calls == [{"title": "Pagare la bolletta"}]
    assert ok1 and out1.startswith("Task creato")
    assert ok2 and title2 == title1 and "already ran" in out2   # reported as handled, not as a failure


def test_two_approvals_of_the_same_card_args_are_two_scopes(tools):
    # the card-level replay (card.already_done) lives in `request`; the dispatcher key is per approval
    run(row("22222222-aaaa", "task_add", {"title": "Latte"}))
    run(row("33333333-aaaa", "task_add", {"title": "Latte"}))
    assert len(tools["task_add"].calls) == 2


def test_task_update_replay_is_safe_and_reports_ok(tools):
    r = row("44444444-aaaa", "task_update", {"id": "T12", "done": True})
    assert run(r)[0] is True
    # natural: the same state when repeated, never reported as a failure. (The protection against a
    # second tap/decide of this tool is the approval layer: single use + `card.already_done`, below.)
    assert run(r)[0] is True


def test_dispatcher_writes_the_tool_log_line(tools, caplog):
    with caplog.at_level(logging.INFO, logger="brain_assist.tools"):
        run(row("55555555-aaaa", "task_add", {"title": "Dentista"}))
    lines = [m for m in caplog.messages if m.startswith("TOOL turn=card-55555555 ") and "tool=task_add" in m]
    assert len(lines) == 1 and "ok=true" in lines[0]


def test_a_refusal_text_is_a_failure_and_may_be_retried(tools):
    tools["task_add"].text = "Missing title"
    r = row("66666666-aaaa", "task_add", {"title": "x"})
    assert run(r)[0] is False
    tools["task_add"].text = "Task creato: x"
    assert run(r)[0] is True and len(tools["task_add"].calls) == 2     # a refusal never took effect


@pytest.mark.parametrize("exc,shown", [
    (RuntimeError("down"), "errore (RuntimeError)"),
    (ApiError(502, "tasks.down", "backend down"), "errore (ApiError)"),
    (asyncio.TimeoutError(), "errore (TimeoutError)"),
])
def test_handler_error_text_is_the_one_cards_always_showed(tools, monkeypatch, exc, shown):
    async def boom(ctx, args):
        raise exc
    monkeypatch.setattr(REGISTRY["task_add"], "handler", boom)
    ok, title, out = run(row("77777777-aaaa", "task_add", {"title": "x"}))
    assert ok is False and title.startswith("Non riuscito") and out == shown


def test_the_card_keeps_its_30s_cap_not_the_model_default(tools, monkeypatch):
    seen = {}
    real = asyncio.wait_for

    async def spy(aw, timeout):
        seen["t"] = timeout
        return await real(aw, timeout)
    monkeypatch.setattr("assist.orchestrator.asyncio.wait_for", spy)
    run(row("88888888-aaaa", "task_add", {"title": "x"}))
    assert seen["t"] == card_actions.EXEC_TIMEOUT_S == 30.0


ADD_PROG = """root = Card([h, btns])
h = CardHeader("Spesa", "da fare")
btns = Buttons([b1])
b1 = Button("Aggiungi task", @ToAssistant("Aggiungi task", {tool: "task_add", args: {title: "Comprare il latte"}}))"""


def test_double_tap_and_double_decide_of_task_add_run_once(client, fake, env, monkeypatch):  # noqa: F811
    add = Count("Task creato: Comprare il latte.")
    monkeypatch.setattr(REGISTRY["task_add"], "handler", add)
    ref = card(client, fake, ADD_PROG)
    assert tap(client, ref, "a1").json()["status"] == "created"
    assert tap(client, ref, "a1").json()["status"] == "duplicate"        # re-sent while waiting
    req = [x for x in env["notify"].sent if x["category"] == "approval"][-1]["payload"]["approval"]
    body = {"decision": "approve", "nonce": req["nonce"]}
    assert client.post(f"/v1/app/approvals/{req['id']}", headers=A, json=body).status_code == 200
    assert client.post(f"/v1/app/approvals/{req['id']}", headers=A, json=body).status_code == 409
    assert wait_executed(req["id"])["status"] == "executed"
    assert tap(client, ref, "a1").status_code == 409                      # replay of an executed card
    assert add.calls == [{"title": "Comprare il latte"}]
    # a re-run of the SAME approval row by the executor (crash + retry) is answered by the dispatcher
    assert asyncio.run(card_actions.execute_approved(approvals.get(req["id"])))[0] is True
    assert len(add.calls) == 1


def _direct_handler_calls():
    found = []
    for p in sorted(ASSIST.rglob("*.py")):
        rel = p.relative_to(ASSIST).as_posix()
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "handler"):
                found.append((rel, node.lineno))
    return found


def test_no_code_calls_a_tool_handler_directly():
    """Structural guard: a handler is called by the dispatcher only. A new card action (or any
    new path) that does `REGISTRY[tool].handler(...)` skips idempotency, the log and undo hooks."""
    bad = [(f, n) for f, n in _direct_handler_calls() if f not in HANDLER_CALLERS]
    assert not bad, f"call orchestrator._exec_tool instead of .handler(): {bad}"
    assert any(f == "orchestration/tooling.py" for f, _ in _direct_handler_calls())     # the guard still sees the dispatcher
