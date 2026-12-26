#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Run, before `git push`, the CI checks that your change can turn red.

    scripts/precheck.sh            # relevant checks for the files this branch touches
    scripts/precheck.sh --fast     # only checks that finish in < 30 s (no pytest, no tsc)
    scripts/precheck.sh --all      # every check, whatever you touched; whole pytest suites
    scripts/precheck.sh --list     # what would run, change nothing

It looks at `git diff <base>...HEAD --name-only` (plus uncommitted and untracked
files), picks the checks those files can break, and runs them from the cheapest to
the most expensive. Output is one line per check; a failure prints at most a dozen
lines of the cause. Exit code: 0 all fine (skips do not fail), 1 at least one check
failed, 2 cannot run (not a git repository, base ref missing).

It needs no network and starts no model: every check is a script of the repository,
ruff, node, pytest or git. A check whose tool is missing is reported as `skip`, never
as green. The base is `origin/main` as last fetched (no fetch is done: the conflict
check is as fresh as your last `git fetch`).

What it does NOT run: Gradle (Android tests), images, the full pytest suites (unless
--all), gitleaks (unless installed). CI stays the judge; this only catches the cheap,
recurrent reds early. Documented in docs/dev/ci-policy.md.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

TAIL = 12  # lines of a failure shown
FAST_LIMIT = 30  # seconds: --fast timeout per check


# ---------------------------------------------------------------- helpers
def sh(cmd: list[str], cwd: Path, env: dict | None = None, timeout: int = 300) -> tuple[int, str]:
    e = dict(os.environ)
    e.update(env or {})
    try:
        p = subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"
    except FileNotFoundError as ex:
        return 127, str(ex)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def git(root: Path, *args: str) -> tuple[int, str]:
    return sh(["git", *args], root, timeout=60)


@dataclass
class Result:
    status: str  # ok | fail | skip
    detail: list[str] = field(default_factory=list)


@dataclass
class Ctx:
    root: Path
    base: str
    files: list[str]  # changed paths (relative), may include deleted ones
    mode: str  # default | fast | all
    py: str = sys.executable or "python3"

    def exists(self, rel: str) -> bool:
        return (self.root / rel).exists()

    def live(self) -> list[str]:
        return [f for f in self.files if (self.root / f).is_file()]

    def touched(self, *prefixes: str, suffix: str | tuple = "") -> list[str]:
        return [f for f in self.files if any(p == "" or f == p or f.startswith(p.rstrip("/") + "/") for p in prefixes)
                and f.endswith(suffix or "")]


def tail(out: str, n: int = TAIL) -> list[str]:
    lines = [ln.rstrip() for ln in out.strip().splitlines() if ln.strip()]
    return lines[-n:]


def py_script(ctx: Ctx, script: str, *args: str, timeout: int = 120, env: dict | None = None) -> Result:
    if not ctx.exists(script):
        return Result("skip", [f"{script} not in this checkout"])
    rc, out = sh([ctx.py, script, *args], ctx.root, env=env, timeout=timeout)
    return Result("ok" if rc == 0 else "fail", [] if rc == 0 else tail(out))


def node_script(ctx: Ctx, *args: str, timeout: int = 120, env: dict | None = None) -> Result:
    node = shutil.which("node")
    if not node:
        return Result("skip", ["node not installed"])
    if not ctx.exists(args[-1] if args[0] == "--test" else args[0]):
        return Result("skip", ["script not in this checkout"])
    rc, out = sh([node, *args], ctx.root, env=env, timeout=timeout)
    return Result("ok" if rc == 0 else "fail", [] if rc == 0 else tail(out))


