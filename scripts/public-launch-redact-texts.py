#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Find and fix private details in the TEXT of pull requests, comments and releases.

A public repository publishes more than the code: every PR title/body/comment
and every release note becomes readable too. The privacy guard only looks at
commits, so this tool runs the same rules (scripts/privacy-guard) over those
texts.  Runbook: docs/dev/going-public.md.

  public-launch-redact-texts.py scan                    report only (category -> PR/release numbers)
  public-launch-redact-texts.py fix --pr 240 700        show what would change (DRY RUN, default)
  public-launch-redact-texts.py fix --pr 240 --apply    edit the PR body on GitHub (external action!)
  public-launch-redact-texts.py fix --release v1.0.12 --apply

Output never contains a matched value: only rule names, counts, numbers and
line numbers. The original text of every edited body is saved first in
--backup-dir (default ./redact-backup, keep it OUTSIDE the repository) so an
edit can be undone with `gh pr edit N --body-file <backup>`.

Substitutions (generic, no personal value in this file):
  claude.ai session links   -> removed
  *.ts.net host names       -> <tailnet-host>
  RFC 1918 / CGNAT IPv4     -> 192.0.2.1 (documentation range)
  /mnt/user, /mnt/cache ... -> <host-path>
  --extra 'REGEX=>REPLACEMENT' for the cases only you know (for instance your
  own domain); repeatable. Whatever the personal blocklist still flags after
  the substitutions is listed as "needs a manual edit".
Edits to a closed/merged PR body do not touch the code, the history or the
merge. Comments: edit by hand in the web UI (the tool lists them).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "privacy-guard"))
import privacy_guard as pg  # noqa: E402

REPO = "enricof64/eri"
SUBS = [
    ("session-link", re.compile(r"https?://claude\.ai/code/\S+|session_[0-9A-Za-z]{8,}"), ""),
    ("tailnet-host", re.compile(r"[\w*.-]*\.ts\.net\b"), "<tailnet-host>"),
    ("private-ip", re.compile(r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}"
                              r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})\b"), "192.0.2.1"),
    ("host-path", re.compile(r"/mnt/(?:user|cache|disk\d+|pool)[A-Za-z0-9_./-]*"), "<host-path>"),
]


def gh(*args: str, data: str | None = None) -> str:
    p = subprocess.run(["gh", *args], input=data, capture_output=True, text=True)
    if p.returncode:
        sys.exit(f"gh {' '.join(args[:3])} failed: {p.stderr.strip()[:200]}")
    return p.stdout


def api_all(path: str) -> list:
    out = gh("api", "--paginate", path)
    # --paginate prints one JSON array per page
    dec, i, items = json.JSONDecoder(), 0, []
    while i < len(out):
        while i < len(out) and out[i].isspace():
            i += 1
        if i >= len(out):
            break
        obj, i = dec.raw_decode(out, i)
        items.extend(obj)
    return items


def findings(label: str, text: str, cfg, bl, extra) -> set[str]:
    rules = {f.rule for f in pg.scan_text(label, text, cfg, bl)}
    for name, rx, _ in SUBS:
        if name in ("host-path", "private-ip"):
            continue  # the guard's own rules (above) decide: it allows the generic Unraid paths
        if rx.search(text):
            rules.add("text:" + name)
    for i, (rx, _) in enumerate(extra):
        if rx.search(text):
            rules.add(f"text:extra{i + 1}")
    return rules


