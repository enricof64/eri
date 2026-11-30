"""scripts/merge-train.py against a fake world: a bare git repository as `origin`,
pull requests simulated as `refs/pull/N/head`, and a fake `gh` executable that keeps
its state in a JSON file and decides the CI result by looking at the pushed tree.

CI oracle of the fake (the real full CI is not run here):
  * a file whose name starts with `BREAK` anywhere in the tree   -> run `failure`
  * a file named `INFRA`                                         -> run `cancelled`
  * both `A.flag` and `B.flag` in the tree (an interaction)      -> run `failure`
The fake `gh pr merge --squash` squashes the PR head onto main with the same
git plumbing the script uses (`merge-tree`), so «the tree that lands is the tree
that was tested» is checked for real.
"""
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "merge-train.py"

FAKE_GH = textwrap.dedent('''\
    #!{python}
    import json, os, subprocess, sys
    S = os.environ["FAKE_GH_STATE"]; BARE = os.environ["FAKE_GH_BARE"]
    st = json.load(open(S))
    A = sys.argv[1:]
    st.setdefault("calls", []).append(A)
    ENV = dict(os.environ, GIT_AUTHOR_NAME="gh", GIT_AUTHOR_EMAIL="gh@example.invalid",
               GIT_COMMITTER_NAME="gh", GIT_COMMITTER_EMAIL="gh@example.invalid")
    def g(*a, inp=None, env=None):
        p = subprocess.run(["git", "--git-dir", BARE, *a], capture_output=True, text=True, input=inp, env=env or ENV)
        return p
    def save():
        json.dump(st, open(S, "w"))
    def out(o):
        save(); print(json.dumps(o)); sys.exit(0)
    def fail(m, c=1):
        save(); sys.stderr.write(m + "\\n"); sys.exit(c)
    def pr(n):
        for p in st["prs"]:
            if p["number"] == int(n):
                return p
        fail("no such PR")
    def advance_main(name):
        idx = os.path.join(BARE, "fake-index")
        e = dict(ENV, GIT_INDEX_FILE=idx)
        main = g("rev-parse", "refs/heads/main").stdout.strip()
        g("read-tree", main, env=e)
        blob = g("hash-object", "-w", "--stdin", inp=name + "\\n").stdout.strip()
        g("update-index", "--add", "--cacheinfo", f"100644,{{blob}},{{name}}", env=e)
        tree = g("write-tree", env=e).stdout.strip()
        c = g("commit-tree", tree, "-p", main, "-m", "somebody else merged " + name).stdout.strip()
        g("update-ref", "refs/heads/main", c)
    def run_for(branch):
        sha = g("rev-parse", "refs/heads/" + branch).stdout.strip()
        if not sha:
            return None
        runs = st.setdefault("runs", {{}})
        if sha not in runs:
            names = g("ls-tree", "-r", "--name-only", sha).stdout.split("\\n")
            base = [os.path.basename(x) for x in names]
            concl, why = "success", ""
            if "INFRA" in base:
                concl, why = "cancelled", ""
            elif any(b.startswith("BREAK") for b in base):
                concl, why = "failure", next(b for b in base if b.startswith("BREAK"))
            elif "A.flag" in base and "B.flag" in base:
                concl, why = "failure", "A.flag+B.flag"
            runs[sha] = {{"databaseId": 1000 + len(runs), "headSha": sha, "status": "completed",
                         "conclusion": concl, "url": "https://example.invalid/run/%d" % (1000 + len(runs)),
                         "why": why, "branch": branch, "polls": st.get("slow", 0)}}
            if st.get("move_main_once"):
                st["move_main_once"] = False
                advance_main("moved-by-someone.txt")
            if st.get("head_change_on_run"):
                n = st.pop("head_change_on_run"); p = pr(n)
                tree = g("rev-parse", p["headRefOid"] + "^{{tree}}").stdout.strip()
                c = g("commit-tree", tree, "-p", p["headRefOid"], "-m", "new push").stdout.strip()
                g("update-ref", f"refs/pull/{{n}}/head", c); p["headRefOid"] = c
        r = runs[sha]
        if r["polls"] > 0:
            r["polls"] -= 1
            return dict(r, status="in_progress", conclusion="")
        return r
    if A[:2] == ["pr", "list"]:
        out([p for p in st["prs"] if p["state"] == "OPEN"])
    if A[:2] == ["pr", "view"]:
        out(pr(A[2]))
    if A[:2] == ["pr", "comment"]:
        pr(A[2]).setdefault("comments", []).append({{"body": A[A.index("--body") + 1]}}); out({{}})
    if A[:2] == ["pr", "merge"]:
        n = int(A[2]); p = pr(n)
        if "--squash" not in A or p["state"] != "OPEN":
            fail("bad merge")
        want = A[A.index("--match-head-commit") + 1]
        if want != p["headRefOid"] or n in st.get("merge_fail", []):
            fail("head branch was modified / merge refused")
        main = g("rev-parse", "refs/heads/main").stdout.strip()
        t = g("merge-tree", "--write-tree", main, p["headRefOid"])
        if t.returncode != 0:
            fail("not mergeable")
        c = g("commit-tree", t.stdout.split()[0], "-p", main, "-m", p["title"] + f" (#{{n}})").stdout.strip()
        g("update-ref", "refs/heads/main", c)
        p["state"] = "MERGED"; st.setdefault("merged", []).append(n)
        out({{}})
    if A[0] == "api":
        path = A[1]
        f = {{A[i + 1].split("=", 1)[0]: A[i + 1].split("=", 1)[1] for i, x in enumerate(A) if x == "-f"}}
        sha = path.rsplit("/", 1)[1]
        st.setdefault("statuses", {{}}).setdefault(sha, []).append(f)
        out({{}})
    if A[:2] == ["run", "list"]:
        b = A[A.index("--branch") + 1]
        r = run_for(b)
        out([r] if r else [])
    if A[:2] == ["run", "view"]:
        rid = int(A[2])
        r = next(x for x in st["runs"].values() if x["databaseId"] == rid)
        out({{"jobs": [{{"name": "Tests / Tests (Python 3.14)", "conclusion": "failure",
                       "steps": [{{"name": "pytest " + r["why"], "conclusion": "failure"}}]}},
                      {{"name": "Gates", "conclusion": "success", "steps": []}}]}})
    fail("fake gh: unsupported " + " ".join(A), 9)
''')


