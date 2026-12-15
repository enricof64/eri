# SPDX-License-Identifier: MPL-2.0
"""Does every module an image's entry point imports exist INSIDE the image?

Runs inside the built image, fed on stdin by .github/scripts/image-smoke.sh:

    docker run -i --rm --network none --entrypoint python IMAGE - [--path DIR] [--optional NAME] MODULE...

`--optional NAME` declares a third-party module the image may legitimately
lack (an opt-in extra, e.g. eri-brain-ingest's extract_msg behind INGEST_EXTRAS).

`--path` adds a directory the service puts on sys.path itself at start-up
(eri-brain-api, eri-brain-ingest and eri-rag-api insert /app/packages).

It never executes the service, so it works for services that connect to a
database at import time (eri-brain-api). It reads the entry module, follows every
import that lands on a file of the service itself (anything outside the stdlib
and site-packages), and checks that each imported module resolves. Top-level
names go through importlib.util.find_spec, which does not run any code; dotted
names below one of the service's packages are resolved on disk, so not even a
package __init__ is executed.

That is the check that would have stopped eri-brain-api on 2026-10-20: server.py
did `import app_login`, the Dockerfile did not COPY app_login.py, and the
container crash-looped on ModuleNotFoundError while every test (run from the
source tree) was green.

Imports inside a `try:` that handles ImportError/ModuleNotFoundError/Exception
are optional by construction and are skipped, as are `if TYPE_CHECKING:` blocks.

Exit 0 = everything resolves; exit 1 = the missing modules, on stderr.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys
import sysconfig

OPTIONAL = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}
SYSTEM = tuple(
    os.path.realpath(p)
    for p in {sysconfig.get_path(k) for k in ("stdlib", "platstdlib", "purelib", "platlib")}
    if p
)
EXTERNAL = "external"


def ours(path: str | None) -> bool:
    return bool(path) and not os.path.realpath(path).startswith(SYSTEM)


def resolve(name: str):
    """EXTERNAL, None (missing) or (source file or None, package dirs or [])."""
    parts = name.split(".")
    try:
        s = importlib.util.find_spec(parts[0])
    except (ImportError, ValueError):
        s = None
    if s is None:
        return None
    locs = list(s.submodule_search_locations or [])
    origin = s.origin if s.origin and s.origin.endswith(".py") else None
    if not (ours(origin) or any(ours(p) for p in locs)):
        return EXTERNAL  # stdlib, site-packages, builtins, frozen
    for part in parts[1:]:
        for loc in locs:
            if os.path.isfile(f := os.path.join(loc, part + ".py")):
                origin, locs = f, []
                break
            if os.path.isdir(d := os.path.join(loc, part)):
                init = os.path.join(d, "__init__.py")
                origin, locs = (init if os.path.isfile(init) else None), [d]
                break
        else:
            return None
    return origin, locs


def optional_ranges(tree: ast.AST) -> list[tuple[int, int]]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            for h in node.handlers:
                if h.type is None:
                    names = {"BaseException"}
                elif isinstance(h.type, ast.Name):
                    names = {h.type.id}
                elif isinstance(h.type, ast.Tuple):
                    names = {e.id for e in h.type.elts if isinstance(e, ast.Name)}
                else:
                    names = set()
                if OPTIONAL & names:
                    out.append((node.lineno, max(b.end_lineno or b.lineno for b in node.body)))
                    break
        elif isinstance(node, ast.If):
            t = node.test
            if getattr(t, "id", None) == "TYPE_CHECKING" or getattr(t, "attr", None) == "TYPE_CHECKING":
                out.append((node.lineno, max(b.end_lineno or b.lineno for b in node.body)))
    return out


def imports_of(path: str, package: str):
    """(module, line, required). `from m import x` yields m (required) and
    m.x (not required: x is usually an attribute, not a submodule)."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    skip = optional_ranges(tree)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if any(a <= node.lineno <= b for a, b in skip):
            continue
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name, node.lineno, True
            continue
        if node.level:
            base = package.split(".") if package else []
            if node.level > 1:
                base = base[: len(base) - node.level + 1]
            mod = ".".join(base + ([node.module] if node.module else []))
        else:
            mod = node.module or ""
        if mod:
            yield mod, node.lineno, True
        for a in node.names:
            if a.name != "*":
                yield (f"{mod}.{a.name}" if mod else a.name), node.lineno, False


def main(argv: list[str]) -> int:
    entries, optional = [], set()
    args = iter(argv)
    for a in args:
        if a == "--path":
            sys.path.insert(0, next(args))
        elif a == "--optional":
            optional.add(next(args))
        else:
            entries.append(a)
    sys.path.insert(0, os.getcwd())
    seen: set[str] = set()
    own: set[str] = set()
    missing: list[str] = []
    todo = [(e, "<entry point>", 0, True) for e in entries]
    while todo:
        name, where, line, required = todo.pop()
        if name in seen:
            continue
        r = resolve(name)
        if r is None:
            if required and name.split(".")[0] not in optional:
                missing.append(f"{name}  (imported at {where}:{line})")
            continue
        seen.add(name)
        if r == EXTERNAL:
            continue
        own.add(name)
        origin, locs = r
        if not origin:
            continue  # namespace package
        pkg = name if locs else name.rpartition(".")[0]
        for mod, ln, req in imports_of(origin, pkg):
            todo.append((mod, origin, ln, req))
            parts = mod.split(".")
            for i in range(1, len(parts)):
                todo.append((".".join(parts[:i]), origin, ln, req or i < len(parts) - 1))
    if missing:
        print("MISSING from the image (ModuleNotFoundError at start-up):", file=sys.stderr)
        for m in sorted(set(missing)):
            print("  - " + m, file=sys.stderr)
        return 1
    print(f"imports ok: {len(seen)} modules resolve, {len(own)} of them the service's own")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
