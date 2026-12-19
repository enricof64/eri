# SPDX-License-Identifier: MPL-2.0
"""Import cycles of brain-assist, brain_core and code-runner: none in brain-assist, none may come back.

The measure lives in `scripts/import_graph.py` (module-level imports only; read its docstring for the exact edge rules).
A strongly connected component of more than one module is a cycle: the modules can only be imported in one working
order, and that order is found at run time.

`assist` has no cycle since the 2026-12 break-up (docs/dev/brain-assist-split.md, stage 1). The only cycle left, in
code-runner, is frozen in BASELINE: it can shrink, never grow, and the test that sees it shrink asks you to lower it.

If this test fails because you ADDED a cycle: import lazily inside the function, or (better) move the shared symbol to a
leaf module that imports neither side, as `assist/tool_core.py` does for the tool registry.
`python scripts/import_graph.py -v` lists the cycles, `--edges assist` the edges inside the largest one.
"""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("import_graph", ROOT / "scripts" / "import_graph.py")
ig = importlib.util.module_from_spec(_spec)
sys.modules["import_graph"] = ig
_spec.loader.exec_module(ig)

# (number of cycles, modules in the largest one, modules in all cycles); measured 2026-12-19
BASELINE = {
    "assist": (0, 0, 0),
    "brain_core": (0, 0, 0),
    "code_runner": (1, 3, 3),
}

# The declared late-bound facade seams (assist/lazy_facade.py): directory -> the module it reads at call time.
LAZY_SEAMS = {
    "approvals_pkg": "assist.approvals",
    "orchestration": "assist.orchestrator",
}


def test_import_cycles_do_not_grow():
    problems = []
    for pkg, allowed in BASELINE.items():
        got, comps = ig.measure(pkg)
        if any(g > a for g, a in zip(got, allowed)):
            members = "; ".join(f"{len(c)}: {', '.join(c[:8])}" for c in comps)
            problems.append(f"{pkg}: cycles/largest/modules-in-cycles {got}, baseline {allowed}: a module-level import closed a cycle ({members})")
    assert not problems, "\n".join(problems)


def test_baseline_is_not_stale():
    stale = []
    for pkg, allowed in BASELINE.items():
        got, _ = ig.measure(pkg)
        if any(g < a for g, a in zip(got, allowed)):
            stale.append(f"{pkg}: now {got}, baseline {allowed}: lower BASELINE")
    assert not stale, "\n".join(stale)


def test_the_detector_finds_a_cycle():
    g = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}}
    assert ig.sccs(g) == [["a", "b", "c"]]


def _graph_of(tmp_path, files):
    pkg = tmp_path / "pk"
    for rel, text in files.items():
        p = pkg / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    ig.PACKAGES["pk"] = pkg
    try:
        return ig.build_graph("pk")
    finally:
        del ig.PACKAGES["pk"]


def test_edge_rules(tmp_path):
    g = _graph_of(tmp_path, {
        "__init__.py": "from . import a\n",
        "a.py": "from . import b\nfrom .reg import REGISTRY\n",
        "b.py": "def f():\n    from . import a\n",  # function-level: not an edge
        "reg.py": "REGISTRY = {}\n",
    })
    assert g["pk.a"] == {"pk.b", "pk.reg"}
    assert g["pk.b"] == set()
    assert g["pk"] == {"pk.a"}


def test_an_outsider_depends_on_the_init_of_the_package_it_enters(tmp_path):
    g = _graph_of(tmp_path, {
        "__init__.py": "",
        "x/__init__.py": "from . import y\n",
        "x/y.py": "",
        "z.py": "from .x import y\n",
    })
    assert g["pk.z"] == {"pk.x.y", "pk.x"}
    assert g["pk.x"] == {"pk.x.y"}  # inside the package: no edge to its own init


def test_a_name_from_the_init_is_a_dependency_on_the_init(tmp_path):
    g = _graph_of(tmp_path, {
        "__init__.py": "X = 1\nfrom . import a\n",
        "a.py": "from . import X\n",  # a needs the name X defined in __init__ while __init__ imports a
    })
    assert ig.sccs(g) == [["pk", "pk.a"]]


def test_the_late_bound_seams_are_the_declared_ones():
    found = {}
    for path in (ROOT / "brain-assist" / "assist").rglob("*.py"):
        if path.name == "lazy_facade.py":
            continue
        for m in re.finditer(r'lazy_module\("([\w.]+)"\)', path.read_text(encoding="utf-8")):
            found.setdefault(path.relative_to(ROOT / "brain-assist" / "assist").parts[0], set()).add(m.group(1))
    assert found == {k: {v} for k, v in LAZY_SEAMS.items()}, (
        "a new `lazy_module(...)` hides an import cycle from this test; remove the cycle with a leaf module instead, "
        "or add the seam to LAZY_SEAMS with a reason")


def test_the_formerly_cyclic_modules_import_cold():
    """Each of these imports first, alone, in a fresh interpreter: before the cycle was broken some of them only worked
    when another module of the cycle had been imported earlier."""
    code = (
        "import importlib, sys\n"
        "for name in sys.argv[1:]:\n"
        "    importlib.import_module(name)\n"
    )
    mods = ["assist.tool_core", "assist.agents.consult", "assist.timers", "assist.approvals_pkg.rules", "assist.orchestration.loop"]
    env = {"PYTHONPATH": f"{ROOT / 'brain-assist'}:{ROOT / 'packages'}:{ROOT / 'shared'}", "PATH": "/usr/bin:/bin"}
    import os
    env = {**os.environ, **env}
    for m in mods:
        r = subprocess.run([sys.executable, "-c", code, m], env=env, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"{m}: {r.stderr[-800:]}"


if __name__ == "__main__":
    sys.exit(ig.main(sys.argv[1:] or ["-v"]))
