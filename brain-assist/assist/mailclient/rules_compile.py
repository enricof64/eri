# SPDX-License-Identifier: MPL-2.0
"""Compiling an ERI rule for the PROVIDER to run (SPEC §941.5B, slice 5): Sieve and Gmail filters, plus the safe merge of a Sieve
script.

`compile_sieve(rule)` / `compile_gmail(rule)` return a `Compiled` or raise `CannotExpress` with EVERY reason, so the UI can say what a
provider cannot do instead of dropping it: triage category, read/starred state, age, snooze, attachment names, the sender's display
name and message text have no provider equivalent. Pure functions: nothing here talks to a server.

The ERI part of a Sieve script sits between two marker lines; the rest of the person's script is never touched, and a script that cannot
be understood (unbalanced braces or quotes) is not overwritten: `merge_script` raises `ScriptUnparseable`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

BEGIN, END = "# BEGIN ERI-MANAGED RULES (do not edit between these lines: ERI rewrites them)", "# END ERI-MANAGED RULES"


class CannotExpress(Exception):
    def __init__(self, reasons: List[Dict[str, str]]):
        super().__init__("cannot be expressed: " + ", ".join(r["field"] for r in reasons))
        self.reasons = reasons


class ScriptUnparseable(Exception):
    pass


@dataclass
class Compiled:
    dialect: str
    text: str = ""
    requires: List[str] = field(default_factory=list)
    obj: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _leaves(tree: Dict[str, Any]) -> List[Dict[str, Any]]:
    if "all" in tree:
        return [x for t in tree["all"] for x in _leaves(t)]
    if "any" in tree:
        return [x for t in tree["any"] for x in _leaves(t)]
    return [tree]


# ── Sieve ───────────────────────────────────────────────────────────────────

_SIEVE_TEXT = {"sender": ("address", "from"), "recipient": ("address", "to"), "subject": ("header", "subject"), "list_id": ("header", "list-id")}
_MATCH = {"is": ":is", "contains": ":contains", "glob": ":matches"}


def _sieve_cond(c: Dict[str, Any], bad: List[Dict[str, str]]) -> str:
    if "all" in c:
        return "allof(" + ", ".join(_sieve_cond(x, bad) for x in c["all"]) + ")"
    if "any" in c:
        return "anyof(" + ", ".join(_sieve_cond(x, bad) for x in c["any"]) + ")"
    f, op, v = c["field"], c["op"], c["value"]
    out = ""
    if f in _SIEVE_TEXT and op in ("is", "contains", "glob", "starts"):
        kind, hdr = _SIEVE_TEXT[f]
        if op == "starts":
            op, v = "glob", str(v) + "*"
        out = f'{kind} {_MATCH[op]} {_q(hdr)} {_q(v)}'
    elif f == "sender_domain":
        out = f'address :domain :is "from" {_q(v)}'
    elif f == "size" and op in ("gt", "lt"):
        out = f'size {":over" if op == "gt" else ":under"} {int(v)}'
    else:
        bad.append({"field": f, "code": "no_sieve_equivalent"})
        return "false"
    return f"not {out}" if c.get("not") else out


def _sieve_actions(then: List[Dict[str, Any]], bad: List[Dict[str, str]], req: set) -> List[str]:
    out = []
    for a in then:
        n, t = a["action"], a.get("target", "")
        if n == "label":
            req.add("imap4flags")
            out.append(f"addflag {_q(t)};")
        elif n == "mark_read":
            req.add("imap4flags")
            out.append('addflag "\\\\Seen";')
        elif n == "star":
            req.add("imap4flags")
            out.append('addflag "\\\\Flagged";')
        elif n == "move":
            req.add("fileinto")
            out.append(f"fileinto {_q(t)};")
        elif n == "archive":
            req.add("fileinto")
            out.append('fileinto "Archive";')
        else:
            bad.append({"field": n, "code": "no_sieve_equivalent"})
    return out


def compile_sieve(rule: Dict[str, Any]) -> Compiled:
    bad: List[Dict[str, str]] = []
    req: set = set()
    cond = _sieve_cond(rule["when"], bad)
    acts = _sieve_actions(rule["then"], bad, req)
    if bad:
        raise CannotExpress(list({(b["field"], b["code"]): b for b in bad}.values()))
    if rule.get("stop"):
        acts.append("stop;")
    body = "\n".join("    " + a for a in acts)
    text = f"# rule {rule['id']}: {re.sub(r'[^A-Za-z0-9 _.-]', '', rule['name'])[:60]}\nif {cond} {{\n{body}\n}}\n"
    return Compiled("sieve", text=text, requires=sorted(req))


def build_block(rules: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """The ERI-managed region for these rules (each already compiled): marker lines, the rules in order, and the `require`s they need."""
    req: set = set()
    parts = []
    for r in rules:
        c = compile_sieve(r)
        req.update(c.requires)
        parts.append(c.text)
    return BEGIN + "\n" + "".join(parts) + END + "\n", sorted(req)


def _balanced(script: str) -> bool:
    depth, in_str, i = 0, False, 0
    while i < len(script):
        ch = script[i]
        if in_str:
            if ch == "\\":
                i += 1
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "#":
            while i < len(script) and script[i] != "\n":
                i += 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not in_str


def merge_script(existing: str, rules: List[Dict[str, Any]]) -> str:
    """The new script text: `existing` with ONLY the managed region replaced (or appended). Everything outside the markers is
    byte-for-byte what it was, except that a `require` line is added or widened when the managed rules need an extension."""
    if not _balanced(existing):
        raise ScriptUnparseable("the script on the server cannot be read safely: it was not changed")
    block, need = build_block(rules)
    a, b = existing.find(BEGIN), existing.find(END)
    if (a == -1) != (b == -1) or (a != -1 and b < a):
        raise ScriptUnparseable("the ERI markers in the script are damaged: it was not changed")
    if a != -1:
        end = b + len(END)
        end = end + 1 if existing[end:end + 1] == "\n" else end
        merged = existing[:a] + block + existing[end:]
    else:
        merged = existing + ("" if not existing or existing.endswith("\n") else "\n") + block
    have = set(re.findall(r'"([a-z0-9-]+)"', "".join(re.findall(r"(?im)^\s*require\s*\[?([^;]*);", merged))))
    missing = [x for x in need if x not in have]
    if missing:
        merged = f'require [{", ".join(_q(x) for x in missing)}];\n' + merged
    return merged


def managed_region(script: str) -> str:
    a, b = script.find(BEGIN), script.find(END)
    return script[a:b + len(END)] if a != -1 and b > a else ""


# ── Gmail filters ───────────────────────────────────────────────────────────

def _gm_term(c: Dict[str, Any], bad: List[Dict[str, str]], top: Dict[str, Any]) -> str:
    if "all" in c or "any" in c:
        kids = [_gm_term(x, bad, top) for x in (c.get("all") or c.get("any"))]
        kids = [k for k in kids if k]
        if not kids:
            return ""
        return "(" + (" " if "all" in c else " OR ").join(kids) + ")" if len(kids) > 1 else kids[0]
    f, op, v = c["field"], c["op"], c["value"]
    neg = "-" if c.get("not") else ""
    if f in ("sender", "sender_domain", "recipient", "subject", "list_id") and op in ("is", "contains", "starts", "glob"):
        key = {"sender": "from", "sender_domain": "from", "recipient": "to", "subject": "subject", "list_id": "list"}[f]
        if op in ("starts", "glob") and f != "subject":
            bad.append({"field": f, "code": "gmail_matches_whole_words_only"})
            return ""
        val = str(v).replace('"', "")
        return f'{neg}{key}:({"@" + val if f == "sender_domain" and "@" not in val else val})' if op != "is" or f == "sender_domain" else f'{neg}{key}:"{val}"'
    if f == "size" and op in ("gt", "lt"):
        top["size"], top["sizeComparison"] = int(v), "larger" if op == "gt" else "smaller"
        return ""
    if f == "attachments" and op == "gt" and int(v) == 0:
        top["hasAttachment"] = True
        return ""
    bad.append({"field": f, "code": "no_gmail_equivalent"})
    return ""


def compile_gmail(rule: Dict[str, Any]) -> Compiled:
    bad: List[Dict[str, str]] = []
    crit: Dict[str, Any] = {}
    q = _gm_term(rule["when"], bad, crit)
    add: List[str] = []
    rem: List[str] = []
    names: List[str] = []
    for a in rule["then"]:
        n, t = a["action"], a.get("target", "")
        if n == "archive":
            rem.append("INBOX")
        elif n == "mark_read":
            rem.append("UNREAD")
        elif n == "star":
            add.append("STARRED")
        elif n in ("label", "move"):
            names.append(t)
            if n == "move":
                rem.append("INBOX")
        else:
            bad.append({"field": n, "code": "no_gmail_equivalent"})
    if bad:
        raise CannotExpress(list({(b["field"], b["code"]): b for b in bad}.values()))
    if q:
        crit["query"] = q
    warn = ["gmail_filters_have_no_stop_and_no_order"] if rule.get("stop") else []
    action: Dict[str, Any] = {}
    if add:
        action["addLabelIds"] = sorted(set(add))
    if rem:
        action["removeLabelIds"] = sorted(set(rem))
    if names:
        action["addLabelNames"] = names                            # ids are resolved when the filter is created
    return Compiled("gmail", obj={"criteria": crit, "action": action}, warnings=warn,
                    text=json.dumps({"criteria": crit, "action": action}, sort_keys=True, indent=1))


def compile_rule(rule: Dict[str, Any], dialect: str) -> Compiled:
    if dialect == "sieve":
        return compile_sieve(rule)
    if dialect == "gmail":
        return compile_gmail(rule)
    raise ValueError("dialect")
