# SPDX-License-Identifier: AGPL-3.0-only
"""ERI lists only what is connected (#377): the tools offered and the abilities
line follow the install's configuration and the person's own connectors, and
stay the same for every turn of the same profile."""
import asyncio

import pytest

from assist import config, prompt, tools
from assist.auth import Principal
from assist.mcp_client import userconn

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")
BOB = Principal(user_id="bob", scopes=("bob",), token_name="t", declared_scope="bob",
                display_name="Bob")
GATED = ["web_search", "deep_research", "research_status", "home_state", "home_control",
         "camera_look"]


def _env(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config.reset()


@pytest.fixture
def minimal(fake, monkeypatch):
    """No Home Assistant, no SearXNG, no Firecrawl, no per-user connectors."""
    _env(monkeypatch, SEARXNG_URL="", FIRECRAWL_URL="", HA_URL="", HA_TOKEN="")

    async def down(connector):
        raise userconn.Unavailable("test")
    monkeypatch.setattr(userconn, "connections", down)
    yield fake
    config.reset()


def _canonical():
    return [n for n in tools.CANONICAL if n in tools.REGISTRY]


def _line(text):
    return next(ln for ln in text.splitlines() if ln.startswith("What you can do here"))


def test_minimal_install_offers_no_gated_tools(minimal):
    names = asyncio.run(tools.enabled(_canonical(), ALICE))
    for n in GATED:
        assert n not in names
    for n in ("ask_brain", "task_add", "read_url"):
        assert n in names


def test_minimal_install_prompt_names_only_what_is_connected(minimal):
    text = asyncio.run(prompt.system_prompt(ALICE))
    line = _line(text).split(" Not connected")[0]     # the «what you can do» part only
    assert "web search" not in line
    assert "smart home" not in line
    assert ("Not connected on this install: home, cameras, web search" in text)
    assert asyncio.run(prompt.system_prompt(ALICE)) == text


def test_full_install_keeps_everything(fake, monkeypatch):
    _env(monkeypatch)                      # conftest defaults: HA, SearXNG, Firecrawl set
    names = asyncio.run(tools.enabled(_canonical(), ALICE))
    assert "web_search" in names and "home_state" in names
    text = asyncio.run(prompt.system_prompt(ALICE))
    assert "smart home (lights, climate, devices)" in text
    assert "web search" in text
    assert "Not connected" not in text


def test_home_through_a_per_user_connector_only(fake, monkeypatch):
    _env(monkeypatch, HA_URL="", HA_TOKEN="")

    async def conns(connector):
        return {"alice": {"token": "t", "url": "http://ha"}}
    monkeypatch.setattr(userconn, "connections", conns)
    assert "home_state" in asyncio.run(tools.enabled(["home_state"], ALICE))
    assert "home_state" not in asyncio.run(tools.enabled(["home_state"], BOB))


def test_secretary_has_no_abilities_line(fake):
    text = asyncio.run(prompt.system_prompt(ALICE, "secretary"))
    assert "What you can do here" not in text
