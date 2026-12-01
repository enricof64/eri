# SPDX-License-Identifier: AGPL-3.0-only
"""Session modes (SPEC §25.16): classic / plan / task / auto.

Pure parts (read-only policy of the planning phases, tasks.md, the plan state
machine) and the runner pipeline with a fake engine and a fake OpenSpec CLI
(no Docker, no network)."""
import asyncio
import json
import os
import shutil
import subprocess

import pytest

from code_runner import config, modes
from code_runner.policy import DESTRUCTIVE_SCOPE, EXTERNAL_SCOPE, WORKSPACE_SCOPE, Policy
from code_runner.sessions import ModeError

from conftest import make_repo, requires_git
from test_sessions import (MODELS, SETTLED, ScriptPipe, finished_run, llm_end, manager_with, policy, text,
                           tool_end, tool_start, types, until)

# ── pure: the read-only policy of Plan mode ─────────────────────────────────


@pytest.mark.parametrize("cmd", [
    "ls -la", "cat README.md", "rg -n clamp src/", "grep -rn foo . | head -20", "find . -name '*.py'",
    "git status", "git diff HEAD", "git log --oneline -5", "git branch -a", "git remote -v",
    "openspec list --json", "openspec status --change add-x --json", "openspec instructions tasks --change add-x --json",
    "openspec validate add-x --strict", "wc -l a.py b.py", "cd src && ls", "ls 2>/dev/null", "rg x 2>&1 | head",
    "fd -e py", "tree -L 2", "head -50 app.py; tail -5 app.py",
])
def test_readonly_commands_allowed(cmd):
    assert modes.readonly_command(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "echo x > a.py", "cat a >> b", "sed -i s/a/b/ f.py", "python3 -c 'open(\"x\",\"w\")'", "pytest -q",
    "pip install requests", "npm i left-pad", "curl https://example.com", "rm -rf build", "touch x", "mkdir d",
    "mv a b", "cp a b", "git commit -am x", "git checkout -b x", "git branch newbranch", "git tag v1",
    "git stash", "git apply p.diff", "git -c core.pager=sh log", "git diff --output=x.txt",
    "find . -delete", "find . -exec rm {} \\;", "fd -x rm", "rg --pre sh x", "sort -o out.txt in.txt",
    "ls $(rm -rf x)", "ls `touch y`", "tee out.txt", "awk '{print > \"x\"}' f", "env X=1 python3 a.py",
    "X=1 ls", "openspec init", "openspec archive add-x -y", "openspec new change foo", "node -e 1",
    "cat <<EOF > x\nhi\nEOF", "ls; rm -f a", "ls && touch b", "ls | xargs rm",
])
def test_readonly_commands_denied(cmd):
    assert not modes.readonly_command(cmd), cmd


def test_plan_decide_only_plan_files_writable():
    ch = "add-clamp"
    assert modes.plan_decide("read", {"path": "/work/a.py"}, ch) == (True, "")
    assert modes.plan_decide("write", {"path": "/work/openspec/changes/add-clamp/proposal.md"}, ch)[0]
    assert modes.plan_decide("edit", {"path": "openspec/changes/add-clamp/specs/x/spec.md"}, ch)[0]
    for p in ("/work/a.py", "/work/openspec/changes/other/tasks.md", "/work/openspec/specs/x/spec.md",
              "/work/openspec/changes/add-clamp/../../../a.py", "/work/openspec/changes/add-clamp-2/x.md", "/tmp/x"):
        ok, why = modes.plan_decide("write", {"path": p}, ch)
        assert not ok and "read-only" in why, p
    # verify phase: no folder at all is writable
    assert not modes.plan_decide("write", {"path": "/work/openspec/changes/add-clamp/tasks.md"}, "")[0]
    assert not modes.plan_decide("some_new_tool", {}, ch)[0]          # unknown tools: fail closed


# ── pure: tasks.md, change ids, verdicts, modes ─────────────────────────────

