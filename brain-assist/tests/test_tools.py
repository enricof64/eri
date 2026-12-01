# SPDX-License-Identifier: AGPL-3.0-only
import asyncio

import httpx

from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")


def run(name, args):
    return asyncio.run(REGISTRY[name].handler(ToolContext(principal=P), args))


def test_read_url_blocks_private_addresses(fake):
    for url in ("http://127.0.0.1:8050/v1/memories/", "http://192.168.0.10:8123/api/states",
                "http://localhost/", "file:///etc/passwd"):
        out = run("read_url", {"url": url})
        assert out.startswith("Unable"), url
    assert not fake.calls


def test_home_control_refuses_locks_and_alarms(fake):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=[
        {"entity_id": "lock.porta", "state": "locked", "attributes": {}},
        {"entity_id": "switch.allarme_casa", "state": "on", "attributes": {"friendly_name": "Allarme"}},
        {"entity_id": "light.cucina", "state": "off", "attributes": {"friendly_name": "Cucina"}}])
    fake.routes["POST ha/api/services/light/turn_on"] = lambda req: httpx.Response(
        200, json=[{"entity_id": "light.cucina", "state": "on", "attributes": {"friendly_name": "Cucina"}}])
    assert "not allowed" in run("home_control", {"entity_id": "lock.porta", "action": "unlock"})
    assert "outside allowed scope" in run("home_control", {"entity_id": "switch.allarme_casa",
                                                         "action": "turn_off"})
    assert "Done" in run("home_control", {"entity_id": "light.cucina", "action": "turn_on"})
    posted = [c.url.path for c in fake.calls if c.method == "POST"]
    assert posted == ["/api/services/light/turn_on"]


def test_home_state_hides_security_entities(fake):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=[
        {"entity_id": "alarm_control_panel.casa", "state": "disarmed", "attributes": {}},
        {"entity_id": "light.sala", "state": "on", "attributes": {"friendly_name": "Sala"}}])
    out = run("home_state", {"only_on": True})
    assert "Sala" in out and "alarm" not in out


def test_ask_brain_falls_back_to_fast_lane_on_budget(fake, monkeypatch):
    monkeypatch.setenv("ASK_BUDGET_S", "0.05")
    monkeypatch.setenv("ASK_TOOL_BUDGET_S", "0.05")
    from assist import config
    config.reset()

    async def slow_ask(req):   # asincrona: non deve bloccare l'event loop
        await asyncio.sleep(0.3)
        return httpx.Response(200, json={"results": [{"layer": "memory", "text": "lento"}]})
    fake.routes["POST mem0/v1/ask"] = slow_ask
    fake.routes["POST mem0/v1/memories/search/"] = lambda req: httpx.Response(
        200, json={"results": [{"memory": "Cleo è la compagna", "score": 0.6}]})
    out = run("ask_brain", {"query": "chi è cleo"})
    assert "Cleo è la compagna" in out and "fast search" in out


def test_ask_brain_tool_waits_longer_than_the_prefetch(monkeypatch):
    # SPEC §163: /v1/ask with documents takes 3-6 s; at 2.5 s the tool always
    # answered from memories only. The tool waits ASK_TOOL_BUDGET_S, capped
    # below the tool timeout so the fast lane still answers in time.
    from assist import config
    from assist.tools.brain_tools import tool_budget_s
    config.reset()
    assert tool_budget_s() == 7.0
    monkeypatch.setenv("TOOL_TIMEOUT_S", "5")
    config.reset()
    assert tool_budget_s() == 4.0
    monkeypatch.setenv("ASK_TOOL_BUDGET_S", "1")
    config.reset()
    assert tool_budget_s() == 2.5          # never below ASK_BUDGET_S
    config.reset()
