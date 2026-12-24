# SPDX-License-Identifier: MPL-2.0
"""HTML of a mail for the «Show original formatting» toggle (SPEC §941.6.3): an allow-list sanitiser on the stdlib.

It RE-SERIALISES: the output is built from the parser's tokens, tag by tag, from a closed list, never copied from
the input, so a construct the parser does not understand cannot survive. No new dependency (the spec recommends
`nh3`; the image has none, and a lockfile change for one function is not worth it: revisit if a corpus failure
shows up). It is the FIRST of two layers: the browser shows the result in `<iframe sandbox="" srcdoc>` under a CSP
that allows no network (`default-src 'none'; img-src data:; style-src 'unsafe-inline'`), the SECOND layer.

What never comes out: scripts, event handlers, forms and inputs, iframes/objects/embeds, svg/math, `<meta>`,
`<link>`, `<base>`, any `href` (a link in a sandboxed frame can still navigate the frame to a remote URL: real links
live in the cleaned-text view, with `rel="noopener noreferrer"`), `srcset`, `background`, CSS `url()` / `image-set()` / `src()` / `@import` /
`expression`, and every remote `src`. An image survives only as a `data:` URI built HERE from an inline `cid:` part
of the same message (a raster type, size-capped); anything else becomes a visible `[image not loaded]` marker, so a
tracking pixel does not load and a person sees that something was withheld.
"""
from __future__ import annotations

import base64
import html as _html
import re
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

from . import safe

CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; sandbox"
MAX_INPUT = 600_000
MAX_DEPTH = 60
MAX_INLINE_IMAGE = 400_000
RASTER = {"image/png", "image/jpeg", "image/gif", "image/webp"}

_ALLOWED = {"a", "abbr", "b", "big", "blockquote", "br", "caption", "center", "cite", "code", "col", "colgroup",
            "dd", "del", "div", "dl", "dt", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img",
            "ins", "li", "ol", "p", "pre", "q", "s", "small", "span", "strike", "strong", "sub", "sup", "table",
            "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul"}
_VOID = {"br", "hr", "img", "col"}
# elements whose CONTENT goes too (not just the tag)
_DROP_CONTENT = {"script", "style", "iframe", "frame", "frameset", "object", "embed", "applet", "svg", "math",
                 "noscript", "template", "head", "title", "textarea", "select", "option", "video", "audio", "canvas",
                 "xmp", "plaintext", "noembed", "noframes"}
_ATTR_OK = {"colspan", "rowspan", "width", "height", "align", "valign", "dir", "lang", "title", "alt", "border",
            "cellpadding", "cellspacing", "face", "size", "color", "bgcolor"}
_NUM = re.compile(r"^\d{1,4}%?$")
_COLOR = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20})$")
_BAD_CSS = re.compile(r"url\s*\(|image-set\s*\(|\bsrc\s*\(|cross-fade\s*\(|element\s*\(|paint\s*\(|attr\s*\(|"
                      r"@import|expression\s*\(|javascript:|vbscript:|behaviou?r\s*:|-moz-binding|\\|/\*|<|>|"
                      r"position\s*:\s*(fixed|absolute|sticky)|z-index\s*:|(^|[\s;-])margin[a-z-]*\s*:[^;]*-\d|"
                      r"(^|[\s;])(top|left|right|bottom)\s*:\s*-", re.I)
_CID = re.compile(r"^cid:(.{1,200})$", re.I)
_MARK = '<span class="eri-img-off">[image not loaded]</span>'


def _css(style: str) -> str:
    """A style attribute without anything that fetches or escapes: whole declarations are kept or dropped."""
    out = []
    for decl in style.split(";")[:40]:
        d = decl.strip()
        if d and ":" in d and not _BAD_CSS.search(d) and len(d) < 200:
            out.append(d)
    return "; ".join(out)


