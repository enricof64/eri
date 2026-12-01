# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §173: the operating procedure of ERI Code (eri-pi/core/prompts/working.md)
and the project context files the sessions rely on."""
from code_runner import engine
from code_runner.engine import PiEngine


def test_procedure_covers_every_point():
    note = engine.working_note()
    for phrase in (
        "already in this prompt",                     # 1. context files are loaded, not re-read
        "never dig secrets out of application databases",
        "short checklist",                            # 2. plan briefly
        "independent reads in the same turn",          # 3. act efficiently
        "Simplicity first",                            # 4.
        "Surgical changes",                            # 5.
        "success criterion",                           # 6. verify before done
        "After two failed attempts",                   # 7. debugging discipline
        "never retry variants",                        # 8. blocked = stop
        "Back up a configuration file",                # 9. safety on the server
        "how you verified it",                         # 10. final report
    ):
        assert phrase in note, phrase


def test_procedure_stays_compact():
    # ~1200 tokens is the budget (774 measured with the Qwen tokenizer on 2026-11-06)
    assert len(engine.working_note().split()) < 700


def test_context_files_are_loaded_by_default():
    # Pi then reads AGENTS.md / CLAUDE.md from /work and its parents (the `server`
    # project is mounted at /work in direct mode, so its AGENTS.md is in the prompt)
    assert "--no-context-files" not in PiEngine.command("m", "a" * 32)
    assert "--no-context-files" in PiEngine.command("m", "a" * 32, context_files=False)
