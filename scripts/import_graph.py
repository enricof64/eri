# SPDX-License-Identifier: MPL-2.0
"""Import graph of the Python packages (brain-assist, brain_core, code-runner): cycles and area boundaries.

    python scripts/import_graph.py                  # cycles of every package (figures)
    python scripts/import_graph.py -v               # ... and the members of each cycle
    python scripts/import_graph.py --edges assist   # the edges inside the largest cycle
    python scripts/import_graph.py --areas          # coupling between the areas of brain-assist (docs/dev/brain-assist-split.md)
    python scripts/import_graph.py --json           # everything, machine readable

Standard library only (`ast`). `tests/test_import_cycles.py` uses `build_graph` / `sccs` from here.

What an edge means. Module A has an edge to module B when A's *module-level* code imports B: a top-level `import`,
also inside `if` / `try` / a class body, but NOT inside a `def` (a function-level import runs later, it is the usual way
to break a cycle and is counted separately by `--areas`). Three precise rules:

* `from P import name`: if `P.name` is a module the edge goes to that submodule only; otherwise (a function, a class, a
  constant) it goes to `P`, because the code needs `P` to be *initialised* far enough to hold the name.
* Importing `a.b.c` first runs `a/__init__` and `a/b/__init__`, so an importer OUTSIDE a package also depends on that
  package's `__init__` (and on everything it imports): an edge is added to every ancestor package of a target that does not
  contain the importer. A module INSIDE the package gets no such edge (the package is already running, and a package whose
  `__init__` imports its submodules to register them is not a cycle by itself); it gets one only when it needs a NAME
  defined in the `__init__` (`from . import ServerTool`, first rule).
* A relative import is resolved against the module's own package, `__init__` files included.

A cycle is a strongly connected component (SCC) with more than one module: those modules can only be imported in one
working order, found at run time, and a cold import of any other member can fail with a half-initialised module.
"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# package name -> directory that holds it
PACKAGES = {
    "assist": ROOT / "brain-assist" / "assist",
    "brain_core": ROOT / "packages" / "brain_core",
    "code_runner": ROOT / "code-runner" / "code_runner",
}


def module_name(pkg: str, base: Path, path: Path) -> str:
    rel = path.relative_to(base).with_suffix("")
    parts = [pkg, *rel.parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def collect_files(pkg: str) -> dict:
    base = PACKAGES[pkg]
    files = {}
    for path in sorted(base.rglob("*.py")):
        if "tests" in path.relative_to(base).parts or path.name.startswith("test_"):
            continue
        files[module_name(pkg, base, path)] = path
    return files


def import_nodes(tree: ast.Module, include_functions: bool):
    """Import nodes of a module: always the module-level ones; with `include_functions` also those inside a def."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and not include_functions:
            continue
        else:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)):
                    stack.append(child)


def edges_of(mod: str, path: Path, files: dict, include_functions: bool = False) -> set:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    except SyntaxError:
        return set()
    is_init = path.name == "__init__.py"
    out = set()
    for node in import_nodes(tree, include_functions):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in files:
                    out.add(a.name)
            continue
        if node.level:
            parts = mod.split(".")
            up = node.level - (1 if is_init else 0)
            anchor = parts[: len(parts) - up] if up else parts
            prefix = ".".join(anchor + ([node.module] if node.module else []))
        else:
            prefix = node.module or ""
        for a in node.names:
            sub = f"{prefix}.{a.name}"
            if sub in files:
                out.add(sub)
            elif prefix in files:
                out.add(prefix)
    out.discard(mod)
    # importing `a.b.c` runs `a/__init__` and `a/b/__init__` first: for an importer OUTSIDE those packages that is a real
    # dependency on their `__init__` (and on everything they import); inside them the package is already running
    for t in list(out):
        parts = t.split(".")
        for i in range(1, len(parts)):
            anc = ".".join(parts[:i])
            if anc in files and anc != mod and not mod.startswith(anc + "."):
                out.add(anc)
    return out


def build_graph(pkg: str, include_functions: bool = False) -> dict:
    files = collect_files(pkg)
    return {m: edges_of(m, p, files, include_functions) for m, p in files.items()}


def sccs(graph: dict) -> list:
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
    """((number of cycles, modules in the largest, modules in all cycles), the cycles)."""
    comps = sccs(build_graph(pkg))
    return (len(comps), max((len(c) for c in comps), default=0), sum(len(c) for c in comps)), comps


# --- areas: how coupled are the feature areas of brain-assist (for docs/dev/brain-assist-split.md) -----------------

