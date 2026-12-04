# SPDX-License-Identifier: AGPL-3.0-only
"""Audit E-1: `assist.eval dump-prompt` writes the real system prompt and tools of a surface, with nothing personal."""
import json

import pytest

from assist.eval import __main__ as cli


@pytest.mark.parametrize("surface", ["chat", "pill"])
def test_dump_writes_the_real_prompt_and_the_tools(fake, tmp_path, surface, capsys):
    assert cli.main(["dump-prompt", "--out", str(tmp_path / surface), "--surface", surface]) == 0
    d = tmp_path / surface
    system = (d / "system.txt").read_text(encoding="utf-8")
    tools = json.loads((d / "tools.json").read_text(encoding="utf-8"))
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert "How you work:" in system and "remember" in system        # the RULES block of production, not a toy prompt
    names = [t["function"]["name"] for t in tools]
    assert "ask_brain" in names and "remember" in names and len(names) >= 10
    assert all(t["type"] == "function" and t["function"]["parameters"] for t in tools)
    assert meta["tools"] == len(names) and meta["approx_tokens"] > 2000
    assert len(meta["system_sha256"]) == 16


def test_dump_is_stable_between_two_runs(fake, tmp_path):
    cli.main(["dump-prompt", "--out", str(tmp_path / "a")])
    cli.main(["dump-prompt", "--out", str(tmp_path / "b")])
    assert (tmp_path / "a" / "system.txt").read_text() == (tmp_path / "b" / "system.txt").read_text()
    assert (tmp_path / "a" / "meta.json").read_text() == (tmp_path / "b" / "meta.json").read_text()


def test_length_expectations_catch_a_cut_answer():
    from assist.eval import cases
    case = {"expect": {"min_chars": 40, "ends_with_sentence": True}}
    whole = {"text": "This is a whole letter, and it ends where it should."}
    cut = {"text": "This is a letter that stops in the middle of a sen"}
    short = {"text": "Done."}
    assert cases.score(case, whole)["ok"]
    assert not cases.score(case, cut)["ok"]
    assert not cases.score(case, short)["ok"]
