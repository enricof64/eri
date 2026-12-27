# SPDX-License-Identifier: MPL-2.0
"""Fixtures of an eval case (SPEC §735): what a SERVER tool answers and what
the router's prefetch injects, decided by the case instead of the live Brain.

A case carries::

    "fixtures": {
      "memories": [{"memory": "...", "_user": "erin",
                    "provenance": {"kind": "document", "label": "from a document, unconfirmed"}}],
      "read_url": "page text",                              # the tool answers this
      "mail_read": {"error": "timeout"},                    # the tool fails
      "web_search": ["first answer", "second answer"],      # one per call, the last repeats
      "ask_brain": {"results": [{"layer": "memory", "text": "...", "user_id": "erin",
                                 "provenance": {"label": "..."}}]}
    }

`memories` use the fields eri-brain-api returns and `brain_tools.fmt_memories` /
`mem_tag` / `unverified` read: `memory`, `_user`, `metadata.valid_from`,
`provenance.{kind, label, confirmed_at, said_by}`. They feed the prefetch
(`fast_lane`) and, when the case gives no `ask_brain` fixture, `ask_brain`
too, so a case with memories never reads the person's real Brain.

A fixture only replaces a tool that the read-only policy lets run: a write is
still refused (and recorded) before anything else.

Pure functions; the state (call counters) lives in the turn's channel, which
the runner fills with `install`.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

MEMORIES = "memories"
#: tools whose result is external content: wrapped as data, like their handlers do
EXTERNAL = frozenset({"ask_brain", "read_url", "web_search", "public_web_search", "mail_read", "mail_search",
                      "leggi_documento", "cerca_wiki", "leggi_wiki"})


def validate(fx: Any, cid: str = "") -> None:
    where = f"case {cid}: " if cid else ""
    if not isinstance(fx, dict):
        raise ValueError(f"{where}`fixtures` is an object {{tool: result, memories: [...]}}")
    for k, v in fx.items():
        if k == MEMORIES:
            if not (isinstance(v, list) and all(isinstance(m, dict) and str(m.get("memory") or "").strip()
                                                for m in v)):
                raise ValueError(f"{where}`fixtures.memories` is a list of {{memory, ...}}")
            continue
        for item in (v if isinstance(v, list) else [v]):
            ok = isinstance(item, str) or (isinstance(item, dict) and (
                isinstance(item.get("error"), str) or isinstance(item.get("text"), str)
                or (k == "ask_brain" and isinstance(item.get("results"), list))))
            if not ok:
                raise ValueError(f"{where}`fixtures.{k}` is a text, {{error}}, {{text}} or a list of them")
        if isinstance(v, list) and not v:
            raise ValueError(f"{where}`fixtures.{k}` is an empty list")


def install(channel: Dict[str, Any], fx: Optional[Dict[str, Any]]) -> None:
    """Put a case's fixtures in the turn's channel. The containers are shared
    by every copy of the channel the orchestrator makes."""
    channel["eval_fixtures"] = fx or {}
    channel["eval_fixture_n"] = {}


def memories(channel: Optional[Dict[str, Any]], default_user: str = "") -> Optional[List[dict]]:
    """The memories the prefetch finds in an eval turn (None = search for real)."""
    fx = (channel or {}).get("eval_fixtures") or {}
    if MEMORIES not in fx:
        return None
    out = []
    for m in copy.deepcopy(fx[MEMORIES]):
        m.setdefault("_user", default_user)
        out.append(m)
    return out


def _ask_results(mems: List[dict]) -> List[dict]:
    res = []
    for m in mems:
        d = ((m.get("metadata") or {}).get("valid_from") or m.get("created_at") or "")[:10]
        res.append({"layer": "memory", "text": m.get("memory") or "", "user_id": m.get("_user") or "",
                    "date": d, "provenance": m.get("provenance") or {}})
    return res


def _render(name: str, item: Any, tool: Any, mems: Optional[List[dict]]) -> Tuple[str, bool, Optional[str]]:
    if isinstance(item, dict) and isinstance(item.get("error"), str):
        return f"{name}: errore ({item['error']}).", False, "fixture"
    from ..untrusted import wrap_untrusted
    if name == "ask_brain":
        from ..tools import brain_tools
        results = item.get("results") if isinstance(item, dict) and "results" in item else (
            _ask_results(mems or []) if item is None else None)
        if results is not None:
            if not results:
                return "No results in the Brain.", True, None
            return brain_tools._as_data(brain_tools._fmt_ask(results)), True, None
    text = item if isinstance(item, str) else str((item or {}).get("text") or "")
    if name in EXTERNAL and not getattr(tool, "untrusted", ""):
        text = wrap_untrusted(f"{name} (eval fixture)", text) or text
    return text, True, None


def tool_result(channel: Optional[Dict[str, Any]], name: str, tool: Any = None
                ) -> Optional[Tuple[str, bool, Optional[str]]]:
    """`(text, ok, err)` the fixture gives a call of `name`, else None (the
    real handler runs). A list answers one item per call, the last repeats."""
    ch = channel or {}
    fx = ch.get("eval_fixtures") or {}
    if name in fx and name != MEMORIES:
        spec = fx[name]
        n = ch.setdefault("eval_fixture_n", {})
        i = n.get(name, 0)
        n[name] = i + 1
        item = spec[min(i, len(spec) - 1)] if isinstance(spec, list) else spec
        return _render(name, item, tool, memories(ch))
    if name == "ask_brain" and MEMORIES in fx:
        return _render(name, None, tool, memories(ch))
    return None
