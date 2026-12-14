#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Commit hygiene check (CONTRIBUTING.md).

No sign-off is required of anyone: contributing means offering the change under
the project licence, MPL-2.0 (inbound = outbound), see CONTRIBUTING.md.

In CI it reads the commits of the pull request through the API (needs
`pull-requests: read`). If the API cannot be reached the check warns and
passes: it must never block a merge on its own failure.

The repository is public, so what is
in a commit message or in the PR text is public for good. Rules, applied to
EVERY commit of the PR (owner, bots and merges included) and to the PR title
and body, and never to commits already on main (only `base..head` is scanned):
  a) a Claude session link (claude.ai/code/session..., claude.ai/chat/...,
     any claude.ai URL with `session_`)                                -> fail
  b) a `Co-Authored-By:` trailer naming Claude or Anthropic            -> fail
  c) commits whose author is the repository owner: any author, committer or
     `...-by:` trailer e-mail that is not a GitHub noreply address or a bot
     (the owner's personal address must not reach the public history) -> fail.
     Outside contributors use their own e-mail legitimately: exempt.
  d) an `Assisted-by:` trailer naming anything but `AI`             -> warning
Rules a, b, d need no API (local `git log`) and still run when the API is
down; only rule c needs the API. On a push to main the same
rules run report-only (warnings, exit 0).

    python3 .github/scripts/commit-check.py            # in CI
    python3 .github/scripts/commit-check.py --selftest
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request

SESSION_LINK = re.compile(r"(?i)claude\.ai/(?:code/session|chat/)|claude\.ai/\S*session_")
CLAUDE_COAUTHOR = re.compile(r"(?mi)^Co-Authored-By:.*(?:claude|anthropic)")
ASSISTED = re.compile(r"(?mi)^Assisted-by:[ \t]*(.*?)[ \t]*$")
TRAILER_EMAIL = re.compile(r"(?mi)^[\w-]+-by:.*?<([^<>\s]+)>")
FIX_HISTORY = ("Fix: last commit `git commit --amend` (older ones: `git rebase -i`, reword), then "
               "`git push --force-with-lease` on YOUR PR branch only; history on main is never rewritten. "
               "Trailer to use, if an AI helped: `Assisted-by: AI`. PR title/body: edit the text, then re-run the job or push.")


def _safe_email(e: str) -> bool:
    e = e.lower()
    return (e.endswith("@users.noreply.github.com") or e == "noreply@github.com"
            or e.endswith("[bot]@users.noreply.github.com"))


def text_problems(where: str, text: str) -> tuple[list[str], list[str]]:
    """Rules a, b (errors) and d (warnings) on one piece of text."""
    errs, warns = [], []
    if SESSION_LINK.search(text):
        errs.append(f"{where}: contains a Claude session link (remove it; it is private context)")
    if CLAUDE_COAUTHOR.search(text):
        errs.append(f"{where}: has a `Co-Authored-By:` trailer naming Claude/Anthropic (remove it)")
    for m in ASSISTED.finditer(text):
        if m.group(1).strip() != "AI":
            warns.append(f"{where}: `Assisted-by:` must be exactly `Assisted-by: AI` (no model or vendor name)")
    return errs, warns


def hygiene(commits: list[dict], title: str, body: str, owner: str) -> tuple[list[str], list[str]]:
    """commits: {sha, author_email, committer_email, author_login (may be ''), message}."""
    errs, warns = [], []
    for c in commits:
        w = f"{c['sha'][:7]} '{c['message'].splitlines()[0][:50] if c['message'] else ''}'"
        e, wn = text_problems(w, c["message"])
        errs += e
        warns += wn
        if (c.get("author_login") or "").lower() == owner.lower():
            bad = {c["author_email"], c["committer_email"], *TRAILER_EMAIL.findall(c["message"])}
            n = sum(1 for x in bad if x and not _safe_email(x))
            if n:
                errs.append(f"{w}: {n} personal-looking e-mail(s) in author/committer/trailers "
                            "(address not shown: the log is public). Use the GitHub noreply address")
    for where, t in (("PR title", title), ("PR body", body)):
        e, wn = text_problems(where, t or "")
        errs += e
        warns += wn
    return errs, warns


def git_commits(base: str, head: str) -> list[dict]:
    """Commits of base..head from the local clone (no API). Fields split by NUL/RS."""
    out = subprocess.run(["git", "log", "--format=%H%x00%ae%x00%ce%x00%B%x1e", f"{base}..{head}"],
                         capture_output=True, text=True, check=True).stdout
    res = []
    for rec in out.split("\x1e"):
        if rec.strip():
            h, ae, ce, msg = rec.lstrip("\n").split("\x00", 3)
            res.append({"sha": h, "author_email": ae, "committer_email": ce, "message": msg, "author_login": ""})
    return res


