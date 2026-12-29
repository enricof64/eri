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


# ---------------------------------------------------------------------------------------------------------------------
# Area boundaries (docs/dev/brain-assist-split.md, stage 4): `assist.finance` and `assist.voice` are packages with a public
# API (their `__init__`). From outside, import the package and nothing deeper; from inside, import only what is listed here.
# The lists are frozen at the 2026-12-19 measure: an entry may be removed, never added without a reason in the PR.
# Function-level imports count (they are the hidden coupling stage 1 did not remove).
# ---------------------------------------------------------------------------------------------------------------------
AREA_MAY_IMPORT = {
    # the declared edges: approvals (cards and executors), mcp_client (the per-person connector), attachment_bridge (the
    # statement upload), tools / tools.files (an agent tool's file helper, function-level), internal (`require_internal`, the
    # service-to-service guard of the ask layer's routes)
    "finance": {"assist.auth", "assist.authz", "assist.errors", "assist.http", "assist.spaces", "assist.tool_core",
                          "assist.secret_card", "assist.approvals", "assist.attachment_bridge", "assist.mcp_client", "assist.mcp_client.broker",
                          "assist.mcp_client.registry", "assist.mcp_client.store", "assist.mcp_client.userconn",
                          "assist.tools", "assist.tools.files", "assist.internal"},
    # voice is the assist WebSocket too, so it reaches the turn machinery; narrowing this is the next stage.
    # call_greeting: the spoken opening of a call (it reads the person's chat prefs itself, so the area does not import them);
    # ratelimit: the per-person voice/dictation limiter (SPEC 909); ops_devices: the device capability check for approvals;
    # assistant_call: `hello.call_id` answers an outbound call of the assistant (SPEC 1006), function-level
    "voice": {"assist", "assist.assistant_call", "assist.auth", "assist.authz", "assist.errors", "assist.config", "assist.datadir", "assist.lang",
                        "assist.brain", "assist.call_greeting", "assist.spaces", "assist.secret_card", "assist.server_texts", "assist.approvals", "assist.attachments", "assist.chat_handoff", "assist.desktops",
                        "assist.ephemeral", "assist.history", "assist.history.service", "assist.lifecycle", "assist.llm",
                        "assist.longjob", "assist.mcp_client", "assist.mcp_client.crypto", "assist.memory_end",
                        "assist.model_registry", "assist.ops_devices", "assist.orchestrator", "assist.pill_profiles", "assist.prompt",
                        "assist.ratelimit", "assist.research_live", "assist.router", "assist.share", "assist.suspended", "assist.turns",
                        "assist.vision", "assist.warmcache"},
}


def boundary_problems(graph, package, may_import):
    """(outsiders reaching past the package's __init__, imports from inside that are not declared, declared but unused)."""
    inside = {m for m in graph if m == package or m.startswith(package + ".")}
    deep = sorted(f"{m} -> {t}" for m, ts in graph.items() if m not in inside for t in ts if t in inside and t != package)
    out = {t for m in inside for t in graph[m] if t not in inside}
    undeclared = sorted(out - may_import)
    unused = sorted(may_import - out)
    return deep, undeclared, unused


def test_area_boundaries():
    graph = ig.build_graph("assist", include_functions=True)
    problems = []
    for area, may in AREA_MAY_IMPORT.items():
        assert any(m.startswith(f"assist.{area}.") for m in graph), f"assist.{area} is not a package any more"
        deep, undeclared, _ = boundary_problems(graph, f"assist.{area}", may)
        if deep:
            problems.append(f"{area}: import the package, not its modules (`from . import {area}`, then a name of its __init__): "
                            + "; ".join(deep))
        if undeclared:
            problems.append(f"{area}: the area now imports {undeclared}; keep it out of the area or add it to AREA_MAY_IMPORT with a reason")
    assert not problems, "\n".join(problems)


def test_area_boundaries_are_not_stale():
    graph = ig.build_graph("assist", include_functions=True)
    stale = []
    for area, may in AREA_MAY_IMPORT.items():
        _, _, unused = boundary_problems(graph, f"assist.{area}", may)
        if unused:
            stale.append(f"{area}: no longer imports {unused}: remove them from AREA_MAY_IMPORT")
    assert not stale, "\n".join(stale)


def test_the_boundary_check_finds_a_deep_import_and_an_undeclared_one(tmp_path):
    g = _graph_of(tmp_path, {
        "__init__.py": "",
        "ar/__init__.py": "",
        "ar/inner.py": "from .. import kernel\nfrom .. import other\n",
        "ar/inner2.py": "",
        "kernel.py": "",
        "other.py": "",
        "user.py": "from .ar import inner2\n",
    })
    deep, undeclared, unused = boundary_problems(g, "pk.ar", {"pk.kernel", "pk.gone"})
    assert deep == ["pk.user -> pk.ar.inner2"] and undeclared == ["pk.other"] and unused == ["pk.gone"]


def test_voice_exports_resolve_and_callers_use_only_them():
    """`assist.voice` loads its modules on first access, so a typo in `_EXPORTS` only shows when called: check them all."""
    import os
    code = (
        "import assist.voice as v\n"
        "bad = []\n"
        "for n in v.__all__:\n"
        "    try:\n"
        "        getattr(v, n)\n"
        "    except Exception as e:\n"
        "        bad.append(f'{n}: {e!r}')\n"
        "assert set(v.__all__) == set(v._EXPORTS), set(v.__all__) ^ set(v._EXPORTS)\n"
        "assert not bad, bad\n"
    )
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'brain-assist'}:{ROOT / 'packages'}:{ROOT / 'shared'}"}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=180, cwd=ROOT / "brain-assist")
    assert r.returncode == 0, r.stderr[-1500:]
    used = {m.group(1) for p in (ROOT / "brain-assist" / "assist").rglob("*.py") if "voice" not in p.relative_to(ROOT / "brain-assist" / "assist").parts[:1]
            for m in re.finditer(r"_voice\.(\w+)", p.read_text(encoding="utf-8"))}
    exports = set(__import__("ast").literal_eval(re.search(r"__all__ = (\[.*?\])", (ROOT / "brain-assist/assist/voice/__init__.py").read_text(), re.S).group(1)))
    assert used <= exports, f"used but not exported: {sorted(used - exports)}"


if __name__ == "__main__":
    sys.exit(ig.main(sys.argv[1:] or ["-v"]))