TASKS = """# Tasks

## 1. Core

- [ ] 1.1 Add clamp() and verify the tests pass
- [x] 1.2 Document it
- [ x] 1.3 Spacing still counts as done
- [~] 1.4 Partial is not done
* [ ] Unnumbered task

## Workflow follow-up

- [ ] archive (not tracked)
"""


def test_parse_and_tick_tasks():
    ts = modes.parse_tasks(TASKS)
    assert [(t["id"], t["done"]) for t in ts] == [("1.1", False), ("1.2", True), ("1.3", True), ("1.4", False),
                                                  ("5", False)]
    assert ts[0]["text"] == "Add clamp() and verify the tests pass" and ts[0]["section"] == "1. Core"
    assert modes.progress(ts) == {"done": 2, "total": 5}
    ticked = modes.parse_tasks(modes.mark_done(TASKS, ts[3]["line"]))
    assert [t["done"] for t in ticked] == [False, True, True, True, False]


def test_change_id_unique():
    assert modes.change_id("Add a clamp() helper!", []) == "add-a-clamp-helper"
    assert modes.change_id("Add clamp", ["add-clamp"]) == "add-clamp-2"
    assert modes.change_id("Add clamp", ["2026-10-01-add-clamp"]) == "add-clamp-2"
    assert modes.CHANGE_RX.match(modes.change_id("???", []))


def test_verdict_and_blocked():
    assert modes.verify_verdict("VERDICT: PASS\nok") is True
    assert modes.verify_verdict("**VERDICT: CRITICAL**\n1 issue") is False
    assert modes.verify_verdict("looks fine") is None
    assert modes.blocked_reason("BLOCKED: the API key is missing") == "the API key is missing"
    assert modes.blocked_reason("Done: added clamp") is None


def test_mode_switch_allowed_in_any_direction():
    """Switching between code modes is allowed in any direction (no 'stricter only' rule).
    The new modes (classic, plan, semi_auto, full_auto) replace the old 2D matrix."""
    # All modes can be switched to each other (no DirectedError), with specific constraints:
    # - Full-auto entry requires approval_id and availability check
    # - Semi-auto entry from non-auto modes requires confirmed=True
    # - Plan entry/exit from pipeline needs idle session
    # These are checked in set_mode(), not a can_switch() function.
    assert modes.CODE_MODES == ("classic", "plan", "semi_auto", "full_auto")


def test_plan_state_machine():
    plan = {}
    for st in ("exploring", "proposed", "revising", "proposed", "approved", "applying", "blocked", "applying",
               "verifying", "failed", "applying", "verifying", "archived", "exploring"):
        modes.transition(plan, st)
    assert plan["state"] == "exploring"
    with pytest.raises(modes.PlanError):
        modes.transition({"state": "proposed"}, "applying")          # never apply without approval
    with pytest.raises(modes.PlanError):
        modes.transition({"state": "exploring"}, "approved")


def test_policy_scopes_for_auto():
    p = Policy.load("")
    scope = lambda c: p.decide("bash", {"command": c})  # noqa: E731
    for c in ("pip install requests", "npm ci", "curl https://pypi.org"):
        d = scope(c)
        assert d.action == "ask" and d.scope == WORKSPACE_SCOPE, c
    assert scope("git commit -am x").action == "allow"     # plain local write: no tap
    for c in ("git reset --hard", "git clean -fd", "git rebase main", "git checkout -- a.py"):
        d = scope(c)
        assert d.action == "ask" and d.scope == DESTRUCTIVE_SCOPE, c
    for c in ("git push origin main", "npm publish", "twine upload dist/*", "gh pr create", "rm -rf /etc",
              "pip install x && git push", "cargo publish"):
        d = scope(c)
        assert d.action == "ask" and d.scope == EXTERNAL_SCOPE, c
    assert scope("docker ps").action == "deny"


def test_custom_policy_rules_default_to_external(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"ask": [{"pattern": "make deploy", "reason": "deploy"},
                                     {"pattern": "make deps", "reason": "deps", "scope": "workspace"}]}))
    p = Policy.load(str(f))
    assert p.decide("bash", {"command": "make deploy"}).scope == EXTERNAL_SCOPE
    assert p.decide("bash", {"command": "make deps"}).scope == WORKSPACE_SCOPE


