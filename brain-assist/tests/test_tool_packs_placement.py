# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §180.15: TOOL_PACKS_PLACEMENT — the pinned pack block at the head of the
user message (default, §180.5) or at its tail (experiment). Head is byte for
byte the behaviour before the switch; tail keeps history, replay and
condensation working with the block last.

Fictional people only (alice, bob); every place is invented."""
import json

import pytest

from test_tool_packs_p1 import _ask, _flag, _user

from assist import config, orchestrator
from assist.eval import __main__ as eval_cli
from assist.history import service as hsvc
from assist.tools import REGISTRY, packs


@pytest.fixture
def people(fake):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    yield fake
    config.reset()


@pytest.fixture
def nearby(monkeypatch):
    """nearby_places without OpenStreetMap: records its arguments."""
    seen = []

    async def handler(ctx, args):
        seen.append(dict(args))
        return "1. Bancomat Centrale — 120 m"
    monkeypatch.setattr(REGISTRY["nearby_places"], "handler", handler)
    return seen


def _place(monkeypatch, where):
    if where is None:
        monkeypatch.delenv("TOOL_PACKS_PLACEMENT", raising=False)
    else:
        monkeypatch.setenv("TOOL_PACKS_PLACEMENT", where)
    config.reset()


@pytest.fixture
def frozen(monkeypatch):
    """The context block (clock) fixed, so two runs send the same bytes."""
    monkeypatch.setattr(orchestrator.prompt, "context_block", lambda ctx: "[Context: fixed]")


def _two_turns(people, client):
    people.llm_reply("Ce n'è una a 120 m.")
    res = _ask(client, "Un bancomat qui vicino?")
    people.llm_reply("Sì.")
    _ask(client, "E un benzinaio?", session_id=res["session_id"])
    return [json.dumps({k: b[k] for k in ("messages", "tools")}, sort_keys=True)
            for b in people.llm_requests[-2:]]


def test_head_is_byte_identical_to_the_unset_switch(people, client, monkeypatch, nearby, frozen):
    _flag(monkeypatch)
    _place(monkeypatch, None)
    unset = _two_turns(people, client)
    orchestrator.SESSIONS.clear()
    _place(monkeypatch, "head")
    assert _two_turns(people, client) == unset
    orchestrator.SESSIONS.clear()
    _place(monkeypatch, "sideways")                     # anything else = head
    assert _two_turns(people, client) == unset
    assert json.loads(unset[0])["messages"][-1]["content"].startswith(packs.HEAD + "places.")


def test_tail_puts_the_block_last_and_the_history_keeps_it_there(people, client, monkeypatch, nearby):
    _flag(monkeypatch)
    _place(monkeypatch, "tail")
    q = "Un bancomat qui vicino?"
    people.llm_reply("", tool_calls=[("use_tool", {"name": "nearby_places", "args": {"category": "atm"}})])
    people.llm_reply("Ce n'è uno a 120 m.")
    res = _ask(client, q)
    first = people.llm_requests[-2]
    u = _user(first)
    assert not u.startswith(packs.HEAD) and u.count(packs.HEAD) == 1
    i = u.index("\n" + packs.HEAD)
    assert u[:i].rstrip().endswith(q) and u.endswith("]") and '"name": "nearby_places"' in u[i:]
    assert nearby == [{"category": "atm"}]
    assert res["timings"]["packs"] == {"places": "router"} and res["timings"]["pack_placement"] == "tail"
    stored = hsvc.store().all_messages(res["conversation_id"])
    assert next(m for m in stored if m["role"] == "user")["content"] == q     # no block stored
    people.llm_reply("Sì.")
    res2 = _ask(client, "E un benzinaio?", session_id=res["session_id"])
    t2 = people.llm_requests[-1]
    hist_user = t2["messages"][1]["content"]
    assert hist_user == q + "\n" + u[i + 1:]            # the turn's words, then the same block
    assert packs.HEAD not in _user(t2) and res2["timings"]["packs"] == {"places": "history"}
    assert first["tools"] == t2["tools"] and first["messages"][0] == t2["messages"][0]


def test_tail_rebuilt_context_and_condensation_pin_again_at_the_tail(people, client, monkeypatch, nearby):
    _flag(monkeypatch)
    _place(monkeypatch, "tail")
    people.llm_reply("Ce n'è una a 120 m.")
    res = _ask(client, "Un bancomat qui vicino?")
    orchestrator.SESSIONS.clear()                       # a restart: the context comes from the store
    people.llm_reply("Va bene.")
    res2 = _ask(client, "Grazie, e domani?", conversation_id=res["conversation_id"])
    u = _user(people.llm_requests[-1])
    assert u.endswith("]") and "Grazie, e domani?\n" + packs.HEAD + "places." in u
    assert res2["timings"]["packs"] == {"places": "replay"}

    async def fit(sess, *a, **kw):
        sess.history = []                   # the turn with the block went into the summary
        return {"condensed": True, "reason": "test"}
    monkeypatch.setattr(orchestrator.budget, "fit", fit)
    people.llm_reply("Prego.")
    res3 = _ask(client, "Grazie", session_id=res2["session_id"])
    u = _user(people.llm_requests[-1])
    assert u.count(packs.HEAD) == 1 and "Grazie\n" + packs.HEAD + "places." in u and u.endswith("]")
    assert res3["timings"]["packs"] == {"places": "replay"}


def test_in_window_sees_a_tail_block_only_when_asked():
    t = packs.text(["places"], {"places": list(packs.PACKS["places"].tools)})
    tail = [{"role": "user", "content": "Un bancomat?\n" + t}]
    assert packs.in_window(tail, tail=True) == {"places"}
    assert packs.in_window(tail) == set()                               # head mode: unchanged
    assert packs.in_window([{"role": "user", "content": t}], tail=True) == {"places"}   # head still seen
    assert packs.in_window([{"role": "user", "content": "x\n" + t + " dopo"}], tail=True) == set()
    assert packs.in_window([{"role": "tool", "content": "x\n" + t}], tail=True) == set()
    assert packs.place("b", "", "tail") == "b" and packs.place("", "k", "tail") == "k"
    assert packs.place("b", "k") == "k\nb" and packs.place("b", "k", "tail") == "b\nk"


def test_eval_flag_sets_the_placement_for_its_process(monkeypatch):
    monkeypatch.setenv("TOOL_PACKS_PLACEMENT", "head")     # restored (unset) at teardown
    config.reset()
    assert config.settings().tool_packs_placement == "head"
    eval_cli.set_packs_placement("tail")
    assert config.settings().tool_packs_placement == "tail"
    monkeypatch.undo()
    config.reset()