class _Clean(HTMLParser):
    def __init__(self, inline: Dict[str, Tuple[str, bytes]]):
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.stack: List[str] = []
        self.skip: Optional[str] = None            # the dropped-content element we are inside
        self.skip_depth = 0
        self.inline = {k.strip("<>").lower(): v for k, v in (inline or {}).items()}
        self.blocked_images = 0

    # tags
    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if self.skip:
            if tag == self.skip:
                self.skip_depth += 1
            return
        if tag in _DROP_CONTENT:
            self.skip, self.skip_depth = tag, 1
            return
        if tag not in _ALLOWED or len(self.stack) >= MAX_DEPTH:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "img":
            self.out.append(self._image(a))
            return
        parts = []
        for k, v in a.items():
            v = v.strip()
            if k in ("width", "height", "colspan", "rowspan", "border", "cellpadding", "cellspacing", "size"):
                if _NUM.match(v):
                    parts.append(f'{k}="{v}"')
            elif k in ("color", "bgcolor"):
                if _COLOR.match(v):
                    parts.append(f'{k}="{v}"')
            elif k == "dir":
                pass                                            # `dir="rtl"` reorders what a person reads: never from a sender
            elif k in ("align", "valign"):
                if re.fullmatch(r"[a-z]{3,10}", v.lower()):
                    parts.append(f'{k}="{v.lower()}"')
            elif k in ("lang", "title", "alt", "face") and k in _ATTR_OK:
                parts.append(f'{k}="{_html.escape(v[:200], quote=True)}"')
            elif k == "style":
                s = _css(v)
                if s:
                    parts.append(f'style="{_html.escape(s, quote=True)}"')
        # a link keeps its text, loses its target (see the module docstring)
        name = "span" if tag == "a" else tag
        self.out.append(f"<{name}{' ' + ' '.join(parts) if parts else ''}>")
        if tag not in _VOID:
            self.stack.append(name)

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.skip:
            if tag == self.skip:
                self.skip_depth -= 1
                if self.skip_depth <= 0:
                    self.skip = None
            return
        name = "span" if tag == "a" else tag
        if name in _ALLOWED or name == "span":
            if name in self.stack:
                while self.stack:
                    top = self.stack.pop()
                    self.out.append(f"</{top}>")
                    if top == name:
                        break

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(_html.escape(safe.neutralise(data), quote=False))

    # a comment, a doctype, a processing instruction, CDATA: dropped
    def handle_comment(self, data: str) -> None: ...
    def handle_decl(self, decl: str) -> None: ...
    def handle_pi(self, data: str) -> None: ...
    def unknown_decl(self, data: str) -> None: ...

    def _image(self, a: Dict[str, str]) -> str:
        m = _CID.match((a.get("src") or "").strip())
        if m:
            hit = self.inline.get(m.group(1).strip("<>").lower())
            if hit and hit[0].lower() in RASTER and 0 < len(hit[1]) <= MAX_INLINE_IMAGE:
                b64 = base64.b64encode(hit[1]).decode()
                alt = _html.escape((a.get("alt") or "")[:200], quote=True)
                dims = "".join(f' {k}="{a[k]}"' for k in ("width", "height") if _NUM.match(a.get(k, "")))
                return f'<img src="data:{hit[0].lower()};base64,{b64}" alt="{alt}"{dims}>'
        self.blocked_images += 1
        return _MARK

    def result(self) -> str:
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def sanitize(html: str, inline: Optional[Dict[str, Tuple[str, bytes]]] = None) -> Tuple[str, int]:
    """(safe HTML fragment, number of images withheld)."""
    p = _Clean(inline or {})
    try:
        p.feed((html or "")[:MAX_INPUT])
        p.close()
    except Exception:  # noqa: BLE001 - a parser failure on hostile input must never pass the input through
        return _html.escape((html or "")[:2000]), 0
    return p.result(), p.blocked_images


_BASE_CSS = ("body{font:14px/1.45 system-ui,sans-serif;margin:12px;color:#222;background:#fff;word-wrap:break-word}"
             "img{max-width:100%;height:auto}table{max-width:100%}.eri-img-off{color:#777;font-size:12px}"
             "blockquote{margin:0 0 0 .6em;padding-left:.8em;border-left:3px solid #ccc}")


def document(html: str, inline: Optional[Dict[str, Tuple[str, bytes]]] = None) -> Dict[str, object]:
    """The whole document for `<iframe sandbox="" srcdoc>`, its CSP also as a `<meta>` (a frame cannot forget it)."""
    body, blocked = sanitize(html, inline)
    doc = ('<!doctype html><html><head><meta charset="utf-8">'
           f'<meta http-equiv="Content-Security-Policy" content="{_html.escape(CSP, quote=True)}">'
           f"<style>{_BASE_CSS}</style></head><body>{body}</body></html>")
    return {"html": doc, "csp": CSP, "images_blocked": blocked}