def test_specs_context(tmp_path):
    d = tmp_path / "openspec" / "specs" / "math-utils"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("## Purpose\nx\n\n### Requirement: Clamp numbers\n\n### Requirement: Round\n")
    txt, n = modes.specs_context(str(tmp_path))
    assert n == 1 and "math-utils: Clamp numbers; Round" in txt
    assert modes.specs_context(str(tmp_path / "nothing")) == ("", 0)


# ── the runner pipeline ─────────────────────────────────────────────────────

pipeline = requires_git


def fake_openspec(m):
    calls = []

    async def run(sess, args):
        calls.append(list(args))
        w = sess.ws.path
        base = os.path.join(w, "openspec")
        if args[0] == "init":
            os.makedirs(os.path.join(base, "specs"), exist_ok=True)
            os.makedirs(os.path.join(base, "changes", "archive"), exist_ok=True)
            with open(os.path.join(base, "config.yaml"), "w") as f:
                f.write("schema: spec-driven\n")
        elif args[:2] == ["new", "change"]:
            os.makedirs(os.path.join(base, "changes", args[2]))
            with open(os.path.join(base, "changes", args[2], ".openspec.yaml"), "w") as f:
                f.write("schema: spec-driven\n")
        elif args[0] == "validate":
            return {"rc": 0, "out": json.dumps({"items": [{"id": args[1], "valid": True}]}), "err": ""}
        elif args[0] == "archive":
            dst = f"2026-10-09-{args[1]}"
            shutil.move(os.path.join(base, "changes", args[1]), os.path.join(base, "changes", "archive", dst))
            return {"rc": 0, "out": "banner\n" + json.dumps({"archive": {"change": args[1], "archivedAs": dst,
                                                                          "specsUpdated": False}}), "err": ""}
        return {"rc": 0, "out": "", "err": ""}

    m.openspec_exec = run
    return calls


def write_plan(ws, change, tasks=("1.1 Add clamp() in util.py and verify with pytest", "1.2 Document clamp"),
               design=True):
    d = os.path.join(ws, "openspec", "changes", change)
    with open(os.path.join(d, "proposal.md"), "w") as f:
        f.write("## Why\nNeed clamp.\n\n## What Changes\n- clamp\n")
    if design:
        with open(os.path.join(d, "design.md"), "w") as f:
            f.write("## Decisions\n- pure function\n")
    with open(os.path.join(d, "tasks.md"), "w") as f:
        f.write("## 1. Core\n\n" + "".join(f"- [ ] {t}\n" for t in tasks))


def plan_events(sess):
    return [e["plan"]["state"] for e in sess.events if e["type"] == "plan"]


