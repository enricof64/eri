# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §427: the hand-off tools exist in eri-coding-mcp only where AGENT_HANDOFF_RECORD is on."""
import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "shared"))

TOOLS = ("hand_off_ticket", "get_assignment", "report_assignment")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "eri-coding-mcp/server.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("AGENT_HANDOFF_RECORD", raising=False)
    mod = _load("coding_mcp_handoff_off")
    assert not [t for t in TOOLS if hasattr(mod, t)]


@pytest.mark.parametrize("val", ["1", "true"])
def test_on_offers_the_tools(monkeypatch, val):
    monkeypatch.setenv("AGENT_HANDOFF_RECORD", val)
    mod = _load("coding_mcp_handoff_on_" + val)
    assert all(hasattr(mod, t) for t in TOOLS)
    # the text tells the model the ticket is not closed by a hand-off
    assert "only a person closes it" in mod.hand_off_ticket.__doc__
