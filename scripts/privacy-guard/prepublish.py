#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""prepublish: audit a whole repository, history included, before it goes public.

`privacy_guard.py scan` looks at what a commit or a push ADDS. Making a private
repository public publishes everything else too: every commit already there, who
wrote it (author, committer and tagger identities live in the objects, not in any
file), every branch and tag, annotated tag messages, big blobs nobody noticed.
This command is that one-off audit. It is read-only, standard library only, and
reuses the engine's rules (generic rules, the salted personal blocklist when the
machine has one, gitleaks when installed). Like the engine it never prints a
matched value: a finding names a commit, a ref or a path and a rule.

Checks (BLOCKER stops the audit with exit code 1; WARN is advice):

  identity   author, committer and tagger name/e-mail of every commit and tag:
             anything but a noreply or example address is a BLOCKER, and so is
             any hit of the personal blocklist.
  history    the generic rules and the blocklist over every line and file name
             ever added, plus commit messages (BLOCKER).
  secrets    gitleaks over the whole history (BLOCKER; WARN when the binary is
             missing, BLOCKER with --require-gitleaks).
  refs       ref names and annotated tag messages are scanned (BLOCKER); the
             count of branches and tags is reported (WARN above --max-branches:
             every branch is published with the repository).
  blobs      objects larger than --max-blob-mb in the history (WARN).
  project    LICENSE, SECURITY.md and CONTRIBUTING.md present (WARN).

Typical use, on a clone with all branches fetched:

    python3 scripts/privacy-guard/prepublish.py audit
    python3 scripts/privacy-guard/prepublish.py audit --revs main --tags --json

