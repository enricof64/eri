# SPDX-License-Identifier: AGPL-3.0-only
"""The fork graph of a main project (SPEC §87): the default branch plus every
fork's branch over a bounded window, laid out in lanes on the server.

One layout for every client: the runner returns the commits in topological
order with, per row, the node's lane and the line segments that cross the
row. A client only draws rows (SVG on the web, a Canvas per row on Android)
— no graph library, no layout code twice.

Per row the segments are `[x1, y1, x2, y2, colour]` where `x` is a lane and
`y` is 0 (top of the row), 1 (the node's middle) or 2 (bottom): lanes that
pass through go top→bottom, the lanes that end on this commit go top→middle,
the commit's parents leave middle→bottom. Rows are independent, so a list can
be virtualised.

The lane algorithm keeps lanes stable (a lane is never renumbered, a freed
lane is reused): each lane waits for one sha; a commit sits in the first lane
waiting for it (the others merge into it), its first parent continues in that
lane, the other parents take the lane already waiting for them or a free one.

Colours follow branches: walking first parents from each head (default branch
first, then the forks), a commit gets the colour of the first branch that
reaches it; the commits reachable only through a merge get the colour of
their merge's second parent chain.

«Fork built on fork»: a fork whose branch contains another fork's unmerged
tip (not in the default branch) is drawn — and reported — as a child of it
(`stacked_on`), the closest such fork when there are several.

Read-only git (`GIT_OPTIONAL_LOCKS=0`), bounded (`limit` commits, at most
`MAX_LIMIT`; optional `days`).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import forks
from .config import Settings, settings

MAX_LIMIT = 2000
SHA_RX = re.compile(r"^[0-9a-fA-F]{7,40}$")
SEP = "\x1f"
WIP = "wip:"


# ── the pure layout ─────────────────────────────────────────────────────────

def assign_branches(commits: Sequence[Dict[str, Any]], heads: Sequence[Tuple[str, str]]) -> Dict[str, int]:
    """sha -> branch index. `heads` = [(name, sha)] in priority order (the
    default branch first). First parents carry the branch; what only a merge
    reaches gets a new index per merged chain."""
    by = {c["sha"]: c for c in commits}
    out: Dict[str, int] = {}
    for i, (_name, sha) in enumerate(heads):
        cur = sha
        while cur in by and cur not in out:
            out[cur] = i
            ps = by[cur]["parents"]
            cur = ps[0] if ps else None
    extra = len(heads)
    for c in commits:                          # topological order: children first
        for p in c["parents"][1:]:
            cur = p
            if cur in by and cur not in out:
                while cur in by and cur not in out:
                    out[cur] = extra
                    ps = by[cur]["parents"]
                    cur = ps[0] if ps else None
                extra += 1
    for c in commits:
        out.setdefault(c["sha"], extra)
    return out


def layout(commits: Sequence[Dict[str, Any]], colour: Dict[str, int]) -> Tuple[List[Dict[str, Any]], int]:
    """Rows `{lane, segs}` for commits in topological order (children before
    parents); `colour` = sha -> colour index. Returns (rows, lane count)."""
    lanes: List[Optional[str]] = []
    rows: List[Dict[str, Any]] = []
    width = 0

    def col(sha: Optional[str]) -> int:
        return colour.get(sha or "", 0)

    for c in commits:
        sha, parents = c["sha"], list(c["parents"])
        before = list(lanes)
        mine = [i for i, s in enumerate(lanes) if s == sha]
        if mine:
            node = mine[0]
        else:
            node = next((i for i, s in enumerate(lanes) if s is None), len(lanes))
            if node == len(lanes):
                lanes.append(None)
        for i in mine:
            lanes[i] = None
        if parents:
            p0 = parents[0]
            # the first parent continues in the node's lane; when another lane
            # already waits for it the two join in the LOWER lane, so the main
            # line keeps lane 0 and a merged branch converges into it
            if p0 in lanes:
                k = lanes.index(p0)
                if k > node:
                    lanes[k] = None
                    lanes[node] = p0
            else:
                lanes[node] = p0
            for p in parents[1:]:
                if p in lanes:
                    continue
                free = next((i for i, s in enumerate(lanes) if s is None and i != node), None)
                if free is None:
                    lanes.append(p)
                else:
                    lanes[free] = p
        while lanes and lanes[-1] is None:
            lanes.pop()
        after = lanes
        segs: List[List[int]] = []
        for i, s in enumerate(before):
            if s is None:
                continue
            if s == sha:
                segs.append([i, 0, node, 1, col(sha)])
            else:
                j = i if i < len(after) and after[i] == s else after.index(s) if s in after else i
                segs.append([i, 0, j, 2, col(s)])
        for p in parents:
            if p in after:
                j = node if node < len(after) and after[node] == p else after.index(p)
                segs.append([node, 1, j, 2, col(p)])
        width = max(width, len(before), len(after), node + 1)
        rows.append({"lane": node, "segs": segs})
    return rows, width


def stacked(tips: Dict[str, str], is_ancestor, in_default, distance) -> Dict[str, str]:
    """{branch: the fork branch it is built on}. `tips` = {branch: sha};
    `is_ancestor(a, b)`, `in_default(sha)`, `distance(sha)` (commits past the
    default branch) are injected so the rule is tested without git."""
    out: Dict[str, str] = {}
    # only tips that are not in the default branch can be built upon (one
    # check per tip), then one ancestry check per pair of those
    open_ = {c: tc for c, tc in tips.items() if not in_default(tc)}
    dist = {c: distance(tc) for c, tc in open_.items()}
    for b, tb in tips.items():
        best, best_d = None, -1
        for c, tc in open_.items():
            if c == b or tc == tb:
                continue
            if dist[c] > best_d and is_ancestor(tc, tb):
                best, best_d = c, dist[c]
        if best:
            out[b] = best
    return out


# ── git ─────────────────────────────────────────────────────────────────────

def _log(path: str, refs: List[str], limit: int, days: Optional[float]) -> List[Dict[str, Any]]:
    args = ["log", "--topo-order", f"-n{limit}", f"--format=%H{SEP}%P{SEP}%an{SEP}%at{SEP}%s"]
    if days:
        args.append(f"--since={int(days * 86400)} seconds ago")
    r = forks.git(path, *args, *refs, "--", timeout=60)
    out = []
    for ln in (r.stdout or "").splitlines():
        parts = ln.split(SEP)
        if len(parts) != 5:
            continue
        sha, parents, author, ts, subject = parts
        out.append({"sha": sha, "parents": parents.split() if parents else [], "author": author[:80],
                    "time": int(ts) if ts.isdigit() else None, "subject": subject[:200]})
    return out


def graph(project: str, include: Sequence[str] = ("active", "abandoned"), limit: int = 300,
          days: Optional[float] = None, prs: Optional[Dict[str, Any]] = None, s: Optional[Settings] = None,
          sessions: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The graph of one main project (its folder, relative to the root)."""
    s = s or settings()
    limit = max(10, min(int(limit or 300), MAX_LIMIT))
    data = forks.scan(project, None, prs, False, s, sessions)
    if not data["projects"]:
        return {"project": project, "rows": [], "commits": [], "heads": [], "forks": [], "lanes": 0}
    proj = data["projects"][0]
    root = os.path.realpath(s.root)
    main = proj.get("main") or os.path.join(root, project)
    default, refs = forks.default_ref(main)
    base = refs[0] if refs else "HEAD"
    rows_f = [r for r in proj["forks"] if r.get("state") in include and r.get("head")]
    tips: Dict[str, str] = {}
    for r in rows_f:
        full = forks._out(main, "rev-parse", "-q", "--verify", f"{r['head']}^{{commit}}")
        if full and r.get("branch"):
            tips[r["branch"]] = full
    base_sha = forks._out(main, "rev-parse", "-q", "--verify", base) or ""
    heads: List[Tuple[str, str]] = [(default or base, base_sha)] if base_sha else []
    heads += [(b, t) for b, t in tips.items()]
    commits = _log(main, [base] + sorted(set(tips.values())), limit, days)
    shas = {c["sha"] for c in commits}

    def is_anc(a: str, b: str) -> bool:
        return forks.git(main, "merge-base", "--is-ancestor", a, b).returncode == 0

    def in_default(x: str) -> bool:
        return bool(base_sha) and is_anc(x, base_sha)

    def distance(x: str) -> int:
        n = forks._out(main, "rev-list", "--count", f"{base}..{x}") if base_sha else "0"
        return int(n) if n and n.isdigit() else 0

    # merged forks are never «built upon» (and squash-merged ones are not
    # ancestors of main): only the open ones are compared, pair by pair
    state = {r.get("branch"): r.get("state") for r in rows_f}
    stack = stacked({b: t for b, t in tips.items() if state.get(b) != "merged"}, is_anc, in_default, distance)
    # uncommitted changes: a «WIP» node above a dirty fork's head
    wips = []
    for r in rows_f:
        t = tips.get(r.get("branch") or "")
        if r.get("dirty") and t in shas:
            wips.append({"sha": WIP + r["path"], "parents": [t], "author": "", "time": None,
                         "subject": "", "wip": True, "changes": r.get("changes") or 0})
    commits = wips + commits
    branch_of = assign_branches(commits, heads + [(w["sha"], w["sha"]) for w in wips])
    for w in wips:                              # a WIP node has the colour of its branch
        branch_of[w["sha"]] = branch_of.get(w["parents"][0], 0)
    rows, width = layout(commits, branch_of)
    labels: Dict[str, List[Dict[str, Any]]] = {}
    if base_sha:
        labels.setdefault(base_sha, []).append({"kind": "default", "name": default or base, "colour": 0})
    by_branch = {r.get("branch"): r for r in rows_f}
    for b, t in tips.items():
        r = by_branch[b]
        labels.setdefault(t, []).append({"kind": "fork", "name": b, "fork": r["path"], "state": r.get("state"),
                                         "colour": branch_of.get(t, 0), "pr": r.get("pr"),
                                         "dirty": r.get("dirty"), "stacked_on": stack.get(b)})
    out_rows = []
    for c, row in zip(commits, rows):
        out_rows.append({**row, "sha": c["sha"] if c.get("wip") else c["sha"][:40], "short": "" if c.get("wip") else c["sha"][:8],
                         "parents": [p for p in c["parents"]], "author": c["author"], "time": c["time"],
                         "subject": c["subject"], "colour": branch_of.get(c["sha"], 0), "wip": bool(c.get("wip")),
                         "changes": c.get("changes"), "labels": labels.get(c["sha"], [])})
    forks_out = []
    for r in rows_f:
        forks_out.append({k: r.get(k) for k in ("path", "name", "kind", "branch", "head", "state", "merged_by",
                                                "ahead", "behind", "dirty", "unpushed", "pr", "cleanable",
                                                "blocked", "last_commit", "session")}
                         | {"stacked_on": stack.get(r.get("branch") or ""),
                            "colour": branch_of.get(tips.get(r.get("branch") or "", ""), 0)})
    return {"project": proj.get("path"), "default_branch": default, "rows": out_rows, "lanes": width,
            "limit": limit, "truncated": len(commits) - len(wips) >= limit, "forks": forks_out,
            "counts": proj.get("counts"), "include": list(include)}


