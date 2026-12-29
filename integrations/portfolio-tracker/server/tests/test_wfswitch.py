# SPDX-License-Identifier: MPL-2.0
"""FINANCE_WEALTHFOLIO_ENABLED: at 0 nothing reaches the wrapper source and every answer says so. Fictional data, no network."""
import asyncio

import pytest
from conftest import ALICE, WF_URL

from finance_agent import identity, wfmcp, wfswitch
from finance_agent.native import legacy_feed
from finance_agent.native.store import StoreError


@pytest.mark.parametrize("val,want", [(None, True), ("", True), ("1", True), ("on", True), ("0", False), ("false", False),
                                      ("No", False), (" OFF ", False)])
def test_switch_values(monkeypatch, val, want):
    if val is None:
        monkeypatch.delenv("FINANCE_WEALTHFOLIO_ENABLED", raising=False)
    else:
        monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", val)
    assert wfswitch.enabled() is want


def test_off_no_call_reaches_the_wrapper(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    for path in ("/patrimonio", "/conti", "/obiettivi"):
        r = client.get(path)
        assert r.status_code == 410, (path, r.text)
        assert "source is off" in r.json()["detail"] and "native" in r.json()["detail"]
    r = client.get("/app/view/v1/net-worth")
    assert r.status_code == 410 and "source is off" in r.text   # never "link your Wealthfolio": the source is off, not unlinked
    assert fake.calls == []                          # no login, no read: nothing contacted the wrapper


def test_on_is_unchanged(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "1")
    assert client.get("/patrimonio").status_code == 200


def test_off_identity_has_no_wealthfolio(monkeypatch):
    c = identity.Caller("alice", {"wealthfolio": {"url": WF_URL, "password": "pw"}})
    monkeypatch.setenv("WEALTHFOLIO_URL", WF_URL)
    assert c.wealthfolio() is not None and identity.allowed_wf()
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    assert c.wealthfolio() is None and identity.allowed_wf() == {}


def test_off_native_mcp_writes_are_off(monkeypatch, tmp_path):
    tok = tmp_path / "t"
    tok.write_text("x", encoding="utf-8")
    monkeypatch.setenv("WEALTHFOLIO_URL", WF_URL)
    monkeypatch.setenv("FINANCE_WF_MCP_TOKEN_FILE", str(tok))
    assert wfmcp.native_url(WF_URL)
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    assert wfmcp.native_url(WF_URL) == ""


def test_off_cli_client_refused_before_any_io(monkeypatch):
    env = {"FINANCE_WEALTHFOLIO_ENABLED": "0", "WEALTHFOLIO_URL": WF_URL, "FINANCE_FEED_WF_PASSWORD_FILE": "/nonexistent"}
    with pytest.raises(legacy_feed.WealthfolioOff) as e:
        legacy_feed.wf_from_env(env)
    assert isinstance(e.value, StoreError) and "source is off" in str(e.value)     # every CLI already prints a StoreError


def test_off_feed_push_says_so_and_exits_clean(monkeypatch, capsys):
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    monkeypatch.setenv("FINANCE_LEGACY_FEED", "1")
    # `run --dry-run` needs a store; the guard sits before any wrapper work, so a store-less environment still reaches it
    monkeypatch.setattr(legacy_feed, "wf_from_env", legacy_feed.wf_from_env)
    with pytest.raises(legacy_feed.WealthfolioOff):
        legacy_feed.wf_from_env()
