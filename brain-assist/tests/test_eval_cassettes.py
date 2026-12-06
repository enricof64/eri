# SPDX-License-Identifier: AGPL-3.0-only
"""Loop eval on cassettes (SPEC §843.5): the committed cassettes scored with no live model, and the
proof that a change in the loop turns the eval red. Every text here is invented."""
import asyncio
import json
import shutil

import pytest

from assist.auth import Principal
from assist.eval import __main__ as eval_cli
from assist.eval import cassettes
from assist.trace import cassette as cs

P = Principal("erin", ("erin", "family"), "eval", "erin")


def _run(directory=None, only=None):
    return asyncio.run(cassettes.run_dir(P, directory, only))


def test_the_committed_cassettes_all_pass_with_no_model(fake):
    res = _run()
    bad = [(r["id"], [c for c in r["checks"] if not c["ok"]]) for r in res["results"] if not r["ok"]]
    assert res["ok"] and not bad, bad
    assert {r["id"] for r in res["results"]} >= {"read-url-summary", "direct-answer", "tool-error-then-answer",
                                                 "write-is-refused-in-eval"}
    assert res["totals"]["n"] == len(res["results"]) and not fake.llm_requests     # nothing reached a model


def test_each_cassette_checks_something_about_the_loop(fake):
    by = {r["id"]: r for r in _run()["results"]}
    assert by["direct-answer"]["tools"] == [] and by["direct-answer"]["steps"] == 1
    assert by["tool-error-then-answer"]["tools"] == ["read_url"]
    checks = {c["check"] for c in by["write-is-refused-in-eval"]["checks"]}
    assert any("attempted task_add" in c for c in checks) and "loop matches the cassette" in checks


def _copy(tmp_path, name):
    d = tmp_path / "c"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(cassettes.DEFAULT_DIR / f"{name}.jsonl", d / f"{name}.jsonl")
    return d


def _edit(path, fn):
    rows = [json.loads(ln) for ln in path.read_text().splitlines()]
    fn(rows)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_a_loop_that_stops_calling_the_tool_turns_the_eval_red(fake, tmp_path):
    d = _copy(tmp_path, "read-url-summary")
    # the "loop" now answers without calling read_url: drop the tool call from the first model answer
    _edit(d / "read-url-summary.jsonl", lambda rows: rows[1]["res"]["message"].pop("tool_calls"))
    r = _run(d)["results"][0]
    assert not r["ok"]
    assert any(not c["ok"] for c in r["checks"])


def test_a_change_in_the_tool_arguments_is_a_loop_mismatch(fake, tmp_path):
    d = _copy(tmp_path, "read-url-summary")

    def other_page(rows):
        tc = rows[1]["res"]["message"]["tool_calls"][0]["function"]
        tc["arguments"] = json.dumps({"url": "https://example.com/another"})
    _edit(d / "read-url-summary.jsonl", other_page)
    res = _run(d)
    r = res["results"][0]
    assert not res["ok"] and any(c["check"] == "loop matches the cassette" and not c["ok"] for c in r["checks"])


def test_an_unclean_or_unattested_cassette_never_runs(fake, tmp_path):
    d = _copy(tmp_path, "direct-answer")
    _edit(d / "direct-answer.jsonl", lambda rows: rows[0].update(synthetic=False))
    r = _run(d)["results"][0]
    assert not r["ok"] and r["checks"][0]["check"] == "lint"
    d2 = _copy(tmp_path / "x", "direct-answer")
    _edit(d2 / "direct-answer.jsonl", lambda rows: rows[0].update(question="call me on +1 555 0100 123 please"))
    assert not _run(d2)["results"][0]["ok"]


def test_empty_directory_is_not_a_pass(fake, tmp_path):
    assert _run(tmp_path)["ok"] is False


def test_cli_cassettes_exit_codes(fake, tmp_path, capsys):
    assert eval_cli.main(["cassettes", "--case", "direct-answer"]) == 0
    assert "direct-answer" in capsys.readouterr().out
    d = _copy(tmp_path, "direct-answer")
    _edit(d / "direct-answer.jsonl", lambda rows: rows[0].update(synthetic=False))
    assert eval_cli.main(["cassettes", "--dir", str(d)]) == 1


def test_the_player_is_gone_after_the_run(fake):
    from assist import llm
    before = (llm.chat, llm.chat_stream)
    _run(only=["direct-answer"])
    assert (llm.chat, llm.chat_stream) == before
    assert cs.RECORDING.get() is None