@pipeline
def test_plan_mode_end_to_end(env):
    ws = os.path.join(env["root"], "demo")
    ch = "add-clamp-helper"

    def explore_done(pipe):
        write_plan(ws, ch)
        return [llm_end(), text("Plan: 2 tasks."), SETTLED]

    explore = ScriptPipe([
        # read-only BEFORE approval: code writes, shell writes, installs and network are denied
        [policy("q1", "write", {"path": "/work/util.py"})],
        [policy("q2", "bash", {"command": "echo 'def clamp(): pass' > util.py"})],
        [policy("q3", "bash", {"command": "pip install numpy"})],
        [policy("q4", "bash", {"command": "curl https://example.com"})],
        [policy("q5", "edit", {"path": "/work/openspec/specs/x/spec.md"})],
        # reading and writing the plan files is fine
        [policy("q6", "bash", {"command": "cat README.md | grep -n x"})],
        [policy("q7", "write", {"path": f"/work/openspec/changes/{ch}/proposal.md"})],
        explore_done,
    ])

    def revise_done(pipe):
        write_plan(ws, ch, tasks=("1.1 Add clamp() in util.py and verify with pytest", "1.2 Test edge cases",
                                  "1.3 Document clamp"))
        return [text("Split the tests out."), SETTLED]

    revise = ScriptPipe([[policy("r1", "write", {"path": "/work/util.py"})], revise_done])

    def task1(pipe):
        with open(os.path.join(ws, "util.py"), "w") as f:
            f.write("def clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n")
        p = os.path.join(ws, "openspec", "changes", ch, "tasks.md")
        txt = open(p).read().replace("- [ ] 1.1", "- [x] 1.1")
        open(p, "w").write(txt)
        return [tool_start("c1", "write", {"path": "/work/util.py"}), tool_end("c1", "write"), llm_end(),
                text("Added clamp."), SETTLED]

    apply = ScriptPipe([
        [policy("a1", "write", {"path": "/work/util.py"})], task1,          # task 1.1 (writes allowed now)
        [text("Edge cases covered."), SETTLED],                              # 1.2: the runner ticks it
        [text("Documented."), SETTLED],                                      # 1.3
        [policy("v1", "edit", {"path": "/work/util.py"})],                   # verify: read-only again
        [text("VERDICT: PASS\nAll tasks done."), SETTLED],
    ])
    m = manager_with([explore, revise, apply])
    calls = fake_openspec(m)

    async def go():
        sess = await m.create("alice", "new", "Add clamp helper", "eri-nothink", MODELS, slug="demo",
                              session_mode="plan", openspec_init=True)
        await finished_run(sess)
        assert sess.plan["state"] == "proposed" and sess.plan["change"] == ch
        assert sess.plan_public()["total"] == 2
        # nothing is applied without approval: a message is a revision request
        with pytest.raises(ModeError):
            await m.review(sess.id, "revise", "")
        await m.review(sess.id, "revise", "Split the edge-case tests into their own task")
        await sess.task_handle
        assert sess.plan["state"] == "proposed" and sess.plan["revision"] == 1
        docs = m.plan_docs(sess.id)
        assert "1.2 Test edge cases" in docs["docs"]["tasks"] and docs["docs"]["design"]
        await m.review(sess.id, "approve")
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    a = explore.answers
    assert [x["allow"] for x in a] == [False, False, False, False, False, True, True]
    assert all("read-only" in x["reason"] for x in a[:5])
    assert "approval_pending" not in types(sess)                     # denied, not asked
    assert revise.answers[0]["allow"] is False
    assert apply.answers[0] == {"allow": True}
    assert apply.answers[1]["allow"] is False and "read-only" in apply.answers[1]["reason"]
    prompts = [o["message"] for o in explore.sent + revise.sent + apply.sent if o["type"] == "prompt"]
    assert "PROPOSE" in prompts[0] and "Add clamp helper" in prompts[0]
    assert "REVISE" in prompts[1] and "Split the edge-case" in prompts[1]
    assert "task 1 of 3" in prompts[2] and "1.1 Add clamp()" in prompts[2]
    assert "task 3 of 3" in prompts[4] and "VERIFY" in prompts[5]
    assert sess.plan["state"] == "archived" and sess.plan["archived_as"] == f"2026-10-09-{ch}"
    assert sess.plan["verify"]["review"]["ok"] is True and sess.plan["verify"]["validate"]["ok"] is True
    assert [c[0] for c in calls] == ["init", "new", "validate", "validate", "validate", "archive"]
    st = plan_events(sess)
    for s_ in ("exploring", "proposed", "revising", "approved", "applying", "verifying", "archived"):
        assert s_ in st
    tasks = [e["step"] for e in sess.events if e["type"] == "step" and e["step"]["kind"] == "task"]
    assert [(t["name"], t["status"]) for t in tasks] == [("1.1", "running"), ("1.1", "ok"), ("1.2", "running"),
                                                          ("1.2", "ok"), ("1.3", "running"), ("1.3", "ok")]
    arch = os.path.join(ws, "openspec", "changes", "archive", f"2026-10-09-{ch}", "tasks.md")
    assert all(t["done"] for t in modes.parse_tasks(open(arch).read()))
    assert "checkpoint" not in types(sess)                           # Plan mode: no per-task commits
    docs = m.plan_docs(sess.id)
    assert docs["docs"]["proposal"] and docs["plan"]["state"] == "archived"


