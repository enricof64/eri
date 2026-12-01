# SPDX-License-Identifier: AGPL-3.0-only
"""Front matter and Markdown facts for the wiki (SPEC §806.3, §806.5).

Two jobs, both pure (no I/O, no clock):

* a small YAML subset reader/writer for the front matter of a page. It reads
  scalars, inline lists `[a, b]`, block lists and quoted strings; anything it
  cannot model (nested maps, multi-line scalars) is kept as an opaque `Raw`
  block and written back verbatim, so a page edited in another tool never loses
  a field when ERI saves it;
* the facts the index needs from a body: wikilinks, embeds, headings, sections.

Formats only (CommonMark, YAML front matter, `[[wikilinks]]`): no code taken
from any other project (SPEC §806.9).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

RESERVED = ("id", "title", "aliases", "tags", "created", "updated", "type", "status", "graph", "project", "order")

_FENCE = re.compile(r"^(\s{0,3})(```+|~~~+)")
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_LINK = re.compile(r"(!?)\[\[([^\[\]\n|#]+?)(?:#([^\[\]\n|]*))?(?:\|([^\[\]\n]*))?\]\]")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INT = re.compile(r"^-?\d{1,15}$")
_FLOAT = re.compile(r"^-?\d{1,15}\.\d{1,15}$")
_BARE_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9 _./@+()-]*$")


@dataclass
class Raw:
    """A block of YAML lines this reader does not model; written back unchanged."""
    lines: List[str]


# ── front matter ──────────────────────────────────────────────────────────────

def split(text: str) -> Tuple[Optional[List[str]], str]:
    """(front-matter lines or None, body). The block must open on line 1 with `---`."""
    t = text.lstrip("\ufeff")
    lines = t.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None, t
    for i in range(1, len(lines)):
        if lines[i].rstrip() in ("---", "..."):
            return [ln.rstrip("\r") for ln in lines[1:i]], "\n".join(lines[i + 1:])
    return None, t


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return re.sub(r'\\(["\\nt])', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), v[1:-1])
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _scalar(v: str) -> Any:
    v = v.strip()
    if not v or v in ("~", "null"):
        return ""
    if v[0] in "\"'":
        return _unquote(v)
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if _INT.match(v):
        return int(v)
    if _FLOAT.match(v):
        return float(v)
    return re.sub(r"\s+#.*$", "", v)


def _split_inline(s: str) -> List[str]:
    out, cur, q = [], "", ""
    for ch in s:
        if q:
            cur += ch
            if ch == q:
                q = ""
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch == ",":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip() or out:
        out.append(cur)
    return [x for x in out if x.strip()]


def parse_front(lines: List[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        m = re.match(r"^([A-Za-z_][\w .-]*?)\s*:\s*(.*)$", ln)
        if not m or ln[:1] in " \t":
            i += 1
            continue
        key, rest = m.group(1).strip(), m.group(2).strip()
        j = i + 1
        block: List[str] = []
        while j < n and (lines[j][:1] in " \t" or lines[j].startswith("- ") or lines[j].strip() == ""):
            block.append(lines[j])
            j += 1
        while block and not block[-1].strip():
            block.pop()
        if rest and not rest.startswith(("|", ">", "&", "*")) and not block:
            if rest.startswith("[") and rest.endswith("]"):
                out[key] = [_scalar(x) for x in _split_inline(rest[1:-1])]
            elif rest.startswith("{"):
                out[key] = Raw([ln])
            else:
                out[key] = _scalar(rest)
        elif not rest and block and all(re.match(r"^\s*-\s+\S", b) for b in block if b.strip()):
            out[key] = [_scalar(re.sub(r"^\s*-\s+", "", b)) for b in block if b.strip()]
        elif not rest and not block:
            out[key] = ""
        else:
            out[key] = Raw([ln] + block)
        i = j
    return out


def _dump_scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if s == "":
        return '""'
    if _DATE.match(s):
        return s
    low = s.lower()
    if (_BARE_OK.match(s) and low not in ("true", "false", "yes", "no", "on", "off", "null", "~")
            and not _INT.match(s) and not _FLOAT.match(s) and ": " not in s and " #" not in s
            and not s.endswith(":")):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def dump_front(d: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for k, v in d.items():
        if isinstance(v, Raw):
            out.extend(v.lines)
        elif isinstance(v, list):
            out.append(f"{k}: [" + ", ".join(_dump_scalar(x) for x in v) + "]")
        else:
            out.append(f"{k}: {_dump_scalar(v)}")
    return out


def parse(text: str) -> Tuple[Dict[str, Any], str]:
    """(front matter dict, body). No front matter → ({}, whole text)."""
    lines, body = split(text)
    if lines is None:
        return {}, body
    return parse_front(lines), body


def render(front: Dict[str, Any], body: str) -> str:
    """The file text: `---`, the front matter in a stable key order, `---`, the body."""
    ordered: Dict[str, Any] = {}
    for k in RESERVED:
        if k in front:
            ordered[k] = front[k]
    for k, v in front.items():
        if k not in ordered:
            ordered[k] = v
    b = body.lstrip("\n")
    return "---\n" + "\n".join(dump_front(ordered)) + "\n---\n" + b


# ── Markdown facts ────────────────────────────────────────────────────────────

def _code_free(body: str) -> List[Tuple[int, str]]:
    """(line number, line) of every line outside a fenced code block, inline code blanked."""
    out: List[Tuple[int, str]] = []
    fence = ""
    for no, ln in enumerate(body.split("\n")):
        m = _FENCE.match(ln)
        if m:
            tok = m.group(2)
            if not fence:
                fence = tok[0]
            elif tok[0] == fence:
                fence = ""
            continue
        if fence:
            continue
        out.append((no, _INLINE_CODE.sub(lambda mm: " " * len(mm.group(0)), ln)))
    return out


def extract_links(body: str) -> List[Dict[str, str]]:
    """Every `[[target#anchor|label]]` / `![[...]]` outside code, in order of appearance."""
    out: List[Dict[str, str]] = []
    for _no, ln in _code_free(body):
        for m in _LINK.finditer(ln):
            target = m.group(2).strip()
            if not target:
                continue
            out.append({"kind": "embed" if m.group(1) else "link", "target": target,
                        "anchor": (m.group(3) or "").strip(), "label": (m.group(4) or "").strip()})
    return out


def headings(body: str) -> List[Dict[str, Any]]:
    out = []
    for no, ln in _code_free(body):
        m = _HEADING.match(ln)
        if m:
            out.append({"level": len(m.group(1)), "text": m.group(2).strip(), "line": no})
    return out


def norm(s: str) -> str:
    """Comparison key for titles, aliases and anchors: case-folded, single spaces."""
    return re.sub(r"\s+", " ", str(s or "").strip()).casefold()


def section(body: str, heading: str) -> Optional[str]:
    """The text under `heading` up to the next heading of the same or a higher level (None: no such heading)."""
    want = norm(heading)
    lines = body.split("\n")
    hs = headings(body)
    for i, h in enumerate(hs):
        if norm(h["text"]) == want:
            end = len(lines)
            for h2 in hs[i + 1:]:
                if h2["level"] <= h["level"]:
                    end = h2["line"]
                    break
            return "\n".join(lines[h["line"] + 1:end]).strip("\n")
    return None


def title_of(front: Dict[str, Any], body: str, fallback: str) -> str:
    t = front.get("title")
    if isinstance(t, str) and t.strip():
        return t.strip()[:200]
    for h in headings(body):
        if h["level"] == 1:
            return h["text"][:200]
    return (fallback or "Untitled")[:200]


def slugify(s: str, fallback: str = "page") -> str:
    """Lower-case ASCII file stem: letters, digits and `-`."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:60].strip("-")
    return t or fallback
