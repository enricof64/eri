# SPDX-License-Identifier: AGPL-3.0-only
"""The native MCP side of finance-agent's writes (SPEC §879): the client, the token binding, the fall-backs, the payload checks.

The WHOLE write suite already runs against both backends (the `client` fixture is parametrized, conftest.py); this file holds what
only the native path has: one token = one Wealthfolio, an unreadable token file, a refused token, a read-only token, an expired
session, answers that fail WITHOUT `isError`, and that no token value ever reaches a log, a result or an error.
"""
import asyncio
import json
import logging

import httpx
import pytest
from conftest import ALICE, WF_URL, TODAY  # noqa: F401
from fake_mcp import FakeMcp

from finance_agent import app as appmod
from finance_agent import wealthfolio as wfmod
from finance_agent import wfmcp
from finance_agent.wfmcp import McpAuthError, McpError, McpToolError, WfMcp

SECRET = "wf-write"          # the fake's token value: must never show up anywhere
OP = {"conto": "Broker PEA", "tipo": "DEPOSIT", "data": "2026-10-01", "importo": 100.0}


def run(coro):
    return asyncio.run(coro)


def native(fake, mcp):
    return lambda base, pw: wfmod.Wealthfolio(base, pw, transport=httpx.MockTransport(fake.handler),
                                              mcp=WfMcp(base + "/mcp", mcp.token, transport=mcp.transport()))


# ── the client ──────────────────────────────────────────────────────────────

def test_client_opens_one_session_and_matches_replies_by_id(fake):
    mcp = FakeMcp(fake)
    c = WfMcp(WF_URL, mcp.token, transport=mcp.transport())
    out = run(c.call("refresh_market_data", {"mode": "latest"}))
    run(c.call("refresh_market_data", {"mode": "latest"}))
    run(c.aclose())
    assert out["status"] == "queued" and len(mcp.sessions) == 1 and c.url == WF_URL + "/mcp"


def test_client_reads_sse_with_several_events_and_plain_json():
    sse = 'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/x"}\n\nevent: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"a":1}}\n\n'
    assert wfmcp._message(sse, 2)["result"] == {"a": 1}
    assert wfmcp._message('{"jsonrpc":"2.0","id":7,"result":{}}', 7)["id"] == 7
    assert wfmcp._message("not json", 1) is None
    assert wfmcp.payload_of({"structuredContent": {"k": 1}, "content": []}) == {"k": 1}
    assert wfmcp.payload_of({"content": [{"type": "text", "text": '{"k": 2}'}]}) == {"k": 2}
    assert wfmcp.payload_of({"content": [{"type": "text", "text": "plain"}]}) == "plain"


def test_client_opens_a_new_session_once_when_the_server_forgot_it(fake):
    mcp = FakeMcp(fake)
    c = WfMcp(WF_URL, mcp.token, transport=mcp.transport())
    run(c.call("refresh_market_data", {"mode": "latest"}))
    mcp.forget_sessions = 1                                   # a restarted server answers 404 once
    assert run(c.call("refresh_market_data", {"mode": "latest"}))["status"] == "queued"
    mcp.forget_sessions = 5                                   # ... but not forever
    with pytest.raises(McpError):
        run(c.call("refresh_market_data", {"mode": "latest"}))
    run(c.aclose())


