# SPDX-License-Identifier: MPL-2.0
"""Permission-rule matcher shared with the CLI (SPEC §804).

A port of the matching half of `apps/eri-cli/core/src/permissions.ts` (`parseRule`, `ruleMatches`): the rule syntax of Claude Code's settings
(`Bash(npm test:*)`, `Read(/dir/**)`, `Edit(src/**)`, `web_search`, `mcp(tool)`). Both implementations answer the scenarios of
`apps/eri-cli/core/policy/permission_rules_golden.jsonl` (see `tests/test_permrules_golden.py`), so a rule means the same in QuERI and in
ERI Code.

Deliberately NOT here: where rules come from (the person's own files, a repository's `.eri/permissions.json` behind the flag and
the hash trust of `project-rules.ts`) and how a decision uses them. ERI Code does not read repository rules yet: until its
owner can approve a file's hash from the app, nothing here is wired into a verdict. Pure functions, no I/O.
"""
from __future__ import annotations

import posixpath
import re
from typing import Any, Dict, Optional

_RULE = re.compile(r"^([A-Za-z_][\w-]*)(?:\((.*)\))?$", re.S | re.A)
# shell syntax that could chain or substitute another command after an approved prefix
_CHAIN = re.compile(r"[;&|`$()<>\n\r\\]")
_SPLIT = re.compile(r"&&|\|\||[;&|\n\r`()]|\$\(")
_PREFIX = re.compile(r"^(.*?)(?::\*|\s\*)$", re.S)
_TREE = re.compile(r"(?:/\*\*|/\*)$")
_TREE_STRIP = re.compile(r"/\*\*?$")


def parse_rule(text: str) -> Optional[Dict[str, Any]]:
    """`{kind, value, tree?, arg?}` or None when the text is not a rule."""
    m = _RULE.match(text.strip())
    if not m:
        return None
    name = m.group(1).lower()
    arg = m.group(2).strip() if m.group(2) is not None else None
    if name == "bash":
        if not arg:
            return None
        prefix = _PREFIX.match(arg)
        words = " ".join((prefix.group(1) if prefix else arg).split())
        if not words or _CHAIN.search(words):
            return None
        return {"kind": "bash-prefix" if prefix else "bash-exact", "value": words}
    if name in ("read", "edit"):
        if not arg:
            return None
        tree = bool(_TREE.search(arg))
        path = _TREE_STRIP.sub("", arg)
        if not path or "*" in path:
            return None
        return {"kind": name, "value": path, "tree": tree}
    if name == "mcp":
        return {"kind": "tool", "value": "mcp", "arg": arg.lower()} if arg else {"kind": "tool", "value": "mcp"}
    return {"kind": "tool", "value": name}


def format_rule(r: Dict[str, Any]) -> str:
    k = r["kind"]
    if k == "bash-exact":
        return f"Bash({r['value']})"
    if k == "bash-prefix":
        return f"Bash({r['value']}:*)"
    if k in ("read", "edit"):
        return f"{k.capitalize()}({r['value']}{'/**' if r.get('tree') else ''})"
    return f"{r['value']}({r['arg']})" if r.get("arg") else r["value"]


def _abs_path(p: str, workspace: str, home: str) -> str:
    q = p
    if q == "~" or q.startswith("~/"):
        q = posixpath.join(home, q[1:].lstrip("/"))
    q = q if q.startswith("/") else posixpath.join(workspace, q)
    n = posixpath.normpath(q)
    if n.startswith("//"):  # python keeps a double leading slash, node does not
        n = "/" + n.lstrip("/")
    return n.rstrip("/") or "/"


def rule_matches(rule: Dict[str, Any], tool: str, inp: Dict[str, Any], workspace: str, home: str, strict: bool = True) -> bool:
    """Does `rule` cover this tool call? `strict` = an allow (never covers shell syntax); False = a deny (any command of a chain)."""
    t = tool.lower()
    kind = rule["kind"]
    if kind in ("bash-exact", "bash-prefix"):
        if t != "bash":
            return False
        cmd = str(inp.get("command") or "").strip()
        if not cmd:
            return False

        def hit(c: str) -> bool:
            words = " ".join(c.split())
            if kind == "bash-exact":
                return words == rule["value"]
            return words == rule["value"] or words.startswith(rule["value"] + " ")

        if strict:
            return not _CHAIN.search(cmd) and hit(cmd)
        return any(hit(part) for part in _SPLIT.split(cmd))
    if kind in ("read", "edit"):
        tools = ["read", "grep", "find", "ls"] if kind == "read" else ["edit", "write"]
        if t not in tools:
            return False
        raw = str(inp.get("path") or inp.get("file_path") or "")
        if not raw:
            return False
        p = _abs_path(raw, workspace, home)
        if ".." in p.split("/"):
            return False
        root = _abs_path(rule["value"], workspace, home)
        return p == root or (rule.get("tree") is True and p.startswith(("" if root == "/" else root) + "/"))
    if rule["value"] != "mcp":
        return t == rule["value"]  # `web_search`, `task`: a tool by its own name
    inner = str(inp.get("tool") or "").lower()
    arg = rule.get("arg")
    return t == "mcp" if arg is None else (t == "mcp" and inner == arg) or t == arg
