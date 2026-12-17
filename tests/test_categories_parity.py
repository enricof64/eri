# SPDX-License-Identifier: MPL-2.0
"""ERI_CATEGORIES: the copy inside eri-brain-mcp (an image without brain_core) parses like brain_core.categories."""
import ast
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from brain_core import categories  # noqa: E402

CASES = ["", None, "a,b", " Alpha , beta ;gamma,,alpha", "!!,??", "x" * 40, ",".join(f"c{i}" for i in range(40)),
         "personal,homelab,coding"]


def _mcp_fn():
    src = (ROOT / "eri-brain-mcp" / "server.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    ns = {"os": os, "re": re}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "_DEFAULT_CATEGORIES" for t in node.targets)) \
                or (isinstance(node, ast.FunctionDef) and node.name == "_categories_list"):
            exec(compile(ast.Module([node], []), "server.py", "exec"), ns)
    return ns["_categories_list"], ns["_DEFAULT_CATEGORIES"]


def test_mcp_copy_matches_brain_core(monkeypatch):
    fn, default = _mcp_fn()
    assert tuple(default) == categories.DEFAULT_CATEGORIES
    for raw in CASES:
        if raw is None:
            monkeypatch.delenv("ERI_CATEGORIES", raising=False)
        else:
            monkeypatch.setenv("ERI_CATEGORIES", raw)
        assert fn() == categories.categories(), raw


def test_no_hardcoded_personal_taxonomy_left():
    """The seven-word list of one person's life must not come back as a literal in the readers."""
    pat = re.compile(r"personal\W{1,4}finance\W{1,4}health\W{1,4}homelab")
    for rel in ("eri-brain-ingest/ingest_core/autotag.py", "eri-brain-mcp/server.py", "brain-assist/assist/memory_end.py",
                "brain-assist/assist/tools/brain_tools.py", "brain-assist/assist/code/cli_brain.py",
                "eri-brain-api/brain_api/status.py", "eri-brain-dashboard/js/tabs/memorie.js"):
        assert not pat.search((ROOT / rel).read_text(encoding="utf-8")), rel