def commit(project: str, sha: str, s: Optional[Settings] = None) -> Dict[str, Any]:
    """One commit of the project's repository: message, author, date, files."""
    s = s or settings()
    if not SHA_RX.match(sha or ""):
        raise ValueError("not a commit id")
    root = os.path.realpath(s.root)
    main = os.path.realpath(os.path.join(root, project.strip("/")))
    full = forks._out(main, "rev-parse", "-q", "--verify", f"{sha}^{{commit}}")
    if not full:
        raise KeyError(sha)
    meta = forks._out(main, "show", "-s", f"--format=%H{SEP}%P{SEP}%an{SEP}%at{SEP}%B", full) or ""
    parts = meta.split(SEP, 4)
    files: Dict[str, Dict[str, Any]] = {}
    # against the first parent, renames as delete + add: the two lists match by path
    num = forks._out(main, "show", "--numstat", "--format=", "--no-renames", "--first-parent", full) or ""
    for ln in num.splitlines():
        a, _, rest = ln.partition("\t")
        d, _, path = rest.partition("\t")
        if path:
            files[path] = {"path": path[:300], "added": int(a) if a.isdigit() else None,
                           "removed": int(d) if d.isdigit() else None, "status": "M"}
    st = forks._out(main, "show", "--name-status", "--format=", "--no-renames", "--first-parent", full) or ""
    for ln in st.splitlines():
        code, _, path = ln.partition("\t")
        if path in files and code[:1] in "ADMT":
            files[path]["status"] = code[:1]
    return {"sha": parts[0] if parts else full, "parents": (parts[1].split() if len(parts) > 1 else []),
            "author": parts[2][:80] if len(parts) > 2 else "",
            "time": int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else None,
            "message": (parts[4] if len(parts) > 4 else "")[:8000], "files": list(files.values())[:500],
            "files_total": len(files)}