@pipeline
def test_plan_reject_and_new_cycle(env):
    ws = os.path.join(env["root"], "demo")

    def done(name):
        def seg(pipe):
            write_plan(ws, name)
            return [text("Plan."), SETTLED]
        return seg

    m = manager_with([ScriptPipe([done("first-idea")]), ScriptPipe([done("second-idea")])])
    fake_openspec(m)

    async def go():
        sess = await m.create("alice", "new", "First idea", "eri-nothink", MODELS, slug="demo",
                              session_mode="plan", openspec_init=True)
        await finished_run(sess)
        with pytest.raises(ModeError):
            await m.review(sess.id, "maybe")
        await m.review(sess.id, "reject", "not now")
        assert sess.plan["state"] == "rejected"
        await m.submit(sess.id, "Second idea", "prompt")             # a new plan cycle, new change
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    assert sess.plan["state"] == "proposed" and sess.plan["change"] == "second-idea"


@pipeline
def test_plan_requires_consent_and_git_workspace(env):
    repo = make_repo(os.path.join(env["root"], "proj"))
    m = manager_with([])
    fake_openspec(m)

    async def go():
        with pytest.raises(ModeError) as e:
            await m.create("alice", "worktree", "x", "eri-nothink", MODELS, path="proj", session_mode="plan")
        assert e.value.code == "openspec.consent"
        os.makedirs(os.path.join(repo, "notgit"), exist_ok=True)
        os.makedirs(os.path.join(env["root"], "folder"), exist_ok=True)
        with pytest.raises(ModeError) as e:
            await m.create("alice", "direct", "x", "eri-nothink", MODELS, path="folder", session_mode="task")
        assert e.value.code == "mode.workspace"
        with pytest.raises(ModeError):
            await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo2", session_mode="bogus")
        # classic never creates openspec/
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo3", start=False)
        assert not os.path.exists(os.path.join(sess.ws.path, "openspec"))

    asyncio.run(go())


def _git_log(path):
    return subprocess.run(["git", "-C", path, "log", "--format=%s"], capture_output=True, text=True).stdout


@pipeline
def test_task_mode_checkpoints_and_stops_on_failure(env):
    ws = os.path.join(env["root"], "demo")
    ch = "build-it"

    def split(pipe):
        write_plan(ws, ch, tasks=("1.1 Create a.py", "1.2 Create b.py"), design=False)
        return [text("2 tasks."), SETTLED]

    def make(name):
        def seg(pipe):
            with open(os.path.join(ws, name), "w") as f:
                f.write("x = 1\n")
            return [text(f"Created {name}."), SETTLED]
        return seg

    first = ScriptPipe([split, make("a.py"), [text("BLOCKED: I need to know the module name"), SETTLED]])
    second = ScriptPipe([make("b.py")])
    m = manager_with([first, second])
    calls = fake_openspec(m)

    async def go():
        sess = await m.create("alice", "new", "Build it", "eri-nothink", MODELS, slug="demo",
                              session_mode="task", openspec_init=True)
        await finished_run(sess)
        assert sess.plan["state"] == "blocked"
        assert sess.plan["error"]["task"] == "1.2" and "module name" in sess.plan["error"]["message"]
        assert sess.public()["resumable"] is True
        await m.submit(sess.id, "Call it b", "prompt")
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    states = plan_events(sess)
    assert "proposed" not in states and "approved" not in states       # no approval stop in Task mode
    assert states.index("applying") > states.index("exploring")
    prompts = [o["message"] for o in first.sent + second.sent if o["type"] == "prompt"]
    assert "SPLIT INTO TASKS" in prompts[0] and "Owner's note: Call it b" in prompts[3]
    assert sess.plan["state"] == "archived"
    log = _git_log(ws)
    assert "ERI Code task 1.1" in log and "ERI Code task 1.2" in log and "archive OpenSpec change build-it" in log
    cps = [e for e in sess.events if e["type"] == "checkpoint"]
    assert [c["task"] for c in cps] == ["1.1", "1.2", "archive"] and all(c["commit"] for c in cps)
    assert "VERIFY" not in " ".join(prompts)                           # Task mode: no agent review
    assert calls[-1][0] == "archive"