def cmd_scan(cfg, bl, extra) -> int:
    units = []
    for p in api_all(f"repos/{REPO}/pulls?state=all&per_page=100"):
        units += [("PR", p["number"], "title", p["title"] or ""), ("PR", p["number"], "body", p["body"] or "")]
    for c in api_all(f"repos/{REPO}/issues/comments?per_page=100"):
        units.append(("PR-comment", int(c["issue_url"].rsplit("/", 1)[1]), "comment", c["body"] or ""))
    for c in api_all(f"repos/{REPO}/pulls/comments?per_page=100"):
        units.append(("PR-review-comment", int(c["pull_request_url"].rsplit("/", 1)[1]), "comment", c["body"] or ""))
    for r in api_all(f"repos/{REPO}/releases?per_page=100"):
        units += [("release", r["tag_name"], "name", r["name"] or ""), ("release", r["tag_name"], "notes", r["body"] or "")]
        units += [("release", r["tag_name"], "asset", a["name"]) for a in r["assets"]]
    hits: dict[tuple[str, str], set] = {}
    for kind, ident, part, text in units:
        for rule in findings(f"{kind}:{ident}:{part}", text, cfg, bl, extra):
            hits.setdefault((kind, rule), set()).add(ident)
    if not hits:
        print("clean: no finding in PR texts, comments, release notes and asset names")
        return 0
    for (kind, rule), ids in sorted(hits.items()):
        print(f"{kind:18} {rule:24} {len(ids):3}  {sorted(ids, key=str)}")
    return 1


def redact(text: str, extra) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for name, rx, rep in SUBS:
        text, n = rx.subn(rep, text)
        if n:
            counts[name] = n
    for i, (rx, rep) in enumerate(extra):
        text, n = rx.subn(rep, text)
        if n:
            counts[f"extra{i + 1}"] = n
    return text, counts


def cmd_fix(args, cfg, bl, extra) -> int:
    todo = [("pr", str(n)) for n in args.pr] + [("release", t) for t in args.release]
    if not todo:
        sys.exit("give at least one --pr N or --release TAG")
    os.makedirs(args.backup_dir, exist_ok=True)
    rc = 0
    for kind, ident in todo:
        old = (json.loads(gh("pr", "view", ident, "--repo", REPO, "--json", "body")) if kind == "pr"
               else json.loads(gh("release", "view", ident, "--repo", REPO, "--json", "body")))["body"] or ""
        new, counts = redact(old, extra)
        left = findings(f"{kind}:{ident}", new, cfg, bl, extra)
        print(f"{kind} {ident}: {counts or 'nothing to substitute'}"
              + (f"; STILL FLAGGED after substitution: {sorted(left)} -> needs a manual edit" if left else ""))
        if left:
            rc = 1
        if new == old:
            continue
        if not args.apply:
            print("   dry run: would edit this body (re-run with --apply)")
            continue
        backup = os.path.join(args.backup_dir, f"{kind}-{ident}.md")
        with open(backup, "w", encoding="utf-8") as f:
            f.write(old)
        os.chmod(backup, 0o600)
        gh(*(["pr", "edit", ident] if kind == "pr" else ["release", "edit", ident]), "--repo", REPO, "--body-file", "-", data=new)
        print(f"   edited; original saved in {backup}")
    return rc


def main() -> int:
    global REPO
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--extra", action="append", default=[], metavar="REGEX=>REPLACEMENT")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    fx = sub.add_parser("fix")
    fx.add_argument("--pr", type=int, nargs="*", default=[])
    fx.add_argument("--release", nargs="*", default=[])
    fx.add_argument("--apply", action="store_true", help="really edit on GitHub (default: dry run)")
    fx.add_argument("--backup-dir", default="./redact-backup")
    args = ap.parse_args()
    REPO = args.repo
    extra = []
    for e in args.extra:
        rx, sep, rep = e.partition("=>")
        if not sep:
            sys.exit("--extra needs REGEX=>REPLACEMENT")
        extra.append((re.compile(rx), rep))
    cfg = pg.Config.from_text("")
    bl, warn = pg.load_blocklist()
    if warn:
        print("note: " + warn, file=sys.stderr)
    return cmd_scan(cfg, bl, extra) if args.cmd == "scan" else cmd_fix(args, cfg, bl, extra)


if __name__ == "__main__":
    sys.exit(main())