Exit codes: 0 no blocker, 1 blockers found, 2 usage or internal error.
"""
from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))


def _engine():
    """The engine module (one file next to this one), loaded by path so this script works from any folder."""
    name = "privacy_guard"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, "privacy_guard.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


BLOCKER, WARN = "BLOCKER", "WARN"

_BOT = re.compile(r"\[bot\]$|^(github-actions|dependabot|renovate)", re.I)
_RESERVED_TLDS = (".example", ".test", ".invalid", ".localhost", ".local")


def _safe_email(email: str) -> bool:
    """An address that is fine to publish: GitHub's noreply forms, a noreply/no-reply mailbox, the
    reserved example names (RFC 2606 / 6761) or nothing at all."""
    e = email.strip().strip("<>").lower()
    if not e:
        return True
    local, _, domain = e.rpartition("@")
    if not domain:
        return False
    if domain == "users.noreply.github.com" or domain.endswith(".noreply.github.com"):
        return True
    if local in ("noreply", "no-reply", "donotreply"):
        return True
    return domain in ("example.com", "example.org", "example.net", "localhost") or domain.endswith(_RESERVED_TLDS)


PROJECT_FILES = (("LICENSE*", "a licence file"), ("SECURITY.md", "a security policy"),
                 ("CONTRIBUTING.md", "contribution rules"))


@dataclass
class Check:
    id: str
    level: str                     # BLOCKER or WARN
    title: str
    ok: bool = True
    detail: List[str] = field(default_factory=list)   # never a matched value


def _git(repo: str, args: Sequence[str]) -> str:
    r = subprocess.run(["git", "-C", repo, "-c", "core.quotePath=false", *args], capture_output=True,
                       text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[-200:]}")
    return r.stdout


def _identity_ok(name: str, email: str) -> bool:
    return _safe_email(email) or bool(_BOT.search(name.strip()))


ACCEPT_ENV = "COMMIT_METADATA_ACCEPT"
ACCEPT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "accepted-identities.txt")


def _norm_addr(a: str) -> str:
    return a.strip().strip("<>").lower()


def load_accepted(cli: Sequence[str] = (), env: Optional[str] = None, path: Optional[str] = None) -> Set[str]:
    """The explicit, narrow list of e-mail addresses that are a deliberate public identity: the
    repo file (one per line, `#` comments), the env var (comma list) and the CLI values, merged."""
    out: Set[str] = set()
    path = path or ACCEPT_FILE
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.split("#", 1)[0].strip()
                if ln:
                    out.add(_norm_addr(ln))
    for v in (env if env is not None else os.environ.get(ACCEPT_ENV, "")).split(","):
        if v.strip():
            out.add(_norm_addr(v))
    out.update(_norm_addr(v) for v in cli if v.strip())
    return out


def identities(repo: str, revs: Sequence[str]) -> Dict[Tuple[str, str], Dict[str, object]]:
    """(name, email) -> {count, first, last, roles} over the commits and annotated tags of `revs`."""
    out: Dict[Tuple[str, str], Dict[str, object]] = {}

    def add(name: str, email: str, role: str, sha: str) -> None:
        d = out.setdefault((name, email), {"count": 0, "roles": set(), "shas": []})
        d["count"] = int(d["count"]) + 1
        d["roles"].add(role)  # type: ignore[union-attr]
        if len(d["shas"]) < 3:  # type: ignore[arg-type]
            d["shas"].append(sha[:10])  # type: ignore[union-attr]

    log = _git(repo, ["log", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce", *revs, "--"])
    for ln in log.splitlines():
        p = ln.split("\0")
        if len(p) == 5:
            add(p[1], p[2], "author", p[0])
            if (p[3], p[4]) != (p[1], p[2]):
                add(p[3], p[4], "committer", p[0])
    tags = _git(repo, ["for-each-ref", "--format=%(objectname)%00%(taggername)%00%(taggeremail)", "refs/tags"])
    for ln in tags.splitlines():
        p = ln.split("\0")
        if len(p) == 3 and p[1]:
            add(p[1], p[2].strip("<>"), "tagger", p[0])
    return out


def run_audit(repo: str, revs: Sequence[str], *, max_branches: int = 50, max_blob_mb: float = 5.0,
              require_gitleaks: bool = False, fingerprints: Optional[str] = None,
              salt_file: Optional[str] = None, use_gitleaks: bool = True) -> List[Check]:
    pg = _engine()
    cfg = pg.Config.load(repo)
    try:
        bl, bl_warn = pg.load_blocklist(fingerprints, salt_file)
    except Exception as e:  # noqa: BLE001 — a broken blocklist must not look like "clean"
        raise RuntimeError(f"blocklist: {e}") from e
    checks: List[Check] = []
    if bl is None:
        # the generic rules still run; names and phones of the owner are NOT checked: say so, loudly
        checks.append(Check("blocklist", WARN, "Personal blocklist", ok=False, detail=[bl_warn]))

    # ── identity ──────────────────────────────────────────────────────────
    ids = identities(repo, revs)
    accepted = load_accepted()   # same list as commit-metadata.py; accepted wins (no strict mode here)
    c = Check("identity", BLOCKER, "Author, committer and tagger identities")
    for i, ((name, email), d) in enumerate(sorted(ids.items(), key=lambda kv: -int(kv[1]["count"])), 1):
        why = []
        acc = _norm_addr(email) in accepted
        if not acc and not _identity_ok(name, email):
            why.append("e-mail is not a noreply/example address")
        hits = pg.scan_text("identity", f"{name} <{'' if acc else email}>", cfg, bl)
        why += [h.rule for h in hits if h.rule.startswith("fingerprint:")]
        if why:
            c.ok = False
            c.detail.append(f"identity #{i}: {', '.join(sorted(set(why)))}; {d['count']} commit(s) as "
                            f"{'/'.join(sorted(d['roles']))}, e.g. {', '.join(d['shas'])}")  # type: ignore[arg-type]
    if not c.ok:
        c.detail.append("fix: rewrite the history with a mailmap (git filter-repo --mailmap FILE) BEFORE "
                        "publishing; a rewrite changes every hash after the first one it touches, so the "
                        "tags and the images named after a sha move with it. Set GitHub's commit e-mail "
                        "to a noreply/dedicated address first or new merges bring it back.")
    checks.append(c)

    # ── history (every added line, file name and commit message) ───────────
    git = pg.default_git(repo)
    c = Check("history", BLOCKER, "Every line, file name and commit message ever added")
    findings = pg.scan_patch(pg.range_patch(git, list(revs)), cfg, bl)
    if findings:
        c.ok = False
        c.detail += [f.render().strip() for f in findings[:50]]
        if len(findings) > 50:
            c.detail.append(f"… and {len(findings) - 50} more")
        c.detail.append("a value that was removed later is still in the history; the fix is a history "
                        "rewrite, not a new commit")
    checks.append(c)

    # ── secrets ───────────────────────────────────────────────────────────
    gl = pg.find_gitleaks() if use_gitleaks else None
    if gl:
        c = Check("secrets", BLOCKER, "gitleaks over the whole history")
        leaks = pg.run_gitleaks(gl, repo, "range", list(revs) if revs else ["--all"])
        if leaks:
            c.ok = False
            c.detail += [f.render().strip() for f in leaks[:50]]
    else:
        c = Check("secrets", BLOCKER if require_gitleaks else WARN, "gitleaks over the whole history",
                  ok=False, detail=["gitleaks is not installed: secrets were NOT checked"])
    checks.append(c)

    # ── refs ──────────────────────────────────────────────────────────────
    refs = _git(repo, ["for-each-ref", "--format=%(refname)%00%(contents:subject)%00%(contents:body)"]).splitlines()
    heads = [r.split("\0")[0] for r in refs if r.startswith(("refs/heads/", "refs/remotes/"))
             and not r.split("\0")[0].endswith("/HEAD")]
    tags = [r.split("\0")[0] for r in refs if r.startswith("refs/tags/")]
    c = Check("refs", BLOCKER, "Branch and tag names, annotated tag messages")
    for ln in refs:
        name, _, rest = ln.partition("\0")
        if name.startswith("refs/pull/"):
            continue
        for f in pg.scan_text(f"ref:{name}", name, cfg, bl) + pg.scan_text(f"ref:{name}", rest.replace("\0", "\n"), cfg, bl):
            c.ok = False
            c.detail.append(f.render().strip())
    c.detail.append(f"{len(heads)} branch(es), {len(tags)} tag(s) would be published")
    checks.append(c)
    w = Check("refs.count", WARN, f"Branches published with the repository (limit {max_branches})")
    if len(heads) > max_branches:
        w.ok = False
        w.detail.append(f"{len(heads)} branches: every one becomes public with its whole history. Publish "
                        "only what you mean to (`git push <public> main --tags`), or delete the stale ones.")
    checks.append(w)

    # ── big blobs ─────────────────────────────────────────────────────────
    c = Check("blobs", WARN, f"Objects over {max_blob_mb:g} MB in the history")
    limit = int(max_blob_mb * 1024 * 1024)
    listing = _git(repo, ["rev-list", "--objects", *revs])
    names = {}
    for ln in listing.splitlines():
        sha, _, path = ln.partition(" ")
        if path:
            names[sha] = path
    if names:
        batch = subprocess.run(["git", "-C", repo, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"],
                               input="\n".join(names) + "\n", capture_output=True, text=True, errors="replace")
        for ln in batch.stdout.splitlines():
            sha, typ, size = (ln.split() + ["", "", "0"])[:3]
            if typ == "blob" and int(size) > limit:
                c.ok = False
                c.detail.append(f"{names.get(sha, sha[:10])}: {int(size) / 1048576:.1f} MB")
    checks.append(c)

    # ── project files ─────────────────────────────────────────────────────
    c = Check("project", WARN, "Files a public project is expected to have")
    root_files = [f for f in os.listdir(repo)]
    for glob, label in PROJECT_FILES:
        if not any(fnmatch.fnmatch(f, glob) for f in root_files):
            c.ok = False
            c.detail.append(f"missing {label} ({glob})")
    checks.append(c)
    return checks


def render(checks: Sequence[Check]) -> str:
    lines: List[str] = []
    for c in checks:
        mark = "ok     " if c.ok else ("BLOCKER" if c.level == BLOCKER else "warning")
        lines.append(f"[{mark}] {c.id:<10} {c.title}")
        if not c.ok or c.id == "refs":
            lines += [f"           {d}" for d in c.detail]
    blockers = [c for c in checks if not c.ok and c.level == BLOCKER]
    lines.append("")
    lines.append(("NO-GO: " + ", ".join(c.id for c in blockers)) if blockers else "GO: no blocker found")
    lines.append("The matched values are never printed; warnings do not stop the audit.")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="prepublish", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit", help="audit the whole repository and its history")
    a.add_argument("--repo", default=".")
    a.add_argument("--revs", nargs="*", default=None,
                   help="revisions to audit (default: all branches, remote branches and tags)")
    a.add_argument("--tags", action="store_true", help="with --revs: also include all tags")
    a.add_argument("--max-branches", type=int, default=50)
    a.add_argument("--max-blob-mb", type=float, default=5.0)
    a.add_argument("--require-gitleaks", action="store_true")
    a.add_argument("--no-gitleaks", action="store_true")
    a.add_argument("--fingerprints")
    a.add_argument("--salt-file")
    a.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    try:
        if args.revs:
            revs = list(args.revs) + (["--tags"] if args.tags else [])
        else:
            revs = ["--branches", "--tags", "--remotes"]
        checks = run_audit(args.repo, revs, max_branches=args.max_branches, max_blob_mb=args.max_blob_mb,
                           require_gitleaks=args.require_gitleaks, fingerprints=args.fingerprints,
                           salt_file=args.salt_file, use_gitleaks=not args.no_gitleaks)
    except Exception as e:  # noqa: BLE001
        print(f"prepublish: {e}", file=sys.stderr)
        return 2
    blockers = [c for c in checks if not c.ok and c.level == BLOCKER]
    if args.json:
        print(json.dumps({"go": not blockers, "checks": [c.__dict__ for c in checks]}, indent=1))
    else:
        print(render(checks))
    return 1 if blockers else 0


if __name__ == "__main__":
    sys.exit(main())
