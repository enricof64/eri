# SPDX-License-Identifier: AGPL-3.0-only
"""Ratchet: the import cycles of brain-assist, brain_core and code-runner may shrink, never grow.

Module-level imports only (also those inside `if` / `try` at module level); an import inside a function is the
usual cycle breaker and is not counted. A strongly connected component (SCC) of more than one module is a cycle:
the modules can only be imported in one working order, and that order is found at run time.

If this test fails because you ADDED a cycle: import lazily inside the function, or move the shared symbol to a leaf
module that imports neither side. If it fails because you REMOVED one: lower the numbers in BASELINE.
`python tests/test_import_cycles_ratchet.py` prints the current figures and the members of the largest SCC.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# package name -> directory that holds it
PACKAGES = {
    "assist": ROOT / "brain-assist" / "assist",
    "brain_core": ROOT / "packages" / "brain_core",
    "code_runner": ROOT / "code-runner" / "code_runner",
}
# measured 2026-12-04: (number of cycles, modules in the largest one, modules in all cycles)
BASELINE = {
    "assist": (5, 76, 101),
    "brain_core": (2, 3, 5),
    "code_runner": (1, 3, 3),
}


def _module_name(pkg: str, base: Path, path: Path) -> str:
    rel = path.relative_to(base).with_suffix("")
    parts = [pkg, *rel.parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _module_level_imports(tree: ast.Module):
    """Import nodes that run when the module is imported: not inside a def / lambda; class bodies and if/try count."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        else:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    stack.append(child)


def build_graph(pkg: str):
    base = PACKAGES[pkg]
    files = {}
    for path in sorted(base.rglob("*.py")):
        if "tests" in path.relative_to(base).parts or path.name.startswith("test_"):
            continue
        files[_module_name(pkg, base, path)] = path
    graph = {m: set() for m in files}
    for mod, path in files.items():
        is_init = path.name == "__init__.py"
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        except SyntaxError:
            continue
        for node in _module_level_imports(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            else:
                if node.level:
                    parts = mod.split(".")
                    up = node.level - (1 if is_init else 0)
                    anchor = parts[: len(parts) - up] if up else parts
                    prefix = ".".join(anchor + ([node.module] if node.module else []))
                else:
                    prefix = node.module or ""
                targets = [prefix] + [f"{prefix}.{a.name}" for a in node.names]
            for t in targets:
                if t in files and t != mod:
                    graph[mod].add(t)
    return graph


def sccs(graph):
    """Tarjan, iterative (the import graph is deep enough to hit the recursion limit)."""
    index, low, on, stack, out, counter = {}, {}, set(), [], [], [0]
    for start in graph:
        if start in index:
            continue
        work = [(start, iter(sorted(graph[start])))]
        index[start] = low[start] = counter[0]
        counter[0] += 1
        stack.append(start)
        on.add(start)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph[w]))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1:
                        out.append(sorted(comp))
    return out


def measure(pkg: str):
    comps = sccs(build_graph(pkg))
    return (len(comps), max((len(c) for c in comps), default=0), sum(len(c) for c in comps)), comps


def test_import_cycles_do_not_grow():
    problems = []
    for pkg, allowed in BASELINE.items():
        got, _ = measure(pkg)
        if any(g > a for g, a in zip(got, allowed)):
            problems.append(f"{pkg}: cycles/largest/modules-in-cycles {got}, baseline {allowed}: a module-level import closed a new cycle")
    assert not problems, "\n".join(problems)


def test_baseline_is_not_stale():
    stale = []
    for pkg, allowed in BASELINE.items():
        got, _ = measure(pkg)
        if any(g < a for g, a in zip(got, allowed)):
            stale.append(f"{pkg}: now {got}, baseline {allowed}: lower BASELINE")
    assert not stale, "\n".join(stale)


def test_the_detector_finds_a_cycle():
    g = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}}
    assert sccs(g) == [["a", "b", "c"]]


if __name__ == "__main__":
    for p in PACKAGES:
        figures, comps = measure(p)
        print(p, figures)
        if comps and "-v" in sys.argv:
            for c in sorted(comps, key=len, reverse=True):
                print("   ", len(c), c[:12])
