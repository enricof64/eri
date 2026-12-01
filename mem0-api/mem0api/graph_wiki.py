# SPDX-License-Identifier: AGPL-3.0-only
"""Native wiki pages as the graph's document source (switch `GRAPH_WIKI_SOURCE=on`, SPEC §806/§808).

Replaces `graph._siyuan_docs_for_graph`: a page becomes a `Document` node keyed by its page id. Reference material
never gets this far: `graph_exclusions.decide` is asked with the page's own `graph_attrs` (its `graph: false`, its
wiki being `kind: reference` or `graph: exclude`), so an excluded page is not a node, its text is not extracted and
it has no edges. The owner label comes from the space (`personal:<u>` -> u, `shared:<s>` -> s); work spaces are not
in the household graph. Pure over a service + actor so the tests need no network.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from . import graph_exclusions as _gx
from . import knowledge_wiki as _kw

BODY_CAP = 8000


def source_on(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get("GRAPH_WIKI_SOURCE", "off") or "off").strip().lower() in ("on", "1", "true", "yes")


def space_owner(space: str) -> str:
    if space.startswith("personal:") or space.startswith("shared:"):
        return space.split(":", 1)[1].strip().lower()
    return ""


def link_for(page_id: str) -> str:
    return f"#wp/{page_id}"


def docs_for_graph(svc, act, readable: List[str], limit: int = 300,
                   excluded_out: Optional[list] = None) -> List[Dict[str, Any]]:
    """`act` is the primary user's actor (what `knowledge_wiki.ctx()` returns); visibility is then cut to
    `readable` owners, so another person's pages never reach the graph. [{doc_id, title, box, hpath, text, owner, wiki_link}] of the pages `user` may read, newest first.
    Excluded pages are only recorded (no text) in `excluded_out`."""
    pages = svc.list_pages(act)
    ok = {r.strip().lower() for r in readable}
    by_wiki = _kw._by_wiki(pages)
    try:
        sources = _gx.excluded_sources()
    except Exception:                                           # noqa: BLE001
        sources = set()
    cand = []
    for (space, slug), rows in by_wiki.items():
        owner = space_owner(space)
        if not owner or owner not in ok:
            continue
        by_path = {p["path"]: p for p in rows}
        for p in rows:
            hpath = "/" + "/".join(c["title"] for c in _kw._chain(p, by_path))
            meta = {"doc_id": p["id"], "box": f"{space}/{slug}", "hpath": hpath}
            why = _gx.decide(meta, p.get("graph_attrs") or {}, set(), {}, sources, source="wiki")
            if why:
                if excluded_out is not None:
                    excluded_out.append({**meta, "title": p["title"], "reason": why})
                continue
            cand.append((p.get("updated") or 0, p, meta, owner))
    out: List[Dict[str, Any]] = []
    for _u, p, meta, owner in sorted(cand, key=lambda t: -int(t[0] or 0))[:limit]:
        full = svc.get_page(act, p["id"])
        text = (p["title"] + ". " + (full.get("body") or "")[:BODY_CAP]).strip()
        out.append({"doc_id": p["id"], "title": p["title"], "box": meta["box"], "hpath": meta["hpath"],
                    "text": text, "owner": owner, "wiki_link": link_for(p["id"])})
    return out


def doc_owners(svc, act, doc_ids: List[str], readable: List[str]) -> Dict[str, str]:
    """{page id: owner} for the wiki pages among `doc_ids` that `readable` may see (ask layer filter)."""
    want = {d for d in doc_ids if d}
    if not want:
        return {}
    ok = {r.strip().lower() for r in readable}
    out = {}
    for p in svc.list_pages(act):
        if p["id"] in want and space_owner(p["space"]) in ok:
            out[p["id"]] = space_owner(p["space"])
    return out
