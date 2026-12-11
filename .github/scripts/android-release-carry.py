#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Partial Android release helper (used by .github/workflows/android-release.yml).

  plan   --apps "chat,note"|all --apps-json FILE   which apps to build, which to carry forward
  fetch  --app eri-chat --out DIR --exclude-tag TAG  copy the previous signed APK + R8 mapping

`plan` prints a JSON object {"build": [{"public","module"}], "carry": [{"public"}]}.
`fetch` looks through the published GitHub Releases, newest first, for the latest one that
carries `<app>-<versionName>.apk`, downloads it UNCHANGED under its original name (so
versionCode and versionName stay those of the old build) together with
`mapping-<app>-<versionName>.txt`, and prints {"tag","apk","mapping"}.
Verification of the signature happens in the workflow (apksigner), not here.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ALL = "all"


def public_name(app: str) -> str:
    """Stable public name: second-brain is published as eri-brain."""
    return "eri-brain" if app == "second-brain" else app


def plan(apps_input: str, apps_json: list) -> dict:
    entries = [{"public": public_name(a["app"]), "module": a["module"]} for a in apps_json]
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


def find_previous(app: str, releases: list):
    """releases: [{"tag": str, "assets": [names]}], newest first. -> (tag, apk, mapping|None) or None."""
    pat = re.compile(rf"^{re.escape(app)}-(\d+(?:\.\d+)*)\.apk$")
    for rel in releases:
        for name in rel["assets"]:
            m = pat.match(name)
            if m:
                mapping = f"mapping-{app}-{m.group(1)}.txt"
                return rel["tag"], name, (mapping if mapping in rel["assets"] else None)
    return None


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def list_releases(exclude_tag: str, limit: int = 40, run=gh) -> list:
    tags = [r["tagName"] for r in json.loads(run("release", "list", "--exclude-drafts", "--limit", str(limit),
                                                   "--json", "tagName")) if r["tagName"] != exclude_tag]
    out = []
    for t in tags:
        data = json.loads(run("release", "view", t, "--json", "assets"))
        out.append({"tag": t, "assets": [a["name"] for a in data["assets"]]})
    return out


def fetch(app: str, out: Path, exclude_tag: str, run=gh, releases=None) -> dict:
    releases = releases if releases is not None else list_releases(exclude_tag, run=run)
    found = find_previous(app, releases)
    if not found:
        raise LookupError(f"no previous GitHub Release carries an APK for {app}: build it (apps=all or list it) "
                          f"instead of carrying it forward")
    tag, apk, mapping = found
    out.mkdir(parents=True, exist_ok=True)
    run("release", "download", tag, "--dir", str(out), "--pattern", apk,
        *(["--pattern", mapping] if mapping else []))
    if not (out / apk).is_file() or (out / apk).stat().st_size == 0:
        raise LookupError(f"{apk} from {tag} did not download")
    return {"tag": tag, "apk": apk, "mapping": mapping}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--apps", default=ALL)
    p.add_argument("--apps-json", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--app", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--exclude-tag", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "plan":
            print(json.dumps(plan(a.apps, json.loads(Path(a.apps_json).read_text()))))
        else:
            print(json.dumps(fetch(a.app, Path(a.out), a.exclude_tag)))
    except (ValueError, LookupError, subprocess.CalledProcessError) as e:
        print(f"::error::{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
