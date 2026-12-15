#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""commit-metadata: who wrote every commit of the whole graph, without printing who.

`privacy_guard.py scan` reads what a commit ADDS and `public-launch-redact-texts.py` reads PR
texts: neither looks at the commit OBJECT, where the author and committer name and e-mail live.
A repository that goes public publishes all of them, including commits reachable only from
`refs/pull/*` (a force-push cannot remove those). This helper checks `%an %ae %cn %ce` of
every commit reachable from ANY ref (`--all`, so fetch the pull refs first, see
docs/dev/going-public.md, D1) with the privacy-guard engine and `prepublish.py`:

  email-not-noreply   an address that is not a GitHub noreply form, a noreply mailbox or an
                      example/reserved name (`prepublish._safe_email`; bots by name are fine)
  email-generic       the engine's generic "real-looking e-mail" rule (a second opinion)
  fingerprint:<cat>   the owner's salted personal blocklist (name or e-mail), when this machine
                      has it (`PRIVACY_GUARD_HOME`, as for the other tools)

Accepted identities. A deliberate PUBLIC identity (the project's role address, which GitHub web
merges also use) is exempt from the two e-mail rules only: `--accept-email ADDR` (repeatable), the
env `COMMIT_METADATA_ACCEPT` (comma list) and `scripts/privacy-guard/accepted-identities.txt` (one
address per line, `#` comments) are merged. The NAME field is always checked. By default accepted
wins over everything about that address, including the owner's salted blocklist; with
`--strict-accept` the blocklist (`fingerprint:<cat>`) still fires on an accepted address. The report
says "accepted N commits" (a count, never the address).

Output: counts per rule and per field (author/committer), and the NAMES OF THE REFS that contain
a flagged commit (capped). Never a name, an address or a matched value. Read-only.

    python3 scripts/privacy-guard/commit-metadata.py                  # whole graph, this clone
    python3 scripts/privacy-guard/commit-metadata.py --require-fingerprints --json

Exit codes: 0 clean, 1 flagged commits, 2 usage or internal error (also: blocklist required but missing).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from collections import Counter
from typing import Dict, List, Optional, Sequence, Set, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pg = _load("privacy_guard")
pp = _load("prepublish")

FIELDS = (("author", 1, 2), ("committer", 3, 4))   # (role, name column, e-mail column) of the log


def _git(repo: str, args: Sequence[str]) -> str:
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[-200:]}")
    return r.stdout


def judge(name: str, email: str, bl, accepted: Optional[Set[str]] = None, strict: bool = False) -> List[str]:
    """The rule ids one (name, e-mail) pair breaks. Rule ids only, never the values.

    An accepted address skips the e-mail rules (and its blocklist match unless `strict`); the name
    is still checked."""
    acc = pp._norm_addr(email) in (accepted or ())
    rules: List[str] = []
    if not acc and not pp._identity_ok(name, email):
        rules.append("email-not-noreply")
        if "email" in pg.generic_findings(email):
            rules.append("email-generic")
    if bl is not None:
        for text in ((name,) if acc and not strict else (email, name)):
            cat = bl.match(text)
            if cat:
                rules.append(f"fingerprint:{cat}")
    return rules


def scan(repo: str, revs: Sequence[str], bl, max_ref_lookups: int = 300,
         accepted: Optional[Set[str]] = None, strict: bool = False) -> Dict[str, object]:
    accepted = accepted or set()
    log = _git(repo, ["log", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce", *revs, "--"])
    cache: Dict[Tuple[str, str], List[str]] = {}
    total, flagged, n_accepted = 0, [], 0                       # flagged: shas
    by_rule: Counter = Counter()                 # (role, rule) -> commits
    for ln in log.splitlines():
        p = ln.split("\0")
        if len(p) != 5:
            continue
        total += 1
        hit = False
        if any(pp._norm_addr(p[ei]) in accepted for _, _, ei in FIELDS):
            n_accepted += 1
        for role, ni, ei in FIELDS:
            key = (p[ni], p[ei])
            if key not in cache:
                cache[key] = judge(p[ni], p[ei], bl, accepted, strict)
            for rule in cache[key]:
                by_rule[(role, rule)] += 1
                hit = True
        if hit:
            flagged.append(p[0])
    refs: Set[str] = set()
    looked = 0
    for sha in flagged[:max_ref_lookups]:
        out = _git(repo, ["for-each-ref", "--format=%(refname)", "--contains", sha])
        refs.update(r for r in out.splitlines() if r)
        looked += 1
    return {"commits": total, "flagged": len(flagged), "accepted": n_accepted, "rules": by_rule, "refs": sorted(refs),
            "ref_lookups": looked, "ref_lookups_skipped": max(0, len(flagged) - looked)}


def render(res: Dict[str, object], max_refs: int) -> str:
    lines = [f"commits scanned: {res['commits']}", f"commits with a flagged identity: {res['flagged']}",
             f"accepted {res['accepted']} commits (explicit public identity, exempt from the e-mail rules)"]
    for (role, rule), n in sorted(res["rules"].items(), key=lambda kv: (-kv[1], kv[0])):  # type: ignore[union-attr]
        lines.append(f"  {role:<9} {rule:<22} {n} commit(s)")
    refs: List[str] = res["refs"]  # type: ignore[assignment]
    if refs:
        lines.append(f"refs that contain a flagged commit: {len(refs)}")
        lines += [f"  {r}" for r in refs[:max_refs]]
        if len(refs) > max_refs:
            lines.append(f"  ... and {len(refs) - max_refs} more")
    if res["ref_lookups_skipped"]:
        lines.append(f"(ref names looked up for {res['ref_lookups']} flagged commits; "
                     f"{res['ref_lookups_skipped']} more were not traced: raise --max-ref-lookups)")
    lines.append("NO-GO: rewrite or accept explicitly (docs/dev/going-public.md, D1)" if res["flagged"]
                 else "GO: every author and committer identity is a noreply, example or explicitly accepted address")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="commit-metadata", description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--revs", nargs="*", default=None, help="revisions to scan (default: --all)")
    ap.add_argument("--fingerprints")
    ap.add_argument("--salt-file")
    ap.add_argument("--require-fingerprints", action="store_true", help="fail if the personal blocklist is missing")
    ap.add_argument("--accept-email", action="append", default=[], metavar="ADDR",
                    help="exempt this address from the e-mail rules (repeatable; see also the env and file)")
    ap.add_argument("--strict-accept", action="store_true",
                    help="an accepted address still fails on the owner's blocklist")
    ap.add_argument("--max-refs", type=int, default=40, help="ref names to print")
    ap.add_argument("--max-ref-lookups", type=int, default=300, help="flagged commits to trace to refs")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        bl, warn = pg.load_blocklist(a.fingerprints, a.salt_file)
        if warn:
            print("commit-metadata: " + warn.replace("only the generic rules ran", "only the address rules ran"),
                  file=sys.stderr)
            if a.require_fingerprints:
                return 2
        accepted = pp.load_accepted(a.accept_email)
        res = scan(a.repo, a.revs or ["--all"], bl, a.max_ref_lookups, accepted, a.strict_accept)
    except Exception as e:  # noqa: BLE001 - one line, never a value
        print(f"commit-metadata: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return 2
    if a.json:
        out = dict(res)
        out["rules"] = {f"{r}:{k}": n for (r, k), n in res["rules"].items()}  # type: ignore[union-attr]
        out["go"] = not res["flagged"]
        print(json.dumps(out, indent=1))
    else:
        print(render(res, a.max_refs))
    return 1 if res["flagged"] else 0


if __name__ == "__main__":
    sys.exit(main())
