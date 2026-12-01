# SPDX-License-Identifier: AGPL-3.0-only
"""Log degli strumenti (logger brain_assist.tools): una riga per chiamata con
fonte e numero di risultati; mai segreti, immagini o corpi di messaggi."""
import asyncio
import json
import logging

import httpx
import pytest

from assist import orchestrator, toollog
from assist.tools import home
from assist.auth import Principal
from assist.tools import ToolContext
from conftest import bearer

P = Principal("erin", ("erin", "family"), "t", "erin+family")
SMS = {"name": "send_sms", "description": "sms",
       "parameters": {"type": "object", "properties": {"to": {"type": "string"},
                                                       "text": {"type": "string"}}},
       "risk": "high"}


@pytest.fixture(autouse=True)
def _no_ha_cache():
    # la cache degli stati di HA (2 s) non deve passare da un test all'altro
    home._STATES["exp"] = 0.0
    yield
    home._STATES["exp"] = 0.0


def _exec(name, args, turn="t1"):
    ctx = ToolContext(principal=P, turn_id=turn)
    call = {"id": "c1", "function": {"name": name, "arguments": json.dumps(args)}}
    return asyncio.run(orchestrator._exec_tool(ctx, call))


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "brain_assist.tools"]


def test_ask_brain_logs_source_and_results(fake, caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    fake.routes["POST mem0/v1/ask"] = lambda req: httpx.Response(200, json={"results": [
        {"layer": "memory", "text": f"fatto {i}"} for i in range(7)]})
    *_, ok, _ms, entry = _exec("ask_brain", {"query": "chi è Cleo"}, turn="abc")
    line = _lines(caplog)[-1]
    assert line.startswith("TOOL turn=abc user=erin tool=ask_brain source=mem0+rag")
    assert 'args="query=chi è Cleo"' in line and "results=7" in line and "ok=true" in line
    assert ok and entry["source"] == "mem0+rag" and entry["results"] == 7
    assert entry["tool"] == "ask_brain" and isinstance(entry["ms"], int)


def test_web_search_logs_searxng_count(fake, caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"title": "a", "url": "https://a.it", "content": "x"},
        {"title": "b", "url": "https://b.it", "content": "y"}]})
    *_, entry = _exec("web_search", {"query": "orari treni"})
    line = _lines(caplog)[-1]
    assert "tool=web_search source=searxng" in line and "results=2" in line
    assert entry["results"] == 2


def test_home_state_logs_domain_and_entities(fake, caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=[
        {"entity_id": "light.sala", "state": "on", "attributes": {"friendly_name": "Sala"}},
        {"entity_id": "light.cucina", "state": "off", "attributes": {"friendly_name": "Cucina"}},
        {"entity_id": "switch.presa", "state": "on", "attributes": {}}])
    *_, entry = _exec("home_state", {"domain": "light"})
    line = _lines(caplog)[-1]
    assert "source=home-assistant:light" in line and "results=2" in line and "ok=true" in line
    # il token di HA non finisce mai nel log
    assert "hatok" not in "\n".join(_lines(caplog))


def test_error_case_logs_ok_false_with_code(fake, caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=[
        {"entity_id": "light.sala", "state": "off", "attributes": {}}])
    fake.routes["POST ha/api/services/light/turn_on"] = lambda req: httpx.Response(500)
    *_, ok, _ms, entry = _exec("home_control", {"entity_id": "light.sala", "action": "turn_on"})
    line = _lines(caplog)[-1]
    assert "ok=false err=http_500" in line and not entry["ok"] and entry["err"] == "http_500"
    # eccezione vera: searxng giu'
    fake.routes["GET searx/search"] = lambda req: httpx.Response(502)
    *_, entry = _exec("web_search", {"query": "x"})
    assert "ok=false err=HTTPStatusError" in _lines(caplog)[-1] and entry["results"] is None
    *_, entry = _exec("non_esiste", {})
    assert "err=tool.unknown" in _lines(caplog)[-1]


def test_device_tool_logged_on_result_and_in_timings(client, fake, caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    body = "ci vediamo alle otto da Mario, porta la torta"
    fake.llm_reply("", [("send_sms", {"to": "Cleo", "text": body})])
    d = client.post("/v1/assist", json={"text": "scrivi a Cleo", "device_tools": [SMS]},
                    headers=h).json()
    fake.llm_reply("Inviato.")
    d2 = client.post("/v1/assist/action_result", headers=h, json={
        "session_id": d["session_id"], "id": d["device_actions"][0]["id"], "ok": True,
        "result": {"sent": True}}).json()
    line = [x for x in _lines(caplog) if "tool=send_sms" in x][-1]
    assert "source=device:send_sms" in line and 'args="to=Cleo len=45"' in line
    assert "torta" not in "\n".join(_lines(caplog))
    t = [x for x in d2["timings"]["tools"] if x["tool"] == "send_sms"][0]
    assert t["source"] == "device:send_sms" and t["ok"] is True and t["device"] is True


def test_device_tool_error_logged(client, fake, caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    fake.llm_reply("", [("send_sms", {"to": "Cleo", "text": "ciao"})])
    d = client.post("/v1/assist", json={"text": "scrivi a Cleo", "device_tools": [SMS]},
                    headers=h).json()
    fake.llm_reply("Non ci sono riuscito.")
    client.post("/v1/assist/action_result", headers=h, json={
        "session_id": d["session_id"], "id": d["device_actions"][0]["id"], "ok": False,
        "error": "permission denied"})
    line = [x for x in _lines(caplog) if "tool=send_sms" in x][-1]
    assert "ok=false err=permission_denied" in line and "results=null" in line


def test_args_never_leak_secrets_or_images():
    s = toollog.summarize_args("x", {
        "query": "meteo", "api_key": "SEGRETO", "token": "tok123", "image": "data:image/png;base64,AAAA",
        "url": "https://ex.com/p?access_token=zzz", "text": "corpo privato del messaggio",
        "blob": "A" * 500})
    for bad in ("SEGRETO", "tok123", "base64", "access_token", "corpo privato", "AAAA"):
        assert bad not in s, bad
    assert "query=meteo" in s and "url=https://ex.com/p" in s
    assert len(toollog.summarize_args("x", {"query": "q" * 500})) <= toollog.ARGS_MAX


def test_count_results_device_shapes():
    assert toollog.count_results([1, 2, 3]) == 3
    assert toollog.count_results({"contacts": [{}, {}]}) == 2
    assert toollog.count_results({"count": 5}) == 5
    assert toollog.count_results({"started": True}) is None
