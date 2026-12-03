#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""CLA check (docs/legal/CLA.md): an outside contributor must agree once.

Who must agree: the PR author and the GitHub login of every commit author, unless
exempt: the repository owner, bots, the PR author when GitHub calls them OWNER /
MEMBER / COLLABORATOR, and the logins in `exempt` of .github/cla-signers.json.
The owner's and the agents' PRs (committed as the owner) are therefore never blocked.

How one agrees: by a comment (or a ticked line in the PR text) written BY THAT
LOGIN on this PR with the line `I have read the CLA and agree`, or by being listed
in .github/cla-signers.json for the current CLA version. The list is read from the
BASE commit through the API, never from the PR's own tree: a PR cannot sign for itself
by editing the file. The recording is done by the maintainer-triggered cla-record
workflow (`--record N`), which only appends login, date, version and hash.

If the API cannot be reached the check warns and passes: it must never block a merge
on its own failure (same rule as dco-check.py).

    python3 .github/scripts/cla-check.py            # in CI (pull_request)
    python3 .github/scripts/cla-check.py --record N # in cla-record.yml
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

PHRASE = "I have read the CLA and agree"
# A line that is the phrase, optionally as a ticked checkbox, optionally with a final full stop.
AGREE = re.compile(r"^\s*(?:[-*]\s*\[[xX]\]\s*)?" + re.escape(PHRASE) + r"\.?\s*$", re.M)
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
CLA_PATH = "docs/legal/CLA.md"
SIGNERS_PATH = ".github/cla-signers.json"


def cla_version(text: str) -> str:
    m = re.search(r"(?m)^Version:\s*(\S+)\s*$", text)
    return m.group(1) if m else ""


def cla_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def agreed(text: str | None) -> bool:
    return bool(AGREE.search(text or ""))


def is_exempt(login: str, owner: str, exempt: list[str], user_type: str = "") -> bool:
    low = login.lower()
    return (low == owner.lower() or low.endswith("[bot]") or user_type == "Bot"
            or low in {e.lower() for e in exempt})


def required_logins(pr: dict, commits: list[dict], owner: str, exempt: list[str]) -> list[str]:
    """Logins that must have agreed. `pr` and `commits` as the REST API gives them."""
    out: list[str] = []
    author = pr.get("user") or {}
    login = author.get("login") or ""
    trusted = pr.get("author_association") in TRUSTED
    if login and not trusted and not is_exempt(login, owner, exempt, author.get("type", "")):
        out.append(login)
    for c in commits:
        a = c.get("author") or {}
        lg = a.get("login") or ""
        if lg and lg.lower() not in {x.lower() for x in out} and lg.lower() != login.lower() \
                and not is_exempt(lg, owner, exempt, a.get("type", "")):
            out.append(lg)
    return out


def agreed_on_pr(login: str, pr: dict, comments: list[dict]) -> bool:
    """The agreement must come from that login itself, never from somebody else."""
    low = login.lower()
    if ((pr.get("user") or {}).get("login") or "").lower() == low and agreed(pr.get("body")):
        return True
    return any(((c.get("user") or {}).get("login") or "").lower() == low
               and (c.get("user") or {}).get("type") != "Bot" and agreed(c.get("body"))
               for c in comments)


def listed(login: str, signers: dict, version: str) -> bool:
    return any((s.get("login") or "").lower() == login.lower() and s.get("cla_version") == version
               for s in signers.get("signers", []))


def missing(pr: dict, commits: list[dict], comments: list[dict], signers: dict, owner: str,
            version: str) -> list[str]:
    need = required_logins(pr, commits, owner, signers.get("exempt", []))
    return [lg for lg in need if not listed(lg, signers, version) and not agreed_on_pr(lg, pr, comments)]


def record(signers: dict, new: list[str], version: str, digest: str, today: str) -> dict:
    """Append `new` (login, date, version, hash); a signer of an older version is replaced."""
    keep = [s for s in signers.get("signers", [])
            if (s.get("login") or "").lower() not in {n.lower() for n in new}]
    keep += [{"login": n, "date": today, "cla_version": version, "cla_sha256": digest} for n in new]
    return {**signers, "signers": sorted(keep, key=lambda s: s["login"].lower())}


def api_get(path: str, token: str, raw: bool = False):
    req = urllib.request.Request(f"https://api.github.com{path}", headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read().decode()
    return data if raw else json.loads(data)


def paged(path: str, token: str) -> list[dict]:
    out, page = [], 1
    sep = "&" if "?" in path else "?"
    while page <= 10:
        chunk = api_get(f"{path}{sep}per_page=100&page={page}", token)
        out += chunk
        if len(chunk) < 100:
            break
        page += 1
    return out


def load_signers(repo: str, ref: str, token: str) -> dict:
    try:
        return json.loads(api_get(f"/repos/{repo}/contents/{SIGNERS_PATH}?ref={ref}", token, raw=True))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no list yet: nobody has signed
            return {"exempt": [], "signers": []}
        raise


def fetch(repo: str, number: int, token: str):
    pr = api_get(f"/repos/{repo}/pulls/{number}", token)
    commits = paged(f"/repos/{repo}/pulls/{number}/commits", token)
    comments = paged(f"/repos/{repo}/issues/{number}/comments", token)
    return pr, commits, comments


def cla_text_at_base() -> str:
    # The CLA text of the working tree: in CI the merge commit, which may carry an edit of
    # the CLA made by this very PR. Only the version number is read from it (and a
    # maintainer reviews any edit of the CLA).
    with open(CLA_PATH, encoding="utf-8") as f:
        return f.read()


HELP = ("Contributors outside the project must agree once to docs/legal/CLA.md (about one page, you keep "
        "your copyright). To agree, write a comment on this pull request with exactly this line:\n\n"
        f"    {PHRASE}\n\nthen re-run this failed check. The login that must comment: ")


def main() -> int:
    argv = sys.argv[1:]
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_TOKEN", "")
    owner = os.environ["GITHUB_REPOSITORY_OWNER"]
    text = cla_text_at_base()
    version = cla_version(text)
    if not version:
        print(f"::error::{CLA_PATH} has no `Version:` line")
        return 1

    if "--record" in argv:
        number = int(argv[argv.index("--record") + 1])
        pr, commits, comments = fetch(repo, number, token)
        with open(SIGNERS_PATH, encoding="utf-8") as f:
            signers = json.load(f)
        need = required_logins(pr, commits, owner, signers.get("exempt", []))
        new = [lg for lg in need if not listed(lg, signers, version) and agreed_on_pr(lg, pr, comments)]
        if not new:
            print("nothing to record")
            return 0
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        out = record(signers, new, version, cla_hash(text), today)
        with open(SIGNERS_PATH, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
            f.write("\n")
        print("recorded: " + ", ".join(new))
        return 0

    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        print("not a pull request: nothing to check")
        return 0
    ev = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
    number = ev["pull_request"]["number"]
    try:
        pr, commits, comments = fetch(repo, number, token)  # fresh: a re-run reuses the old payload
        signers = load_signers(repo, ev["pull_request"]["base"]["sha"], token)
    except Exception as e:
        print(f"::warning::CLA check skipped, API error: {e}")
        return 0
    todo = missing(pr, commits, comments, signers, owner, version)
    if todo:
        for lg in todo:
            print(f"::error::{lg} has not agreed to the CLA (version {version})")
        print(HELP + ", ".join(todo))
        return 1
    print(f"CLA ok (version {version}): nobody missing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
