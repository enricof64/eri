"""Lazy-loaded tool packs (SPEC §180, P1: the pilot pack `places`).

Plain ERI in the chat (client `chat`/`app`, typed turns, no agent, no closed
channel profile, no work space) declares a fixed **core** of tools plus
`load_tools` and `use_tool`; the tools of a **pack** leave the declared block.
Their schemas reach the model as TEXT at the end of the conversation, so the
cached prefix (tools + system prompt) never changes:

- the router preloads a pack (`preload`): its text is a pinned block at the
  head of the user message (`text`), kept as is by the compacted history;
- the model loads one with `load_tools` (the same text as the tool result);
- the model calls a pack tool with `use_tool(name, args)`: the orchestrator
  validates the arguments (`argcheck`) and runs the inner tool as if native.

`TOOL_PACKS_MODE=native` (an eval arm, §180.3 C) appends the loaded packs'
schemas to the declared tools instead (no text, no `use_tool`).

A pack is defined here (id, tools, index line, router triggers), so tests and
the eval know it; a tool belongs to at most one pack. A pack only exposes
tools the person already has: what `visible()`/`enabled()` filtered out is
not in any pack text, so nothing is granted.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Pattern, Sequence, Tuple

from . import REGISTRY, ServerTool, ToolContext, register

LOAD = "load_tools"
USE = "use_tool"
#: the clients whose plain-ERI turns use packs in P1 (voice and the pill: P3)
CHAT_CLIENTS = frozenset({"chat", "app"})


def _rx(*words: str) -> Pattern:
    return re.compile(r"(?<![a-zà-ù])(?:" + "|".join(words) + r")", re.I)


@dataclass(frozen=True)
class Pack:
    id: str
    tools: Tuple[str, ...]
    index: str                      # the model-facing line of the system prompt's index
    rules: Tuple[str, ...] = ()     # router RULES that preload it
    words: Optional[Pattern] = None  # extra trigger words (the router RULES stay unchanged)


PACKS: Dict[str, Pack] = {p.id: p for p in (
    Pack("places", ("nearby_places", "percorso", "isocrona", "location"),
         "places — places nearby, open now, routes and travel times, where the user is",
         rules=("places", "location"),
         words=_rx(r"quanto ci (?:metto|vuole|metti|mettiamo)", r"percors", r"strada per",
                   r"come (?:arrivo|ci arrivo|si arriva|raggiungo)", r"a piedi", r"in macchina",
                   r"di macchina", r"in auto\b", r"in bici", r"in moto\b", r"raggiung",
                   r"isocron", r"fin dove", r"da qui a", r"mi trovo", r"in che (?:via|citt|quartiere|zona)")),
)}
TOOL_PACK: Dict[str, str] = {t: p.id for p in PACKS.values() for t in p.tools}

INDEX_HEAD = {
    "dispatch": "Tool packs (call load_tools first, then use_tool; never say a tool is missing "
                "before loading its pack):",
    "native": "Tool packs (call load_tools first, then call their tools directly; never say a tool "
              "is missing before loading its pack):",
}
HEAD = "[Tool packs loaded: "
_BLOCK = re.compile(r"\[Tool packs loaded: ([a-z0-9_, ]+)\.")
LOAD_MAX_CHARS = 24000


def preload(text: str, groups: Sequence[str]) -> List[str]:
    """The packs the router preloads for this request (rule hits, trigger words)."""
    t = text or ""
    return [p.id for p in PACKS.values()
            if any(g in groups for g in p.rules) or (p.words is not None and p.words.search(t))]


def mode_for(user_id: str, client: str, *, input_kind: str = "text", closed: bool = False,
             agent: Any = None, space: Any = None, consult: bool = False) -> str:
    """`off`, `dispatch` or `native` for this turn: the flag (`TOOL_PACKS`,
    `TOOL_PACKS_USERS`, `TOOL_PACKS_MODE`) and, in P1, plain ERI in the chat only."""
    from ..config import tool_packs_mode
    m = tool_packs_mode(user_id)
    if m == "off" or closed or agent is not None or space is not None or consult:
        return "off"
    if input_kind == "voice" or (client or "") not in CHAT_CLIENTS:
        return "off"
    return m


def available(names: Iterable[str]) -> Dict[str, List[str]]:
    """`{pack: [tools]}` among `names` (the tools this profile may be offered,
    after `visible`/`enabled`); a pack with none of them is absent."""
    have = set(names)
    out: Dict[str, List[str]] = {}
    for p in PACKS.values():
        ts = [t for t in p.tools if t in have and t in REGISTRY]
        if ts:
            out[p.id] = ts
    return out


def core(names: Sequence[str], avail: Dict[str, List[str]], mode: str) -> List[str]:
    """The declared built-in block: `names` without the pack tools, then
    `load_tools` (and `use_tool` in dispatch mode). Order otherwise kept."""
    if not avail:
        return list(names)
    out = [n for n in names if n not in TOOL_PACK and n not in (LOAD, USE)]
    return out + ([LOAD, USE] if mode == "dispatch" else [LOAD])


def index_block(avail: Dict[str, List[str]], mode: str) -> str:
    """The system prompt's pack index: fixed per profile (the packs it can see)."""
    if not avail:
        return ""
    return "\n".join([INDEX_HEAD.get(mode, INDEX_HEAD["dispatch"])]
                     + [f"- {PACKS[pid].index}" for pid in PACKS if pid in avail])


