# SPDX-License-Identifier: AGPL-3.0-only
"""`mostra_ui` (issue #354): ERI answers with a small read-only visual card
(KPI, table, chart, list) written in openui-lang, shown by the artifact
viewer. Behind `OPENUI_ENABLED` (default off).

Lazy by design: the base prompt only carries this tool's short description.
The component spec (~1k tokens, `prompt_blocks/openui-v1.md`) is read when the
model calls `mostra_ui()` with no arguments — an on-demand prompt block, the
same bytes every time (prompt cache), kept whole in the session history.

The program is VALIDATED here before it is stored: only the whitelisted
components, positional arity, defined and used names, no actions (`@…`), no
bindings (`$…`), size limits. An invalid program goes back to the model as an
error it can fix in the same turn, never to the user as a blank card (the
renderer drops what it does not understand in silence).

What a card can send back is extracted HERE, at store time, into the
artifact: follow-ups (`FollowUpBlock` -> `followups`, sent as the person's
next message) and actions (`Button(label, @ToAssistant(label, {tool, args,
campi?}))` -> `actions`, validated and frozen by card_actions.check, executed
only after an approval). The clients send a tap only if it matches one of
those (web: postMessage from the sandboxed frame, Android: a refused
navigation, WhatsApp: «Rispondi 1…»). No bindings (`$`), no other `@` steps.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from . import prompt_blocks
from .tools import ServerTool, ToolContext, register, report

NAME = "mostra_ui"
BLOCK = "openui-v1"
TYPE = "ui"                         # artifact type (artifacts/spec.UI_TYPES)
MAX_CHARS = 16000
MAX_STATEMENTS = 160
MAX_DEPTH = 12
TESTO_CHARS = 1200
MAX_FOLLOWUPS = 4
FOLLOWUP_CHARS = 120

# component -> (min positional args, max positional args)
COMPONENTS: Dict[str, Tuple[int, int]] = {
    "Card": (1, 1), "CardHeader": (0, 2), "TextContent": (1, 2), "Callout": (3, 3),
    "Separator": (0, 0), "OverviewCardBlock": (1, 2), "OverviewCardItem": (2, 3),
    "Text": (1, 4), "MetricIndicatorInline": (1, 3), "Table": (1, 1), "Col": (2, 3),
    "BarChart": (2, 5), "LineChart": (2, 5), "Series": (2, 2), "PieChart": (2, 3),
    "ListBlock": (1, 2), "ListItem": (1, 2), "EntityList": (1, 1), "TagBlock": (1, 1),
    "FollowUpBlock": (1, 1), "FollowUpItem": (1, 1),
    # actions and small forms (card_actions.py): every Button has an action
    "Buttons": (1, 2), "Button": (2, 3), "Form": (3, 3), "FormControl": (2, 3), "Input": (1, 2),
}

DESCRIPTION = (
    "Show the answer as a visual card in the chat (KPI cards, table, bar/line/pie chart, list, "
    "key-value rows, follow-up suggestions, buttons for a task) when data is clearer seen than read. First call it with NO arguments: it "
    "returns the component spec (once per conversation). Then call it with `openui` (a program "
    "in that spec), `testo` (the same answer in 1-3 plain sentences) and `titolo`. Not for short "
    "answers.")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "openui": {"type": "string", "description": "openui-lang program (read the spec first)"},
        "testo": {"type": "string", "description": "the answer as 1-3 plain sentences"},
        "titolo": {"type": "string"},
    },
    "required": [],
}


def enabled() -> bool:
    return (os.getenv("OPENUI_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def offer(names: List[str], client: str) -> List[str]:
    """`mostra_ui` LAST for chat clients when the feature is on, removed
    otherwise (voice, secretary: they cannot draw it). WhatsApp gets it only
    when the card can be sent as an image (openui_png). Off = the tool list
    is exactly what it was, byte for byte."""
    from . import openui_png
    from .artifacts.tool import enabled_for
    names = [n for n in names if n != NAME]
    if enabled() and (enabled_for(client) or ((client or "").lower() == "whatsapp"
                                              and openui_png.enabled())):
        names.append(NAME)
    return names


# ── openui-lang subset parser ───────────────────────────────────────────────

class Invalid(ValueError):
    """A message for the MODEL (it can fix the program)."""


_TOKEN = re.compile(r"""
    (?P<ws>[ \t\r]+)
  | (?P<nl>\n)
  | (?P<str>"(?:[^"\\\n]|\\.)*")
  | (?P<num>-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<act>@[A-Za-z]+)
  | (?P<punct>[=()\[\]{},:])
  | (?P<bad>.)
