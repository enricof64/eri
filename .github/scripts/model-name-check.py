#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Model-name ratchet for Kotlin, Rust, TypeScript and JSON (F6).

`prompt-language-check.py` stops literal model names (`local-*`, `eri-*`, `qwen…`, `claude-…`) in Python code: code asks for a
ROLE, the name is a setting. This is the same rule for the other languages, with its OWN baseline
(`model-name-baseline.txt`) so that the two lists never conflict.

A finding is a quoted string that IS a model name (the regex of the Python check, imported, not copied) on a line where the
word «model» comes before it (`model = "x"`, `"model": "x"`, `defaultModel("x")`, `models: ["a", "b"]`). Comment lines are
skipped. Exceptions: `model-name:allow` on the line (a built-in default VALUE of a setting, a registry of known models), or an
entry in the baseline. Tests, lockfiles, build output, vendored code and translation files are not scanned.

Baseline keys are `path::model:value` (no line numbers, so an unrelated edit never invalidates them). The baseline may only
shrink: a line that matches nothing fails (`stale`). `--update` rewrites it. Standard library only.
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / ".github" / "scripts" / "model-name-baseline.txt"
EXTS = (".kt", ".kts", ".rs", ".ts", ".tsx", ".json")
SKIP_PARTS = {"node_modules", "build", "dist", "target", "third-party", "tests", "test", "__tests__", "androidUnitTest",
              "androidTest", "commonTest", "jvmTest", "iosTest", "desktopTest", "fixtures", "eval", "evals", "locales",
              "i18n", "composeResources", "res", ".gradle", "docs"}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "tsconfig.json", "components.example.json"}
TEST_FILE = re.compile(r"(Test|Tests|Spec)\.kt$|\.(test|spec)\.tsx?$|_test\.rs$")
# "x", and for TypeScript also 'x' and `x` (no ${}); escaped quotes inside a string (Gradle `\"x\"`) are dropped from the value
STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`([^`$\\\n]*)`')
COMMENT = re.compile(r"^\s*(//|/\*|\*)")


def _load_python_check():
    spec = importlib.util.spec_from_file_location("prompt_language_check", ROOT / ".github" / "scripts" / "prompt-language-check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_PL = _load_python_check()
MODEL_NAME, MODEL_ALLOW = _PL.MODEL_NAME, _PL.MODEL_ALLOW


def files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    for rel in filter(None, out.split("\0")):
        p = Path(rel)
        if not rel.endswith(EXTS) or p.name in SKIP_NAMES or TEST_FILE.search(p.name) or SKIP_PARTS & set(p.parts[:-1]):
            continue
        yield ROOT / rel


def findings(path: Path):
    """(key, line number, why) of every literal model name in `path`."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return
    rel = path.relative_to(ROOT).as_posix()
    in_test = False
    prev = ""
    for n, line in enumerate(lines, 1):
        if path.suffix == ".rs" and "#[cfg(test)]" in line:
            in_test = True                     # the rest of a Rust file is its test module
        if in_test or COMMENT.match(line) or MODEL_ALLOW in line:
            if line.strip():
                prev = line
            continue
        scan = line
        for m in STRING.finditer(scan):
            if m.group(1) is None and path.suffix not in (".ts", ".tsx"):
                continue                      # single quotes / backticks are strings only in TypeScript
            v = next(g for g in m.groups() if g is not None).replace('\\"', "").strip()   # \"x\" (Gradle): the quotes are not the name
            if len(v) > 60 or not MODEL_NAME.match(v):
                continue
            before = scan[:m.start()]
            # a literal that opens its line (array or argument continuation) takes the context of the line above
            ctx = before if before.strip(" \t,[(") else prev + before
            if "model" in ctx.lower():
                yield f"{rel}::model:{v}", n, f"literal model name {v!r} (ask the role / a setting, not a name in code)"
        if line.strip():
            prev = line


def read_baseline() -> set:
    if not BASELINE.exists():
        return set()
    return {l.strip() for l in BASELINE.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}


def main() -> int:
    base = read_baseline()
    seen, bad = set(), []
    for path in files():
        for key, n, why in findings(path):
            seen.add(key)
            if key not in base:
                bad.append(f"{key.split('::')[0]}:{n}: {why}")
    if "--update" in sys.argv:
        BASELINE.write_text("# Known literal model names in Kotlin/Rust/TypeScript/JSON (ratchet: may only shrink).\n"
                            "# Own file: the Python list is prompt-language-baseline.txt. Replace the literal with a setting\n"
                            "# (or mark a built-in default VALUE with `model-name:allow`) and delete the line.\n"
                            + "".join(k + "\n" for k in sorted(seen)), encoding="utf-8")
        print(f"baseline written: {len(seen)} entries")
        return 0
    for stale in sorted(base - seen):
        bad.append(f"{BASELINE.relative_to(ROOT)}: stale baseline entry (fixed? delete the line): {stale}")
    if bad:
        print("Literal model names found (a model is chosen in Settings, never written in code; "
              "`model-name:allow` marks a built-in default value):")
        print("\n".join("  " + b for b in bad))
        return 1
    print("model-name-check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