@pipeline
def test_verify_failure_then_fix(env, monkeypatch):
    ws = os.path.join(env["root"], "demo")
    ch = "fix-me"

    def split(pipe):
        write_plan(ws, ch, tasks=("1.1 Do it",), design=False)
        return [text("1 task."), SETTLED]

    first = ScriptPipe([split, [text("done"), SETTLED]])
    second = ScriptPipe([[text("fixed"), SETTLED]])
    m = manager_with([first, second])
    fake_openspec(m)
    checks = iter([{"ok": False, "rc": 1, "output": "1 failed"}, {"ok": True, "rc": 0, "output": "ok"}])

    async def fake_check(sess):
        r = next(checks)
        await m.emit(sess, {"type": "check", **r})
        return r

    m.run_check = fake_check

    async def go():
        sess = await m.create("alice", "new", "Fix me", "eri-nothink", MODELS, slug="demo",
                              session_mode="task", openspec_init=True, check="pytest -q")
        await finished_run(sess)
        assert sess.plan["state"] == "failed" and sess.plan["error"]["code"] == "plan.verify_failed"
        assert "1 failed" in sess.plan["error"]["message"]
        await m.submit(sess.id, "the test expects 3", "prompt")
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    assert "FIX BEFORE ARCHIVING" in [o for o in second.sent if o["type"] == "prompt"][0]["message"]
    assert sess.plan["state"] == "archived"


@pipeline
def test_semi_auto_mode_migrated_from_auto_session_mode(env):
    """Session mode 'auto' (legacy) migrates to code_mode='semi_auto'."""
    m = manager_with([])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", session_mode="auto",
                              start=False)
        # session_mode="auto" migrates to code_mode="semi_auto"
        assert sess.code_mode == "semi_auto"
        assert sess.session_mode == "classic"  # the workflow
        # In semi_auto, the auto dict is initialized with caps
        assert sess.auto is not None
        return sess

    sess = asyncio.run(go())
    assert sess.code_mode == "semi_auto" and sess.public()["code_mode"] == "semi_auto"
    # Default caps: 0 = no cap for auto modes
    assert sess.public()["auto"]["caps"]["llm_calls"] == 0


@pipeline
@pytest.mark.parametrize("cap,segs,status,code", [
    ("CODE_AUTO_MAX_LLM_CALLS", [[llm_end(), llm_end(), llm_end(), text("x")]], "cap", "auto.cap_calls"),
    ("CODE_AUTO_MAX_FAILURES", [[tool_start("c1", "bash", {"command": "pytest"}), tool_end("c1", "bash", "E", True),
                                 tool_start("c2", "bash", {"command": "pytest"}), tool_end("c2", "bash", "E", True),
                                 text("x")]], "paused", "auto.paused_failures"),
])
def test_auto_caps_stop_the_run(env, monkeypatch, cap, segs, status, code):
    """When caps are set, LLM call cap stops with status='cap', failure cap pauses with status='paused'."""
    monkeypatch.setenv(cap, "2")
    config.reset()
    pipe = ScriptPipe(segs)
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", session_mode="auto")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    done = [e for e in sess.events if e["type"] == "done"][0]
    assert done["status"] == status and done["error_code"] == code and done["auto"]["used"]
    assert any(o["type"] == "abort" for o in pipe.sent)


@pipeline
def test_auto_wall_cap(env, monkeypatch):
    monkeypatch.setenv("CODE_AUTO_MAX_WALL_S", "0.5")
    config.reset()
    pipe = ScriptPipe([[text("thinking")]])                            # never settles by itself
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", session_mode="auto")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    done = [e for e in sess.events if e["type"] == "done"][0]
    assert done["status"] == "cap" and done["error_code"] == "auto.cap_wall"


