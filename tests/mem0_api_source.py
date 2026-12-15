# SPDX-License-Identifier: MPL-2.0
"""eri-brain-api's code as text: server.py plus the brain_api/ package.

Some tests check eri-brain-api by reading its source (ast, regex, exec of single
functions), because importing it pulls in mem0, psycopg2 and a CalDAV server.
The code used to be one server.py; it is now server.py plus one module per
area under brain_api/, so these helpers give those tests one view of all of it.

A missing file is a failure, not a skip: a check that reads nothing stays
green on nothing.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "eri-brain-api"
FILES = [API_DIR / "server.py"] + sorted((API_DIR / "brain_api").glob("*.py"))

# Names a route decorator is called on: `@app.<verb>` / `@router.<verb>`.
ROUTE_OWNERS = ("app", "router")

_NODE_FILE = {}


def _check():
    assert (API_DIR / "server.py").exists(), f"server.py not found: {API_DIR / 'server.py'}"
    n = len(FILES) - 1
    assert n >= 10, f"brain_api/ has {n} .py files, expected at least 10"


def source() -> str:
    """The text of every file, each preceded by a `# ---- <path> ----` line."""
    _check()
    parts = []
    for f in FILES:
        parts.append(f"# ---- {f.relative_to(ROOT)} ----\n")
        parts.append(f.read_text(encoding="utf-8").rstrip("\n") + "\n")
    return "".join(parts)


def tree() -> ast.Module:
    """One ast.Module with the bodies of every file, each parsed on its own."""
    _check()
    body = []
    for f in FILES:
        mod = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        for node in ast.walk(mod):
            _NODE_FILE[id(node)] = f
        body.extend(mod.body)
    return ast.Module(body=body, type_ignores=[])


def get_source_segment(node: ast.AST) -> str:
    """ast.get_source_segment() against the file the node was parsed from."""
    f = _NODE_FILE.get(id(node))
    assert f is not None, "node not from mem0_api_source.tree()"
    return ast.get_source_segment(f.read_text(encoding="utf-8"), node) or ""
