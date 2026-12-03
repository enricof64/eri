# SPDX-License-Identifier: AGPL-3.0-only
"""Tool calls the model wrote as TEXT instead of a structured call (2026-10-14).

Qwen-family models emit calls as markup that the server (llama.cpp's
`--jinja` parser) turns into `tool_calls`:

    <tool_call>
    <function=NAME>
    <parameter=KEY>
    VALUE
    </parameter>
    </function>
    </tool_call>

(or, Hermes style, `<tool_call>{"name": ..., "arguments": {...}}</tool_call>`).
When the request offers NO tools — the last step of a turn, after MAX_STEPS —
nothing parses it and the markup ended up in the answer shown to the person.
A parser miss can do the same with tools offered.

- `MarkupFilter` holds the markup back while the answer streams;
- `extract` returns the text without it plus the calls it describes, so the
  run loop can execute them (when the tool is offered) or drop them.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

MARKERS = ("<tool_call>", "<function=")

_BLOCK = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
_FUNC = re.compile(r"<function=([^>\s]+)\s*>(.*?)</function>", re.S)
_PARAM = re.compile(r"<parameter=([^>\s]+)\s*>(.*?)</parameter>", re.S)


def policy() -> str:
    """`TEXT_TOOL_CALLS`: `local` (default: the models served by our own llama.cpp, whose parser sometimes
    misses a call), `off`, `all`, or a comma list of model-id globs. A paid/cloud model has a native
    tool-call API and is never asked to write calls as text (V2-H2)."""
    return (os.getenv("TEXT_TOOL_CALLS") or "local").strip().lower()


def recovery_allowed(model: Optional[str], turn_messages: Iterable[Dict[str, Any]], is_paid: bool = False) -> bool:
    """May a call found in the model's answer TEXT be executed? Never when this turn's tool results already
    contain call markup (a page, mail or document quoting a fake `<tool_call>`: the model's answer may only
    be repeating it), and only for the models the policy names."""
    for m in turn_messages or ():
        if isinstance(m, dict) and m.get("role") == "tool" and has_markup(str(m.get("content") or "")):
            return False
    p = policy()
    if p in ("off", "0", "false", "no", "none"):
        return False
    if p == "all":
        return True
    if p == "local":
        return not is_paid
    mid = (model or "").lower()
    return any(fnmatch.fnmatchcase(mid, g.strip()) for g in p.split(",") if g.strip())


def has_markup(text: Optional[str]) -> bool:
    return bool(text) and any(m in text for m in MARKERS)


def _partial(buf: str) -> int:
    """Length of the longest suffix of `buf` that may start a marker."""
    best = 0
    for m in MARKERS:
        for n in range(min(len(m) - 1, len(buf)), 0, -1):
            if m.startswith(buf[-n:]):
                best = max(best, n)
                break
    return best


class MarkupFilter:
    """Streaming: emits the answer up to the first call markup, nothing after
    it (the final text of the turn is authoritative and carries any prose
    that followed). Text that might start a marker is held back."""

    def __init__(self) -> None:
        self.buf = ""
        self.stopped = False

    def feed(self, chunk: str) -> str:
        if self.stopped:
            return ""
        self.buf += chunk or ""
        idx = [i for i in (self.buf.find(m) for m in MARKERS) if i >= 0]
        if idx:
            out, self.buf, self.stopped = self.buf[:min(idx)], "", True
            return out
        keep = _partial(self.buf)
        out = self.buf[:len(self.buf) - keep]
        self.buf = self.buf[len(self.buf) - keep:]
        return out

    def flush(self) -> str:
        out, self.buf = ("" if self.stopped else self.buf), ""
        return out


def _value(raw: str, schema: Optional[Dict[str, Any]]) -> Any:
    raw = raw.strip("\n")
    if (schema or {}).get("type") == "string":
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _schemas(tools: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out = {}
    for t in tools or []:
        fn = t.get("function") or {}
        if fn.get("name"):
            out[fn["name"]] = (fn.get("parameters") or {}).get("properties") or {}
    return out


def _call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": "call_" + uuid.uuid4().hex[:12], "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def _parse_block(body: str, props: Dict[str, Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    found = []
    for fm in _FUNC.finditer(body):
        name = fm.group(1).strip()
        params = props.get(name) or {}
        args = {pm.group(1).strip(): _value(pm.group(2), params.get(pm.group(1).strip()))
                for pm in _PARAM.finditer(fm.group(2))}
        found.append((name, args))
    if not found:
        try:
            obj = json.loads(body)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("name"), str):
            args = obj.get("arguments") or obj.get("parameters") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = None
            if isinstance(args, dict):
                found.append((obj["name"], args))
    return found


def extract(text: str, tools: Iterable[Dict[str, Any]] = ()) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """`(clean_text, calls, names)`: the text without any call markup; the
    complete calls it held, as OpenAI `tool_calls`, for the tools in `tools`
    only; `names` of every call met (offered or not, complete or not)."""
    if not has_markup(text):
        return text, [], []
    props = _schemas(tools)
    calls: List[Dict[str, Any]] = []
    names: List[str] = []

    def take(body: str) -> str:
        for name, args in _parse_block(body, props):
            names.append(name)
            if name in props:
                calls.append(_call(name, args))
        return ""
    clean = _BLOCK.sub(lambda m: take(m.group(1)), text)
    # a bare <function=...>...</function> (no wrapper)
    clean = _FUNC.sub(lambda m: take(m.group(0)), clean)
    # an unclosed call (cut by max_tokens): never executed, never shown
    cut = [i for i in (clean.find(m) for m in MARKERS) if i >= 0]
    if cut:
        tail = clean[min(cut):]
        nm = re.search(r"<function=([^>\s]+)", tail)
        if nm:
            names.append(nm.group(1))
        clean = clean[:min(cut)]
    clean = re.sub(r"</?tool_call>", "", clean)
    return re.sub(r"\n{3,}", "\n\n", clean).strip(), calls, list(dict.fromkeys(names))