@pipeline
def test_mode_switch(env):
    """Mode switching in any direction: semi_auto→classic→plan."""
    m = manager_with([])
    fake_openspec(m)

    async def go():
        # Create with legacy session_mode="auto" (migrates to code_mode="semi_auto")
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", session_mode="auto",
                              start=False)
        assert sess.code_mode == "semi_auto"

        # Switch to classic: any direction allowed, no confirmation needed
        await m.set_mode(sess.id, "classic")
        assert sess.session_mode == "classic" and sess.auto == {}
        assert sess.code_mode == "classic"

        # Switch back to semi_auto: requires confirmation (from non-auto to auto)
        with pytest.raises(ModeError) as e:
            await m.set_mode(sess.id, "semi_auto")
        assert e.value.code == "mode.confirm"
        await m.set_mode(sess.id, "semi_auto", confirmed=True)
        assert sess.code_mode == "semi_auto"

        # Switch to classic again
        await m.set_mode(sess.id, "classic")

        # Switch to plan: without OpenSpec, it uses the read-only flavour (session_mode stays "classic")
        await m.set_mode(sess.id, "plan")
        assert sess.code_mode == "plan"
        assert sess.session_mode == "classic"  # no pipeline without OpenSpec

        # Switch back to classic
        await m.set_mode(sess.id, "classic")

        # Switch to plan with OpenSpec init: now it creates the pipeline (session_mode="plan")
        await m.set_mode(sess.id, "plan", openspec_init=True)
        assert sess.code_mode == "plan"
        assert sess.session_mode == "plan" and sess.plan["init"] is True

        ev = [x for x in sess.events if x["type"] == "mode"]
        # Events: semi_auto→classic, classic→semi_auto, semi_auto→classic, classic→plan, plan→classic, classic→plan
        assert [(x["from"], x["to"]) for x in ev] == [("semi_auto", "classic"), ("classic", "semi_auto"),
                                                        ("semi_auto", "classic"), ("classic", "plan"),
                                                        ("plan", "classic"), ("classic", "plan")]

        # "task" is not a code_mode (it's a session_mode value within plan)
        with pytest.raises(ModeError):
            await m.set_mode(sess.id, "task")

    asyncio.run(go())


@pipeline
def test_specs_context_in_classic_first_prompt(env):
    repo = make_repo(os.path.join(env["root"], "proj"), {
        "README.md": "x\n", "openspec/config.yaml": "schema: spec-driven\n",
        "openspec/specs/math/spec.md": "### Requirement: Clamp numbers\n"})
    assert repo
    pipe = ScriptPipe([[text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "worktree", "Fix clamp", "eri-nothink", MODELS, path="proj")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    first = [o for o in pipe.sent if o["type"] == "prompt"][0]["message"]
    assert "OpenSpec specs of this project" in first and "math: Clamp numbers" in first
    assert first.rstrip().endswith("Fix clamp")
    assert sess.context_info.get("specs") == 1


@pipeline
def test_archive_detected_from_the_folder_when_stdout_is_lost(env):
    ws = os.path.join(env["root"], "demo")

    def split(pipe):
        write_plan(ws, "lost-out", tasks=("1.1 Do it",), design=False)
        return [text("1 task."), SETTLED]

    m = manager_with([ScriptPipe([split, [text("done"), SETTLED]])])
    fake_openspec(m)
    inner = m.openspec_exec

    async def lossy(sess, args):
        r = await inner(sess, args)
        if args[0] == "archive":
            r = {"rc": 0, "out": "", "err": "WARNING: Your kernel does not support swap limit capabilities"}
        return r

    m.openspec_exec = lossy

    async def go():
        sess = await m.create("alice", "new", "Lost out", "eri-nothink", MODELS, slug="demo",
                              session_mode="task", openspec_init=True)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert sess.plan["state"] == "archived" and sess.plan["archived_as"] == "2026-10-09-lost-out"