def sh(*cmd, cwd=None, env=None, inp=None, check=True):
    p = subprocess.run(list(cmd), cwd=cwd, env=env, capture_output=True, text=True, input=inp)
    if check and p.returncode:
        raise AssertionError(f"{cmd}: {p.stderr}{p.stdout}")
    return p


class World:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.bare = tmp / "origin.git"
        self.seed = tmp / "seed"
        self.work = tmp / "work"
        self.state_file = tmp / "state.json"
        self.env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "MERGE_TRAIN_GH": str(tmp / "gh"), "FAKE_GH_STATE": str(self.state_file),
            "FAKE_GH_BARE": str(self.bare), "MERGE_TRAIN_POLL": "0", "MERGE_TRAIN_START_TIMEOUT": "5",
        }
        self.git("init", "-q", "--bare", "-b", "main", str(self.bare), cwd=tmp)
        self.git("clone", "-q", str(self.bare), str(self.seed), cwd=tmp)
        self.git("checkout", "-q", "-b", "main", cwd=self.seed)
        (self.seed / "shared.txt").write_text("".join(f"line {i}\n" for i in range(1, 21)))
        (self.seed / "other.txt").write_text("other\n")
        self.git("add", ".", cwd=self.seed)
        self.git("commit", "-q", "-m", "base", cwd=self.seed)
        self.git("push", "-q", "origin", "main", cwd=self.seed)
        self.git("clone", "-q", str(self.bare), str(self.work), cwd=tmp)
        (tmp / "gh").write_text(FAKE_GH.format(python=sys.executable))
        (tmp / "gh").chmod(0o755)
        self.state = {"prs": []}
        self.save()

    def git(self, *a, cwd=None, check=True):
        return sh("git", *a, cwd=cwd or self.work, env=self.env, check=check)

    def save(self):
        self.state_file.write_text(json.dumps(self.state))

    def load(self):
        self.state = json.loads(self.state_file.read_text())
        return self.state

    def pr(self, n, files, *, edits=None, base="main", title=None, **extra):
        """A PR from the current main: `files` are written, `edits` = {path: [(line_no, text)]}."""
        s = self.seed
        self.git("fetch", "-q", "origin", cwd=s)
        self.git("checkout", "-q", "-B", f"pr-{n}", f"origin/{base}", cwd=s)
        for path, content in files.items():
            (s / path).parent.mkdir(parents=True, exist_ok=True)
            (s / path).write_text(content)
        for path, changes in (edits or {}).items():
            lines = (s / path).read_text().splitlines(keepends=True)
            for no, text in changes:
                lines[no - 1] = text + "\n"
            (s / path).write_text("".join(lines))
        self.git("add", "-A", cwd=s)
        self.git("commit", "-q", "-m", f"pr {n}", cwd=s)
        head = self.git("rev-parse", "HEAD", cwd=s).stdout.strip()
        self.git("push", "-q", "origin", f"HEAD:refs/pull/{n}/head", cwd=s)
        paths = list(files) + list(edits or {})
        pr = {
            "number": n, "title": title or f"feat: change {n}", "headRefOid": head, "isDraft": False,
            "isCrossRepository": False, "baseRefName": "main", "mergeable": "MERGEABLE", "labels": [],
            "statusCheckRollup": [
                {"workflowName": "PR", "name": "Checks result", "status": "COMPLETED", "conclusion": "SUCCESS",
                 "completedAt": "2026-11-30T10:00:00Z"},
                {"context": "Full CI", "state": "PENDING"},
            ],
            "files": [{"path": p} for p in paths], "state": "OPEN", "comments": [],
        }
        pr.update(extra)
        self.state["prs"].append(pr)
        self.save()
        return pr

    def main_edit(self, path, line_no, text):
        s = self.seed
        self.git("fetch", "-q", "origin", cwd=s)
        self.git("checkout", "-q", "-B", "main", "origin/main", cwd=s)
        lines = (s / path).read_text().splitlines(keepends=True)
        lines[line_no - 1] = text + "\n"
        (s / path).write_text("".join(lines))
        self.git("commit", "-qam", "main moves", cwd=s)
        self.git("push", "-q", "origin", "main", cwd=s)

    def tool(self, *args):
        p = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.work, env=self.env,
                           capture_output=True, text=True, timeout=120)
        return p.returncode, p.stdout + p.stderr

    def remote_refs(self):
        return sh("git", "--git-dir", str(self.bare), "for-each-ref", "--format=%(refname) %(objectname)",
                  env=self.env).stdout

    def main_log(self):
        return sh("git", "--git-dir", str(self.bare), "log", "--format=%s", "main", env=self.env).stdout.splitlines()

    def main_tree_files(self):
        return set(sh("git", "--git-dir", str(self.bare), "ls-tree", "-r", "--name-only", "main",
                      env=self.env).stdout.split())


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def statuses(w, pr):
    return w.load().get("statuses", {}).get(pr["headRefOid"], [])


