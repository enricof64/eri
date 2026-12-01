# SPDX-License-Identifier: AGPL-3.0-only
"""A small iCalendar (RFC 5545) codec that keeps what it does not understand.

Why not a library: brain-assist has none, and the job here is narrow — read a
VTODO, change a handful of properties, write it back WITHOUT losing anything
another client put there (Apple Reminders' X-APPLE-*, Tasks.org's X-*,
geo, attachments, VTIMEZONEs). So a component is a list of raw properties
(name, parameters, value as on the wire) plus sub-components, and only the
properties we touch are re-encoded. Parsing never throws on unknown content.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Prop:
    name: str                                   # upper case
    params: List[Tuple[str, str]] = field(default_factory=list)   # (NAME, raw value)
    value: str = ""                             # raw (escaped) value

    def param(self, key: str) -> Optional[str]:
        k = key.upper()
        for n, v in self.params:
            if n == k:
                return v.strip('"')
        return None

    def encode(self) -> str:
        ps = "".join(f";{n}={v}" for n, v in self.params)
        return f"{self.name}{ps}:{self.value}"


@dataclass
class Component:
    name: str
    props: List[Prop] = field(default_factory=list)
    subs: List["Component"] = field(default_factory=list)

    # ── access ──────────────────────────────────────────────────────────────
    def get(self, name: str) -> Optional[Prop]:
        n = name.upper()
        return next((p for p in self.props if p.name == n), None)

    def get_all(self, name: str) -> List[Prop]:
        n = name.upper()
        return [p for p in self.props if p.name == n]

    def text(self, name: str) -> str:
        p = self.get(name)
        return unescape(p.value) if p else ""

    def remove(self, name: str) -> None:
        n = name.upper()
        self.props = [p for p in self.props if p.name != n]

    def set(self, name: str, value: str, params: Optional[List[Tuple[str, str]]] = None) -> None:
        """Replace every `name` with one property (in place of the first, so the
        order of the others does not move)."""
        n = name.upper()
        new = Prop(n, list(params or []), value)
        for i, p in enumerate(self.props):
            if p.name == n:
                self.props[i] = new
                self.props = [q for j, q in enumerate(self.props) if j == i or q.name != n]
                return
        self.props.append(new)

    def set_text(self, name: str, value: str) -> None:
        self.set(name, escape(value))

    def sub(self, name: str) -> Optional["Component"]:
        n = name.upper()
        return next((c for c in self.subs if c.name == n), None)

    def subs_named(self, name: str) -> List["Component"]:
        n = name.upper()
        return [c for c in self.subs if c.name == n]


# ── text values ─────────────────────────────────────────────────────────────

def escape(s: str) -> str:
    return (s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def unescape(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            out.append("\n" if n in "nN" else n)
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def split_list(raw: str) -> List[str]:
    """A comma-separated TEXT list (CATEGORIES), honouring `\\,`."""
    items, cur, i = [], [], 0
    while i < len(raw):
        c = raw[i]
        if c == "\\" and i + 1 < len(raw):
            cur.append(raw[i:i + 2])
            i += 2
            continue
        if c == ",":
            items.append(unescape("".join(cur)))
            cur = []
        else:
            cur.append(c)
        i += 1
    items.append(unescape("".join(cur)))
    return [x.strip() for x in items if x.strip()]


# ── wire format ─────────────────────────────────────────────────────────────

def _unfold(text: str) -> List[str]:
    lines: List[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw.strip():
            lines.append(raw)
    return lines


def _split_line(line: str) -> Prop:
    """NAME;P1=a;P2="b:c":value — colons and semicolons inside quotes are data."""
    in_q, i, cut = False, 0, -1
    while i < len(line):
        c = line[i]
        if c == '"':
            in_q = not in_q
        elif c == ":" and not in_q:
            cut = i
            break
        i += 1
    head, value = (line, "") if cut < 0 else (line[:cut], line[cut + 1:])
    parts, cur, in_q = [], [], False
    for c in head:
        if c == '"':
            in_q = not in_q
        if c == ";" and not in_q:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    parts.append("".join(cur))
    params = []
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params.append((k.strip().upper(), v))
    return Prop(parts[0].strip().upper(), params, value)


def parse(text: str) -> Component:
    """The outermost component (normally VCALENDAR). Tolerant: stray END lines
    and missing ENDs are absorbed instead of raising."""
    root = Component("ROOT")
    stack = [root]
    for line in _unfold(text or ""):
        p = _split_line(line)
        if p.name == "BEGIN":
            c = Component(p.value.strip().upper())
            stack[-1].subs.append(c)
            stack.append(c)
        elif p.name == "END":
            if len(stack) > 1:
                stack.pop()
        else:
            stack[-1].props.append(p)
    return root.subs[0] if root.subs else Component("VCALENDAR")


def _fold(line: str) -> str:
    """Lines longer than 75 octets are folded (RFC 5545 §3.1), never inside a
    UTF-8 character."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    out, chunk, size, limit = [], [], 0, 75
    for ch in line:
        b = len(ch.encode("utf-8"))
        if size + b > limit:
            out.append("".join(chunk))
            chunk, size, limit = [], 0, 74          # continuation lines start with a space
        chunk.append(ch)
        size += b
    out.append("".join(chunk))
    return "\r\n ".join(out)


def serialize(c: Component) -> str:
    lines = [f"BEGIN:{c.name}"]
    lines += [_fold(p.encode()) for p in c.props]
    body = "\r\n".join(lines)
    for s in c.subs:
        body += "\r\n" + serialize(s).rstrip("\r\n")
    return body + f"\r\nEND:{c.name}\r\n"
