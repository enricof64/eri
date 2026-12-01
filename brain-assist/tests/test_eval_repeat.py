# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §737: repetitions with a seed, run identity, GPU-busy flag, --model. Invented data."""
import asyncio
import json

import pytest

from assist.eval import cases, runner


def test_repetitions_priority_and_validation():
    c = {"repeat": 5, "pass_at": 4}
    assert cases.repetitions(c) == (5, 4)
    assert cases.repetitions({}, {"repeat": 3}) == (3, 3)
    assert cases.repetitions(c, {"repeat": 2}, repeat=7) == (7, 4)
    assert cases.repetitions({"repeat": 2, "pass_at": 2}, None, pass_at=9) == (2, 2)   # capped at n
    for bad in ({"repeat": 0}, {"repeat": 99}, {"repeat": 2, "pass_at": 3}, {"pass_at": "x"}, {"repeat": True}):
        with pytest.raises(ValueError):
            cases.validate({"cases": [{"question": "q", **bad}]})
    with pytest.raises(ValueError):
        cases.validate({"repeat": 0, "cases": [{"question": "q"}]})


def test_aggregate_shows_the_first_failure_and_flags_flaky():
    runs = [{"id": "a", "ok": True, "ms": 10, "checks": []},
            {"id": "a", "ok": False, "ms": 30, "checks": [{"check": "x", "ok": False}], "sources": ["s"]},
            {"id": "a", "ok": True, "ms": 20, "checks": []}]
    agg = cases.aggregate(runs, 2)
    assert agg["ok"] and agg["repeat"] == {"n": 3, "passes": 2, "pass_at": 2, "flaky": True}
    assert agg["ms"] == 20 and agg["checks"][0]["check"] == "x" and len(agg["reps"]) == 3
    assert not cases.aggregate(runs, 3)["ok"]
    solo = cases.aggregate(runs[:1], 1)
    assert solo["ok"] and "reps" not in solo and solo["repeat"]["flaky"] is False
    assert cases.totals([agg])["flaky"] == ["a"]


def test_gpu_state_reads_llama_swap_running():
    own = ["qwen38-27b"]
    assert runner.gpu_state({"running": []}, own)["gpu_busy"] is False
    assert runner.gpu_state({"running": [{"model": "qwen38-27b", "state": "ready"}]}, own)["gpu_busy"] is False
    other = runner.gpu_state({"running": [{"model": "qwen38-27b", "state": "ready"},
                                          {"model": "paddleocr-vl-1.6", "state": "ready"}]}, own)
    assert other["gpu_busy"] and other["foreign"] == ["paddleocr-vl-1.6"]
    assert runner.gpu_state({"running": [{"model": "qwen38-27b", "state": "starting"}]}, own)["gpu_busy"]
    assert runner.gpu_state(None, own)["gpu_busy"] is None
    assert runner.gpu_state({"nope": 1}, own)["gpu_busy"] is None


def test_build_identity_prefers_the_environment(monkeypatch):
    monkeypatch.setenv("IMAGE_TAG", "brain-assist:sha-abc1234")
    monkeypatch.setenv("GIT_SHA", "abc1234")
    b = runner.build_identity()
    assert b["image"] == "brain-assist:sha-abc1234" and b["git_sha"] == "abc1234" and b["version"]
    monkeypatch.delenv("IMAGE_TAG")
    monkeypatch.setenv("EVAL_IMAGE", "custom")
    assert runner.build_identity()["image"] == "custom"


def _set(tmp_path, extra=None):
    (tmp_path / "cases").mkdir(exist_ok=True)
    (tmp_path / "cases" / "r.json").write_text(json.dumps({"name": "r", "cases": [
        {"id": "sum", "question": "Quanto fa 17 per 23?", "repeat": 3, "pass_at": 2,
         "expect": {"numbers": [{"value": 391, "tol": 0}]}}], **(extra or {})}), encoding="utf-8")


def test_run_repeats_with_seeds_model_and_identity(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    monkeypatch.setenv("EVAL_LLAMA_SWAP_URL", "http://nowhere.invalid")
    monkeypatch.setenv("GIT_SHA", "abc1234")
    _set(tmp_path)
    for t in ("391", "390", "391"):
        fake.llm_reply(t)
    run_ = asyncio.run(runner.run("r", user="erin", seed=500))
    r = run_["results"][0]
    assert r["ok"] and r["repeat"]["passes"] == 2 and r["repeat"]["flaky"]
    assert [x["seed"] for x in r["reps"]] == [500, 501, 502]
    assert [q.get("seed") for q in fake.llm_requests[-3:]] == [500, 501, 502]
    assert run_["config"]["git_sha"] == "abc1234" and run_["config"]["image"] == "abc1234"
    assert run_["config"]["seed"] == 500 and run_["gpu_busy"] is None
    assert run_["totals"]["flaky"] == ["sum"] and run_["pollution"]["ok"]


def test_no_seed_for_a_single_unseeded_run_and_model_is_forwarded(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    monkeypatch.setenv("EVAL_LLAMA_SWAP_URL", "http://nowhere.invalid")
    _set(tmp_path)
    with pytest.raises(ValueError, match="not allowed"):
        asyncio.run(runner.run("r", user="erin", model="some-unknown-alias"))
    from assist import config
    monkeypatch.setenv("ASSIST_MODELS_ALLOWED", "local-nothink,eri-high")
    config.reset()
    fake.llm_reply("391")
    run_ = asyncio.run(runner.run("r", user="erin", repeat=1, pass_at=1, model="local-nothink"))
    assert "seed" not in fake.llm_requests[-1]
    assert fake.llm_requests[-1]["model"] == "local-nothink"
    assert run_["config"]["model"] == "local-nothink" and run_["config"]["model_asked"] == "local-nothink"
    monkeypatch.delenv("ASSIST_MODELS_ALLOWED")
    config.reset()


def test_rescore_rescores_every_repetition(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    monkeypatch.setenv("EVAL_LLAMA_SWAP_URL", "http://nowhere.invalid")
    _set(tmp_path)
    for t in ("391", "390", "391"):
        fake.llm_reply(t)
    run_ = asyncio.run(runner.run("r", user="erin"))
    (tmp_path / "cases" / "r.json").write_text(json.dumps({"name": "r", "cases": [
        {"id": "sum", "question": "Quanto fa 17 per 23?", "repeat": 3, "pass_at": 3,
         "expect": {"numbers": [{"value": 390, "tol": 0}]}}]}), encoding="utf-8")
    again = runner.rescore(run_["run_id"])
    r = again["results"][0]
    assert r["repeat"]["passes"] == 1 and not r["ok"] and len(r["reps"]) == 3
