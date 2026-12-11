# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §872: `ticket_report`, any agent opens a ticket for the coding side.

The ticket store and the project lookup are faked; every name and text is invented."""
import asyncio
import time

import pytest

from assist.agents import baseline
from assist.auth import Principal
from assist.tickets import client, report as tr
from assist.tickets.client import TicketError
from assist.tools import CANONICAL, REGISTRY, ToolContext
from assist.tools import code_task

PROJECT = {"id": "p_eri", "slug": "eri", "key": "ERI", "name": "ERI", "space_id": "sp_main",
           "space_name": "", "personal": True}


def pr(user="erin", token="app-erin") -> Principal:
    return Principal(user_id=user, scopes=(user,), token_name=token, declared_scope=user)


def ctx(p=None, agent_id="", agent_name="", channel=None) -> ToolContext:
    return ToolContext(principal=p or pr(), agent_id=agent_id, agent_name=agent_name, channel=channel or {})


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_TICKET_REPORT", "1")
    monkeypatch.setenv("AGENT_TICKETS_STORE", str(tmp_path / "agent_tickets.sqlite"))
    monkeypatch.delenv("AGENT_TICKETS_PER_DAY", raising=False)
    monkeypatch.delenv("AGENT_TICKETS_DEDUPE_DAYS", raising=False)
    monkeypatch.delenv("AGENT_TICKET_PROJECT", raising=False)
    box = {"calls": [], "projects": [PROJECT], "fail": None}

    async def cands(p):
        return list(box["projects"])

    async def call(method, path, **kw):
        box["calls"].append({"method": method, "path": path, **kw})
        if box["fail"]:
            raise box["fail"]
        return {"key": f"ERI-{len(box['calls'])}", "title": kw["json"]["title"]}

    monkeypatch.setattr(code_task, "candidates", cands)
    monkeypatch.setattr(client, "call", call)
    return box


def run(args, c=None):
    return asyncio.run(REGISTRY[tr.NAME].handler(c or ctx(), args))


GOOD = {"title": "Wealthfolio refuses bond ISINs", "description": "registra_operazione failed: "
        "Could not find 'ES0000012J15' in market data. I tried search and quote."}


def test_creates_the_ticket_as_the_person_via_the_agent_and_starts_nothing(world):
    out = run({**GOOD, "severity": "high", "area": "Wealthfolio!"},
              ctx(agent_id="a" * 32, agent_name="ERI Finance", channel={"channel": "whatsapp"}))
    assert "ERI-1 opened" in out and "Nothing was started" in out
    (c,) = world["calls"]
    assert c["method"] == "POST" and c["path"] == "/spaces/sp_main/projects/p_eri/tickets"
    assert c["as_user"] == "erin" and c["via"] == "eri:" + "a" * 32
    body = c["json"]
    assert body["priority"] == "high" and body["type"] == "bug" and "assignee" not in body
    assert {"agent-report", "agent:eri-finance", "channel:whatsapp", "area:wealthfolio"} <= set(body["labels"])
    assert "ERI Finance" in body["body"] and "exact" not in body["title"]
    assert c["headers"]["Idempotency-Key"].startswith("eri-rep-")


def test_plain_eri_uses_via_eri(world):
    run(GOOD)
    assert world["calls"][0]["via"] == "eri" and "agent:eri" in world["calls"][0]["json"]["labels"]


def test_same_title_is_not_opened_twice_and_the_model_is_told_the_key(world):
    run(GOOD)
    out = run({**GOOD, "title": "  wealthfolio REFUSES bond isins "})
    assert "Already reported as ERI-1" in out and len(world["calls"]) == 1


def test_dedupe_window_expires(world, monkeypatch):
    run(GOOD)
    real = time.time
    monkeypatch.setattr(tr.time, "time", lambda: real() + 8 * 86400)
    assert "opened" in run(GOOD) and len(world["calls"]) == 2


def test_per_agent_daily_limit_and_other_agents_have_their_own(world, monkeypatch):
    monkeypatch.setenv("AGENT_TICKETS_PER_DAY", "2")
    a = ctx(agent_id="a" * 32)
    for i in range(2):
        assert "opened" in run({**GOOD, "title": f"problem {i}"}, a)
    out = run({**GOOD, "title": "problem 3"}, a)
    assert out.startswith("Limit reached") and len(world["calls"]) == 2
    assert "opened" in run({**GOOD, "title": "problem 4"}, ctx(agent_id="b" * 32))


def test_limit_zero_turns_the_tool_off(world, monkeypatch):
    monkeypatch.setenv("AGENT_TICKETS_PER_DAY", "0")
    assert run(GOOD) == "Tool not available here." and not world["calls"]


@pytest.mark.parametrize("secret", [
    "token sbmcp_abcdefgh12345678", "key sk-abcdefghijklmnopqrstuvwxyz0123", "ghp_" + "a1" * 15,
    "IBAN FR76 3000 6000 0112 3456 7890 189", "password: hunter2hunter2",
])
def test_a_secret_is_refused_and_nothing_is_sent(world, secret):
    out = run({"title": "tool fails", "description": "error with " + secret})
    assert out.startswith("Refused") and secret not in out and not world["calls"]
    assert run({"title": secret, "description": "x"}).startswith("Refused")


def test_an_isin_is_not_a_secret(world):
    assert "opened" in run({"title": "bond FR0014003513 has no quote", "description": "ISIN EU000A1G0DR4 and a price 99,30"})


def test_personal_data_is_masked(world):
    run({"title": "mail to mario.rossi@example.com fails",
         "description": "call +33 6 12 34 56 78 or write to mario.rossi@example.com"})
    b = world["calls"][0]["json"]
    assert "example.com" not in b["title"] + b["body"] and "[email]" in b["body"] and "[phone]" in b["body"]


def test_bad_input(world):
    assert "required" in run({"title": "", "description": "x"})
    assert "required" in run({"title": "x", "description": " "})
    assert run({**GOOD, "severity": "urgent"}).startswith("severity")
    assert not world["calls"]


def test_no_project_and_store_errors_are_plain_text_and_not_counted(world):
    world["projects"] = []
    assert "No ticket project" in run(GOOD)
    world["projects"] = [PROJECT]
    world["fail"] = TicketError(403, "tickets.forbidden", "no right")
    assert not run(GOOD).startswith("Ticket ")
    world["fail"] = None
    assert "opened" in run(GOOD)            # a refused try did not use up the title or the day


def test_project_comes_from_the_env_name(world, monkeypatch):
    other = {**PROJECT, "id": "p_x", "slug": "second-brain", "key": "SB", "name": "Second Brain"}
    world["projects"] = [PROJECT, other]
    monkeypatch.setenv("AGENT_TICKET_PROJECT", "second brain")
    run(GOOD)
    assert world["calls"][0]["path"].endswith("/projects/p_x/tickets")


def test_never_offered_to_shared_secretary_or_channel_tokens(monkeypatch):
    monkeypatch.setenv("AGENT_TICKET_REPORT", "1")
    t = REGISTRY[tr.NAME]
    assert t.allow(pr()) and not t.allow(pr("family")) and not t.allow(pr("secretary"))
    assert not t.allow(pr(token="channel:whatsapp"))


def test_it_is_a_baseline_tool_with_the_baseline_exclusions():
    assert tr.NAME in baseline.DEFAULT and tr.NAME not in CANONICAL     # offered at the tail by `offer`, not by the canonical list

    class A:
        tools = ["web_search"]
        consult = False
        meta = None
    assert tr.NAME in baseline.resolve(A(), REGISTRY)
    assert tr.NAME not in baseline.resolve(A(), REGISTRY, allowed_tools=["web_search"])      # closed channel profile
    assert tr.NAME not in baseline.resolve(A(), REGISTRY, channel={"role": "guest"})          # non-owner role
    assert tr.NAME not in baseline.resolve(A(), REGISTRY, consult=True)
    A.meta = {"baseline_tools": False}
    assert not baseline.resolve(A(), REGISTRY)


def test_offer_appends_once_for_a_person_and_never_in_a_work_space_or_for_others(monkeypatch):
    monkeypatch.setenv("AGENT_TICKET_REPORT", "1")
    assert tr.offer(["ask_brain"], pr()) == ["ask_brain", tr.NAME]
    assert tr.offer(["ask_brain", tr.NAME], pr()) == ["ask_brain", tr.NAME]
    assert tr.offer(["ask_brain"], pr("family")) == ["ask_brain"]
    ws = Principal(user_id="erin", scopes=("erin",), token_name="app-erin", declared_scope="erin", space=object())
    assert tr.offer(["ask_brain"], ws) == ["ask_brain"]


def test_off_by_default_the_block_does_not_change(monkeypatch):
    monkeypatch.delenv("AGENT_TICKET_REPORT", raising=False)
    assert tr.offer(["ask_brain"], pr()) == ["ask_brain"] and not REGISTRY[tr.NAME].allow(pr())