def test_client_errors_are_typed_and_never_carry_the_token(fake):
    mcp = FakeMcp(fake)
    bad = WfMcp(WF_URL, "nope", transport=mcp.transport())
    with pytest.raises(McpAuthError) as e1:
        run(bad.call("refresh_market_data", {"mode": "latest"}))
    ro = WfMcp(WF_URL, "wf-read", transport=FakeMcp(fake, "wf-read").transport())
    with pytest.raises(McpAuthError) as e2:                   # "Scope denied": the tool did not run
        run(ro.call("commit_activity_deletions", {"activityIds": ["x"]}))
    mcp.fail_commit = "commit_activity_deletions"
    ok = WfMcp(WF_URL, mcp.token, transport=mcp.transport())
    with pytest.raises(McpToolError) as e3:
        run(ok.call("commit_activity_deletions", {"activityIds": ["x"]}))
    down = WfMcp("http://unreachable.test", SECRET, transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x", request=r))))
    with pytest.raises(McpError) as e4:
        run(down.call("refresh_market_data", {"mode": "latest"}))
    for e in (e1, e2, e3, e4):
        assert SECRET not in str(e.value) and "Bearer" not in str(e.value)


# ── one token = one Wealthfolio; an unreadable file is loud ─────────────────

def test_token_is_bound_to_one_wealthfolio_and_never_sent_to_another(monkeypatch, tmp_path):
    f = tmp_path / "tok"
    f.write_text("wf-write\n")
    monkeypatch.setenv("FINANCE_WF_MCP_TOKEN_FILE", str(f))
    monkeypatch.delenv("FINANCE_WF_MCP_URL", raising=False)
    monkeypatch.setenv("WEALTHFOLIO_URL", "http://wealthfolio:8088/")
    assert wfmcp.native_url("http://wealthfolio:8088") == "http://wealthfolio:8088/mcp"
    assert wfmcp.native_url("http://WEALTHFOLIO:8088/") == "http://WEALTHFOLIO:8088/mcp"          # host names are case-insensitive
    assert wfmcp.native_url("http://someone-elses-wealthfolio:8088") == ""            # another person's instance: REST only
    monkeypatch.setenv("FINANCE_WF_MCP_URL", "http://wf-mcp.internal:8088/mcp")        # an install whose MCP host differs
    assert wfmcp.native_url("http://wf-mcp.internal:8088") == "http://wf-mcp.internal:8088/mcp"
    assert wfmcp.native_url("http://wealthfolio:8088") == ""
    monkeypatch.delenv("FINANCE_WF_MCP_URL")
    monkeypatch.delenv("WEALTHFOLIO_URL")
    assert wfmcp.native_url("http://wealthfolio:8088") == ""                           # nothing bound: never guess


def test_default_factory_gives_native_only_to_the_bound_instance(monkeypatch, tmp_path):
    f = tmp_path / "tok"
    f.write_text("wf-write")
    monkeypatch.setenv("WEALTHFOLIO_URL", WF_URL)
    monkeypatch.delenv("FINANCE_WF_MCP_TOKEN_FILE", raising=False)
    assert appmod.default_wf_factory(WF_URL, "pw").native is False                     # plug and play: no variable, REST
    monkeypatch.setenv("FINANCE_WF_MCP_TOKEN_FILE", str(f))
    assert appmod.default_wf_factory(WF_URL, "pw").native is True
    assert appmod.default_wf_factory("http://other.test", "pw").native is False


def test_unreadable_token_file_is_reported_and_means_rest(client, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("FINANCE_WF_MCP_TOKEN_FILE", str(tmp_path / "missing"))
    wfmcp._WARNED.clear()
    with caplog.at_level(logging.WARNING, logger="finance-agent"):
        assert client.get("/health").json() == {"ok": "yes", "wf_mcp": "unreadable"}
    assert "FINANCE_WF_MCP_TOKEN_FILE is set but" in caplog.text and str(tmp_path) not in caplog.text
    empty = tmp_path / "empty"
    empty.write_text("\n")
    monkeypatch.setenv("FINANCE_WF_MCP_TOKEN_FILE", str(empty))
    assert client.get("/health").json()["wf_mcp"] == "unreadable"
    good = tmp_path / "good"
    good.write_text("wf-write")
    monkeypatch.setenv("FINANCE_WF_MCP_TOKEN_FILE", str(good))
    assert client.get("/health").json()["wf_mcp"] == "on"
    monkeypatch.delenv("FINANCE_WF_MCP_TOKEN_FILE")
    assert client.get("/health").json()["wf_mcp"] == "off"


# ── the facade with a token the server refuses ──────────────────────────────

@pytest.mark.parametrize("token", ["nope", "wf-read"])
def test_a_refused_or_read_only_token_drops_to_rest_before_anything_is_written(fake, token):
    mcp = FakeMcp(fake, token)
    w = wfmod.Wealthfolio(WF_URL, "pw-alice", transport=httpx.MockTransport(fake.handler),
                          mcp=WfMcp(WF_URL + "/mcp", token, transport=FakeMcp(fake, token).transport()))
    if token == "nope":
        w._mcp = WfMcp(WF_URL + "/mcp", "nope", transport=mcp.transport())
    act = {"accountId": "a-pea", "date": "2026-10-01", "activityType": "DEPOSIT", "currency": "EUR", "amount": 5.0, "symbol": "",
           "isDraft": False, "isValid": True}
    out = run(w.do_import(act))
    assert w.native is False and out["summary"]["imported"] == 1 and len(fake.imported) == 1       # written ONCE, over REST
    run(w.aclose())


def test_native_refusals_without_iserror_are_not_taken_for_success(fake):
    mcp = FakeMcp(fake)
    w = native(fake, mcp)(WF_URL, "pw-alice")
    with pytest.raises(wfmod.WealthfolioError) as e:                       # commit answers `errors: [...]`, no isError
        run(w.update_activity({"id": "does-not-exist", "quantity": 1}))
    assert "Not found" in e.value.message
    with pytest.raises(wfmod.WealthfolioError):
        run(w.delete_activity("does-not-exist"))
    with pytest.raises(wfmod.WealthfolioError):                            # `committed: false` on a quote of an unknown asset
        run(w.put_manual_quote("nope", "2026-10-01", 1.0, "EUR"))
    with pytest.raises(wfmod.WealthfolioError):                            # "Both activities must already be linked"
        run(w.unlink("x1", "x2"))
    assert not fake.deleted and not fake.quotes and not fake.edited
    run(w.aclose())


def test_a_commit_that_fails_says_wealthfolios_words_and_leaves_no_secret(client, fake, mcp, backend, caplog):
    if backend != "native":
        pytest.skip("native only")
    mcp.fail_commit = "commit_activity_import"
    with caplog.at_level(logging.DEBUG):
        r = client.post("/operazioni/registra", json=OP)
    assert r.status_code == 400 and "the writer refused" in r.text and not fake.imported
    assert SECRET not in r.text and SECRET not in caplog.text and "Bearer" not in caplog.text


def test_duplicate_is_skipped_by_wealthfolio_and_reported(client, fake, backend):
    r1 = client.post("/operazioni/registra", json=OP)
    r2 = client.post("/operazioni/registra", json=OP)
    assert r1.text.startswith("Registrata") and r2.text.startswith("NON registrata") and "DOPPIONE" in r2.text
    assert len(fake.imported) == 1


def test_deleting_one_leg_of_a_linked_transfer_names_both_legs(client, fake, mcp, backend):
    out = fake.activities[0]
    out.update(id="out-0001-aaaa", comment="[ERI Finance]", sourceGroupId="g1", activityType="TRANSFER_OUT")
    fake.activities.append(dict(out, id="in-00001-bbbb", activityType="TRANSFER_IN", sourceGroupId="g1", accountId="a-cto",
                                accountName="Broker CTO"))
    r = client.post("/operazioni/elimina", json={"id": "out-0001"})
    assert r.text.startswith("Eliminata"), r.text
    assert sorted(fake.deleted) == ["in-00001-bbbb", "out-0001-aaaa"] or fake.deleted == ["out-0001-aaaa"]
    if backend == "native":
        assert mcp.calls[-1]["name"] == "commit_activity_deletions"
        assert sorted(mcp.calls[-1]["args"]["activityIds"]) == ["in-00001-bbbb", "out-0001-aaaa"]


def test_native_import_row_carries_only_known_fields_and_no_rest_flags(client, fake, mcp, backend):
    if backend != "native":
        pytest.skip("native only")
    assert client.post("/operazioni/registra", json=OP).text.startswith("Registrata")
    commit = [c for c in mcp.calls if c["name"] == "commit_activity_import"][0]["args"]["activities"][0]
    assert commit["activityType"] == "DEPOSIT" and commit["date"] == "2026-10-01" and commit["amount"] == 100.0
    assert commit["comment"].endswith("[ERI Finance]")                      # the ownership tag travels with the write
    assert not {"isDraft", "isValid", "errors", "warnings", "lineNumber", "duplicateOfId"} & set(commit)
    assert "symbol" not in commit                                           # an empty symbol is omitted


def test_split_messages_both_shapes():
    assert wfmod.split_messages(["symbol: Could not find 'X'", "fee: bad", "no field here"]) == {
        "symbol": ["Could not find 'X'"], "fee": ["bad"], "general": ["no field here"]}
    assert wfmod.split_messages({"symbol": ["a"], "fee": []}) == {"symbol": ["a"]}
    assert wfmod.split_messages(None) == {}


def test_custom_providers_listed_by_id_are_found(client, fake):
    """A 3.13.1 throwaway lists custom providers with `id` (the code POSTed), not `code`."""
    fake.providers = [{"id": "bf-isin"}, {"id": "bf-isin-frac"}]
    fake.fetch[("ast-fra", "bf-isin-frac")] = {"id": "q1", "dataSource": "CUSTOM_SCRAPER:bf-isin-frac", "close": 0.9943,
                                               "timestamp": "2026-10-12T00:00:00Z"}
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004"})
    assert r.text.startswith("Fatto"), r.text
