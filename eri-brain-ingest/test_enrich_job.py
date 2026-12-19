# SPDX-License-Identifier: MPL-2.0
"""eri-brain-enrich: the LLM passes (tags of new documents, weekly distillation) run as a one-shot process, so
the resident ingest keeps none of what they allocate. `INGEST_ENRICH_MODE` = subprocess (default) | external |
inline (rollback)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from test_support import ING, _async_stub, _IngestCase, _run

HERE = Path(__file__).resolve().parent
EN = ING.enrich


def test_the_default_is_a_separate_process():
    src = (HERE / "ingest_core" / "enrich.py").read_text()
    assert 'os.getenv("INGEST_ENRICH_MODE", "subprocess")' in src


def test_the_one_shot_job_runs_and_exits(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(HERE.parent / "packages"), os.environ.get("PYTHONPATH", "")]))
    monkeypatch.setenv("MARKDOWN_DIR", str(tmp_path))
    monkeypatch.setenv("AUTOTAG_ENABLED", "0")
    monkeypatch.setattr(EN, "MODE", "subprocess")
    assert asyncio.run(EN.launch("tags")) == 0


def test_external_mode_leaves_it_to_the_host_cron(monkeypatch):
    monkeypatch.setattr(EN, "MODE", "external")
    called = []
    monkeypatch.setattr(EN, "run_job", _async_stub(result=0, calls=called))
    assert asyncio.run(EN.launch("distill")) == 0
    assert called == []


def test_unknown_job_is_refused():
    assert EN.main(["bogus"]) == 2


class TestCycleHandOff(_IngestCase):

    def test_no_pending_tags_no_process(self):
        launched = []
        self.patch("launch", _async_stub(result=0, calls=launched))
        old = EN.MODE
        EN.MODE = "subprocess"
        self.addCleanup(setattr, EN, "MODE", old)
        _run(ING._tag_pending())
        self.assertEqual(launched, [], "an empty queue must not cost a process start")

    def test_pending_tags_go_to_the_one_shot_job(self):
        launched = []
        self.patch("launch", _async_stub(result=0, calls=launched))
        old = EN.MODE
        EN.MODE = "subprocess"
        self.addCleanup(setattr, EN, "MODE", old)
        ING.autotag_queue.add("alice", "nextcloud", "/f/a.pdf", "h", "a.pdf")
        drained = []
        self.patch("drain", _async_stub(result={}, calls=drained))
        _run(ING._tag_pending())
        self.assertEqual([c[0] for c in launched], [("tags",)])
        self.assertEqual(drained, [], "the resident process must not run the LLM pass itself")


def test_weekly_distillation_is_scheduled_through_the_job():
    src = (HERE / "ingest_core" / "scheduler.py").read_text()
    assert "scheduler.add_job(_weekly_distill" in src and "scheduler.add_job(run_weekly_distill" not in src
