# SPDX-License-Identifier: AGPL-3.0-only
"""After a merge: bring the local folder up to date, never forcing (SPEC §97.4).

The local folder is the checkout the session's worktree branched from
(`ws.repo`). Its default branch is fast-forwarded to the merged one only when
nothing local can be lost:

- the folder is clean → `git merge --ff-only`;
- the folder has changes, and EVERY changed path (staged, unstaged,
  untracked) already has exactly that content in the merged branch (typically
  the same edits prepared by hand before the session) → they are stashed, the
  branch is fast-forwarded and the stash, now redundant, is dropped (popped
  back if the fast-forward fails);
- anything else (different changes, local commits not on the remote, another
  branch checked out with a dirty tree) → nothing is touched and the reason is
  reported. No `reset --hard`, no `checkout -f`, no `clean`, ever.

The default branch not checked out is moved with `update-ref <new> <old>`
only when it is a fast-forward (the ref update is atomic against <old>).

git runs as the owner of the repository's `.git`, through `workspace.run`
(hooks, fsmonitor and the repository's drivers disarmed, #380). The fetch is
authenticated like the push: an explicit URL, the token as a one-process
header, and refused when the repository config could redirect it.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from . import gitsafe
from .config import settings
from .workspace import GitError, Workspace, _env, _git_identity, git


def _status(repo: str, own: str) -> List[Tuple[str, str]]:
    """(XY, path) of every change of the work tree (renames: both paths)."""
    r = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none",
            as_owner_of=own, readonly=True)
    out: List[Tuple[str, str]] = []
    parts = r.stdout.split("\0")
    i = 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if len(e) < 4:
            continue
        xy, path = e[:2], e[3:]
        out.append((xy, path))
        if "R" in xy or "C" in xy:
            if i < len(parts) and parts[i]:
                out.append(("D ", parts[i]))     # the old name of a rename: gone locally
            i += 1
    return out


def _target_blobs(repo: str, own: str, rev: str, paths: List[str]) -> Dict[str, str]:
    """{path: blob id} in `rev` for the given paths (absent = not there)."""
    if not paths:
        return {}
    r = git(repo, "ls-tree", "-z", "--full-tree", rev, "--", *paths, as_owner_of=own, readonly=True)
    out: Dict[str, str] = {}
    for e in r.stdout.split("\0"):
        meta, _, path = e.partition("\t")
        bits = meta.split()
        if len(bits) == 3 and bits[1] == "blob":
            out[path] = bits[2]
    return out


def changes_match(repo: str, own: str, rev: str) -> Tuple[bool, str]:
    """Does every local change already have exactly its content in `rev`?"""
    changes = _status(repo, own)
    if not changes:
        return True, ""
    if any(xy[0] == "U" or xy[1] == "U" or xy in ("AA", "DD") for xy, _ in changes):
        return False, "a merge conflict is in progress"
    paths = sorted({p for _, p in changes})
    target = _target_blobs(repo, own, rev, paths)
    present = [p for p in paths if os.path.lexists(os.path.join(repo, p))]
    for p in present:
        full = os.path.join(repo, p)
        if os.path.islink(full) or not os.path.isfile(full):
            return False, f"{p}: not a regular file"
    gone = [p for p in paths if p not in present]
    if any(p in target for p in gone):
        return False, "a file deleted locally is still in the merged branch"
    if present:
        hashes = _hash_paths(repo, own, present)
        if len(hashes) != len(present):
            return False, "local files could not be compared"
        for p, h in zip(present, hashes):
            if target.get(p) != h:
                return False, "local changes differ from the merged ones"
    return True, ""


def _hash_paths(repo: str, own: str, paths: List[str]) -> List[str]:
    from .workspace import _owner, run
    uid, gid = _owner(own)
    r = run(["git", "-C", repo, "hash-object", "--no-filters", "--stdin-paths"], cwd=repo, uid=uid, gid=gid,
            env={"GIT_OPTIONAL_LOCKS": "0"}, input_text="\n".join(paths) + "\n", timeout=120)
    return r.stdout.split()


def _rev(repo: str, own: str, ref: str) -> str:
    r = git(repo, "rev-parse", "-q", "--verify", ref + "^{commit}", as_owner_of=own, readonly=True, check=False)
    return r.stdout.strip() if r.returncode == 0 else ""


def realign(ws: Workspace, forge: Any, branch: str) -> Dict[str, Any]:
    """Fetch the merged default branch and fast-forward the local folder when
    it is safe. Never raises for a git problem: the outcome is reported."""
    from .forges import git_auth_env
    repo = ws.repo if ws.mode == "worktree" else ""
    if not repo or not os.path.isdir(os.path.join(repo, ".git")) or not branch:
        return {"state": "skipped", "reason": "no local folder to update"}
    own = os.path.join(repo, ".git")
    try:
        bad = gitsafe.push_config_problems(repo, _env(), ("local", "worktree"))
        if bad:
            return {"state": "not_touched",
                    "reason": "the folder's git config sets " + ", ".join(sorted(set(bad))[:3])}
        remote_ref = f"refs/remotes/origin/{branch}"
        try:
            git(repo, "fetch", "--no-tags", forge.repo_git_url(), f"+refs/heads/{branch}:{remote_ref}",
                as_owner_of=own, env=git_auth_env(forge), timeout=180)
        except GitError as e:
            return {"state": "not_touched", "reason": "fetch failed: " + forge.redact(str(e))[-200:]}
        new = _rev(repo, own, remote_ref)
        local = _rev(repo, own, f"refs/heads/{branch}")
        if not new or not local:
            return {"state": "not_touched", "reason": f"no local {branch} branch"}
        if new == local:
            return {"state": "up_to_date"}
        anc = git(repo, "merge-base", "--is-ancestor", local, new, as_owner_of=own, readonly=True, check=False)
        if anc.returncode != 0:
            return {"state": "not_touched", "reason": f"the local {branch} has commits that are not on the remote"}
        head = git(repo, "symbolic-ref", "-q", "HEAD", as_owner_of=own, readonly=True, check=False).stdout.strip()
        if head != f"refs/heads/{branch}":
            # not checked out: moving the ref touches no file (atomic against `local`)
            git(repo, "update-ref", f"refs/heads/{branch}", new, local, as_owner_of=own)
            return {"state": "fast_forward", "reason": f"{branch} was not checked out"}
        if not _status(repo, own):
            git(repo, "merge", "--ff-only", new, as_owner_of=own, timeout=180)
            return {"state": "fast_forward"}
        ok, why = changes_match(repo, own, new)
        if not ok:
            return {"state": "not_touched", "reason": why}
        git(repo, "stash", "push", "--include-untracked", "-m", "ERI Code: changes already merged",
            as_owner_of=own, env=_git_identity(settings()), timeout=120)
        try:
            git(repo, "merge", "--ff-only", new, as_owner_of=own, timeout=180)
        except GitError:
            git(repo, "stash", "pop", as_owner_of=own, check=False, timeout=120)
            return {"state": "not_touched", "reason": "the fast-forward failed; local changes restored"}
        git(repo, "stash", "drop", as_owner_of=own, check=False)
        return {"state": "cleaned_fast_forward"}
    except (GitError, OSError) as e:
        return {"state": "not_touched", "reason": forge.redact(str(e))[-200:]}
    except Exception as e:  # noqa: BLE001 - timeouts and the like: reported, never raised
        return {"state": "not_touched", "reason": type(e).__name__}
