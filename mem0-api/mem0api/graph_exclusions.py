# SPDX-License-Identifier: AGPL-3.0-only
"""Reference material kept out of the knowledge graph (SPEC 808 G1).

A manual, a handbook, a standing reference is something to *search*, not something to draw: its text
used to be fed to entity extraction and every page became a `Document` node, so a 500-page vehicle manual put
hundreds of part names in the graph. Four rules decide, first match wins, all read at snapshot time:

1. page flag      the page carries `graph: false` or `reference: true` (SiYuan block attributes
                  `custom-graph` / `custom-reference`; a native wiki page reads its front matter and passes
                  the same two keys). `graph: true` forces the page IN, whatever the other rules say: it is the
                  «one click» that flips a wrong guess.
2. collection     a row in `graph_exclusions` (scope, source, ref, reason, set_by) names the notebook or the page;
                  the existing SiYuan data has no front matter, so this is how it is excluded untouched.
3. importer       an import that is a manual: `custom-import-kind: manual`, a PDF of more than
                  GRAPH_REFERENCE_PDF_PAGES pages, or more than GRAPH_REFERENCE_PAGES pages under one
                  top-level folder of one notebook. A fresh import therefore needs no manual step.
4. source         GRAPH_EXCLUDE_SOURCES (comma separated, e.g. `siyuan`) names sources never fed to the graph.

Excluded means: not a node, text not sent to extraction, no edges. Still searchable, still in RAG and the tools.
The functions here are pure (the DB helpers take a connection factory) so they are testable without the server.
"""

import os
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

SRC_NOTEBOOK = "siyuan_notebook"
SRC_PAGE = "siyuan_page"
SOURCES = {SRC_NOTEBOOK, SRC_PAGE}

REASON_PAGE = "page_flag"
REASON_COLLECTION = "collection"
REASON_IMPORT = "manual_import"
REASON_SOURCE = "source"

# SiYuan custom attributes read for rule 1 and rule 3 (names are lowercase, `custom-` prefix is SiYuan's).
ATTR_NAMES = ("custom-graph", "custom-reference", "custom-import-kind", "custom-source-pages")


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def reference_pages_threshold() -> int:
    return _int_env("GRAPH_REFERENCE_PAGES", 100)


def reference_pdf_pages_threshold() -> int:
    return _int_env("GRAPH_REFERENCE_PDF_PAGES", 40)


def excluded_sources() -> Set[str]:
    """GRAPH_EXCLUDE_SOURCES, lowercase. Read on each call so a restart is not needed in tests."""
    return {s.strip().lower() for s in os.getenv("GRAPH_EXCLUDE_SOURCES", "").split(",") if s.strip()}


def _truthy(v: Any) -> Optional[bool]:
    s = str(v if v is not None else "").strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off"):
        return False
    return None


def top_folder(hpath: str) -> str:
    """First path segment of a SiYuan human path ('/Manual/Ch1/Page' -> 'Manual'); '' for a root page."""
    parts = [p for p in (hpath or "").split("/") if p]
    return parts[0] if len(parts) > 1 else ""


def root_counts(docs: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, str], int]:
    """Pages per (notebook, top-level folder): the size of one import, as seen in the tree."""
    out: Dict[Tuple[str, str], int] = {}
    for d in docs:
        top = top_folder(d.get("hpath") or "")
        if top:
            k = (d.get("box") or "", top)
            out[k] = out.get(k, 0) + 1
    return out


