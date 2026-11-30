#!/usr/bin/env python3
"""Merge train: one full CI for 1..N pull requests (docs/dev/ci-policy.md, SPEC 774).

    scripts/merge-train.py run                       # the standard way to merge (no arguments)
    scripts/merge-train.py plan   [PR...] [--max N] [--exclude N,N] [--json]
    scripts/merge-train.py run    [PR...] [--max N] [--exclude N,N] [--max-trains K]
    scripts/merge-train.py status
    scripts/merge-train.py unlock

`plan` only reads: which open PRs are ready, which are not and why, the proposed
batch and whether the batch merges cleanly. `run` builds the train, waits for ONE
full CI on the merged tree, merges the PRs (squash, in order) or bisects a red
train and drops the guilty PR. `status` shows the lock and the train branches.

How it stays safe (the rules are in the spec; this is the short version):

  * Nothing reaches main without a green full CI on the tree that becomes main.
    The train is a chain of ONE SQUASH COMMIT PER PR on top of origin/main; the
    tip tree is what main will be. Before each merge main must still be the
    commit the train was built on (else: nothing merged, train rebuilt), and
    after each merge main's tree must equal the chain's tree (else: loud stop).
  * PRs from forks are never added (the train runs with secrets on our runners).
    A PR that touches `.github/{workflows,actions,scripts}` rides alone, because
    the train reads its workflow from the tree it verifies.
  * No `update-branch`, no label changes, no rerun of a tree that already ran.
    A red train is bisected on PREFIXES of the chain (log2 N more runs).
    A cancelled/timed-out run is infrastructure: the script stops, it does not
    blame a PR.
  * Only one train at a time: a lock ref `refs/merge-train/lock` on the remote.
  * «Full CI» of a PR is written right before that PR is merged (success) or
    when it is found guilty (failure), never earlier.

Needs git >= 2.38 (merge-tree --write-tree) and an authenticated `gh`. Nothing
here touches the working tree: it works on objects and remote refs only.
Environment (tests): MERGE_TRAIN_GH (gh binary), MERGE_TRAIN_REMOTE, MERGE_TRAIN_MAX,
MERGE_TRAIN_EXCLUDE, MERGE_TRAIN_POLL (seconds between polls),
MERGE_TRAIN_START_TIMEOUT / MERGE_TRAIN_CI_TIMEOUT (seconds).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import time

GH = os.environ.get("MERGE_TRAIN_GH", "gh")
REMOTE = os.environ.get("MERGE_TRAIN_REMOTE", "origin")
BASE_BRANCH = "main"
WORKFLOW = "merge-train.yml"
LOCK_REF = "refs/merge-train/lock"
TRAIN_IDENT = ("merge-train", "merge-train@users.noreply.github.com")
# A PR touching these changes what verifies its neighbours: it travels alone.
CI_SENSITIVE = re.compile(r"^\.github/(workflows|actions|scripts)/")
DOCS_ONLY = re.compile(r"(\.md$|^docs/|^LICENSE|^\.github/(ISSUE_TEMPLATE/|PULL_REQUEST_TEMPLATE))")
MARK = "<!-- merge-train:{kind}:{sha} -->"


def poll_seconds() -> float:
    return float(os.environ.get("MERGE_TRAIN_POLL", "30"))


def say(msg: str = "") -> None:
    print(msg, flush=True)


class Fatal(Exception):
    """Stop the run with a message; exit code 1 (2 = infrastructure, 3 = main inconsistent)."""

    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


# ── git / gh plumbing ───────────────────────────────────────────────────────
def run(cmd: list[str], *, check: bool = True, env: dict | None = None, inp: str | None = None):
    e = dict(os.environ)
    if env:
        e.update(env)
    p = subprocess.run(cmd, capture_output=True, text=True, env=e, input=inp)
    if check and p.returncode != 0:
        raise Fatal(f"command failed ({p.returncode}): {' '.join(cmd[:4])}...\n{p.stderr.strip() or p.stdout.strip()}")
    return p


def git(*args: str, check: bool = True, env: dict | None = None, inp: str | None = None):
    return run(["git", *args], check=check, env=env, inp=inp)


def gh(*args: str, check: bool = True, inp: str | None = None):
    return run([GH, *args], check=check, inp=inp)


def gh_json(*args: str):
    out = gh(*args).stdout
    return json.loads(out) if out.strip() else None


def remote_sha(ref: str) -> str:
    out = git("ls-remote", REMOTE, ref).stdout.split()
    return out[0] if out else ""


def fetch_main() -> str:
    git("fetch", "--quiet", "--no-tags", REMOTE, BASE_BRANCH)
    sha = git("rev-parse", "FETCH_HEAD").stdout.strip()
    return sha


def fetch_pr_head(n: int) -> str:
    git("fetch", "--quiet", "--no-tags", REMOTE, f"refs/pull/{n}/head")
    return git("rev-parse", "FETCH_HEAD").stdout.strip()


def tree_of(sha: str) -> str:
    return git("rev-parse", f"{sha}^{{tree}}").stdout.strip()


def changed_files(a: str, b: str) -> list[str]:
    return [x for x in git("diff", "--name-only", a, b).stdout.splitlines() if x]


# ── readiness of one PR ─────────────────────────────────────────────────────
def checks_state(rollup: list[dict]) -> tuple[int, int, int]:
    """(pending, failed, total) on the LAST run of every check (like the old merge script)."""
    latest: dict[str, dict] = {}
    for c in rollup or []:
        key = (c.get("workflowName") or "") + "/" + (c.get("name") or c.get("context") or "")
        status = c.get("status") or "COMPLETED"
        concl = (c.get("conclusion") or c.get("state") or "").upper()
        t = c.get("completedAt") or c.get("startedAt") or ""
        cur = {"status": status.upper(), "concl": concl, "t": t}
        if key not in latest or t >= latest[key]["t"]:
            latest[key] = cur
    pend = sum(1 for v in latest.values() if v["status"] not in ("COMPLETED", "SUCCESS"))
    # «Full CI» is a commit status: PENDING there means «not requested», not «running».
    fail = sum(1 for v in latest.values() if v["concl"] in ("FAILURE", "TIMED_OUT", "CANCELLED", "ERROR"))
    return pend, fail, len(latest)


_FILES: dict[tuple[str, str], list[str]] = {}


def files_of(pr: dict, base: str) -> list[str]:
    """Files the PR changes against main: from git (complete), else from gh (first 100 only)."""
    head = pr.get("headRefOid") or ""
    key = (base, head)
    if key in _FILES:
        return _FILES[key]
    res: list[str] | None = None
    try:
        h = fetch_pr_head(pr["number"])
        mb = git("merge-base", base, h, check=False).stdout.strip()
        if mb:
            res = changed_files(mb, h)
    except Fatal:
        res = None
    if res is None:
        res = [f["path"] if isinstance(f, dict) else f for f in (pr.get("files") or [])]
    _FILES[key] = res
    return res


def classify(pr: dict, excluded: set[int]) -> str:
    """'' when the PR may join a train, else the reason it may not."""
    n = pr["number"]
    labels = {l["name"] if isinstance(l, dict) else l for l in pr.get("labels") or []}
    if n in excluded:
        return "excluded (--exclude)"
    if pr.get("isDraft"):
        return "draft"
    if pr.get("isCrossRepository"):
        return "fork: never in a train (secrets and self-hosted runners); review it and merge it by hand with label ci:full"
    if pr.get("baseRefName", BASE_BRANCH) != BASE_BRANCH:
        return f"base is {pr.get('baseRefName')}, not {BASE_BRANCH}"
    # `ci:full` no longer keeps a PR out (2026-11-30): the label only asks for the PR's
    # OWN full run, while the train verifies the merged tree anyway. A labelled PR
    # joins once its checks are finished and not red, like any other; its own heavy
    # run is just redundant. Normal PRs should NOT carry the label (merge3.sh, agents).
    if "no-train" in labels:
        return "has label no-train"
    if pr.get("mergeable") == "CONFLICTING":
        return "conflicts with main (GitHub): merge main into the branch yourself"
    pend, fail, total = checks_state(pr.get("statusCheckRollup") or [])
    if total == 0:
        return "no checks yet"
    if fail:
        return f"{fail} check(s) failed on the last run"
    if pend:
        return f"{pend} check(s) still running"
    return ""


def list_open_prs() -> list[dict]:
    fields = "number,title,headRefOid,isDraft,isCrossRepository,baseRefName,mergeable,labels,statusCheckRollup,files"
    prs = gh_json("pr", "list", "--state", "open", "--base", BASE_BRANCH, "--limit", "200", "--json", fields) or []
    return sorted(prs, key=lambda p: p["number"])


def build_batch(ready: list[dict], max_n: int, base: str) -> list[dict]:
    """First PRs in number order, at most max_n; a CI-sensitive PR is a batch of one."""
    batch: list[dict] = []
    for pr in ready:
        sens = any(CI_SENSITIVE.match(f) for f in files_of(pr, base))
        if sens and batch:
            break
        batch.append(pr)
        if sens or len(batch) >= max_n:
            break
    return batch


# ── building the train ──────────────────────────────────────────────────────
class Item:
    def __init__(self, pr: dict, head: str, files: list[str]):
        self.n: int = pr["number"]
        self.title: str = pr["title"]
        self.head = head
        self.files: set[str] = set(files)
        self.commit = ""
        self.tree = ""

    def __repr__(self) -> str:
        return f"#{self.n}"


def commit_env() -> dict:
    return {
        "GIT_AUTHOR_NAME": TRAIN_IDENT[0], "GIT_AUTHOR_EMAIL": TRAIN_IDENT[1],
        "GIT_COMMITTER_NAME": TRAIN_IDENT[0], "GIT_COMMITTER_EMAIL": TRAIN_IDENT[1],
    }


def merge_tree(a: str, b: str) -> tuple[str, list[str]]:
    """('tree', []) when `b` merges into `a`, ('', conflicted files) otherwise."""
    p = git("merge-tree", "--write-tree", "--name-only", a, b, check=False)
    lines = p.stdout.splitlines()
    if p.returncode == 0:
        return lines[0].strip(), []
    if p.returncode == 1:
        files: list[str] = []
        for line in lines[1:]:
            if not line.strip():
                break
            files.append(line.strip())
        return "", files
    raise Fatal(f"git merge-tree failed: {p.stderr.strip()}")


Dropped = tuple[int, "Item | None", str, str]  # (PR number, item if its head is known, kind, message)


def assemble(prs: list[dict], base: str, train_id: str) -> tuple[list[Item], list[Dropped]]:
    """Chain of squash commits on `base`. Returns (items, dropped)."""
    items: list[Item] = []
    dropped: list[Dropped] = []
    tip = base
    for pr in prs:
        n = pr["number"]
        try:
            head = fetch_pr_head(n)
        except Fatal as e:
            dropped.append((n, None, "fetch", f"cannot fetch refs/pull/{n}/head ({e})"))
            continue
        if pr.get("headRefOid") and head != pr["headRefOid"]:
            dropped.append((n, None, "moved", f"head moved while planning ({pr['headRefOid'][:7]} -> {head[:7]}), skipped"))
            continue
        it = Item(pr, head, files_of(pr, base))
        tree, conflict = merge_tree(tip, head)
        if not tree:
            on_main, _ = merge_tree(base, head)
            if not on_main:
                msg = f"conflicts with {BASE_BRANCH} in: {', '.join(conflict[:8])}"
                kind = "conflict-main"
            else:
                others = [f"#{x.n}" for x in items if x.files & set(conflict)] or ["an earlier PR of the train"]
                msg = f"conflicts with {', '.join(others)} in: {', '.join(conflict[:8])}"
                kind = "conflict-train"
            dropped.append((n, it, kind, msg))
            continue
        items.append(it)
        it.tree = tree
        trailers = (
            f"Train-Id: {train_id}\nTrain-Base: {base}\n"
            f"Train-PRs: {' '.join(f'{x.n}@{x.head}' for x in items)}\n"
        )
        msg = f"{it.title} (#{it.n})\n\n{trailers}"
        it.commit = git("commit-tree", tree, "-p", tip, "-m", msg, env=commit_env()).stdout.strip()
        tip = it.commit
    return items, dropped


# ── lock ────────────────────────────────────────────────────────────────────
def lock_info() -> dict | None:
    sha = remote_sha(LOCK_REF)
    if not sha:
        return None
    try:
        git("fetch", "--quiet", "--no-tags", REMOTE, LOCK_REF)
        body = git("log", "-1", "--format=%B", "FETCH_HEAD").stdout
        return json.loads(body)
    except (Fatal, ValueError):
        return {"owner": "unknown", "started": "unknown"}


def acquire_lock() -> None:
    info = {"owner": f"{os.environ.get('USER', 'user')}@{socket.gethostname()} pid {os.getpid()}",
            "started": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    empty = git("hash-object", "-t", "tree", "-w", "--stdin", inp="").stdout.strip()
    c = git("commit-tree", empty, "-m", json.dumps(info), env=commit_env()).stdout.strip()
    # `--force-with-lease=<ref>:` with an empty expectation = «the ref must not exist».
    p = git("push", "--quiet", f"--force-with-lease={LOCK_REF}:", REMOTE, f"{c}:{LOCK_REF}", check=False)
    if p.returncode != 0:
        cur = lock_info()
        who = f"{cur['owner']} since {cur['started']}" if cur else "someone"
        raise Fatal(f"another train holds the lock ({who}). Check `merge-train.py status`; "
                    "if no train is really running, `merge-train.py unlock`.")


def release_lock() -> None:
    git("push", "--quiet", REMOTE, f":{LOCK_REF}", check=False)


# ── CI ──────────────────────────────────────────────────────────────────────
class CiResult:
    def __init__(self, kind: str, url: str = "", run_id: int = 0, failed: list[str] | None = None):
        self.kind = kind          # success | failure | infra
        self.url = url
        self.run_id = run_id
        self.failed = failed or []

    @property
    def ok(self) -> bool:
        return self.kind == "success"


def failed_jobs(run_id: int) -> list[str]:
    try:
        data = gh_json("run", "view", str(run_id), "--json", "jobs") or {}
    except Fatal:
        return ["(could not read the jobs of the run)"]
    out = []
    for j in data.get("jobs", []):
        if j.get("conclusion") == "failure":
            steps = [s["name"] for s in j.get("steps", []) if s.get("conclusion") == "failure"]
            out.append(f"{j['name']}" + (f" > {', '.join(steps)}" if steps else ""))
    return out or ["(no failed job listed: see the run)"]


def run_ci(branch: str, sha: str, label: str) -> CiResult:
    """Push `sha` as `branch`, wait for ONE run of merge-train.yml on it, classify the result."""
    say(f"  CI: pushing {branch} ({label}, {sha[:7]})")
    git("push", "--quiet", "--force", REMOTE, f"{sha}:refs/heads/{branch}")
    t0 = time.time()
    start_timeout = float(os.environ.get("MERGE_TRAIN_START_TIMEOUT", "900"))
    ci_timeout = float(os.environ.get("MERGE_TRAIN_CI_TIMEOUT", str(150 * 60)))
    found = None
    while True:
        runs = gh_json("run", "list", "--workflow", WORKFLOW, "--branch", branch, "--limit", "20",
                       "--json", "databaseId,headSha,status,conclusion,url") or []
        mine = [r for r in runs if r.get("headSha") == sha]
        if mine:
            found = mine[0]
            if found.get("status") == "completed":
                break
        elif time.time() - t0 > start_timeout:
            raise Fatal(f"no run of {WORKFLOW} started on {branch} within {int(start_timeout)}s "
                        "(Actions disabled? no runner? workflow not on this branch?)", 2)
        if time.time() - t0 > ci_timeout:
            raise Fatal(f"CI on {branch} did not finish within {int(ci_timeout)}s: {found and found.get('url')}", 2)
        time.sleep(poll_seconds())
    concl = found.get("conclusion")
    rid = int(found["databaseId"])
    if concl == "success":
        return CiResult("success", found.get("url", ""), rid)
    if concl == "failure":
        return CiResult("failure", found.get("url", ""), rid, failed_jobs(rid))
    return CiResult("infra", found.get("url", ""), rid, [f"conclusion={concl}"])


def delete_branch(branch: str) -> None:
    git("push", "--quiet", REMOTE, f":refs/heads/{branch}", check=False)


# ── PR side effects ─────────────────────────────────────────────────────────
def set_status(sha: str, state: str, description: str, url: str = "") -> None:
    args = ["api", f"repos/{{owner}}/{{repo}}/statuses/{sha}", "-f", f"state={state}",
            "-f", "context=Full CI", "-f", f"description={description[:140]}"]
    if url:
        args += ["-f", f"target_url={url}"]
    gh(*args)


def comment_once(n: int, kind: str, head: str, text: str) -> None:
    marker = MARK.format(kind=kind, sha=head[:7])
    try:
        data = gh_json("pr", "view", str(n), "--json", "comments") or {}
        if any(marker in (c.get("body") or "") for c in data.get("comments", [])):
            return
    except Fatal:
        pass
    gh("pr", "comment", str(n), "--body", f"{marker}\n{text}", check=False)


def report_dropped(dropped: list[Dropped], comment: bool) -> None:
    for n, it, kind, msg in dropped:
        say(f"  DROPPED #{n}: {msg}")
        if comment and it:
            comment_once(it.n, kind, it.head,
                         f"merge train: left the train. {msg}.\n\n"
                         "Nothing was changed on this branch (no automatic update-branch). "
                         "Fix it and push; the next train will pick it up.")


# ── landing ─────────────────────────────────────────────────────────────────
def completo_for(items: list[Item], i: int) -> str:
    """'completo' only if no LATER PR of the chain touches this PR's files: then the
    tree that was tested holds this head's version of every file it changed, and the
    main-side shortcuts (Android «already verified») stay sound for its merge commit."""
    later = set().union(*[x.files for x in items[i + 1:]]) if i + 1 < len(items) else set()
    return "completo" if not (items[i].files & later) else "treno"


def land(items: list[Item], base: str, train_id: str, run_url: str) -> str:
    """Merge items in order. Returns 'merged' or 'rebuild' (nothing merged, main/head moved)."""
    expected = base
    for i, it in enumerate(items):
        cur = remote_sha(f"refs/heads/{BASE_BRANCH}")
        if cur != expected:
            if i == 0:
                say(f"  main moved ({expected[:7]} -> {cur[:7]}) before any merge: train must be rebuilt")
                return "rebuild"
            raise Fatal(f"main moved to {cur[:7]} while landing (expected {expected[:7]}); "
                        f"merged so far: {items[:i]}, not merged: {items[i:]}. Run a new train for the rest "
                        "(main's own CI covers what is in it).", 3)
        info = gh_json("pr", "view", str(it.n), "--json", "state,headRefOid,mergeable") or {}
        if info.get("state") != "OPEN" or info.get("headRefOid") != it.head:
            if i == 0:
                say(f"  {it}: closed or head changed since the train started: train must be rebuilt")
                return "rebuild"
            raise Fatal(f"{it} changed after the train started (state={info.get('state')}), "
                        f"merged so far: {items[:i]}; not merged: {items[i:]}.", 3)
        # Best effort: GitHub's own test-merge of this PR, when it is up to date, must
        # produce the tree we tested. A mismatch means GitHub would land something else.
        m = git("fetch", "--quiet", "--no-tags", REMOTE, f"refs/pull/{it.n}/merge", check=False)
        if m.returncode == 0:
            gm = git("rev-parse", "FETCH_HEAD").stdout.strip()
            gparents = git("rev-list", "--parents", "-n", "1", gm).stdout.split()[1:]
            if gparents and gparents[0] == expected and tree_of(gm) != it.tree:
                raise Fatal(f"GitHub's merge of {it} on main gives a different tree than the tested one: stop.", 3)
        desc = f"{completo_for(items, i)}: treno {train_id}, {len(items)} PR, tests/images/android verdi sull'albero unito"
        set_status(it.head, "success", desc, run_url)
        p = gh("pr", "merge", str(it.n), "--squash", "--match-head-commit", it.head, check=False)
        if p.returncode != 0:
            set_status(it.head, "pending", "treno: merge non riuscito, nulla verificato per questa testa", run_url)
            raise Fatal(f"gh pr merge {it.n} failed: {(p.stderr or p.stdout).strip()}\n"
                        f"merged so far: {items[:i]}; not merged: {items[i:]}.", 3)
        new = fetch_main()
        parents = git("rev-list", "--parents", "-n", "1", new).stdout.split()[1:]
        if new != remote_sha(f"refs/heads/{BASE_BRANCH}") or parents != [expected] or tree_of(new) != it.tree:
            raise Fatal(f"after merging {it}, main ({new[:7]}) is not the tested tree on top of {expected[:7]}. "
                        "main may hold an untested tree: look at main's CI NOW.", 3)
        say(f"  merged {it} -> main {new[:7]} (tree equals the tested one)")
        expected = new
    return "merged"


# ── commands ────────────────────────────────────────────────────────────────
def pick(args, prs: list[dict]) -> tuple[list[dict], list[tuple[int, str]]]:
    excluded = {int(x) for x in re.split(r"[,\s]+", args.exclude or os.environ.get("MERGE_TRAIN_EXCLUDE", "")) if x}
    wanted = [int(x) for x in args.prs]
    pool = [p for p in prs if not wanted or p["number"] in wanted]
    missing = [(n, "not an open PR to main") for n in wanted if n not in {p["number"] for p in prs}]
    ready, notready = [], list(missing)
    for p in pool:
        why = classify(p, excluded)
        (notready.append((p["number"], why)) if why else ready.append(p))
    return ready, notready


def cmd_plan(args) -> int:
    base = fetch_main()
    prs = list_open_prs()
    ready, notready = pick(args, prs)
    batch = build_batch(ready, args.max, base)
    out = {"main": base, "ready": [p["number"] for p in ready], "not_ready": notready,
           "batch": [p["number"] for p in batch], "dropped": []}
    if batch:
        items, dropped = assemble(batch, base, "plan")
        out["batch"] = [i.n for i in items]
        out["dropped"] = [{"pr": n, "kind": k, "why": m} for n, _, k, m in dropped]
        out["final_tree"] = items[-1].tree if items else ""
    if args.json:
        say(json.dumps(out, indent=2))
        return 0
    say(f"main {base[:7]}; N max {args.max}")
    say("not ready:" if notready else "not ready: none")
    for n, why in notready:
        say(f"  #{n}: {why}")
    say(f"ready: {', '.join(f'#{n}' for n in out['ready']) or 'none'}")
    say(f"proposed train ({len(out['batch'])}): {', '.join(f'#{n}' for n in out['batch']) or 'none'}")
    for d in out["dropped"]:
        say(f"  would drop #{d['pr']}: {d['why']}")
    rest = [n for n in out["ready"] if n not in out["batch"] and n not in {d["pr"] for d in out["dropped"]}]
    if rest:
        say(f"next trains: {', '.join(f'#{n}' for n in rest)}")
    say("(nothing was changed)")
    return 0


def cmd_status(args) -> int:
    say(f"main {remote_sha('refs/heads/main')[:7]}")
    info = lock_info()
    say(f"lock: {info['owner']} since {info['started']}" if info else "lock: free")
    out = git("ls-remote", "--heads", REMOTE, "refs/heads/train/*").stdout.split()
    for sha, ref in zip(out[0::2], out[1::2]):
        br = ref.removeprefix("refs/heads/")
        runs = gh_json("run", "list", "--workflow", WORKFLOW, "--branch", br, "--limit", "5",
                       "--json", "headSha,status,conclusion,url") or []
        mine = [r for r in runs if r.get("headSha") == sha]
        st = (mine[0]["conclusion"] or mine[0]["status"]) if mine else "no run yet"
        say(f"train branch {br} @ {sha[:7]}: {st} {mine[0]['url'] if mine else ''}")
    if not out:
        say("train branches: none")
    return 0


def cmd_unlock(args) -> int:
    info = lock_info()
    if not info:
        say("no lock")
        return 0
    say(f"removing the lock held by {info['owner']} since {info['started']}")
    release_lock()
    return 0


def cmd_run(args) -> int:
    acquire_lock()
    created: list[str] = []
    trains = 0
    dropped_all: set[int] = set()
    try:
        rebuilds = 0
        while True:
            if trains >= args.max_trains:
                say(f"stopping: {trains} trains run (--max-trains)")
                break
            base = fetch_main()
            prs = [p for p in list_open_prs() if p["number"] not in dropped_all]
            ready, notready = pick(args, prs)
            for n, why in notready:
                say(f"  skip #{n}: {why}")
            batch = build_batch(ready, args.max, base)
            if not batch:
                say("nothing ready: done")
                break
            train_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S") + f"-{base[:7]}"
            say(f"train {train_id}: main {base[:7]}, PRs {[p['number'] for p in batch]}")
            items, dropped = assemble(batch, base, train_id)
            report_dropped(dropped, comment=True)
            dropped_all |= {n for n, _, _, _ in dropped}
            if not items:
                continue
            branch = f"train/{train_id}"
            created.append(branch)
            trains += 1
            res = run_ci(branch, items[-1].commit, f"{len(items)} PR")
            if res.kind == "infra":
                raise Fatal(f"CI run did not complete normally ({', '.join(res.failed)}): {res.url}\n"
                            "Not blaming any PR. Nothing merged. Look at the run, then run again.", 2)
            if res.ok:
                outcome = land(items, base, train_id, res.url)
                delete_branch(branch)
                if outcome == "rebuild":
                    rebuilds += 1
                    if rebuilds > 2:
                        raise Fatal("main or a PR head moved three times in a row: stopping, nothing merged.")
                    continue
                continue
            # red: bisect on prefixes of the chain
            say(f"  RED: {res.url}")
            for j in res.failed:
                say(f"    failed: {j}")
            lo, hi, red = 0, len(items), res
            while hi - lo > 1:
                mid = (lo + hi) // 2
                sub = f"{branch}-p{mid}"
                created.append(sub)
                trains += 1
                r = run_ci(sub, items[mid - 1].commit, f"first {mid} of {len(items)}")
                delete_branch(sub)
                if r.kind == "infra":
                    raise Fatal(f"CI run did not complete normally ({', '.join(r.failed)}): {r.url}\n"
                                "Not blaming any PR. Nothing merged. Look at the run, then run again.", 2)
                if r.ok:
                    lo = mid
                else:
                    hi, red = mid, r
            guilty = items[hi - 1]
            what = "; ".join(red.failed)
            if len(items) == 1:
                say(f"  {guilty} is red alone. If main is red too, it is not this PR: check main's last run.")
            say(f"  GUILTY {guilty}: first red prefix ({hi} of {len(items)}); failed: {what} {red.url}")
            set_status(guilty.head, "failure", f"completo: treno {train_id}: {what}"[:140], red.url)
            comment_once(guilty.n, "red", guilty.head,
                         f"merge train {train_id}: removed from the train because the full CI is red with this PR "
                         f"and green without it. Failed: {what}\n\nRun: {red.url}\n\n"
                         "Fix and push (a new head gets a new chance). Not rerun blindly.")
            dropped_all.add(guilty.n)
            delete_branch(branch)
            if lo > 0:
                say(f"  prefix of {lo} PR(s) is green and was tested: landing it")
                outcome = land(items[:lo], base, train_id, red.url)
                if outcome == "rebuild":
                    say("  main moved meanwhile: the rest will be rebuilt on the next loop")
            continue
    except KeyboardInterrupt:
        say("interrupted")
        return 130
    except Fatal as e:
        say(f"STOP: {e}")
        return e.code
    finally:
        for b in created:
            delete_branch(b)
        release_lock()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("prs", nargs="*", help="PR numbers (default: every ready PR, oldest first)")
        sp.add_argument("--max", type=int, default=int(os.environ.get("MERGE_TRAIN_MAX", "6")), help="PRs per train (default 6)")
        sp.add_argument("--exclude", default="", help="comma-separated PR numbers to leave out")
        if name == "plan":
            sp.add_argument("--json", action="store_true")
        else:
            sp.add_argument("--max-trains", type=int, default=8, help="CI runs allowed in one invocation, bisect included")
    sub.add_parser("status")
    sub.add_parser("unlock")
    args = ap.parse_args(argv)
    try:
        return {"plan": cmd_plan, "run": cmd_run, "status": cmd_status, "unlock": cmd_unlock}[args.cmd](args)
    except Fatal as e:
        say(f"STOP: {e}")
        return e.code


if __name__ == "__main__":
    sys.exit(main())