# prefix of the module name (after `assist.`) -> area. First match wins; anything else is `core`.
AREAS = [
    ("mail", ("mail", "mailclient", "mailboxes", "himalaya", "gmail", "attachment", "drive_api", "google_mcp", "tools.mail",
              "tools.drive", "tools.nextcloud", "tools.attachment_view", "tools.share", "send_file", "share_card")),
    ("voice", ("voice", "ws", "stt", "tts", "audio", "speech", "wake", "live", "livebus", "earcons", "dictation_ws")),
    ("finance", ("finance", "tools.finance_setup_tools")),
    ("code", ("code", "tools.code_", "tools.github", "forges", "tickets")),
    ("mcp", ("mcp_client", "mcp_")),
    ("approvals", ("approvals", "approvals_pkg")),
    ("agents", ("agents", "crews", "skills", "architect", "builder", "tools.architect")),
    ("channels", ("channels", "matrix", "checkins", "push", "apns", "notify", "webpush")),
    ("research", ("research", "websearch", "tools.web", "kiwix", "tools.kiwix", "maps", "maptiles", "tools.places", "tools.valhalla")),
    ("schedules", ("schedules", "timers", "followups", "proactive")),
]


def area_of(mod: str) -> str:
    rest = mod[len("assist."):] if mod.startswith("assist.") else mod
    for area, prefixes in AREAS:
        for p in prefixes:
            if rest == p or rest.startswith(p + ".") or ("." not in p and rest.startswith(p + "_")):
                return area
    return "core"


def area_matrix():
    """For every pair of areas: how many modules of A import a module of B (module level, then in functions)."""
    files = collect_files("assist")
    mod_level = build_graph("assist")
    full = build_graph("assist", include_functions=True)
    pairs = {}
    for m, targets in full.items():
        a = area_of(m)
        for t in targets:
            b = area_of(t)
            if a == b:
                continue
            row = pairs.setdefault((a, b), {"module": set(), "function": set()})
            kind = "module" if t in mod_level[m] else "function"
            row[kind].add((m, t))
    return files, pairs


def _print_areas():
    files, pairs = area_matrix()
    sizes = {}
    for m in files:
        sizes[area_of(m)] = sizes.get(area_of(m), 0) + 1
    print("modules per area:", ", ".join(f"{a} {n}" for a, n in sorted(sizes.items(), key=lambda x: -x[1])))
    print("\nimport edges A -> B between areas (module-level / function-level):")
    for (a, b), row in sorted(pairs.items(), key=lambda kv: -(len(kv[1]["module"]) + len(kv[1]["function"]))):
        print(f"  {a:10} -> {b:10} {len(row['module']):4} / {len(row['function']):4}")
    print("\nfor each area: what it imports (out) and who imports it (in), core excluded")
    for a in sorted(sizes):
        if a == "core":
            continue
        out = sorted({b for (x, b) in pairs if x == a and b != "core"})
        inn = sorted({x for (x, b) in pairs if b == a and x != "core"})
        print(f"  {a:10} out: {', '.join(out) or '-'}   in: {', '.join(inn) or '-'}")
    print("\ncore surface: the core modules each area imports (distinct; most used first), and how many core modules import the area")
    for a in sorted(sizes):
        if a == "core":
            continue
        used = {}
        for (x, b), row in pairs.items():
            if x == a and b == "core":
                for _m, t in row["module"] | row["function"]:
                    used[t] = used.get(t, 0) + 1
        top = ", ".join(f"{t[len('assist.'):]}({n})" for t, n in sorted(used.items(), key=lambda kv: -kv[1])[:6])
        callers = {m for (x, b), row in pairs.items() if b == a and x == "core" for m, _t in row["module"] | row["function"]}
        print(f"  {a:10} {len(used):3} core modules used; {len(callers):3} core modules import it; top: {top}")


def main(argv):
    verbose = "-v" in argv
    if "--areas" in argv:
        _print_areas()
        return 0
    pkgs = [a for a in argv if a in PACKAGES] or list(PACKAGES)
    if "--edges" in argv:
        pkg = pkgs[0]
        g = build_graph(pkg)
        comps = sccs(g)
        if not comps:
            print("no cycle")
            return 0
        big = set(max(comps, key=len))
        for m in sorted(big):
            print(m, "->", ", ".join(sorted(d for d in g[m] if d in big)))
        return 0
    result = {}
    for p in pkgs:
        figures, comps = measure(p)
        result[p] = {"figures": figures, "cycles": sorted(comps, key=len, reverse=True)}
    if "--json" in argv:
        print(json.dumps(result, indent=1))
        return 0
    for p, r in result.items():
        print(p, r["figures"], "(cycles, largest, modules in cycles)")
        if verbose:
            for c in r["cycles"]:
                print("   ", len(c), ", ".join(c))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