def decide(doc: Dict[str, Any], attrs: Dict[str, str], exclusions: Set[Tuple[str, str]],
           counts: Dict[Tuple[str, str], int], sources: Optional[Set[str]] = None,
           source: str = "siyuan") -> Optional[str]:
    """Why `doc` stays out of the graph (a REASON_*), or None when it belongs in it.

    doc: {doc_id, box, hpath}; attrs: that page's block attributes, name -> value;
    exclusions: {(source, ref)} from `graph_exclusions`; counts: `root_counts` of the whole listing."""
    attrs = attrs or {}
    # rule 1: the page itself
    forced = _truthy(attrs.get("custom-graph"))
    if forced is True:
        return None
    if forced is False or _truthy(attrs.get("custom-reference")) is True:
        return REASON_PAGE
    # rule 2: the collection (notebook) or the page named in graph_exclusions
    if (SRC_NOTEBOOK, doc.get("box") or "\0") in exclusions or (SRC_PAGE, doc.get("doc_id") or "\0") in exclusions:
        return REASON_COLLECTION
    # rule 3: it is a manual, by its own declaration or by the size of its import
    if (attrs.get("custom-import-kind") or "").strip().lower() in ("manual", "handbook", "reference"):
        return REASON_IMPORT
    try:
        if int(attrs.get("custom-source-pages") or 0) > reference_pdf_pages_threshold():
            return REASON_IMPORT
    except ValueError:
        pass
    top = top_folder(doc.get("hpath") or "")
    if top and counts.get((doc.get("box") or "", top), 0) > reference_pages_threshold():
        return REASON_IMPORT
    # rule 4: the source as a whole
    if (source or "").lower() in (sources if sources is not None else excluded_sources()):
        return REASON_SOURCE
    return None


def attrs_from_front_matter(fm: Dict[str, Any]) -> Dict[str, str]:
    """Hook for the native wiki (SPEC 806): its pages carry front matter, not SiYuan attributes. Pass the result to
    `decide` as `attrs`. Keys read: `graph`, `reference`, `import_kind`, `source_pages` (a `.wiki.yml` `graph: false` or
    `kind: reference` is passed by the wiki as `graph: false` / `reference: true` of every page in that wiki)."""
    fm = fm or {}
    out: Dict[str, str] = {}
    for key, attr in (("graph", "custom-graph"), ("reference", "custom-reference"),
                      ("import_kind", "custom-import-kind"), ("source_pages", "custom-source-pages")):
        if fm.get(key) is not None:
            out[attr] = str(fm[key]).lower() if isinstance(fm[key], bool) else str(fm[key])
    return out


# ── storage ──────────────────────────────────────────────────────────────────

CREATE_SQL = """CREATE TABLE IF NOT EXISTS graph_exclusions (
    scope TEXT NOT NULL, source TEXT NOT NULL, ref TEXT NOT NULL,
    reason TEXT, set_by TEXT, created_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (source, ref))"""


def load(cur) -> Set[Tuple[str, str]]:
    cur.execute("SELECT source, ref FROM graph_exclusions")
    return {(str(r[0]), str(r[1])) for r in cur.fetchall()}


def list_rows(get_conn: Callable) -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT scope, source, ref, reason, set_by, created_at FROM graph_exclusions "
                        "ORDER BY created_at DESC")
            return [{"scope": r[0], "source": r[1], "ref": r[2], "reason": r[3], "set_by": r[4],
                     "created_at": r[5].isoformat() if hasattr(r[5], "isoformat") else r[5]}
                    for r in cur.fetchall()]
    finally:
        conn.close()


def put(get_conn: Callable, scope: str, source: str, ref: str, reason: str, set_by: str) -> None:
    conn = get_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(CREATE_SQL)
            cur.execute("INSERT INTO graph_exclusions(scope, source, ref, reason, set_by) VALUES (%s,%s,%s,%s,%s) "
                        "ON CONFLICT (source, ref) DO UPDATE SET scope=EXCLUDED.scope, reason=EXCLUDED.reason, "
                        "set_by=EXCLUDED.set_by", (scope, source, ref, reason, set_by))
    finally:
        conn.close()


def remove(get_conn: Callable, source: str, ref: str) -> None:
    conn = get_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM graph_exclusions WHERE source=%s AND ref=%s", (source, ref))
    finally:
        conn.close()


def node_kind(node_type: str) -> str:
    """Snapshot `kind` (SPEC 808.4), derived from the entity type; additive, `type` stays."""
    t = (node_type or "").lower()
    if t == "person":
        return "person"
    if t == "project":
        return "project"
    if t == "document":
        return "document"
    return "entity"
