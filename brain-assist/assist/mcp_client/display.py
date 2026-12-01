# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §312 for external tools: lift a `display` object out of an MCP/OpenAPI tool result.

A server (any OpenAPI/MCP tool) may put a top-level `display` object in its JSON result. When it
validates as a `progress_list` it is attached to the tool step exactly like a native tool's
(`tools.report(display=...)`), so the person sees the live list and the history keeps it. The
model does NOT get the list twice: it already has the per-item fields of the result, so the
`display` it sees is replaced by a stub. An invalid `display` is ignored: the call never fails
and the raw object is never shown to the person.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, Optional, Tuple

from .. import approval_batch

MAX_PARSE_BYTES = 256 * 1024          # a bigger result is not parsed (and is not lifted)
MAX_ITEMS = 100                       # lifted lists are tighter than the native 200
_TAG = re.compile(r"<[^>]*>")
_BAD = re.compile("[" + "".join(chr(c) for c in (*range(0, 9), *range(11, 32), 127, *range(128, 160), *range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2066, 0x206A), 0xFEFF)) + "]")


def _text(v: Any, n: int) -> str:
    s = unicodedata.normalize("NFC", str(v))
    s = _BAD.sub("", _TAG.sub("", s))
    return " ".join(s.split())[:n]


def clean(d: Any) -> Optional[Dict[str, Any]]:
    """Strict form of a lifted display, or None. Reuses the native validator, then removes
    markup/control characters and tightens the caps; zero usable items is invalid."""
    if not isinstance(d, dict) or d.get("type") != "progress_list" or not isinstance(d.get("items"), list):
        return None
    d = {**d, "items": d["items"][:MAX_ITEMS]}
    pl = approval_batch.clean_progress(d)
    if not pl:
        return None
    items = []
    for it in pl["items"]:
        label = _text(it.get("label", ""), 120)
        if not label:
            continue
        o = {**it, "label": label}
        for k, n in (("sublabel", 120), ("detail", 300)):
            if k in o:
                o[k] = _text(o[k], n)
                if not o[k]:
                    del o[k]
        items.append(o)
    if not items:
        return None
    pl["items"] = items
    pl["title"] = _text(pl.get("title", ""), 120)
    if "summary" in pl:
        pl["summary"] = _text(pl["summary"], 300)
    return pl


def _find(res: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """(JSON object of the result, the content part holding it or None for structuredContent)."""
    sc = res.get("structuredContent")
    if isinstance(sc, dict):
        return sc, None
    return _text_obj(res)


def _text_obj(res: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    parts = [c for c in res.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
    if len(parts) != 1:
        return None, None
    raw = parts[0].get("text")
    if not isinstance(raw, str) or len(raw) > MAX_PARSE_BYTES or raw.lstrip()[:1] != "{":
        return None, None
    try:
        obj = json.loads(raw)
    except ValueError:
        return None, None
    return (obj, parts[0]) if isinstance(obj, dict) else (None, None)


def lift(res: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """(result for the model, display for the person). The model's copy has the valid `display`
    replaced by a stub; anything else (no JSON, no display, invalid display) is returned as is."""
    try:
        obj, part = _find(res)
        if obj is None or "display" not in obj:
            return res, None
        pl = clean(obj["display"])
        if pl is None:
            return res, None
        stub: Dict[str, Any] = {"type": "progress_list", "shown_to_person": True}
        if pl.get("summary"):
            stub["summary"] = pl["summary"][:120]
        slim = {"display": stub, **{k: v for k, v in obj.items() if k != "display"}}   # stub first: survives a cut
        new = dict(res)
        if part is None:                      # structuredContent; MCP servers usually repeat it as text too
            new["structuredContent"] = slim
            tobj, tpart = _text_obj(res)
            if tobj is not None and isinstance(tobj.get("display"), dict):
                part, slim = tpart, {"display": stub, **{k: v for k, v in tobj.items() if k != "display"}}
        if part is not None:
            text = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
            new["content"] = [{**c, "text": text} if c is part else c for c in res["content"]]
        return new, pl
    except Exception:  # noqa: BLE001 - a display never fails a tool call
        return res, None


def stub_text(text: str) -> str:
    """The same stub for an already formatted result text (the note an approved write leaves in the
    history, which the model reads later). Unparsable or without a valid display: unchanged."""
    try:
        res, pl = lift({"content": [{"type": "text", "text": text}]})
        return res["content"][0]["text"] if pl is not None else text
    except Exception:  # noqa: BLE001
        return text
