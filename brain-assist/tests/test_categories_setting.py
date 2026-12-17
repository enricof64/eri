# SPDX-License-Identifier: MPL-2.0
"""ERI_CATEGORIES in brain-assist: the extraction prompt, the fallback bucket, the remember tool and the CLI window."""
import json

from assist import memory_end as me


def _facts(cat):
    raw = json.dumps({"summary": "s", "facts": [{"text": "Alice prefers tea", "category": cat, "evidence": "I prefer tea"}]})
    return me.parse(raw)["facts"][0]["category"]


def test_default_buckets_and_fallback(monkeypatch):
    monkeypatch.delenv("ERI_CATEGORIES", raising=False)
    assert me.valid_categories() == {"personal", "work", "health", "finance", "travel"}
    assert _facts("travel") == "travel"
    assert _facts("homelab") == "personal"          # not in the default list: the fallback, never a made-up bucket


def test_configured_list_is_what_the_extractor_accepts(monkeypatch):
    monkeypatch.setenv("ERI_CATEGORIES", "personal,homelab,coding")
    assert _facts("homelab") == "homelab" and _facts("travel") == "personal"


def test_prompt_names_the_configured_buckets(monkeypatch):
    monkeypatch.setenv("ERI_CATEGORIES", "alpha,beta")
    text = me.with_categories(me.PROMPT)
    assert '"category": "<alpha|beta>"' in text and "homelab" not in text and "<<categories>>" not in text
    monkeypatch.delenv("ERI_CATEGORIES")
    assert '"category": "<personal|work|health|finance|travel>"' in me.with_categories(me.PROMPT)


def test_remember_tool_enum_and_cli_pattern_follow_the_default():
    from assist import tools
    from assist.tools import brain_tools  # noqa: F401  (registers the tools)
    enum = tools.REGISTRY["remember"].parameters["properties"]["category"]["enum"]
    assert "homelab" not in enum and "personal" in enum
    from assist.code import cli_brain
    assert cli_brain.RememberIn(fact="a fact").category is None
