# SPDX-License-Identifier: AGPL-3.0-only
"""The fork graph (SPEC §87): the lane layout (pure), parents, «fork built on
fork», a squash-merged branch, WIP nodes and the commit detail. Real git in a
tmpdir, fictional project «Acme Care»."""
import os

import pytest
from conftest import requires_git, sh
from fastapi.testclient import TestClient

from code_runner import api, config, forkgraph, forks
from code_runner.sessions import Manager

pytestmark = requires_git

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


def g(path, *args):
    import subprocess
    return subprocess.run(["git", "-C", str(path), *GIT_ID, *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(path, name, content, msg):
    with open(os.path.join(path, name), "w") as f:
        f.write(content)
    g(path, "add", "-A")
    g(path, "commit", "-qm", msg)


# ── the pure layout ─────────────────────────────────────────────────────────

def C(sha, *parents):
    return {"sha": sha, "parents": list(parents)}


def test_linear_history_is_one_lane():
    cs = [C("c", "b"), C("b", "a"), C("a")]
    rows, width = forkgraph.layout(cs, {})
    assert [r["lane"] for r in rows] == [0, 0, 0] and width == 1
    assert rows[0]["segs"] == [[0, 1, 0, 2, 0]]                      # node -> parent below
    assert rows[1]["segs"] == [[0, 0, 0, 1, 0], [0, 1, 0, 2, 0]]
    assert rows[2]["segs"] == [[0, 0, 0, 1, 0]]                      # the root: nothing below


def test_branch_and_merge_take_a_second_lane_and_come_back():
    # m merges f into the main line; f and b both come from a
    cs = [C("m", "b", "f"), C("f", "a"), C("b", "a"), C("a")]
    colour = forkgraph.assign_branches(cs, [("main", "m")])
    assert colour["m"] == colour["b"] == colour["a"] == 0 and colour["f"] == 1
    rows, width = forkgraph.layout(cs, colour)
    assert [r["lane"] for r in rows] == [0, 1, 0, 0] and width == 2
    # the merge sends a line to the second parent's lane, in its colour
    assert [0, 1, 1, 2, 1] in rows[0]["segs"]
    # on «b» the branch's lane converges into the main line, which keeps lane 0
    assert [1, 0, 0, 2, 0] in rows[2]["segs"]
    assert rows[3]["segs"] == [[0, 0, 0, 1, 0]]


def test_two_branches_on_one_parent_share_it():
    cs = [C("x", "a"), C("y", "a"), C("a")]
    rows, width = forkgraph.layout(cs, {})
    assert rows[0]["lane"] == 0 and rows[1]["lane"] == 1 and rows[2]["lane"] == 0
    assert width == 2


def test_stacked_rule_picks_the_closest_unmerged_fork():
    tips = {"feat/a": "A", "feat/b": "B", "feat/c": "C", "done": "D"}
    anc = {("A", "B"), ("A", "C"), ("B", "C"), ("D", "C")}
    dist = {"A": 1, "B": 2, "C": 3, "D": 0}
    out = forkgraph.stacked(tips, lambda a, b: (a, b) in anc, lambda x: x == "D", lambda x: dist[x])
    assert out == {"feat/b": "feat/a", "feat/c": "feat/b"}            # «done» is merged: never a parent


# ── on a real repository ────────────────────────────────────────────────────

@pytest.fixture
def repo(env, tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_FORKS_GRACE_H", "0")
    config.reset()
    forks.reset_cache()
    root = env["root"]
    origin = tmp_path / "origin.git"
    sh("git", "init", "-q", "--bare", "-b", "main", str(origin))
    main = root / "acme-care"
    sh("git", "clone", "-q", str(origin), str(main))
    g(main, "checkout", "-q", "-b", "main")
    commit(main, "README.md", "Acme Care\n", "init")
    g(main, "push", "-q", "-u", "origin", "main")
    g(main, "remote", "set-head", "origin", "main")
    g(main, "worktree", "add", "-q", "-b", "feat/base", str(root / "wt-base"), "main")
    commit(root / "wt-base", "base.txt", "base\n", "base work")
    # a fork built on the other fork
    g(main, "worktree", "add", "-q", "-b", "feat/top", str(root / "wt-top"), "feat/base")
    commit(root / "wt-top", "top.txt", "top\n", "top work")
    # a squash-merged one
    g(main, "worktree", "add", "-q", "-b", "feat/sq", str(root / "wt-sq"), "main")
    commit(root / "wt-sq", "sq.txt", "sq\n", "squash me")
    commit(root / "wt-sq", "sq2.txt", "sq2\n", "and more")
    g(main, "merge", "-q", "--squash", "feat/sq")
    g(main, "commit", "-qm", "Squash feat/sq (#3)")
    g(main, "push", "-q", "origin", "main")
    g(main, "fetch", "-q", "origin")
    with open(root / "wt-top" / "wip.txt", "w") as f:
        f.write("not yet\n")
    yield {"root": root, "main": main}
    forks.reset_cache()


def test_graph_of_a_project(repo):
    gph = forkgraph.graph("acme-care", include=("active", "merged", "abandoned"))
    assert gph["default_branch"] == "main" and gph["lanes"] >= 2
    rows = gph["rows"]
    by_sha = {r["sha"]: r for r in rows}
    # parents link rows; every parent in the window is a row
    for r in rows:
        for p in r["parents"]:
            assert p in by_sha or r is rows[-1] or not p
    # the dirty fork has a WIP node above its head, in its colour
    wip = [r for r in rows if r["wip"]]
    assert len(wip) == 1 and wip[0]["sha"] == "wip:wt-top" and wip[0]["changes"] == 1
    top_head = g(repo["main"], "rev-parse", "feat/top")
    assert wip[0]["parents"] == [top_head] and wip[0]["colour"] == by_sha[top_head]["colour"]
    # labels: the default branch and each fork, with its state
    labels = {lb["name"]: lb for r in rows for lb in r["labels"]}
    assert labels["main"]["kind"] == "default"
    assert labels["feat/top"]["stacked_on"] == "feat/base" and labels["feat/top"]["fork"] == "wt-top"
    assert labels["feat/sq"]["state"] == "merged"
    f = {x["branch"]: x for x in gph["forks"]}
    assert f["feat/top"]["stacked_on"] == "feat/base" and f["feat/base"]["stacked_on"] is None
    assert f["feat/sq"]["merged_by"] == "squash" and f["feat/sq"]["stacked_on"] is None
    # the squash-merged branch is drawn as its own line off main (never an ancestor of main)
    sq_head = g(repo["main"], "rev-parse", "feat/sq")
    assert by_sha[sq_head]["colour"] != by_sha[g(repo["main"], "rev-parse", "main")]["colour"]
    # topological: every child before its parents
    pos = {r["sha"]: i for i, r in enumerate(rows)}
    assert all(pos[p] > pos[r["sha"]] for r in rows for p in r["parents"] if p in pos)


def test_filters_and_limit(repo):
    only_active = forkgraph.graph("acme-care", include=("active",))
    names = {lb["name"] for r in only_active["rows"] for lb in r["labels"]}
    assert "feat/sq" not in names and {"feat/base", "feat/top", "main"} <= names
    small = forkgraph.graph("acme-care", include=("active",), limit=10)
    assert small["limit"] == 10 and len([r for r in small["rows"] if not r["wip"]]) <= 10
    assert forkgraph.graph("nope")["rows"] == []


def test_commit_detail(repo):
    sha = g(repo["main"], "rev-parse", "feat/top")
    d = forkgraph.commit("acme-care", sha[:10])
    assert d["sha"] == sha and d["message"].strip() == "top work" and d["author"] == "t"
    assert d["files"] == [{"path": "top.txt", "added": 1, "removed": 0, "status": "A"}]
    with pytest.raises(ValueError):
        forkgraph.commit("acme-care", "HEAD; rm -rf /")
    with pytest.raises(KeyError):
        forkgraph.commit("acme-care", "0" * 40)


def test_api_graph_and_commit(repo):
    c = TestClient(api.app)
    api.MANAGER = Manager(engine_factory=lambda *a: None)
    h = {"Authorization": "Bearer runner-token"}
    assert c.post("/forks/graph", json={"project": "acme-care"}).status_code == 401
    r = c.post("/forks/graph", json={"project": "acme-care", "include": ["active"], "limit": 50}, headers=h)
    assert r.status_code == 200 and r.json()["rows"]
    assert c.post("/forks/graph", json={"project": "acme-care", "include": ["all"]}, headers=h).status_code == 422
    assert c.post("/forks/graph", json={"project": "acme-care", "limit": 99999}, headers=h).status_code == 422
    assert c.post("/forks/graph", json={"project": "../x"}, headers=h).status_code == 422
    sha = g(repo["main"], "rev-parse", "feat/base")
    r = c.post("/forks/commit", json={"project": "acme-care", "sha": sha}, headers=h)
    assert r.status_code == 200 and r.json()["files"][0]["path"] == "base.txt"
    assert c.post("/forks/commit", json={"project": "acme-care", "sha": "zz"}, headers=h).status_code == 422
    assert c.post("/forks/commit", json={"project": "acme-care", "sha": "0" * 40}, headers=h).status_code == 404
    api.MANAGER = None