def n_runs(w):
    return len(w.load().get("runs", {}))


# ── plan ────────────────────────────────────────────────────────────────────
def test_plan_reads_only_and_explains(w):
    w.pr(1, {"a.txt": "1\n"})
    w.pr(2, {"b.txt": "2\n"})
    w.pr(3, {"c.txt": "3\n"}, isDraft=True)
    w.pr(4, {"d.txt": "4\n"}, isCrossRepository=True)
    w.pr(5, {"e.txt": "5\n"}, labels=[{"name": "ci:full"}])
    w.pr(6, {"f.txt": "6\n"}, statusCheckRollup=[{"workflowName": "PR", "name": "Checks result",
                                                  "status": "COMPLETED", "conclusion": "FAILURE", "completedAt": "x"}])
    w.pr(7, {"g.txt": "7\n"}, statusCheckRollup=[{"workflowName": "PR", "name": "Gates", "status": "IN_PROGRESS",
                                                  "conclusion": "", "startedAt": "x"}])
    w.pr(8, {"h.txt": "8\n"})
    before = w.remote_refs()
    code, out = w.tool("plan", "--exclude", "8")
    assert code == 0, out
    assert w.remote_refs() == before
    calls = [c for c in w.load()["calls"]]
    assert all(c[:2] in (["pr", "list"], ["pr", "view"]) for c in calls), calls
    assert "proposed train (2): #1, #2" in out
    assert "#3: draft" in out and "#4: fork" in out and "#5: has label ci:full" in out
    assert "#6: 1 check(s) failed" in out and "#7: 1 check(s) still running" in out and "#8: excluded" in out
    assert "nothing was changed" in out


