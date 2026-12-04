# SPDX-License-Identifier: AGPL-3.0-only
"""Ratchet: nobody adds a new "answer = content or reasoning_content" fallback.

The thought of a thinking model is never the answer (`brain_core.llm_text.completion_text` is the one policy).
This test scans non-test Python for an `or` / `if-else` expression that reads `reasoning_content` as an
alternative to something else, and for the tuple `("content", "reasoning_content")` used as a fallback list.
Reading the thought on its own (display, streaming, usage counting) is not flagged.

`BASELINE` maps file -> number of remaining legacy sites. It may only shrink: a new file or a higher count fails;
a lower count also fails, with the instruction to lower the number, so the baseline never goes stale.
"""
import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"tests", "node_modules", ".git", "vendor", "static"}

# Legacy sites. Standalone code cannot import brain_core (hermes plugin, installer, host scripts); the eval
# harnesses are run by hand. Migrate an entry to completion_text() when its file is next touched, then delete it.
BASELINE = {
    "mem0-api/mem0api/store.py": 1,                   # mem0 monkeypatch parser, loaded by AST in tests/ with a bare namespace
    "mem0-api/eval/graph_eval.py": 1,                 # offline eval harnesses, run by hand
    "mem0-ingest/eval/autotag_eval.py": 1,
    "mem0-ingest/eval/classify_eval.py": 1,
    "mem0-ingest/eval/distill_eval.py": 1,
    "mem0-ingest/eval/run_eval.py": 1,
    "integrations/hermes/second-brain/distill.py": 1,  # the Hermes plugin ships alone, without brain_core
    "install/smoke.py": 1,                            # installer smoke test, stdlib only
    "brain-assist/assist/code/local_llm.py": 1,        # counts streamed characters of any delta kind (usage), not an answer
    "scripts/backfill-categories.py": 1,
    "scripts/backfill-fact-keys.py": 1,
    "scripts/backfill-rag-categories.py": 1,
    "scripts/consolidate.py": 1,
    "scripts/full-consolidation.py": 1,
    "scripts/health_insights.py": 1,
    "scripts/hierarchy.py": 1,
    "scripts/memory-doc-classify-dryrun.py": 1,
    "scripts/memory-hygiene.py": 1,
    "scripts/weekly-digest.py": 1,
}


def _is_thought_read(node: ast.AST) -> bool:
    """Does the expression READ `reasoning_content` (a .get / getattr / [..] / attribute), not just mention it."""
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and any(isinstance(x, ast.Constant) and x.value == "reasoning_content" for x in n.args[:2]):
            return True
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value == "reasoning_content":
            return True
        if isinstance(n, ast.Attribute) and n.attr == "reasoning_content":
            return True
    return False


def _is_thought_named(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("reasoning"):
            return True
    return False


def _count(tree: ast.AST) -> int:
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            # `a or b`: flagged when the thought is an alternative to something that is not a thought
            # (`reasoning_content or reasoning` is two names of the thought: display code, fine)
            if any(_is_thought_read(v) for v in node.values) and not all(_is_thought_named(v) or isinstance(v, ast.Constant) for v in node.values):
                n += 1
        elif isinstance(node, ast.IfExp) and _is_thought_read(node):
            n += 1
        elif isinstance(node, ast.Tuple):
            consts = {e.value for e in node.elts if isinstance(e, ast.Constant)}
            if {"content", "reasoning_content"} <= consts:
                n += 1
    return n


def _scan() -> dict:
    found = {}
    # Tracked files only: a virtualenv or a vendored SDK inside the checkout is not our code.
    tracked = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    for name in tracked:
        path = ROOT / name
        rel = Path(name)
        parts = set(rel.parts[:-1])
        if parts & SKIP_DIRS or rel.name.startswith("test_") or rel.name == "conftest.py":
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if "reasoning_content" not in text:
                continue
            tree = ast.parse(text, str(path))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        c = _count(tree)
        if c:
            found[rel.as_posix()] = c
    return found


def test_no_new_reasoning_content_answer_fallback():
    found = _scan()
    grew = {p: (found[p], BASELINE.get(p, 0)) for p in found if found[p] > BASELINE.get(p, 0)}
    assert not grew, (
        "a thought (`reasoning_content`) must never be read as the answer: use "
        "`brain_core.llm_text.completion_text(message)` (an empty content is an empty answer). "
        f"New fallbacks (found, allowed): {grew}")


def test_baseline_only_shrinks():
    found = _scan()
    stale = {p: (found.get(p, 0), n) for p, n in BASELINE.items() if found.get(p, 0) < n}
    assert not stale, f"lower these numbers in BASELINE (or delete the entry): {stale}"


def test_the_detector_sees_the_old_patterns():
    for src in ('x = m.get("content") or m.get("reasoning_content") or ""',
                'x = m.get("content") or ("" if c else m.get("reasoning_content"))',
                'for k in ("content", "reasoning_content"): pass',
                'x = a.content or getattr(a, "reasoning_content", None)'):
        assert _count(ast.parse(src)) >= 1, src
    for ok in ('t = d.get("reasoning_content") or d.get("reasoning")',   # thought only: display
               'x = completion_text(m)'):
        assert _count(ast.parse(ok)) == 0, ok
