#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail when a workflow could run fork code on a self-hosted runner.

The runner label comes from a repository variable (`vars.CI_RUNNER`), and
variables are visible to pull requests from forks. Once the repository is
public, an unguarded `runs-on: ${{ fromJSON(vars.CI_RUNNER ...) }}` would run a
stranger's code on the maintainer's machine. The accepted form is

    runs-on: ${{ fromJSON((github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository) && vars.CI_RUNNER || '"ubuntu-24.04"') }}

(fork PRs fall back to a GitHub-hosted runner). Rules, per workflow file:

  * `pull_request_target` is forbidden (it runs with secrets and a write token);
  * a literal `self-hosted` label in `runs-on` is forbidden: use the variable
    with the guard above;
  * a `runs-on` that reads `vars.<NAME>` must contain the guard, unless the file
    has no `pull_request` and no `workflow_call` trigger (nothing from a fork
    can start it: push/tag/schedule/dispatch on a fork run in the fork's own
    context, with the fork's variables).

    python3 .github/scripts/runner-guard-check.py            # whole repository
    python3 .github/scripts/runner-guard-check.py --selftest
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = "github.event.pull_request.head.repo.full_name == github.repository"


def check(name: str, text: str) -> list[str]:
    errors: list[str] = []
    lines = [(i, l) for i, l in enumerate(text.splitlines(), 1) if not l.lstrip().startswith("#")]
    body = "\n".join(l for _, l in lines)
    if re.search(r"^\s*pull_request_target\s*:", body, re.M):
        errors.append(f"{name}: pull_request_target is forbidden (secrets + write token on fork code)")
    reachable = bool(re.search(r"^\s*(pull_request|workflow_call)\s*:", body, re.M))
    for i, l in lines:
        m = re.match(r"\s*runs-on:\s*(.*)$", l)
        if not m:
            continue
        val = m.group(1)
        if re.search(r"self-hosted", val):
            errors.append(f"{name}:{i}: literal self-hosted label in runs-on; use the guarded vars.CI_RUNNER form")
        elif re.search(r"\bvars\.", val) and reachable and GUARD not in val:
            errors.append(f"{name}:{i}: runs-on reads a variable without the fork guard ({GUARD})")
    return errors


def selftest() -> int:
    good = "on:\n  pull_request:\njobs:\n  a:\n    runs-on: ${{ fromJSON(%s && vars.CI_RUNNER || 'x') }}\n" % GUARD
    bad = "on:\n  pull_request:\njobs:\n  a:\n    runs-on: ${{ fromJSON(vars.CI_RUNNER || 'x') }}\n"
    called = bad.replace("pull_request:", "workflow_call:")
    sched = bad.replace("pull_request:", "schedule:")
    lit = "on:\n  push:\njobs:\n  a:\n    runs-on: [self-hosted, x]\n"
    target = "on:\n  pull_request_target:\njobs:\n  a:\n    runs-on: ubuntu-24.04\n"
    assert not check("g", good)
    assert check("b", bad) and check("c", called) and check("l", lit) and check("t", target)
    assert not check("s", sched)
    print("runner-guard-check: selftest ok")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    errors: list[str] = []
    files = sorted((ROOT / ".github/workflows").glob("*.y*ml"))
    for f in files:
        errors += check(f.relative_to(ROOT).as_posix(), f.read_text())
    for e in errors:
        print(f"::error title=runner-guard::{e}")
    print(f"runner-guard-check: {len(files)} workflow(s), {len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