# ---------------------------------------------------------------- checks
def c_conflict(ctx: Ctx) -> Result:
    rc, out = git(ctx.root, "merge-tree", "--write-tree", "--name-only", "--no-messages", ctx.base, "HEAD")
    if rc == 0:
        _, behind = git(ctx.root, "rev-list", "--count", f"HEAD..{ctx.base}")
        n = behind.strip()
        return Result("ok", [f"clean merge; {n} commit(s) of {ctx.base} not in your branch"] if n not in ("", "0") else [])
    if rc == 1:
        names = [ln for ln in out.splitlines()[1:] if ln.strip()]
        return Result("fail", [f"conflicts with {ctx.base} in {len(names)} file(s):", *names[:TAIL],
                               f"fix: git rebase {ctx.base} (or merge it) and resolve"])
    return Result("skip", [f"merge-tree could not run (rc {rc}): " + " ".join(tail(out, 2))])


def _load_commit_check(ctx: Ctx):
    p = ctx.root / ".github/scripts/commit-check.py"
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location("commit_check_local", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def c_commit_hygiene(ctx: Ctx) -> Result:
    """CI's commit-check rules a, b, c, d (session link, Co-Authored-By, personal e-mail, Assisted-by) on the local commits."""
    mod = _load_commit_check(ctx)
    if mod is None:
        return Result("skip", ["commit-check.py not in this checkout"])
    try:
        commits = mod.git_commits(ctx.base, "HEAD")  # runs in the cwd = repo root (see main)
    except Exception as ex:  # pragma: no cover
        return Result("skip", [f"cannot read commits: {ex}"])
    _, me = git(ctx.root, "config", "user.email")
    _, url = git(ctx.root, "remote", "get-url", "origin")
    m = re.search(r"github\.com[:/]([^/]+)/", url)
    owner = m.group(1) if m else "owner"
    for c in commits:  # the author of these commits is you: apply rule c as CI would for the owner
        if me.strip() and c["author_email"] == me.strip():
            c["author_login"] = owner
    errs, warns = mod.hygiene(commits, "", "", owner)
    notes = [f"warning: {w}" for w in warns]
    if errs:
        return Result("fail", [*errs, *notes][:TAIL])
    return Result("ok", notes[:3])


def c_spec(ctx: Ctx) -> Result:
    r = py_script(ctx, "scripts/spec-sections.py")
    if r.status == "fail":  # errors first: the warnings (heading in another file) bury them
        rc, out = sh([ctx.py, "scripts/spec-sections.py"], ctx.root)
        errs = [ln.replace("::error ", "") for ln in out.splitlines() if "::error" in ln]
        return Result("fail", errs[:TAIL] or r.detail)
    if r.status == "ok":  # warnings (heading in the wrong file) on files you touched
        rc, out = sh([ctx.py, "scripts/spec-sections.py"], ctx.root)
        mine = [ln for ln in out.splitlines() if "::warning" in ln and any(f in ln for f in ctx.files)]
        if mine:
            return Result("ok", ["warning: " + ln.split("::warning ", 1)[-1] for ln in mine[:5]])
    return r


def c_pin(ctx: Ctx) -> Result:
    return py_script(ctx, ".github/scripts/pin-check.py")


def c_runner_guard(ctx: Ctx) -> Result:
    r = py_script(ctx, ".github/scripts/runner-guard-check.py", "--selftest")
    return r if r.status != "ok" else py_script(ctx, ".github/scripts/runner-guard-check.py")


def c_licence(ctx: Ctx) -> Result:
    return py_script(ctx, ".github/scripts/licence-check.py", "--offline")


def c_spdx(ctx: Ctx) -> Result:
    files = ctx.live()
    return py_script(ctx, "scripts/spdx-headers.py", "--check", *files) if files else Result("ok")


def c_prompt_lang(ctx: Ctx) -> Result:
    return py_script(ctx, ".github/scripts/prompt-language-check.py")


def c_assistant_name(ctx: Ctx) -> Result:
    return py_script(ctx, ".github/scripts/assistant-name-check.py")


def c_model_name(ctx: Ctx) -> Result:
    return py_script(ctx, ".github/scripts/model-name-check.py")


def c_word_guard(ctx: Ctx) -> Result:
    return py_script(ctx, "scripts/word-guard.py", "--base", ctx.base)


def c_env_docs(ctx: Ctx) -> Result:
    return py_script(ctx, "scripts/env-audit.py", "--check")


def c_old_names(ctx: Ctx) -> Result:
    return py_script(ctx, "tests/test_old_service_names.py")


def c_migrations(ctx: Ctx) -> Result:
    return py_script(ctx, "scripts/migrations_gate.py", "--base", ctx.base)


def c_i18n_lint(ctx: Ctx) -> Result:
    return node_script(ctx, "scripts/i18n-lint.mjs")


def c_i18n_central(ctx: Ctx) -> Result:
    for args in (("scripts/i18n-generate.mjs", "--roundtrip"), ("scripts/i18n-check.mjs",), ("--test", "scripts/i18n.test.mjs")):
        r = node_script(ctx, *args)
        if r.status != "ok":
            return r
    return Result("ok")


def c_ui_lint(ctx: Ctx) -> Result:
    return node_script(ctx, "scripts/ui-lint.mjs")


def c_dashboard_tests(ctx: Ctx) -> Result:
    # TZ=UTC: the runners are UTC, a host in Europe/Rome hides (or invents) time-dependent reds
    if not list((ctx.root / "eri-brain-dashboard/tests").glob("*.test.mjs")):
        return Result("skip", ["no eri-brain-dashboard/tests"])
    return _dash(ctx)


def _dash(ctx: Ctx) -> Result:
    node = shutil.which("node")
    if not node:
        return Result("skip", ["node not installed"])
    tests = sorted(str(p.relative_to(ctx.root)) for p in (ctx.root / "eri-brain-dashboard/tests").glob("*.test.mjs"))
    rc, out = sh([node, "--test", "--test-concurrency=2", *tests], ctx.root, env={"TZ": "UTC"}, timeout=180)
    if rc == 0:
        return Result("ok")
    fails = [ln.strip() for ln in out.splitlines() if ln.lstrip().startswith("✖") and "(" in ln][:TAIL]
    return Result("fail", fails or tail(out))


def _ruff_cmd(ctx: Ctx) -> list[str] | None:
    if shutil.which("ruff"):
        return ["ruff"]
    rc, _ = sh([ctx.py, "-m", "ruff", "--version"], ctx.root, timeout=20)
    return [ctx.py, "-m", "ruff"] if rc == 0 else None


def c_ruff(ctx: Ctx) -> Result:
    cmd = _ruff_cmd(ctx)
    if not cmd:
        return Result("skip", ["ruff not installed (CI pins ruff==0.14.2: pip install ruff==0.14.2)"])
    if not ctx.exists(".github/ruff.toml"):
        return Result("skip", [".github/ruff.toml not in this checkout"])
    files = [f for f in ctx.live() if f.endswith(".py")]
    if ctx.mode == "all" or any(f.endswith("ruff.toml") for f in ctx.files):
        files = ["."]
    if not files:
        return Result("skip", ["no python file touched"])
    rc, out = sh([*cmd, "check", "--config", ".github/ruff.toml", "--no-cache", "--output-format=concise", *files], ctx.root, timeout=120)
    return Result("ok" if rc == 0 else "fail", [] if rc == 0 else tail(out))


# Android ratchet: a Python port of NoHardCodedStringsTest (same regexes, same rules),
# for when Gradle is not available. Gradle remains the authority.
_LIT = re.compile(r'"((?:[^"\\]|\\.)*)"')
_WORD = "A-Za-zÀ-ÖØ-öø-ÿ"
_SENT = re.compile(rf"[{_WORD}]{{2,}} +[{_WORD}]{{2,}}|[À-ÖØ-öø-ÿ]")
_SKIP = ("i18n-ok", "Log.", "error(", "require(")


def _kt_hits(path: Path):
    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        t = line.strip()
        if t.startswith(("//", "*", "/*", "import ")) or any(s in line for s in _SKIP):
            continue
        code = line.split(" // ", 1)[0]
        for m in _LIT.finditer(code):
            if _SENT.search(m.group(1)):
                yield n, t, m.group(1)


def c_android_ratchet(ctx: Ctx) -> Result:
    notes: list[str] = []
    bad: list[str] = []
    app = "apps/brain-android/androidApp"
    if ctx.mode == "all" or ctx.touched(f"{app}/src/main/kotlin", f"{app}/src/test/resources/i18n-baseline.txt"):
        src = ctx.root / app / "src/main/kotlin"
        bl = ctx.root / app / "src/test/resources/i18n-baseline.txt"
        if src.is_dir() and bl.is_file():
            base = {ln for ln in bl.read_text().splitlines() if ln.strip() and not ln.startswith("#")}
            found = set()
            for f in src.rglob("*.kt"):
                rel = f.relative_to(src).as_posix()
                found |= {f"{rel}:{lit}" for _, _, lit in _kt_hits(f)}
            bad += [f"{app}: new hard-coded text (move to res/values en+it, or `// i18n-ok: reason`): {x}" for x in sorted(found - base)]
            bad += [f"{app}: baseline entry no longer present, delete it: {x}" for x in sorted(base - found)]
    onb = "apps/brain-android/core/onboarding"
    if ctx.mode == "all" or ctx.touched(f"{onb}/src"):
        for sub in ("commonMain", "iosMain", "androidMain"):
            for f in (ctx.root / onb / "src" / sub / "kotlin").rglob("*.kt"):
                bad += [f"{onb}: {f.name}:{n}: hard-coded text: {t[:80]}" for n, t, _ in _kt_hits(f)]
    if not bad and not (ctx.root / app).is_dir():
        return Result("skip", ["no Android sources in this checkout"])
    notes.append("grep port of NoHardCodedStringsTest; Gradle not run") if not bad else None
    return Result("fail", bad[:TAIL]) if bad else Result("ok", notes)


def c_privacy(ctx: Ctx) -> Result:
    eng = "scripts/privacy-guard/privacy_guard.py"
    if not ctx.exists(eng):
        return Result("skip", [f"{eng} not in this checkout"])
    # as CI: the engine and the config as they are on the base, so a PR that edits them is judged by the old ones
    rc, src = git(ctx.root, "show", f"{ctx.base}:{eng}")
    tmp = None
    engine = ctx.root / eng
    if rc == 0:
        tmp = Path(tempfile.mkdtemp(prefix="precheck-")) / "privacy_guard.py"
        tmp.write_text(src)
        engine = tmp
    cmd = [ctx.py, str(engine), "scan", "--range", f"{ctx.base}..HEAD", "--action", "merge"]
    if git(ctx.root, "cat-file", "-e", f"{ctx.base}:.privacy-guard.json")[0] == 0:
        cmd += ["--config-rev", ctx.base]
    notes: list[str] = []
    if shutil.which("gitleaks"):
        cmd.append("--require-gitleaks")
    else:
        cmd.append("--no-gitleaks")
        notes.append("gitleaks not installed: personal-data patterns checked, secrets scan left to CI")
    try:
        rc, out = sh(cmd, ctx.root, env={"PRIVACY_GUARD_FINGERPRINTS": os.environ.get("PRIVACY_GUARD_FINGERPRINTS", "/nonexistent")}, timeout=120)
    finally:
        if tmp:
            shutil.rmtree(tmp.parent, ignore_errors=True)
    out = "\n".join(ln for ln in out.splitlines() if "personal blocklist not found" not in ln)
    return Result("ok", notes) if rc == 0 else Result("fail", tail(out))


# ---- pytest, mapped from touched files to the suite that owns them
SUITES = {  # top dir of a touched file -> (cwd, prefix to strip, extra env)
    "packages": ("packages", "packages/", {}),
    "tests": ("tests", "tests/", {"PYTHONPATH": "../shared"}),
    "integrations": ("integrations/hermes", "integrations/hermes/", {}),
}
TEST_RE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")


def _suite_of(ctx: Ctx, f: str):
    top = f.split("/", 1)[0]
    if top == "integrations" and not f.startswith("integrations/hermes/"):
        return None
    if top in SUITES:
        cwd, strip, env = SUITES[top]
        return cwd, strip, env
    if "/" in f and (ctx.root / top / "tests").is_dir() or top in ("eri-brain-ingest", "eri-rag-api"):
        return top, top + "/", {}
    return None


def c_pytest(ctx: Ctx) -> Result:
    if sh([ctx.py, "-c", "import pytest"], ctx.root, timeout=20)[0] != 0:
        return Result("skip", ["pytest not installed"])
    plan: dict[str, tuple[set[str], dict, bool]] = {}
    for f in ctx.files:
        if not f.endswith(".py"):
            continue
        s = _suite_of(ctx, f)
        if not s:
            continue
        cwd, strip, env = s
        targets, _, whole = plan.setdefault(cwd, (set(), env, False))
        if (ctx.root / f).is_file() and TEST_RE.search(f):
            targets.add(f[len(strip):])
        elif (ctx.root / f).is_file():  # source: its test_<stem>.py, if there is one
            for t in (ctx.root / cwd).rglob(f"test_{Path(f).stem}.py"):
                targets.add(t.relative_to(ctx.root / cwd).as_posix())
        if ctx.mode == "all":
            plan[cwd] = (targets, env, True)
    if not plan:
        return Result("skip", ["no python file with a pytest suite touched"])
    problems: list[str] = []
    ran = 0
    for cwd, (targets, env, whole) in sorted(plan.items()):
        if whole:
            args = ["tests"] if (ctx.root / cwd / "tests").is_dir() else ["."]
        elif targets:
            args = sorted(targets)
        else:
            continue
        rc, out = sh([ctx.py, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider", *args], ctx.root / cwd,
                     env={"TZ": "UTC", **env}, timeout=900 if ctx.mode == "all" else 300)
        ran += 1
        if rc == 0:
            continue
        if re.search(r"ModuleNotFoundError|No module named|ImportError", out) and rc in (2, 4):
            problems.append(f"{cwd}: dependencies missing locally (pip install -r .github/requirements-ci.txt): skipped")
            continue
        problems += [f"{cwd}:", *["  " + ln for ln in tail(out, 8)]]
        return Result("fail", problems[:TAIL])
    if ran == 0:
        return Result("skip", ["touched sources have no mapped test_<name>.py (use --all for the whole suite)"])
    return Result("skip", problems) if problems and ran == len(problems) else Result("ok", problems)


def c_node_tests(ctx: Ctx) -> Result:
    """Touched *.test.mjs outside the dashboard (the dashboard has its own, whole-suite check)."""
    t = [f for f in ctx.live() if f.endswith(".test.mjs") and not f.startswith(("eri-brain-dashboard/tests/", "scripts/i18n.test"))]
    if not t:
        return Result("skip", ["no other node test touched"])
    return node_script(ctx, "--test", *t, timeout=120, env={"TZ": "UTC"})


def c_eri_pi(ctx: Ctx) -> Result:
    d = ctx.root / "apps" / "eri-cli"
    if not (d / "node_modules").is_dir():
        return Result("skip", ["apps/eri-cli/node_modules missing (npm ci there to enable; CI runs tsc + node --test)"])
    npm = shutil.which("npm")
    if not npm:
        return Result("skip", ["npm not installed"])
    rc, out = sh([npm, "run", "--silent", "test" if ctx.mode == "all" else "lint"], d, timeout=600)
    return Result("ok" if rc == 0 else "fail", [] if rc == 0 else tail(out))


# ---------------------------------------------------------------- registry
@dataclass
class Check:
    name: str
    order: float  # rough seconds; also the run order
    fast: bool
    relevant: Callable[[Ctx], bool]
    run: Callable[[Ctx], Result]
    why: str = ""


def _any(ctx: Ctx, *prefixes: str, suffix: str | tuple = "") -> bool:
    return bool(ctx.touched(*prefixes, suffix=suffix))


WORKFLOWISH = (".github", "docker-compose.yml", "docker-compose.dev.yml", "scripts/precheck")
DEPFILES = ("requirements", "package.json", "package-lock.json", "go.mod", "Dockerfile", "pyproject.toml", "THIRD_PARTY_NOTICES.md", "gradle", "Cargo.toml", ".toml")


def _deps_touched(ctx: Ctx) -> bool:
    return any(f.startswith(".github/") or f.endswith(DEPFILES) or "Dockerfile" in f or f.endswith("libs.versions.toml") for f in ctx.files)


CHECKS: list[Check] = [
    Check("conflict-main", 0.2, True, lambda c: True, c_conflict, "merge-tree against the base"),
    Check("commit-hygiene", 0.3, True, lambda c: True, c_commit_hygiene, "no session link / Co-Authored-By / personal e-mail"),
    Check("spec-sections", 0.3, True, lambda c: _any(c, "docs/brain-assist"), c_spec, "duplicate section numbers, file/heading"),
    Check("prompt-language", 0.3, True, lambda c: _any(c, "brain-assist", ".github/scripts") or any("-agent/" in f for f in c.files), c_prompt_lang, "English prompts"),
    Check("assistant-name", 0.3, True, lambda c: _any(c, "brain-assist", ".github/scripts"), c_assistant_name, "assistant name where it speaks (baseline only shrinks)"),
    Check("model-name", 0.3, True, lambda c: _any(c, ".github/scripts") or _any(c, "", suffix=(".kt", ".kts", ".rs", ".ts", ".tsx", ".json")), c_model_name, "no literal model names (Kotlin/Rust/TS/JSON)"),
    Check("runner-guard", 0.5, True, lambda c: _any(c, ".github/workflows", ".github/scripts/runner-guard"), c_runner_guard, "runs-on rules in workflows"),
    Check("pin-check", 0.5, True, lambda c: _deps_touched(c) or _any(c, "docker-compose", suffix=".yml"), c_pin, "floating versions"),
    Check("licence-check", 1, True, lambda c: _deps_touched(c) or _any(c, "apps/brain-android", suffix=(".toml", ".kts")), c_licence, "dependencies listed in THIRD_PARTY_NOTICES"),
    Check("spdx-headers", 0.5, True, lambda c: bool(c.live()), c_spdx, "SPDX-License-Identifier in new source files"),
    Check("word-guard", 0.5, True, lambda c: True, c_word_guard, "the former name does not spread (baseline only shrinks)"),
    Check("env-documented", 7, True, lambda c: True, c_env_docs, "every environment variable the code or compose reads is documented"),
    Check("old-service-names", 0.5, True, lambda c: True, c_old_names, "the mem0-* service names do not come back (SPEC 947)"),
    Check("migrations-gate", 0.5, True, lambda c: _any(c, "packages/brain_core/db", "scripts/migrations"), c_migrations, "reversible migrations"),
    Check("i18n-lint", 1, True, lambda c: _any(c, "eri-brain-dashboard", "scripts/i18n"), c_i18n_lint, "dashboard keys, dynamic keys"),
    Check("i18n-central", 1, True, lambda c: _any(c, "eri-brain-dashboard/locales", "i18n", "scripts/i18n"), c_i18n_central, "roundtrip + i18n-check + its tests"),
    Check("ui-lint", 1, True, lambda c: _any(c, "eri-brain-dashboard", "scripts/ui-lint"), c_ui_lint, "dashboard UI rules + baseline"),
    Check("ruff", 2, True, lambda c: _any(c, "", suffix=".py") or _any(c, ".github/ruff.toml"), c_ruff, "ruff with .github/ruff.toml"),
    Check("android-ratchet", 2, True, lambda c: _any(c, "apps/brain-android", suffix=(".kt", "i18n-baseline.txt")), c_android_ratchet, "NoHardCodedStringsTest port"),
    Check("privacy-guard", 3, True, lambda c: True, c_privacy, "personal data / secrets in the commits"),
    Check("dashboard-tests", 5, True, lambda c: _any(c, "eri-brain-dashboard", "brain-assist", "scripts/i18n", "docs/brain-assist"), c_dashboard_tests, "node --test (assist-allowlist, time-dependent tests, TZ=UTC)"),
    Check("node-tests", 5, True, lambda c: any(f.endswith(".test.mjs") for f in c.files), c_node_tests, "touched node tests"),
    Check("pytest", 60, False, lambda c: _any(c, "", suffix=".py"), c_pytest, "touched test files + test_<module>.py of touched sources (TZ=UTC)"),
    Check("eri-pi", 90, False, lambda c: _any(c, "apps/eri-cli"), c_eri_pi, "tsc (--all: build + node tests)"),
]


# ---------------------------------------------------------------- driver
def repo_root(start: Path) -> Path | None:
    rc, out = sh(["git", "rev-parse", "--show-toplevel"], start, timeout=20)
    return Path(out.strip()) if rc == 0 else None


def pick_base(root: Path, wanted: str | None) -> str | None:
    for ref in ([wanted] if wanted else ["origin/main", "main"]):
        if ref and git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")[0] == 0:
            return ref
    return None


def changed_files(root: Path, base: str) -> list[str]:
    seen: dict[str, None] = {}
    for args in (["diff", "--name-only", f"{base}...HEAD"], ["diff", "--name-only", "HEAD"], ["ls-files", "--others", "--exclude-standard"]):
        rc, out = git(root, *args)
        for ln in out.splitlines() if rc == 0 else []:
            if ln.strip():
                seen[ln.strip()] = None
    return list(seen)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the CI checks your change can break, before git push.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--fast", action="store_true", help="only checks that take seconds (no pytest, no tsc)")
    g.add_argument("--all", action="store_true", help="every check whatever you touched; whole pytest suites of touched dirs")
    ap.add_argument("--base", help="ref to compare with (default origin/main, then main)")
    ap.add_argument("--list", action="store_true", help="show the checks that would run and stop")
    ap.add_argument("--only", help="comma-separated check names")
    a = ap.parse_args(argv)

    root = repo_root(Path.cwd())
    if not root:
        print("precheck: not inside a git repository", file=sys.stderr)
        return 2
    os.chdir(root)
    base = pick_base(root, a.base)
    if not base:
        print("precheck: no origin/main (or main) to compare with: git fetch origin, or pass --base REF", file=sys.stderr)
        return 2
    mode = "fast" if a.fast else "all" if a.all else "default"
    ctx = Ctx(root, base, changed_files(root, base), mode)
    only = set(a.only.split(",")) if a.only else None

    plan: list[Check] = []
    for c in sorted(CHECKS, key=lambda c: c.order):
        if only and c.name not in only:
            continue
        if mode == "fast" and not c.fast:
            continue
        if mode != "all" and not c.relevant(ctx):
            continue
        plan.append(c)

    _, short = git(root, "rev-parse", "--short", base)
    _, ts = git(root, "log", "-1", "--format=%cr", base)
    print(f"precheck [{mode}] vs {base} ({short.strip()}, last commit {ts.strip()}): {len(ctx.files)} file(s) touched, {len(plan)} check(s)")
    if a.list:
        for c in plan:
            print(f"  {c.name:<16} {c.why}")
        return 0
    if not ctx.files:
        print("  nothing changed against the base.")

    counts = {"ok": 0, "fail": 0, "skip": 0}
    t_all = time.time()
    for c in plan:
        t0 = time.time()
        try:
            res = c.run(ctx)
        except Exception as ex:  # a bug in a check must not hide the others
            res = Result("fail", [f"precheck internal error: {type(ex).__name__}: {ex}"])
        dt = time.time() - t0
        counts[res.status] += 1
        label = {"ok": "ok  ", "fail": "FAIL", "skip": "skip"}[res.status]
        first = res.detail[0] if res.detail and res.status == "skip" else ""
        print(f" {label} {c.name:<16} {dt:5.1f}s {first}")
        rest = res.detail[1:] if res.status == "skip" else res.detail
        for ln in rest[:TAIL]:
            print(f"        {ln}")
    verdict = "NOT ready to push" if counts["fail"] else "ready to push"
    print(f"{counts['ok']} ok, {counts['fail']} FAIL, {counts['skip']} skip in {time.time() - t_all:.0f}s: {verdict}"
          + ("" if mode == "all" else " (CI may still find more; --all runs everything)"))
    return 1 if counts["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