def _schema_line(name: str) -> str:
    t = REGISTRY[name]
    return json.dumps({"name": t.name, "description": t.description, "parameters": t.parameters},
                      ensure_ascii=False)


def text(ids: Sequence[str], avail: Dict[str, List[str]]) -> str:
    """The pinned block / `load_tools` result for the packs `ids` (dispatch):
    one schema JSON line per tool, then the tools' usage hints. Built from the
    CURRENT registry: a replay after a restart shows the current schemas."""
    ids = [i for i in ids if i in avail]
    if not ids:
        return ""
    lines = [f"{HEAD}{', '.join(ids)}. Call these tools with use_tool(name, args), "
             "args as each schema says:"]
    hints: List[str] = []
    for pid in ids:
        for n in avail[pid]:
            lines.append(_schema_line(n))
            h = (REGISTRY[n].hint or "").strip()
            if h and h not in hints:
                hints.append(h)
    lines += hints
    return "\n".join(lines) + "]"


def native_text(ids: Sequence[str]) -> str:
    return f"{HEAD}{', '.join(ids)}. Their tools are now declared: call them directly.]"


def in_window(messages: Iterable[Dict[str, Any]]) -> set:
    """Packs whose text is in `messages` already: a `load_tools` result (it
    STARTS with the block), or a pinned block at the head of a user message
    (an old image's placeholder may precede it on its line). A block anywhere
    else does not count: a shortened tool result may keep only its head, and
    the person may type anything."""
    out: set = set()
    for m in messages or []:
        role = m.get("role")
        if role not in ("user", "tool"):
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
        i = c.find(HEAD) if isinstance(c, str) else -1
        if i < 0 or (i > 0 and (role == "tool" or i > 80 or "\n" in c[:i])):
            continue
        hit = _BLOCK.match(c, i)
        if hit and c.find("]", hit.end()) > 0:
            out.update(x.strip() for x in hit.group(1).split(",") if x.strip())
    return out