def test_plan_json_and_conflict_preview(w):
    w.pr(1, {}, edits={"shared.txt": [(1, "one")]})
    w.pr(2, {}, edits={"shared.txt": [(1, "two")]})
    code, out = w.tool("plan", "--json")
    data = json.loads(out)
    assert code == 0 and data["batch"] == [1]
    assert data["dropped"][0]["pr"] == 2 and "conflicts with #1" in data["dropped"][0]["why"]


# ── run: green ──────────────────────────────────────────────────────────────
def test_green_train_merges_in_order_with_one_ci(w):
    p = [w.pr(n, {f"f{n}.txt": f"{n}\n"}) for n in (1, 2, 3)]
    code, out = w.tool("run")
    assert code == 0, out
    assert w.main_log()[:3] == ["feat: change 3 (#3)", "feat: change 2 (#2)", "feat: change 1 (#1)"]
    assert {"f1.txt", "f2.txt", "f3.txt"} <= w.main_tree_files()
    st = w.load()
    assert n_runs(w) == 1 and st["merged"] == [1, 2, 3]
    # the tree of main is exactly the tree the CI ran on
    tested = next(iter(st["runs"]))
    tt = sh("git", "--git-dir", str(w.bare), "rev-parse", f"{tested}^{{tree}}", env=w.env).stdout
    mt = sh("git", "--git-dir", str(w.bare), "rev-parse", "main^{tree}", env=w.env).stdout
    assert tt == mt
    for pr in p:
        s = statuses(w, pr)
        assert s[-1]["state"] == "success" and s[-1]["context"] == "Full CI" and s[-1]["description"].startswith("completo")
    refs = w.remote_refs()
    assert "refs/heads/train/" not in refs and "refs/merge-train/lock" not in refs
    labels = [c for c in st["calls"] if c[:2] == ["pr", "edit"]]
    assert not labels and not any("update-branch" in " ".join(c) for c in st["calls"])


def test_overlapping_files_do_not_all_claim_completo(w):
    p1 = w.pr(1, {}, edits={"shared.txt": [(2, "first")]})
    p2 = w.pr(2, {}, edits={"shared.txt": [(18, "second")]})
    code, out = w.tool("run")
    assert code == 0, out
    assert statuses(w, p1)[-1]["description"].startswith("treno")
    assert statuses(w, p2)[-1]["description"].startswith("completo")
    assert w.main_tree_files() >= {"shared.txt"}


def test_max_splits_into_trains(w):
    for n in (1, 2, 3):
        w.pr(n, {f"f{n}.txt": "x\n"})
    code, out = w.tool("run", "--max", "2")
    assert code == 0, out
    assert n_runs(w) == 2 and w.load()["merged"] == [1, 2, 3]


def test_ci_sensitive_pr_rides_alone(w):
    w.pr(1, {"a.txt": "1\n"})
    w.pr(2, {".github/workflows/x.yml": "name: x\n"})
    w.pr(3, {"c.txt": "3\n"})
    code, out = w.tool("plan")
    assert "proposed train (1): #1" in out
    code, out = w.tool("run")
    assert code == 0, out
    assert n_runs(w) == 3 and w.load()["merged"] == [1, 2, 3]