def api_get(path: str, token: str):
    req = urllib.request.Request(f"https://api.github.com{path}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def selftest() -> int:
    owner = ("ownerlogin", "123")
    # ---- commit hygiene ----
    ow = "ownerlogin"
    nr = "123+ownerlogin@users.noreply.github.com"

    def hc(msg, ae=nr, ce="noreply@github.com", login=ow):
        return {"sha": "9" * 40, "author_email": ae, "committer_email": ce, "message": msg, "author_login": login}

    def h(cs, title="feat: x", body="text"):
        return hygiene(cs, title, body, ow)
    link = "https://claude.ai/" + "code/session_01FAKE"
    # (a) session link
    assert h([hc("feat: x")]) == ([], [])
    assert h([hc(f"feat: x\n\n{link}")])[0]
    assert h([hc("feat: x")], title=f"x {link}")[0]
    assert h([hc("feat: x")], body=f"see https://claude.ai/chat/abc")[0]
    assert h([hc("feat: x")], body=None) == ([], [])
    # (b) co-author
    assert h([hc("x\n\nCo-Authored-By: Claude <noreply@anthropic.com>")])[0]
    assert h([hc("x\n\nco-authored-by: Bot <noreply@anthropic.com>")])[0]
    assert h([hc("x\n\nCo-authored-by: Dev One <dev@example.org>", login="someone")])[0] == []
    # (c) owner personal e-mail (fixtures are example.org)
    assert h([hc("x", ae="me@example.org")])[0]
    assert h([hc("x", ce="me@example.org")])[0]
    assert h([hc("x\n\nSigned-off-by: Me <me@example.org>")])[0]
    assert h([hc("x\n\nSigned-off-by: Me <%s>" % nr)])[0] == []
    assert h([hc("x", ae="dev@example.org", login="someone")])[0] == []          # outsider: own address ok
    assert h([hc("x", ae="dev@example.org", login="")])[0] == []
    assert h([hc("x", ae="29139614+renovate[bot]@users.noreply.github.com", login=ow)])[0] == []
    assert "example.org" not in " ".join(h([hc("x", ae="me@example.org")])[0])  # never echoed
    # (d) Assisted-by: warn only
    assert h([hc("x\n\nAssisted-by: AI")]) == ([], [])
    e, w = h([hc("x\n\nAssisted-by: Claude Opus")])
    assert e == [] and w
    print("selftest ok: hygiene rules a-d pass and fail as specified")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    event = os.environ.get("GITHUB_EVENT_NAME")
    if event == "push":  # report-only on main: never fail, never touch the API
        ev = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
        before, after = ev.get("before", ""), ev.get("after", "")
        if not before or set(before) == {"0"} or not after or not os.environ.get("GITHUB_REF", "").startswith("refs/heads/"):
            print("push without a usable range: nothing to report")
            return 0
        try:
            commits = git_commits(before, after)
        except Exception as e:
            print(f"::warning::commit hygiene report skipped: {e}")
            return 0
        errs, warns = hygiene(commits, "", "", os.environ.get("GITHUB_REPOSITORY_OWNER", ""))
        for p in errs + warns:
            print(f"::warning::(report only, push) {p}")
        return 0
    if event != "pull_request":
        print("not a pull request: nothing to check")
        return 0
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_TOKEN", "")
    owner = os.environ["GITHUB_REPOSITORY_OWNER"]
    ev = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
    pr = ev["pull_request"]
    number = pr["number"]
    failed = 0

    # 1. hygiene a/b/d on the local git log (base..head = only what the PR adds)
    title, body = pr.get("title") or "", pr.get("body") or ""
    try:  # fresh text: a re-run reuses the old event payload
        fresh = api_get(f"/repos/{repo}/pulls/{number}", token)
        title, body = fresh.get("title") or "", fresh.get("body") or ""
    except Exception as e:
        print(f"::warning::could not refresh PR title/body ({e}); using the event payload")
    try:
        local = git_commits(pr["base"]["sha"], pr["head"]["sha"])
    except Exception as e:
        print(f"::warning::local commit scan skipped: {e}")
        local = []

    # 2. API: commit authors (rule c needs the login)
    commits, page, api_ok = [], 1, True
    try:
        while page <= 10:
            chunk = api_get(f"/repos/{repo}/pulls/{number}/commits?per_page=100&page={page}", token)
            commits += chunk
            if len(chunk) < 100:
                break
            page += 1
    except Exception as e:  # never block a merge because the API is down
        print(f"::warning::owner e-mail check skipped, API error: {e}")
        api_ok = False
    if api_ok:  # enrich the local records with the author login
        logins = {c["sha"]: ((c.get("author") or {}).get("login") or "") for c in commits}
        for c in local:
            c["author_login"] = logins.get(c["sha"], "")
        if not local:  # no clone: fall back to the API payload
            local = [{"sha": c["sha"], "author_email": c["commit"]["author"].get("email") or "",
                      "committer_email": (c["commit"].get("committer") or {}).get("email") or "",
                      "message": c["commit"]["message"], "author_login": logins[c["sha"]]} for c in commits]
    errs, warns = hygiene(local, title, body, owner)
    for w in warns:
        print(f"::warning::{w}")
    for p in errs:
        print(f"::error::{p}")
    if errs:
        failed = 1
        print(FIX_HISTORY)
    print(f"{len(local)} commit(s) + PR text scanned for hygiene, {len(errs)} problem(s), {len(warns)} warning(s)")

    return failed


if __name__ == "__main__":
    sys.exit(main())