""", re.X)


def _tokens(src: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for m in _TOKEN.finditer(src):
        kind = m.lastgroup
        val = m.group()
        if kind == "ws":
            continue
        if kind == "act" and val != "@ToAssistant":
            raise Invalid(f"{val} is not allowed: the only action is @ToAssistant(label, {{tool, args}})")
        if kind == "bad":
            if val in "@$":
                raise Invalid(f"'{val}' is not allowed: no bindings, the only action is @ToAssistant")
            raise Invalid(f"unexpected character {val!r}")
        out.append((kind, val))
    out.append(("end", ""))
    return out


class _Parser:
    def __init__(self, src: str, may_call: Any = None):
        self.t = _tokens(src)
        self.i = 0
        self.defs: Dict[str, Any] = {}
        self.refs: set = set()
        self.calls: List[str] = []
        self.followups: List[str] = []
        self.actions: List[Dict[str, Any]] = []
        self.placed = 0                      # actions used as a Button's action
        self.inputs: List[str] = []
        self.may_call = may_call

    def peek(self) -> Tuple[str, str]:
        return self.t[self.i]

    def take(self, kind: str, val: Optional[str] = None) -> str:
        k, v = self.t[self.i]
        if k != kind or (val is not None and v != val):
            want = val or kind
            raise Invalid(f"expected {want!r} but found {v or 'end of program'!r}")
        self.i += 1
        return v

    def skip_nl(self, depth: int) -> None:
        # newlines are statement separators at top level, whitespace inside brackets
        while depth and self.peek()[0] == "nl":
            self.i += 1

    def program(self) -> None:
        while True:
            while self.peek()[0] == "nl":
                self.i += 1
            if self.peek()[0] == "end":
                break
            name = self.take("name")
            self.take("punct", "=")
            if name in self.defs:
                raise Invalid(f"'{name}' is defined twice")
            if len(self.defs) >= MAX_STATEMENTS:
                raise Invalid(f"too many statements (max {MAX_STATEMENTS})")
            self.defs[name] = self.expr(0)
            if self.peek()[0] not in ("nl", "end"):
                raise Invalid(f"one statement per line: unexpected {self.peek()[1]!r} after '{name}'")

    def expr(self, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise Invalid("nesting too deep: define parts on their own lines")
        self.skip_nl(depth)
        k, v = self.peek()
        if k == "str":
            self.i += 1
            return ("str", v)
        if k == "num":
            self.i += 1
            return ("num", v)
        if k == "name":
            self.i += 1
            if v in ("true", "false", "null"):
                return ("lit", v)
            if self.peek() == ("punct", "("):
                return self.call(v, depth)
            if v[:1].isupper() and v in COMPONENTS:
                raise Invalid(f"{v} must be called: {v}(...)")
            self.refs.add(v)
            return ("ref", v)
        if k == "act":
            return self.action(depth)
        if (k, v) == ("punct", "["):
            self.i += 1
            items = self.seq("]", depth + 1)
            return ("arr", items)
        if (k, v) == ("punct", "{"):
            self.i += 1
            obj = []
            while True:
                self.skip_nl(depth + 1)
                if self.peek() == ("punct", "}"):
                    self.i += 1
                    break
                kk, kv = self.peek()
                if kk not in ("name", "str"):
                    raise Invalid(f"object key expected, found {kv!r}")
                self.i += 1
                self.take("punct", ":")
                obj.append((kv, self.expr(depth + 1)))
                self.skip_nl(depth + 1)
                if self.peek() == ("punct", ","):
                    self.i += 1
            return ("obj", obj)
        raise Invalid(f"unexpected {v or 'end of program'!r}")

    def seq(self, close: str, depth: int) -> List[Any]:
        items: List[Any] = []
        while True:
            self.skip_nl(depth)
            if self.peek() == ("punct", close):
                self.i += 1
                return items
            items.append(self.expr(depth))
            self.skip_nl(depth)
            if self.peek() == ("punct", ","):
                self.i += 1
            elif self.peek() != ("punct", close):
                raise Invalid(f"expected ',' or '{close}', found {self.peek()[1] or 'end'!r}")

    def action(self, depth: int) -> Any:
        from . import card_actions
        self.i += 1
        self.take("punct", "(")
        args = self.seq(")", depth + 1)
        if len(args) != 2 or args[0][0] != "str" or args[1][0] != "obj":
            raise Invalid('an action is @ToAssistant("label", {tool: "...", args: {...}})')
        if len(self.actions) >= card_actions.MAX_ACTIONS:
            raise Invalid(f"at most {card_actions.MAX_ACTIONS} actions in a card")
        try:
            act = card_actions.check(_string(args[0][1]), _literal(args[1]), self.may_call)
        except card_actions.ActionInvalid as e:
            raise Invalid(f"action not allowed: {e}")
        act = {"id": f"a{len(self.actions) + 1}", **act}
        self.actions.append(act)
        return ("act", act["id"])

    def call(self, comp: str, depth: int) -> Any:
        if comp not in COMPONENTS:
            raise Invalid(f"unknown component '{comp}': use only {', '.join(COMPONENTS)}")
        self.take("punct", "(")
        # `key: value` arguments are a classic mistake: positional only
        j = self.i
        while self.t[j][0] == "nl":
            j += 1
        if self.t[j][0] == "name" and self.t[j + 1] == ("punct", ":"):
            raise Invalid(f"{comp}: arguments are positional, not 'name: value'")
        args = self.seq(")", depth + 1)
        lo, hi = COMPONENTS[comp]
        if not lo <= len(args) <= hi:
            raise Invalid(f"{comp} takes {lo}-{hi} arguments, got {len(args)}")
        self.calls.append(comp)
        if comp == "FollowUpItem":
            self.followups.append(_followup_text(args[0]))
        for n, a in enumerate(args):
            if a[0] == "act":
                if comp != "Button" or n != 1:
                    raise Invalid("@ToAssistant goes only as the 2nd argument of a Button")
                self.placed += 1
        if comp == "Button" and args[1][0] != "act":
            raise Invalid('every Button needs its action: Button("label", @ToAssistant("label", {tool, args}))')
        if comp == "Input":
            if args[0][0] != "str":
                raise Invalid('Input takes its field name as a string: Input("due_date", "AAAA-MM-GG")')
            self.inputs.append(_string(args[0][1]))
        return ("call", comp, args)


def _string(tok: str) -> str:
    try:
        v = json.loads(tok)
    except ValueError:
        v = tok[1:-1]
    return str(v)


def _literal(node: Any) -> Any:
    """A literal value of the program (the context of an action), or Invalid."""
    kind = node[0]
    if kind == "str":
        return _string(node[1])
    if kind == "num":
        return json.loads(node[1])
    if kind == "lit":
        return {"true": True, "false": False, "null": None}[node[1]]
    if kind == "arr":
        return [_literal(x) for x in node[1]]
    if kind == "obj":
        return {k.strip('"'): _literal(v) for k, v in node[1]}
    raise Invalid("write the action's {tool, args} inline, with literal values only")


def _followup_text(arg: Any) -> str:
    if arg[0] != "str":
        raise Invalid('FollowUpItem takes the text itself: FollowUpItem("...")')
    text = " ".join(_string(arg[1]).split())
    if not text or len(text) > FOLLOWUP_CHARS:
        raise Invalid(f"a follow-up is 1-{FOLLOWUP_CHARS} characters: the words the user would send")
    return text


def validate(src: Any) -> str:
    """The program, stripped, or raises Invalid."""
    return parse(src)[0]


def parse(src: Any, may_call: Any = None) -> Tuple[str, Dict[str, Any]]:
    """(program, extras) or raises Invalid. `extras`: what the card may send
    back, frozen with it (`followups`: the suggestion texts; `actions`: the
    validated tool calls). `may_call(tool)`: the turn could call that tool."""
    if not isinstance(src, str) or not src.strip():
        raise Invalid("openui is empty: read the spec (call mostra_ui with no arguments) and write a program")
    src = src.strip()
    m = re.match(r"^```[\w-]*[ \t]*\n(.*)\n```$", src, re.S)
    if m:
        src = m.group(1).strip()
    if len(src) > MAX_CHARS:
        raise Invalid(f"program too large ({len(src)} characters, max {MAX_CHARS}): make it smaller")
    p = _Parser(src, may_call)
    p.program()
    root = p.defs.get("root")
    if root is None:
        raise Invalid("the program must define root = Card([...])")
    if not (root[0] == "call" and root[1] == "Card"):
        raise Invalid("root must be a Card(...) call")
    missing = sorted(p.refs - set(p.defs))
    if missing:
        raise Invalid(f"undefined name(s): {', '.join(missing)}")
    unused = sorted(set(p.defs) - p.refs - {"root"})
    if unused:
        raise Invalid(f"defined but never used (would not render): {', '.join(unused)}")
    if len(p.followups) > MAX_FOLLOWUPS:
        raise Invalid(f"at most {MAX_FOLLOWUPS} follow-ups")
    if p.placed != len(p.actions):
        raise Invalid("@ToAssistant goes only as the 2nd argument of a Button")
    missing = sorted({c for a in p.actions for c in a["campi"]} - set(p.inputs))
    if missing:
        raise Invalid(f"campi without an Input of that name: {', '.join(missing)}")
    extras: Dict[str, Any] = {}
    if p.followups:
        extras["followups"] = list(dict.fromkeys(p.followups))
    if p.actions:
        extras["actions"] = p.actions
    return src, extras


def as_text(content: str) -> str:
    """The fallback text of a stored `ui` artifact ('' when unreadable)."""
    try:
        return str(json.loads(content).get("testo") or "")
    except (ValueError, AttributeError):
        return ""


def followups(content: str) -> List[str]:
    """The follow-ups frozen in a stored `ui` artifact ([] when none)."""
    try:
        f = json.loads(content).get("followups") or []
    except (ValueError, AttributeError):
        return []
    return [str(x) for x in f if isinstance(x, str)][:MAX_FOLLOWUPS] if isinstance(f, list) else []


# ── the tool ────────────────────────────────────────────────────────────────

async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    src = args.get("openui")
    if not (isinstance(src, str) and src.strip()):
        report(source="prompt_blocks", results=1)
        return prompt_blocks.text(BLOCK)
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")
    if not cid or not owner:
        report(source="openui", err="no_conversation")
        return "UI not available here: answer in plain text."
    try:
        program, extras = parse(src, ctx.may_call or (lambda _n: False))
    except Invalid as e:
        report(source="openui", err="invalid")
        return f"UI NOT shown: {e}. Fix the program and call mostra_ui again."
    testo = " ".join(str(args.get("testo") or "").split())[:TESTO_CHARS]
    if not testo:
        report(source="openui", err="no_text")
        return "UI NOT shown: `testo` is required (the same answer in 1-3 plain sentences). Call again."
    from .artifacts import spec
    from .artifacts.tool import _store_new
    title = spec.clean_title(args.get("titolo")) or "Risposta"
    # the turn's custom agent, re-checked at every tap (card_actions.agent_ok)
    agent = {"agent_id": ctx.agent_id} if getattr(ctx, "agent_id", "") else {}
    content = json.dumps({"openui": program, "testo": testo, **extras, **agent}, ensure_ascii=False)
    out = await _store_new(ctx, cid, owner, TYPE, title, content, None)
    if not out.startswith("Artifact"):
        return out
    if (conv.get("channel") or (ctx.channel or {}).get("channel")) == "whatsapp":
        return out.replace("in the side panel", "as an image in WhatsApp")
    return out.replace("in the side panel", "as a card")


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="openui", timeout_s=10,
                           max_chars=len(prompt_blocks.text(BLOCK)) + 200, ability="visual cards (charts, tables, KPIs)", idempotency="natural"))