# ── run: red ────────────────────────────────────────────────────────────────
def test_red_train_bisects_drops_culprit_and_merges_the_rest(w):
    p = {n: w.pr(n, {f"f{n}.txt": "x\n", **({"BREAK-it": "x\n"} if n == 3 else {})}) for n in (1, 2, 3, 4)}
    code, out = w.tool("run")
    assert code == 0, out
    st = w.load()
    assert st["merged"] == [1, 2, 4]
    assert "GUILTY #3" in out and "Tests / Tests (Python 3.14)" in out
    # 1 full train (4, red) + prefix 2 (green) + prefix 3 (red) + the rebuilt train for #4
    assert n_runs(w) == 4
    last = statuses(w, p[3])[-1]
    assert last["state"] == "failure" and "Tests" in last["description"]
    bodies = [c["body"] for c in st["prs"][2]["comments"]]
    assert len(bodies) == 1 and "removed from the train" in bodies[0]
    assert "BREAK-it" not in w.main_tree_files() and "refs/heads/train/" not in w.remote_refs()


def test_interaction_between_two_green_prs_blames_the_later_one(w):
    w.pr(1, {"A.flag": "a\n"})
    w.pr(2, {"B.flag": "b\n"})
    code, out = w.tool("run")
    assert code == 0, out
    assert w.load()["merged"] == [1] and "GUILTY #2" in out


def test_single_red_pr_is_reported_not_merged(w):
    w.pr(1, {"BREAK-x": "x\n"})
    code, out = w.tool("run")
    assert code == 0 and w.load().get("merged") is None
    assert "GUILTY #1" in out and "red alone" in out and n_runs(w) == 1


def test_cancelled_run_is_infrastructure_not_a_verdict(w):
    p = w.pr(1, {"INFRA": "x\n"})
    w.pr(2, {"b.txt": "x\n"})
    code, out = w.tool("run")
    assert code == 2, out
    st = w.load()
    assert st.get("merged") is None and n_runs(w) == 1
    assert not statuses(w, p) and not st["prs"][0]["comments"]
    refs = w.remote_refs()
    assert "refs/heads/train/" not in refs and "refs/merge-train/lock" not in refs


# ── run: conflicts, forks, exclusion ────────────────────────────────────────
def test_conflicts_leave_the_train_with_a_message(w):
    w.pr(1, {}, edits={"shared.txt": [(1, "one")]})
    w.pr(2, {}, edits={"shared.txt": [(1, "two")]})            # conflicts with #1
    w.pr(3, {}, edits={"other.txt": [(1, "mine")]})            # conflicts with main (below)
    w.main_edit("other.txt", 1, "theirs")
    code, out = w.tool("run")
    assert code == 0, out
    st = w.load()
    assert st["merged"] == [1]
    assert "DROPPED #2: conflicts with #1" in out and "DROPPED #3: conflicts with main" in out
    assert len(st["prs"][1]["comments"]) == 1 and "no automatic update-branch" in st["prs"][1]["comments"][0]["body"]
    assert len(st["prs"][2]["comments"]) == 1


def test_fork_pr_and_excluded_pr_never_join(w):
    w.pr(1, {"a.txt": "1\n"}, isCrossRepository=True)
    w.pr(2, {"b.txt": "2\n"})
    w.pr(3, {"c.txt": "3\n"})
    code, out = w.tool("run", "--exclude", "3")
    assert code == 0, out
    assert w.load()["merged"] == [2]


# ── run: main or a head moves ───────────────────────────────────────────────
def test_main_moved_during_ci_rebuilds_instead_of_merging(w):
    w.pr(1, {"a.txt": "1\n"})
    w.state["move_main_once"] = True
    w.save()
    code, out = w.tool("run")
    assert code == 0, out
    assert "main moved" in out and n_runs(w) == 2
    assert w.load()["merged"] == [1] and "moved-by-someone.txt" in w.main_tree_files()


def test_head_changed_during_ci_rebuilds(w):
    w.pr(1, {"a.txt": "1\n"})
    w.state["head_change_on_run"] = 1
    w.save()
    code, out = w.tool("run")
    assert code == 0, out
    assert "head changed" in out and n_runs(w) == 2 and w.load()["merged"] == [1]


