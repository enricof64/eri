#!/usr/bin/env python3
"""DCO check (CONTRIBUTING.md, file DCO): commits by anyone but the repository
owner and bots must carry a `Signed-off-by:` line with the author's own e-mail.

Exempt, by design (the owner and their agents commit under the owner's
identity and carry no sign-off; the owner is the licensor, so a sign-off adds
nothing):
  - commits whose author e-mail is the owner's GitHub noreply address
    (`<repository_owner_id>+<repository_owner>@users.noreply.github.com`);
  - bots (author login ends in `[bot]`, e.g. Renovate, Dependabot);
  - merge commits (more than one parent).
The same wording is used for every contributor: outsiders get the rules of
CONTRIBUTING.md, not a different check.

In CI it reads the commits of the pull request through the API (needs
`pull-requests: read`). If the API cannot be reached the check warns and
passes: it must never block a merge on its own failure.

    python3 .github/scripts/dco-check.py            # in CI
    python3 .github/scripts/dco-check.py --selftest
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

SIGN = re.compile(r"(?mi)^Signed-off-by:\s*(.+?)\s*<([^<>\s]+)>\s*$")


def verdict(commits: list[dict], owner: str, owner_id: str) -> list[str]:
    """Return the problems found; empty = ok. `commits` as the REST API gives them."""
    noreply = f"{owner_id}+{owner}@users.noreply.github.com".lower()
    problems = []
    for c in commits:
        sha = c["sha"][:7]
        if len(c.get("parents") or []) > 1:
            continue
        email = (c["commit"]["author"].get("email") or "").lower()
        login = ((c.get("author") or {}).get("login") or "")
        if email == noreply or login.endswith("[bot]") or email.endswith("[bot]@users.noreply.github.com"):
            continue
        signed = {m.group(2).lower() for m in SIGN.finditer(c["commit"]["message"])}
        if email not in signed:
            subject = c["commit"]["message"].splitlines()[0][:70]
            problems.append(f"{sha} «{subject}» by <{email}> has no `Signed-off-by: Name <{email}>` line")
    return problems


def selftest() -> int:
    def mk(sha, email, msg, login="someone", parents=1):
        return {"sha": sha * 40, "parents": [{}] * parents, "author": {"login": login},
                "commit": {"author": {"email": email}, "message": msg}}
    owner = ("ownerlogin", "123")
    ok = [mk("a", "123+ownerlogin@users.noreply.github.com", "feat: x", "ownerlogin"),
          mk("b", "29139614+renovate[bot]@users.noreply.github.com", "chore: bump", "renovate[bot]"),
          mk("c", "x@example.org", "Merge branch main", parents=2),
          mk("d", "dev@example.org", "fix: y\n\nSigned-off-by: Dev One <dev@example.org>")]
    bad = [mk("e", "dev@example.org", "fix: z"),
           mk("f", "dev@example.org", "fix: w\n\nSigned-off-by: Someone Else <other@example.org>")]
    assert verdict(ok, *owner) == [], verdict(ok, *owner)
    got = verdict(bad, *owner)
    assert len(got) == 2, got
    print("selftest ok: owner, bot, merge, signed outsider pass; two unsigned outsider commits fail")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        print("not a pull request: nothing to check")
        return 0
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_TOKEN", "")
    number = json.load(open(os.environ["GITHUB_EVENT_PATH"]))["pull_request"]["number"]
    commits, page = [], 1
    try:
        while page <= 10:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/pulls/{number}/commits?per_page=100&page={page}",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                chunk = json.load(r)
            commits += chunk
            if len(chunk) < 100:
                break
            page += 1
    except Exception as e:  # never block a merge because the API is down
        print(f"::warning::DCO check skipped, API error: {e}")
        return 0
    problems = verdict(commits, os.environ["GITHUB_REPOSITORY_OWNER"], os.environ["REPO_OWNER_ID"])
    for p in problems:
        print(f"::error::{p}")
    if problems:
        print("Add the sign-off with `git commit --amend -s --no-edit` (or `git rebase --signoff main`) "
              "and push again. What the sign-off means: DCO and CONTRIBUTING.md.")
    print(f"{len(commits)} commit(s) checked, {len(problems)} without sign-off")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