def schemas_for(ids: Sequence[str], avail: Dict[str, List[str]],
                declared: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Native arm: the schemas of the packs' tools not declared yet."""
    seen = set(declared)
    out = []
    for pid in ids:
        for n in avail.get(pid) or []:
            if n not in seen:
                seen.add(n)
                out.append(REGISTRY[n].schema())
    return out


@dataclass
class TurnPacks:
    """The packs of one turn: the mode, what this profile may load, what is
    loaded (`{id: router|replay|history|model}`, the turn's `timings.packs`)
    and the session they persist in."""
    mode: str
    avail: Dict[str, List[str]]
    loaded: Dict[str, str] = field(default_factory=dict)
    session: Any = None
    errors: int = 0                 # use_tool calls refused by the validation
    new_native: List[str] = field(default_factory=list)

    def tools(self) -> set:
        return {t for ts in self.avail.values() for t in ts}

    def pack_of(self, name: str) -> Optional[str]:
        pid = TOOL_PACK.get(name)
        return pid if pid in self.avail and name in self.avail[pid] else None

    def load(self, pid: str, source: str) -> bool:
        """Marks `pid` loaded; True when it was not before (in this turn)."""
        if pid not in self.avail or pid in self.loaded:
            return False
        self.loaded[pid] = source
        stored = getattr(self.session, "packs", None)
        if isinstance(stored, dict):
            stored.setdefault(pid, source)
        if self.mode == "native":
            self.new_native.append(pid)
        return True

    def take_native(self) -> List[str]:
        out, self.new_native = self.new_native, []
        return out

    # ── use_tool ────────────────────────────────────────────────────────────

    def resolve(self, args: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        """`(inner name, inner args, error)` of a `use_tool` call; error "" =
        valid (args coerced as the XML parser would). Errors are short,
        corrective and in English (SPEC §180.5)."""
        from . import argcheck
        name = args.get("name")
        inner = args.get("args", {})
        if isinstance(inner, str):
            try:
                inner = json.loads(inner) if inner.strip() else {}
            except ValueError:
                inner = None
        if inner is None:
            inner = {}
        if not isinstance(name, str) or not name.strip() or not isinstance(inner, dict):
            return "", {}, ('use_tool: "name" (a tool of a loaded pack) and "args" (a JSON object) '
                            "are required. " + self._listing())
        name = name.strip()
        if self.pack_of(name) is None:
            return name, {}, f'use_tool: unknown tool "{name}". ' + self._listing()
        schema = REGISTRY[name].parameters
        errs = argcheck.errors(schema, inner)
        if errs:
            return name, inner, (f"use_tool: {name}: {'; '.join(errs)}. Parameters: "
                                 f"{params_line(schema)}. Call use_tool again with corrected args.")
        return name, argcheck.coerce(schema, inner), ""

    def _listing(self) -> str:
        loaded = [t for pid in self.avail if pid in self.loaded for t in self.avail[pid]]
        other = [pid for pid in self.avail if pid not in self.loaded]
        out = f"Tools of the loaded packs: {', '.join(loaded) or 'none'}."
        if other:
            out += f" Other packs (load_tools first): {', '.join(other)}."
        return out


def params_line(schema: Dict[str, Any]) -> str:
    props = (schema or {}).get("properties") or {}
    req = set((schema or {}).get("required") or [])
    out = []
    for k, v in props.items():
        typ = v.get("type")
        typ = "|".join(typ) if isinstance(typ, list) else (typ or "any")
        bits = [typ] + (["required"] if k in req else [])
        enum = v.get("enum")
        if isinstance(enum, list) and len(enum) <= 8:
            bits.append("one of " + "|".join(map(str, enum)))
        out.append(f"{k} ({', '.join(bits)})")
    return ", ".join(out) or "none"


# ── the two declared tools ───────────────────────────────────────────────────

def _ids(args: Dict[str, Any]) -> List[str]:
    raw = args.get("packs", args.get("pack"))
    if isinstance(raw, str):
        raw = re.split(r"[,\s]+", raw)
    return [str(x).strip().lower() for x in (raw or []) if str(x).strip()]


async def _load(ctx: ToolContext, args: Dict[str, Any]) -> str:
    pk: Optional[TurnPacks] = getattr(ctx, "packs", None)
    if pk is None:
        return "load_tools: no tool packs in this conversation; use the declared tools."
    ids = list(dict.fromkeys(_ids(args)))
    new = [i for i in ids if i in pk.avail and pk.load(i, "model")]
    already = [i for i in ids if i in pk.avail and i not in new]
    unknown = [i for i in ids if i not in pk.avail]
    parts: List[str] = []
    if new:
        parts.append(text(new, pk.avail) if pk.mode == "dispatch" else native_text(new))
    if already:
        parts.append(f"Already loaded: {', '.join(already)}. Call its tools with "
                     + ("use_tool." if pk.mode == "dispatch" else "their names."))
    if unknown or not ids:
        parts.append((f"Unknown pack: {', '.join(unknown)}. " if unknown else "No pack named. ")
                     + index_block(pk.avail, pk.mode))
    return "\n".join(parts)


async def _use(ctx: ToolContext, args: Dict[str, Any]) -> str:
    # The orchestrator dispatches use_tool itself (`_exec_tool`); this runs only
    # where no pack is active (e.g. a replayed call with TOOL_PACKS=off).
    return "use_tool: no tool packs in this conversation; call the declared tools directly."


register(ServerTool(
    LOAD,
    "Load tool packs (ids from the «Tool packs» list of the system prompt) so their tools can be "
    "used in this conversation. Load the pack before saying a tool is missing.",
    {"type": "object", "properties": {
        "packs": {"type": "array", "items": {"type": "string"}, "description": "pack ids, e.g. [\"places\"]"}},
     "required": ["packs"]},
    _load, timeout_s=5, source="packs", max_chars=LOAD_MAX_CHARS))

register(ServerTool(
    USE,
    "Call a tool of a loaded tool pack: name = the tool, args = its arguments as its schema says.",
    {"type": "object", "properties": {
        "name": {"type": "string", "description": "a tool of a loaded pack"},
        "args": {"type": "object", "description": "the tool's arguments"}},
     "required": ["name"]},
    _use, timeout_s=5, source="packs"))