def test_merge_refused_midway_stops_loudly_and_clears_the_status(w):
    p = [w.pr(n, {f"f{n}.txt": "x\n"}) for n in (1, 2, 3)]
    w.state["merge_fail"] = [2]
    w.save()
    code, out = w.tool("run")
    assert code == 3, out
    st = w.load()
    assert st["merged"] == [1] and "STOP" in out and "not merged: [#2, #3]" in out
    assert statuses(w, p[1])[-1]["state"] == "pending" and not statuses(w, p[2])
    assert "refs/merge-train/lock" not in w.remote_refs()


# ── lock, status ────────────────────────────────────────────────────────────
def test_lock_held_refuses_and_unlock_frees(w):
    w.pr(1, {"a.txt": "1\n"})
    empty = w.git("hash-object", "-t", "tree", "-w", "--stdin", cwd=w.work).stdout.strip()
    c = sh("git", "commit-tree", empty, "-m", json.dumps({"owner": "someone@elsewhere", "started": "2026-11-30T09:00:00+00:00"}),
           cwd=w.work, env=w.env).stdout.strip()
    w.git("push", "-q", "origin", f"{c}:refs/merge-train/lock")
    code, out = w.tool("run")
    assert code == 1 and "another train holds the lock" in out and "someone@elsewhere" in out
    assert n_runs(w) == 0 and w.load().get("merged") is None
    code, out = w.tool("status")
    assert "lock: someone@elsewhere" in out
    assert w.tool("unlock")[0] == 0
    code, out = w.tool("run")
    assert code == 0 and w.load()["merged"] == [1]


# ── units ───────────────────────────────────────────────────────────────────
def _module():
    spec = importlib.util.spec_from_file_location("merge_train", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_checks_state_uses_the_last_run_of_each_check():
    mt = _module()
    roll = [
        {"workflowName": "PR", "name": "Gates", "status": "COMPLETED", "conclusion": "CANCELLED", "completedAt": "2026-01-01T10:00:00Z"},
        {"workflowName": "PR", "name": "Gates", "status": "COMPLETED", "conclusion": "SUCCESS", "completedAt": "2026-01-01T10:05:00Z"},
        {"context": "Full CI", "state": "PENDING"},
    ]
    assert mt.checks_state(roll) == (0, 0, 2)
    roll.append({"context": "Full CI", "state": "FAILURE"})  # same key: the later entry replaces it
    assert mt.checks_state(roll)[1] == 1


def test_changed_paths_of_a_train_branch_use_the_train_base(tmp_path):
    """build-una-volta.sh `cambiato` on refs/heads/train/*: diff against `Train-Base:`, not «all changed»."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    r = tmp_path / "r"
    sh("git", "init", "-q", "-b", "main", str(r), env=env)
    (r / "docs").mkdir()
    (r / "docs" / "a.md").write_text("a\n")
    (r / "src.py").write_text("x\n")
    sh("git", "add", ".", cwd=r, env=env)
    sh("git", "commit", "-qm", "base", cwd=r, env=env)
    base = sh("git", "rev-parse", "HEAD", cwd=r, env=env).stdout.strip()
    (r / "docs" / "a.md").write_text("b\n")
    sh("git", "commit", "-qam", f"train\n\nTrain-Base: {base}\n", cwd=r, env=env)
    tip = sh("git", "rev-parse", "HEAD", cwd=r, env=env).stdout.strip()
    genv = {**env, "GITHUB_REF": "refs/heads/train/x", "GITHUB_SHA": tip, "GITHUB_REPOSITORY": "o/r",
            "GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_PATH": "/dev/null"}
    script = ROOT / ".github" / "scripts" / "build-una-volta.sh"
    docs = sh("bash", str(script), "cambiato", "docs", cwd=r, env=genv).stdout.strip()
    code = sh("bash", str(script), "cambiato", "src.py", cwd=r, env=genv).stdout.strip()
    assert (docs, code) == ("true", "false")
    nobase = {**genv, "GITHUB_SHA": base}
    assert sh("bash", str(script), "cambiato", "src.py", cwd=r, env=nobase).stdout.strip() == "true"  # fail-safe
