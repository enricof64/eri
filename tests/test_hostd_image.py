# SPDX-License-Identifier: MPL-2.0
"""code-hostd has its own minimal image (code-hostd/Dockerfile): only the modules the broker imports.

The broker runs `privileged` with `pid: host`. Its image copies a hand-written list of `code_runner` modules instead
of the whole runner image (fastapi, uvicorn, httpx, cryptography, docker CLI, git). Two ways that list can go wrong,
both checked here without docker:

1. hostd (or a module it imports, eagerly OR inside a function, e.g. fullauto -> asklist, readonly -> pyreadonly)
   starts importing a `code_runner` module the Dockerfile does not copy: the broker would crash on the first request
   that reaches that line (image-imports.py in the smoke test catches it too, but only after a build);
2. it starts importing something outside the standard library: the image has no pip packages at all.

And the other direction: a copied module that hostd no longer imports is surface for nothing.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "code-runner" / "code_runner"
DOCKERFILE = ROOT / "code-hostd" / "Dockerfile"


def closure(entry: str = "hostd") -> tuple[set[str], set[str]]:
    """(code_runner modules reachable from `entry`, top-level absolute imports), following every import node."""
    seen: set[str] = set()
    absolute: set[str] = set()
    todo = [entry]
    while todo:
        mod = todo.pop()
        if mod in seen:
            continue
        seen.add(mod)
        tree = ast.parse((PKG / f"{mod}.py").read_text(), filename=f"{mod}.py")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] == "code_runner":
                        todo.append(a.name.split(".")[1])
                    else:
                        absolute.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    top = (node.module or "").split(".")[0]
                    if top == "code_runner":
                        rest = (node.module or "").split(".")[1:]
                        todo.extend(rest[:1] or [a.name for a in node.names])
                    elif top != "__future__":
                        absolute.add(top)
                elif node.module:                              # from .x import y
                    todo.append(node.module.split(".")[0])
                else:                                          # from . import x, y
                    todo.extend(a.name for a in node.names)
    return seen, absolute


def copied() -> tuple[set[str], set[str]]:
    """(code_runner module names, other destinations) the Dockerfile copies into /app/code_runner."""
    text = re.sub(r"\\\n", " ", DOCKERFILE.read_text())
    mods: set[str] = set()
    other: set[str] = set()
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0].upper() != "COPY":
            continue
        srcs, dest = [p for p in parts[1:-1] if not p.startswith("--")], parts[-1]
        for s in srcs:
            m = re.fullmatch(r"code-runner/code_runner/(\w+)\.py", s)
            if m and dest.rstrip("/") == "/app/code_runner":
                mods.add(m.group(1))
            else:
                other.add(f"{s} -> {dest}")
    return mods, other


def test_every_module_hostd_imports_is_copied_and_nothing_else():
    need, _ = closure()
    mods, _ = copied()
    assert need - mods == set(), f"hostd imports modules the image does not copy: {sorted(need - mods)}"
    assert mods - need - {"__init__"} == set(), f"copied but never imported by hostd: {sorted(mods - need)}"
    assert "__init__" in mods


def test_hostd_needs_only_the_standard_library():
    _, absolute = closure()
    third_party = {m for m in absolute if m not in sys.stdlib_module_names}
    assert third_party == set(), f"the code-hostd image has no pip packages: {sorted(third_party)}"


def test_the_platform_profiles_are_copied_next_to_hostplatform():
    _, other = copied()
    assert "apps/eri-cli/core/policy/platforms.json -> /app/code_runner/platforms.json" in other


def test_the_closure_follows_function_level_imports():
    """The lazy imports are the ones a whole-module glance misses: keep them in the closure on purpose."""
    need, _ = closure()
    assert {"asklist", "pyreadonly", "classic_params"} <= need
