# SPDX-License-Identifier: AGPL-3.0-only
"""Local forks of a project: linked worktrees and clones of the same remote (SPEC §86).

A "fork" is a working copy of a project that is not the project itself:

* a **linked worktree** (`git rev-parse --git-common-dir` differs from
  `--git-dir`; on disk its `.git` is a file) of a main checkout, wherever the
  main checkout lives (in the root, or in `CODE_FORKS_EXTRA_REPOS`);
* a **clone** of the same remote as a main project (another top-level folder
  of the root whose `origin` is the same repository).

The **main project** of a remote is one checkout in the root: the one that
owns the most worktrees in the root, then one not named like a worktree
(`wt-…`), then the one named like the repository, then by name. The picker
shows only main projects; their forks are a count and a list on demand.

States (the clients show them in Italian):

* `merged` («già unito») — the fork's commits are in the default branch:
  its tip is an ancestor of it, every commit has an equivalent there
  (`git cherry`: a rebase, or a squash of a one-commit branch), the whole branch diff equals one commit of
  it (`git patch-id`: a squash merge, also when the branch is gone upstream),
  or its pull request is merged AND the PR head is the fork's tip (brain-assist
  passes the PRs; nothing is fetched from here). Every proof covers the tip,
  so a merged fork never holds commits beyond what was merged. Git-only proofs
  wait `CODE_FORKS_GRACE_H` after the last activity: a worktree just created
  from `main` is an ancestor of it too.
* `abandoned` («abbandonato») — not merged, no open PR, last commit older than
  `CODE_FORKS_STALE_DAYS`. Shown, never removed automatically.
* `active` («attivo») — everything else.

Cleanup (`cleanup`) removes ONLY merged forks that are clean (no uncommitted
or untracked files), never a main checkout, never the folder of an ERI Code
session that is not finished, never a path outside the root:

* worktree: `git worktree remove` (no `--force`: git refuses a dirty one
  again), the branch deleted with `git branch -d`, or `-D` when the merge was
  proven another way (squash, PR) — never the default branch — then
  `git worktree prune`;
* clone: moved to `<root>/.trash/forks/` (kept `CODE_FORKS_TRASH_DAYS`, 30,
  like the rest of the 30-day trash), never deleted outright; only when it has
  no stash, no linked worktree and no other local branch with commits no
  remote has.

Every step is logged (`<state>/forks.log`, JSON lines, no secrets).

Read-only git runs with `GIT_OPTIONAL_LOCKS=0`; scans are parallel and cached
for `TTL_S`; the cleanup always rescans first.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import gitsafe
from .config import Settings, forbidden_roots, settings

log = logging.getLogger("code-runner.forks")

TTL_S = 60.0
WORKERS = 8
PATCH_WINDOW = 1500          # commits of the default branch compared by patch-id
TRASH_DIR = os.path.join(".trash", "forks")
STATES = ("active", "merged", "abandoned")


# ── git ─────────────────────────────────────────────────────────────────────

def _env(readonly: bool) -> Dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp",
           "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_COUNT": "1",
           "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
    if readonly:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    return gitsafe.harden(env)


def git(path: str, *args: str, timeout: float = 30.0, input_text: Optional[str] = None,
        owner_of: Optional[str] = None, readonly: bool = True) -> subprocess.CompletedProcess:
    """git in `path`; writes run as the owner of `owner_of` (the repo's .git)
    when the runner is root, like the rest of the runner."""
    kw: Dict[str, Any] = {}
    if owner_of and os.geteuid() == 0:
        try:
            st = os.stat(owner_of)
            if (st.st_uid, st.st_gid) != (0, 0):
                kw.update(user=st.st_uid, group=st.st_gid, extra_groups=[], umask=0o002)
        except OSError:
            pass
    try:
        argv = ["git", "-C", path, *args]
        return subprocess.run(argv, env=gitsafe.for_call(_env(readonly), argv), capture_output=True,
                              text=True, errors="replace", timeout=timeout, input=input_text, **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(args, 125, "", type(e).__name__)


def _out(path: str, *args: str, timeout: float = 30.0) -> Optional[str]:
    r = git(path, *args, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else None


# ── remotes ─────────────────────────────────────────────────────────────────

_SCP_RX = re.compile(r"^(?:[^@/]+@)?([^:/]+):(?!//)(.+)$")


def remote_key(url: str) -> str:
    """`host/owner/name` (lowercase, no `.git`, no credentials): the identity
    of a repository whatever the URL form (https, ssh, scp-like)."""
    u = (url or "").strip()
    if not u:
        return ""
    if "://" in u:
        rest = u.split("://", 1)[1]
        host, _, path = rest.partition("/")
        host = host.rsplit("@", 1)[-1]
        if u.lower().startswith("ssh://"):
            host = host.split(":", 1)[0]        # ssh port is not part of the identity
    else:
        m = _SCP_RX.match(u)
        if not m:
            return "file:" + os.path.normpath(u).lower()
        host, path = m.group(1), m.group(2)
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    host = host.lower()
    if host in ("www.github.com", "ssh.github.com"):
        host = "github.com"
    return f"{host}/{path}".lower()


def owner_repo(url: str) -> Optional[Tuple[str, str]]:
    key = remote_key(url)
    parts = key.split("/")
    return (parts[-2], parts[-1]) if len(parts) >= 3 and not key.startswith("file:") else None


def _origin(path: str) -> str:
    """origin's URL (else the first remote), read with `git config --file`
    so that a broken worktree never matters. Credentials never leave here."""
    cfg = os.path.join(path, "config")
    r = git("/", "config", "--file", cfg, "--get-regexp", r"^remote\..*\.url$", timeout=10)
    rows = []
    for line in (r.stdout or "").splitlines():
        k, _, v = line.strip().partition(" ")
        if v:
            rows.append((k != "remote.origin.url", k, v))
    rows.sort()
    return rows[0][2] if rows else ""


# ── discovery (cheap: file reads, one `git config` per checkout) ────────────

@dataclass
class Checkout:
    """A repository with its own .git directory (a main candidate)."""
    path: str                 # absolute real path of the working tree
    common: str               # its .git directory (real path)
    url: str = ""             # origin (clean of credentials only in the answers)
    key: str = ""
    in_root: bool = True
    worktrees: List["Linked"] = field(default_factory=list)


@dataclass
class Linked:
    """A linked worktree folder in the root."""
    path: str
    gitdir: str               # <common>/worktrees/<name>
    common: str
    reachable: bool


@dataclass
class Group:
    """A main project and its forks (worktrees + clones), one per remote."""
    key: str
    main: Optional[Checkout]
    url: str = ""
    checkouts: List[Checkout] = field(default_factory=list)   # every checkout of this remote
    worktrees: List[Linked] = field(default_factory=list)
    clones: List[Checkout] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.worktrees) + len(self.clones)


def _read_gitfile(p: str) -> Optional[str]:
    try:
        with open(p, encoding="utf-8") as f:
            head = f.read(4096).strip()
    except OSError:
        return None
    return head[len("gitdir:"):].strip() if head.startswith("gitdir:") else None


def _linked(path: str) -> Optional[Linked]:
    gd = _read_gitfile(os.path.join(path, ".git"))
    if not gd:
        return None
    if not os.path.isabs(gd):
        gd = os.path.normpath(os.path.join(path, gd))
    common = ""
    try:
        with open(os.path.join(gd, "commondir"), encoding="utf-8") as f:
            c = f.read().strip()
        common = os.path.realpath(c if os.path.isabs(c) else os.path.join(gd, c))
    except OSError:
        # the main repo is not reachable from here (not mounted): guess it
        # from the path git wrote, for the grouping only
        m = re.match(r"^(.*)/worktrees/[^/]+/?$", gd)
        common = m.group(1) if m else gd
    reachable = os.path.isdir(gd) and os.path.isdir(common)
    return Linked(path=os.path.realpath(path), gitdir=os.path.realpath(gd) if reachable else gd,
                  common=common, reachable=reachable)


def _checkout(path: str, in_root: bool) -> Optional[Checkout]:
    g = os.path.join(path, ".git")
    if not os.path.isdir(g):
        return None
    url = _origin(g)
    real = os.path.realpath(path)
    return Checkout(path=real, common=os.path.realpath(g), url=url,
                    key=remote_key(url) or f"local:{real}", in_root=in_root)


def _top_dirs(root: str) -> Iterable[str]:
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(root, n)
        if n.startswith(".") or os.path.islink(p) or not os.path.isdir(p):
            continue
        out.append(p)
    return out


def _main_score(c: Checkout, s: Settings) -> Tuple:
    name = os.path.basename(c.path)
    repo = c.key.rsplit("/", 1)[-1]
    in_root_wts = sum(1 for w in c.worktrees if w.path.startswith(os.path.realpath(s.root) + "/"))
    return (not c.in_root, -in_root_wts, name.startswith(("wt-", s.worktree_prefix)), name.lower() != repo, name)


def discover(s: Optional[Settings] = None) -> Dict[str, Any]:
    """Every main project of the root with its forks. Cheap: no git status,
    no history walk (that is `inspect`). Returns
    `{groups: {key: Group}, by_path: {real path: key}, unreachable: [Linked]}`."""
    s = s or settings()
    root = os.path.realpath(s.root)
    checkouts: Dict[str, Checkout] = {}           # common dir -> checkout
    linked: List[Linked] = []
    for p in _top_dirs(root):
        c = _checkout(p, True)
        if c is not None:
            checkouts[c.common] = c
            continue
        w = _linked(p)
        if w is not None:
            linked.append(w)
    for extra in s.forks_extra_repos:
        if any(extra.startswith(r) for r in forbidden_roots()):  # e.g. Unraid's FUSE share: never scanned
            continue
        c = _checkout(extra, False)
        if c is not None and c.common not in checkouts:
            checkouts[c.common] = c
    unreachable: List[Linked] = []
    for w in linked:
        owner = checkouts.get(w.common)
        if owner is None or not w.reachable:
            unreachable.append(w)
            continue
        owner.worktrees.append(w)
    groups: Dict[str, Group] = {}
    for c in checkouts.values():
        g = groups.setdefault(c.key, Group(key=c.key, main=None, url=c.url))
        g.checkouts.append(c)
    for g in groups.values():
        g.checkouts.sort(key=lambda c: _main_score(c, s))
        g.main = g.checkouts[0] if g.checkouts[0].in_root else None
        for c in g.checkouts:
            g.worktrees += c.worktrees
            if c is not g.main and c.in_root:
                g.clones.append(c)
    by_path: Dict[str, str] = {}
    for g in groups.values():
        for c in g.checkouts:
            by_path[c.path] = g.key
        for w in g.worktrees:
            by_path[w.path] = g.key
    return {"groups": groups, "by_path": by_path, "unreachable": unreachable}


def fork_paths(s: Optional[Settings] = None) -> Tuple[Set[str], Dict[str, int]]:
    """For the picker: (real paths that are forks — hidden at the top level,
    {real path of a main project: number of forks})."""
    d = discover(s)
    hidden: Set[str] = set()
    counts: Dict[str, int] = {}
    for g in d["groups"].values():
        hidden.update(c.path for c in g.clones)
        hidden.update(w.path for w in g.worktrees)
        if g.main is not None:
            counts[g.main.path] = g.count
    return hidden, counts


# ── inspection (git per fork) ───────────────────────────────────────────────

_PATCH_CACHE: Dict[Tuple[str, str], Set[str]] = {}
_PATCH_LOCK = threading.Lock()
_PATCH_KEYS: Dict[Tuple[str, str], threading.Lock] = {}


def _git_bytes(path: str, *args: str, data: Optional[bytes] = None, timeout: float = 120.0) -> bytes:
    """git with bytes in and out: diffs may hold any encoding (binary files)."""
    try:
        argv = ["git", "-C", path, *args]
        r = subprocess.run(argv, env=gitsafe.for_call(_env(True), argv), capture_output=True,
                           timeout=timeout, input=data)
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return r.stdout if r.returncode == 0 else b""


def _patch_ids(path: str, ref_sha: str) -> Set[str]:
    """Patch ids of the last PATCH_WINDOW non-merge commits of the default
    branch: one walk per repository and tip (cached; parallel inspections of
    the same repository wait for the first one)."""
    common = _out(path, "rev-parse", "--path-format=absolute", "--git-common-dir") or path
    key = (common, ref_sha)
    with _PATCH_LOCK:
        if key in _PATCH_CACHE:
            return _PATCH_CACHE[key]
        lock = _PATCH_KEYS.setdefault(key, threading.Lock())
    with lock:
        with _PATCH_LOCK:
            if key in _PATCH_CACHE:
                return _PATCH_CACHE[key]
        log_p = _git_bytes(path, "log", "-p", "--no-merges", "--no-color", "--no-ext-diff", "--no-textconv",
                           f"-n{PATCH_WINDOW}", ref_sha)
        ids: Set[str] = set()
        if log_p:
            out = _git_bytes(path, "patch-id", "--stable", data=log_p)
            ids = {ln.split()[0].decode() for ln in out.splitlines() if ln.strip()}
        with _PATCH_LOCK:
            if len(_PATCH_CACHE) > 64:
                _PATCH_CACHE.clear()
            _PATCH_CACHE[key] = ids
            _PATCH_KEYS.pop(key, None)
    return ids


def _branch_patch_id(path: str, base: str, tip: str) -> Optional[str]:
    d = _git_bytes(path, "diff", "--no-color", "--no-ext-diff", "--no-textconv", base, tip, timeout=60)
    if not d.strip():
        return None
    first = _git_bytes(path, "patch-id", "--stable", data=d, timeout=60).split()
    return first[0].decode() if first else None


def default_ref(path: str) -> Tuple[str, List[str]]:
    """(default branch name, the refs that count as «the default branch»:
    origin's and the local one, those that exist)."""
    name = ""
    head = _out(path, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if head and "/" in head:
        name = head.split("/", 1)[1]
    if not name:
        for cand in ("main", "master", "trunk", "develop"):
            if _out(path, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{cand}") \
                    or _out(path, "rev-parse", "--verify", "-q", f"refs/heads/{cand}"):
                name = cand
                break
    refs = [r for r in (f"refs/remotes/origin/{name}", f"refs/heads/{name}")
            if name and _out(path, "rev-parse", "--verify", "-q", r)]
    return name, refs


def _activity(f_path: str, gitdir: str) -> float:
    """When the fork was last touched: its HEAD / index / the folder."""
    best = 0.0
    for p in (os.path.join(gitdir, "HEAD"), os.path.join(gitdir, "index"), f_path):
        try:
            best = max(best, os.stat(p).st_mtime)
        except OSError:
            pass
    return best


def inspect(path: str, kind: str, gitdir: str, main_path: str, prs: Optional[Dict[str, Any]] = None,
            s: Optional[Settings] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """Everything the clients show about one fork, and whether it may be cleaned."""
    s = s or settings()
    now = now or time.time()
    root = os.path.realpath(s.root)
    rel = os.path.relpath(path, root) if path.startswith(root + "/") else path
    row: Dict[str, Any] = {"path": rel, "name": os.path.basename(path), "kind": kind,
                           "main": os.path.relpath(main_path, root) if main_path.startswith(root + "/") else main_path}
    branch = _out(path, "symbolic-ref", "-q", "--short", "HEAD")
    tip = _out(path, "rev-parse", "-q", "--verify", "HEAD^{commit}")
    row.update(branch=branch, head=tip[:12] if tip else None)
    if not tip:
        row.update(state="active", cleanable=False, blocked=["no_commit"], dirty=None)
        return row
    last = _out(path, "log", "-1", "--format=%ct", tip)
    row["last_commit"] = int(last) if last and last.isdigit() else None
    name, refs = default_ref(path)
    row["default_branch"] = name or None
    base = refs[0] if refs else ""
    if base:
        lr = _out(path, "rev-list", "--left-right", "--count", f"{base}...{tip}")
        try:
            behind, ahead = (int(x) for x in (lr or "0 0").split())
        except ValueError:
            behind, ahead = 0, 0
        row.update(ahead=ahead, behind=behind)
    st = git(path, "status", "--porcelain=v1", "-uall", "--ignore-submodules=none", timeout=60)
    dirty = st.returncode != 0 or bool(st.stdout.strip())
    row["dirty"] = dirty
    row["changes"] = len(st.stdout.splitlines()) if st.returncode == 0 else None
    unp = _out(path, "rev-list", "--count", tip, "--not", "--remotes")
    row["unpushed"] = int(unp) if unp and unp.isdigit() else 0
    gone = False
    if branch:
        track = _out(path, "for-each-ref", "--format=%(upstream)|%(upstream:track)", f"refs/heads/{branch}") or ""
        up, _, tr = track.partition("|")
        row["upstream"] = up.replace("refs/remotes/", "", 1) or None
        gone = "gone" in tr
    row["upstream_gone"] = gone
    pr = (prs or {}).get(branch or "") if branch else None
    if pr:
        row["pr"] = {k: pr.get(k) for k in ("number", "url", "state", "merged", "title") if k in pr}

    # merged? every proof covers the tip
    merged_by = None
    if name and branch == name:
        merged_by = None                      # the default branch itself is never «a merged fork»
    elif pr and pr.get("merged") and str(pr.get("head_sha") or "").lower() == tip.lower():
        # the PR merged exactly this tip: nothing on the branch is newer than the merge
        merged_by = "pr"
    if merged_by is None and refs and not (name and branch == name):
        for ref in refs:
            if git(path, "merge-base", "--is-ancestor", tip, ref).returncode == 0:
                merged_by = "ancestry"
                break
        if merged_by is None and base:
            ch = _out(path, "cherry", base, tip) or ""
            lines = [ln for ln in ch.splitlines() if ln.strip()]
            if lines and all(ln.startswith("-") for ln in lines):
                merged_by = "cherry"
        if merged_by is None and base:
            mb = _out(path, "merge-base", base, tip)
            ref_sha = _out(path, "rev-parse", base)
            if mb and ref_sha:
                pid = _branch_patch_id(path, mb, tip)
                if pid and pid in _patch_ids(path, ref_sha):
                    merged_by = "squash"
    activity = max(_activity(path, gitdir), float(row.get("last_commit") or 0))
    row["activity"] = int(activity)
    if merged_by and merged_by != "pr" and now - activity < s.forks_grace_h * 3600:
        row["grace"] = True                   # just created or just used: not yet «merged»
        merged_by = None
    row["merged_by"] = merged_by
    if merged_by:
        state = "merged"
    elif (not pr or pr.get("state") != "open") and row.get("last_commit") \
            and now - row["last_commit"] > s.forks_stale_days * 86400:
        state = "abandoned"
    else:
        state = "active"
    row["state"] = state

    blocked: List[str] = []
    if state != "merged":
        blocked.append("not_merged")
    if dirty:
        blocked.append("dirty")
    if not path.startswith(root + "/"):
        blocked.append("outside_root")
    if kind == "worktree":
        if os.path.exists(os.path.join(gitdir, "locked")):
            blocked.append("locked")
    else:
        if _out(path, "rev-parse", "-q", "--verify", "refs/stash"):
            blocked.append("stash")
        wl = _out(path, "worktree", "list", "--porcelain") or ""
        if sum(1 for ln in wl.splitlines() if ln.startswith("worktree ")) > 1:
            blocked.append("has_worktrees")
        others = [b for b in (_out(path, "for-each-ref", "--format=%(refname)", "refs/heads") or "").splitlines()
                  if b and b != f"refs/heads/{branch}"]
        if others:
            n = _out(path, "rev-list", "--count", *others, "--not", "--remotes", *refs)
            if n and n.isdigit() and int(n) > 0:
                blocked.append("unpushed_branches")
    row["blocked"] = blocked
    row["cleanable"] = not blocked
    return row


# ── scans (parallel, cached) ────────────────────────────────────────────────

_SCAN_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_SCAN_LOCK = threading.Lock()


def _pr_map(prs: Optional[Dict[str, Any]], key: str) -> Dict[str, Any]:
    """`prs` as brain-assist sends it: {remote key: {branch: pr}}; `*` = the
    PRs of the one project being scanned (brain-assist knows its forge repo,
    not the runner's key)."""
    if not prs:
        return {}
    if "*" in prs and isinstance(prs["*"], dict):
        return prs["*"]
    if key in prs and isinstance(prs[key], dict):
        return prs[key]
    return {}


def _group_rows(g: Group, prs: Dict[str, Any], s: Settings) -> List[Dict[str, Any]]:
    jobs = []
    main_path = g.main.path if g.main else (g.checkouts[0].path if g.checkouts else "")
    for w in g.worktrees:
        owner = next((c for c in g.checkouts if c.common == w.common), None)
        jobs.append((w.path, "worktree", w.gitdir, owner.path if owner else main_path))
    for c in g.clones:
        jobs.append((c.path, "clone", c.common, main_path))
    if not jobs:
        return []
    now = time.time()

    def one(j):
        try:
            return inspect(j[0], j[1], j[2], j[3], prs, s, now)
        except Exception as e:  # noqa: BLE001
            log.exception("fork inspect %s", j[0])
            return {"path": j[0], "name": os.path.basename(j[0]), "kind": j[1], "state": "active",
                    "cleanable": False, "blocked": ["error"], "error": type(e).__name__}

    with ThreadPoolExecutor(max_workers=min(WORKERS, len(jobs))) as ex:
        rows = list(ex.map(one, jobs))
    order = {"merged": 0, "active": 1, "abandoned": 2}
    rows.sort(key=lambda r: (order.get(r.get("state"), 3), -(r.get("last_commit") or 0)))
    return rows


def _summary(g: Group, rows: List[Dict[str, Any]], s: Settings) -> Dict[str, Any]:
    root = os.path.realpath(s.root)
    counts = {st: sum(1 for r in rows if r.get("state") == st) for st in STATES}
    counts["cleanable"] = sum(1 for r in rows if r.get("cleanable"))
    counts["merged_dirty"] = sum(1 for r in rows if r.get("state") == "merged" and r.get("dirty"))
    main = g.main
    return {"key": g.key, "url": _clean(g.url),
            "path": os.path.relpath(main.path, root) if main and main.path.startswith(root + "/") else None,
            "main": main.path if main else None, "external": main is None,
            "default_branch": next((r.get("default_branch") for r in rows if r.get("default_branch")), None),
            "counts": counts, "forks": rows}


def _clean(url: str) -> str:
    u = (url or "").strip()
    return re.sub(r"(://)[^/@]+@", r"\1", u)


def scan(project: Optional[str] = None, key: Optional[str] = None, prs: Optional[Dict[str, Any]] = None,
         fresh: bool = False, s: Optional[Settings] = None, sessions: Optional[Dict[str, str]] = None
         ) -> Dict[str, Any]:
    """The forks of one main project (by its folder `project`, relative to the
    root, or by its remote `key`), or of every project. `sessions` =
    {real path: session id} of ERI Code sessions not finished (protected)."""
    s = s or settings()
    d = discover(s)
    root = os.path.realpath(s.root)
    groups: List[Group] = list(d["groups"].values())
    if project:
        real = os.path.realpath(os.path.join(root, project.strip("/")))
        k = d["by_path"].get(real)
        groups = [d["groups"][k]] if k else []
    elif key:
        groups = [g for g in groups if g.key == key.lower()]
    out = []
    for g in groups:
        if not g.count:
            continue
        ck = (g.key, json.dumps(_pr_map(prs, g.key), sort_keys=True, default=str))
        with _SCAN_LOCK:
            hit = _SCAN_CACHE.get(ck)
        if hit and not fresh and hit[0] > time.time():
            summary = hit[1]
        else:
            summary = _summary(g, _group_rows(g, _pr_map(prs, g.key), s), s)
            with _SCAN_LOCK:
                if len(_SCAN_CACHE) > 128:
                    _SCAN_CACHE.clear()
                _SCAN_CACHE[ck] = (time.time() + TTL_S, summary)
        out.append(_protect(summary, sessions or {}, root))
    return {"projects": out, "unreachable": len(d["unreachable"]) if not (project or key) else None}


def _protect(summary: Dict[str, Any], sessions: Dict[str, str], root: str) -> Dict[str, Any]:
    """A fork that holds an ERI Code session not finished is never cleanable."""
    rows = []
    for r in summary["forks"]:
        real = os.path.realpath(r["path"] if os.path.isabs(r["path"]) else os.path.join(root, r["path"]))
        sid = sessions.get(real)
        if sid:
            r = {**r, "session": sid, "cleanable": False,
                 "blocked": sorted(set(r.get("blocked") or []) | {"session"})}
        rows.append(r)
    counts = dict(summary["counts"])
    counts["cleanable"] = sum(1 for r in rows if r.get("cleanable"))
    return {**summary, "forks": rows, "counts": counts}


def reset_cache() -> None:
    with _SCAN_LOCK:
        _SCAN_CACHE.clear()
    with _PATCH_LOCK:
        _PATCH_CACHE.clear()


# ── cleanup ─────────────────────────────────────────────────────────────────

def _log(s: Settings, entry: Dict[str, Any]) -> None:
    entry = {"ts": round(time.time()), **entry}
    log.info("forks cleanup: %s", json.dumps(entry, ensure_ascii=False))
    try:
        os.makedirs(s.state_dir, exist_ok=True)
        with open(os.path.join(s.state_dir, "forks.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("forks.log not writable")


def _remove_worktree(row: Dict[str, Any], real: str, s: Settings) -> Dict[str, Any]:
    main = row["main"] if os.path.isabs(row["main"]) else os.path.join(os.path.realpath(s.root), row["main"])
    own = os.path.join(main, ".git")
    steps = []
    r = git(main, "worktree", "remove", real, owner_of=own, readonly=False, timeout=120)
    steps.append({"step": "worktree remove", "rc": r.returncode, "err": (r.stderr or "").strip()[-200:]})
    if r.returncode != 0:
        return {"ok": False, "steps": steps}
    br = row.get("branch")
    if br and br != row.get("default_branch"):
        d = git(main, "branch", "-d", br, owner_of=own, readonly=False)
        steps.append({"step": "branch -d", "rc": d.returncode, "err": (d.stderr or "").strip()[-200:]})
        if d.returncode != 0 and row.get("merged_by") in ("squash", "pr", "cherry", "ancestry"):
            # merged into origin's default branch but not into this checkout's HEAD
            # (or squash-merged): the proof above covers the tip, nothing is lost
            dd = git(main, "branch", "-D", br, owner_of=own, readonly=False)
            steps.append({"step": "branch -D", "rc": dd.returncode, "err": (dd.stderr or "").strip()[-200:]})
    p = git(main, "worktree", "prune", owner_of=own, readonly=False)
    steps.append({"step": "worktree prune", "rc": p.returncode})
    return {"ok": True, "steps": steps}


def _trash_clone(real: str, s: Settings) -> Dict[str, Any]:
    root = os.path.realpath(s.root)
    trash = os.path.join(root, TRASH_DIR)
    os.makedirs(trash, exist_ok=True)
    dest = os.path.join(trash, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(real))
    os.rename(real, dest)            # same filesystem: a move, nothing copied, nothing deleted
    return {"ok": True, "steps": [{"step": "moved to trash", "to": os.path.relpath(dest, root)}]}


def purge_trash(s: Optional[Settings] = None, now: Optional[float] = None) -> List[str]:
    """Delete the trashed clones older than CODE_FORKS_TRASH_DAYS."""
    s = s or settings()
    now = now or time.time()
    trash = os.path.join(os.path.realpath(s.root), TRASH_DIR)
    gone = []
    try:
        names = os.listdir(trash)
    except OSError:
        return gone
    for n in names:
        p = os.path.join(trash, n)
        try:
            if os.path.islink(p) or now - os.stat(p).st_mtime < s.forks_trash_days * 86400:
                continue
        except OSError:
            continue
        shutil.rmtree(p, ignore_errors=True)
        gone.append(n)
        _log(s, {"action": "trash purge", "path": os.path.join(TRASH_DIR, n)})
    return gone


def cleanup(project: Optional[str] = None, key: Optional[str] = None, paths: Optional[List[str]] = None,
            prs: Optional[Dict[str, Any]] = None, dry_run: bool = False, s: Optional[Settings] = None,
            sessions: Optional[Dict[str, str]] = None, who: str = "") -> Dict[str, Any]:
    """Remove the merged, clean forks of a project (all of them, or only
    `paths`). Rescans first; every rule is checked again here."""
    s = s or settings()
    root = os.path.realpath(s.root)
    res: Dict[str, Any] = {"removed": [], "skipped": [], "errors": [], "dry_run": dry_run}
    data = scan(project, key, prs, fresh=True, s=s, sessions=sessions)
    want = {p.strip("/") for p in paths or []}
    mains = {os.path.realpath(c) for g in discover(s)["groups"].values() for c in
             [x.path for x in g.checkouts if x is g.main]}
    for proj in data["projects"]:
        for row in proj["forks"]:
            if want and row["path"] not in want:
                continue
            real = os.path.realpath(row["path"] if os.path.isabs(row["path"]) else os.path.join(root, row["path"]))
            blocked = list(row.get("blocked") or [])
            if real in mains or real == root or not real.startswith(root + "/"):
                blocked.append("main")
            if blocked or not row.get("cleanable"):
                res["skipped"].append({"path": row["path"], "reasons": sorted(set(blocked)) or ["not_cleanable"]})
                continue
            if dry_run:
                res["removed"].append({"path": row["path"], "branch": row.get("branch"), "kind": row["kind"]})
                continue
            try:
                out = _remove_worktree(row, real, s) if row["kind"] == "worktree" else _trash_clone(real, s)
            except Exception as e:  # noqa: BLE001
                out = {"ok": False, "steps": [{"step": "error", "err": type(e).__name__}]}
            entry = {"action": "remove" if row["kind"] == "worktree" else "trash", "who": who,
                     "path": row["path"], "branch": row.get("branch"), "head": row.get("head"),
                     "merged_by": row.get("merged_by"), "ok": out["ok"], "steps": out["steps"]}
            _log(s, entry)
            if out["ok"]:
                res["removed"].append({"path": row["path"], "branch": row.get("branch"), "kind": row["kind"],
                                       "merged_by": row.get("merged_by")})
            else:
                res["errors"].append({"path": row["path"], "steps": out["steps"]})
    if want:
        seen = {r["path"] for r in res["removed"]} | {r["path"] for r in res["skipped"]} \
            | {r["path"] for r in res["errors"]}
        for p in sorted(want - seen):
            res["skipped"].append({"path": p, "reasons": ["not_a_fork"]})
    if not dry_run:
        res["trash_purged"] = purge_trash(s)
        reset_cache()
    return res


def history(s: Optional[Settings] = None, limit: int = 50) -> List[Dict[str, Any]]:
    """The last cleanup steps (newest first), for the clients."""
    s = s or settings()
    try:
        with open(os.path.join(s.state_dir, "forks.log"), encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out
