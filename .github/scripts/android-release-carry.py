#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Partial Android release helper (used by .github/workflows/android-release.yml).

  plan --apps "chat,note"|all --apps-json FILE   which apps to build and release

`plan` prints {"build": [{"public","module","name","tag_prefix","title"}], "carry": [{"public"}]}.
`carry` is the apps that are NOT built this time: they get no release (every app has its own
Release, tag `<tag_prefix>-<TAG>`, so an app that did not change keeps its latest one).
Why per app: Obtainium compares one version string per release with the installed versionName;
a shared release showed every unchanged app as outdated. Verification of the signature happens
in the workflow (apksigner), not here.
"""
import argparse
import json
import sys
from pathlib import Path

ALL = "all"


def public_name(app: str) -> str:
    """Stable public name: second-brain is published as eri-brain."""
    return "eri-brain" if app == "second-brain" else app


def plan(apps_input: str, apps_json: list) -> dict:
    # `"github_release": false` keeps an app out of the GitHub Releases (ERI Auto is for Google Play: SPEC 901)
    entries = [{"public": public_name(a["app"]), "module": a["module"], "name": a["name"],
                "tag_prefix": public_name(a["app"]).removeprefix("eri-"), "title": a["name"]}
               for a in apps_json if a.get("github_release", True)]
    known = {e["public"] for e in entries}
    raw = (apps_input or ALL).strip().lower()
    if raw in ("", ALL):
        wanted = known
    else:
        wanted = set()
        for tok in (t.strip() for t in raw.split(",")):
            if not tok:
                continue
            name = tok if tok.startswith("eri-") else f"eri-{tok}"
            if name not in known:
                short = sorted(k.removeprefix("eri-") for k in known)
                raise ValueError(f"unknown app '{tok}': use a comma list of {', '.join(short)} or 'all'")
            wanted.add(name)
        if not wanted:
            raise ValueError("apps lists no app: use a comma list or 'all'")
    return {
        "build": [e for e in entries if e["public"] in wanted],
        "carry": [{"public": e["public"]} for e in entries if e["public"] not in wanted],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--apps", default=ALL)
    p.add_argument("--apps-json", required=True)
    a = ap.parse_args(argv)
    try:
        print(json.dumps(plan(a.apps, json.loads(Path(a.apps_json).read_text()))))
    except ValueError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
