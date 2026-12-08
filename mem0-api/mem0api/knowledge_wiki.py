# SPDX-License-Identifier: AGPL-3.0-only
"""The native-wiki backend of /v1/knowledge (switch `KNOWLEDGE_BACKEND=wiki`).

`knowledge.py` was a proxy to SiYuan. With the switch on, the same routes are served in-process from the
native wiki (SPEC §806) acting as the primary user, and SiYuan is no longer called. Everything here is pure
over a `WikiService` + an actor, so it is tested with the in-memory service (no network, no database).

Rules worth knowing:
* a notebook NAME maps to a wiki through `KNOWLEDGE_WIKI_MAP` (`Notes=shared:household/notes,Projects=personal:alice/projects`, example names);
* `note` is a real upsert: the chain of titles is resolved page by page (a page with children is
  `dir/_index.md`), missing parents are created, an existing leaf is updated in place and never duplicated
  (SiYuan's `createDocWithMd` created a copy on every call);
* `hpath` of a page is the chain of titles, the importer also stores it as the prop `source_hpath`;
* a project doc is ONE page per project in the Projects wiki, found by the prop `project_slug`.
"""
from __future__ import annotations

import os
import posixpath
import re
import time
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

# No people baked in: a deployment names its own wikis (the space of a person is `personal:<user id>`).
# Empty = no notebook mapped; project docs then answer a clear 422 until `Projects=<space>/<slug>` is set.
DEFAULT_MAP = ""
_TRUE = ("1", "true", "yes", "on")


def backend_is_wiki(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get("KNOWLEDGE_BACKEND", "") or "").strip().lower() == "wiki"


def siyuan_source_on(env: Optional[Dict[str, str]] = None) -> bool:
    """`WIKI_SIYUAN_SOURCE`: on by default; only an explicit off/0/false/no hides the SiYuan source."""
    e = os.environ if env is None else env
    return str(e.get("WIKI_SIYUAN_SOURCE", "on") or "on").strip().lower() not in ("off", "0", "false", "no")


def siyuan_retired(env: Optional[Dict[str, str]] = None) -> bool:
    """SiYuan is fully replaced: nothing reads it (source off) and nothing writes it (backend wiki)."""
    return backend_is_wiki(env) and not siyuan_source_on(env)


def parse_map(raw: Optional[str] = None) -> Dict[str, Tuple[str, str]]:
    """`Name=space/slug,...` -> {name: (space, slug)}. A malformed entry is skipped."""
    out: Dict[str, Tuple[str, str]] = {}
    for part in ((os.getenv("KNOWLEDGE_WIKI_MAP") or DEFAULT_MAP) if raw is None else raw).split(","):
        name, _, target = part.partition("=")
        space, _, slug = target.strip().rpartition("/")
        if name.strip() and space and slug:
            out[name.strip()] = (space, slug)
    return out


def norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip()).casefold()


# ── the service and the actor ────────────────────────────────────────────────

_CTX: Dict[str, Any] = {}      # tests install {"svc": ..., "act": ..., "project_id": callable}


def ctx() -> Tuple[Any, Any]:
    """(WikiService, actor of the primary user). Lazy imports: `mounts` imports this package's routers."""
    if "svc" in _CTX:
        return _CTX["svc"], _CTX["act"]
    from . import mounts
    from .identity import default_user
    uid = default_user()
    return mounts._wiki_service(), SimpleNamespace(user_id=uid, scopes=[uid], write_scopes=None, is_admin=False)


def project_id_for(slug: str) -> Optional[str]:
    """First-class project id (`pr_...`) of a legacy project slug in the owner's personal space, best effort."""
    if "project_id" in _CTX:
        return _CTX["project_id"](slug)
    try:
        from brain_core.scopes import spaces as sp
        from .identity import default_user
        from .store import get_pg_conn
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM brain_projects WHERE space_id=%s AND (legacy_slug=%s OR slug=%s) LIMIT 1",
                            (sp.personal_space_id(default_user()), slug, slug))
                r = cur.fetchone()
                return r[0] if r else None
        finally:
            conn.close()
    except Exception:                                           # noqa: BLE001 — a missing link is not an error
        return None


# ── tree helpers ─────────────────────────────────────────────────────────────

def _parent_dir(path: str) -> str:
    """Directory that holds the page's PARENT: `a/b/_index.md` -> `a`, `a/b/c.md` -> `a/b`."""
    d = posixpath.dirname(path)
    return posixpath.dirname(d) if posixpath.basename(path) == "_index.md" else d


def _by_wiki(pages: List[Dict[str, Any]]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for p in pages:
        out.setdefault((p["space"], p["wiki"]), []).append(p)
    return out


def _parent_of(page: Dict[str, Any], by_path: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    pd = _parent_dir(page["path"])
    return by_path.get(f"{pd}/_index.md") if pd else None


def _chain(page: Dict[str, Any], by_path: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out, cur, guard = [page], page, 0
    while guard < 64:
        guard += 1
        cur = _parent_of(cur, by_path)
        if cur is None:
            break
        out.append(cur)
    return list(reversed(out))


def _stamp(ts: Any) -> str:
    try:
        return time.strftime("%Y%m%d%H%M%S", time.gmtime(int(ts)))
    except (TypeError, ValueError):
        return ""


def day_of(ts: Any) -> str:
    st = _stamp(ts)
    return f"{st[0:4]}-{st[4:6]}-{st[6:8]}" if st else ""


def tree(svc, act, *, wikis: Optional[List[Tuple[str, str]]] = None) -> Dict[str, Any]:
    """The SiYuan `/v1/knowledge/tree` shape from the wiki index: {docs:[{id,title,hpath,path,box,updated}]}."""
    pages = svc.list_pages(act)
    docs = []
    for (space, slug), rows in sorted(_by_wiki(pages).items()):
        if wikis is not None and (space, slug) not in wikis:
            continue
        by_path = {p["path"]: p for p in rows}
        for p in sorted(rows, key=lambda r: r["path"]):
            chain = _chain(p, by_path)
            docs.append({"id": p["id"], "title": p["title"],
                         "hpath": "/" + "/".join(c["title"] for c in chain),
                         "path": "/" + "/".join(c["id"] for c in chain) + ".sy",
                         "box": f"{space}/{slug}", "updated": _stamp(p.get("updated"))})
    return {"docs": docs, "truncated": False}


def notebooks(default: str) -> Dict[str, Any]:
    nbs = [{"id": f"{sp}/{sl}", "name": name, "closed": False} for name, (sp, sl) in parse_map().items()]
    return {"notebooks": nbs, "default": default}


def _resolve_wiki(notebook: str) -> Tuple[str, str]:
    m = parse_map()
    if notebook in m:
        return m[notebook]
    for name, (space, slug) in m.items():                       # an id of the form space/slug is accepted too
        if notebook == f"{space}/{slug}":
            return space, slug
    return "", ""


def search(svc, act, query: str, limit: int) -> Dict[str, Any]:
    """The SiYuan `fullTextSearchBlock` shape the callers read: data.blocks[{id,rootID,hPath,content,box}]."""
    hits = svc.search(act, query, limit=max(1, min(int(limit or 10), 100)))
    pages = svc.list_pages(act)
    index = {k: {q["path"]: q for q in rows} for k, rows in _by_wiki(pages).items()}
    pool = {p["id"]: p for p in pages}
    blocks = []
    for h in hits:
        p = pool.get(h["id"])
        hpath = "/" + h["title"]
        if p:
            chain = _chain(p, index.get((p["space"], p["wiki"]), {}))
            hpath = "/" + "/".join(c["title"] for c in chain)
        blocks.append({"id": h["id"], "rootID": h["id"], "hPath": hpath, "content": h.get("snippet") or h["title"],
                       "box": f"{h['space']}/{h['wiki']}", "score": h.get("score")})
    return {"code": 0, "msg": "", "data": {"blocks": blocks}}


def get_doc(svc, act, pid: str) -> Dict[str, Any]:
    p = svc.get_page(act, pid)
    return {"code": 0, "msg": "", "data": {"id": p["id"], "kramdown": p["body"], "markdown": p["body"],
                                           "title": p["title"], "rev": p["rev"]}}


def put_doc(svc, act, pid: str, markdown: str) -> Dict[str, Any]:
    svc.update_page(act, pid, {"body": markdown}, None, source="app")
    return {"code": 0, "id": pid, "updated": True}


def append(svc, act, pid: str, markdown: str) -> Dict[str, Any]:
    svc.edit_page(act, pid, {"op": "append", "text": markdown}, source="app")
    return {"code": 0, "msg": "", "data": [{"doOperations": [{"id": pid}]}]}


def _segments(path: str) -> List[str]:
    return [re.sub(r"\s+", " ", s).strip() for s in str(path or "").split("/") if s.strip()]


def upsert_note(svc, act, space: str, slug: str, path: str, markdown: str) -> Dict[str, Any]:
    """Create or update the page at the hPath `path` (a chain of titles). Idempotent."""
    segs = _segments(path)
    if not segs:
        from fastapi import HTTPException
        raise HTTPException(422, "path required")
    rows = svc.list_pages(act, space, slug)
    by_path = {p["path"]: p for p in rows}
    parent: Optional[Dict[str, Any]] = None
    hp = "/" + "/".join(segs)
    # the importer's own record of the human path wins: a renamed or re-parented page is still THE page
    byprop = sorted((p for p in rows if (p.get("props") or {}).get("source_hpath") == hp), key=lambda p: p["id"])
    if byprop:
        full = svc.get_page(act, byprop[0]["id"])
        if full["body"].strip() != markdown.strip():
            svc.update_page(act, byprop[0]["id"], {"body": markdown}, None, source="app")
        return {"code": 0, "msg": "", "data": byprop[0]["id"], "updated": True}
    for i, seg in enumerate(segs):
        kids = sorted((p for p in rows if (_parent_of(p, by_path) or {}).get("id") == (parent or {}).get("id")
                       and norm(p["title"]) == norm(seg)), key=lambda p: p["id"])
        last = i == len(segs) - 1
        if kids:
            parent = kids[0]
            continue
        payload: Dict[str, Any] = {"space": space, "wiki": slug, "title": seg, "body": markdown if last else ""}
        if parent:
            payload["parent"] = parent["id"]
        if last:
            payload["props"] = {"source_hpath": "/" + "/".join(segs)}
        created = svc.create_page(act, payload, source="app")
        if last:
            return {"code": 0, "msg": "", "data": created["id"], "updated": False}
        parent = created
        rows = svc.list_pages(act, space, slug)
        by_path = {p["path"]: p for p in rows}
    full = svc.get_page(act, parent["id"])
    if full["body"].strip() != markdown.strip():
        svc.update_page(act, parent["id"], {"body": markdown}, None, source="app")
    return {"code": 0, "msg": "", "data": parent["id"], "updated": True}


# ── project docs ─────────────────────────────────────────────────────────────

def _project_page(svc, act, space: str, slug_w: str, slug: str) -> Optional[Dict[str, Any]]:
    rows = svc.list_pages(act, space, slug_w)
    hit = sorted((p for p in rows if (p.get("props") or {}).get("project_slug") == slug), key=lambda p: p["id"])
    if hit:
        return hit[0]
    by_path = {p["path"]: p for p in rows}
    top = sorted((p for p in rows if _parent_of(p, by_path) is None and norm(p["title"]) == norm(slug)),
                 key=lambda p: p["id"])
    return top[0] if top else None


def project_doc_get(svc, act, slug: str) -> Optional[Dict[str, Any]]:
    space, w = parse_map().get("Projects", ("", ""))
    p = _project_page(svc, act, space, w, slug) if space else None
    return get_doc(svc, act, p["id"]) if p else None


def project_doc_append(svc, act, slug: str, markdown: str) -> Dict[str, Any]:
    space, w = parse_map().get("Projects", ("", ""))
    if not space:
        from fastapi import HTTPException
        raise HTTPException(422, "no 'Projects' entry in KNOWLEDGE_WIKI_MAP")
    p = _project_page(svc, act, space, w, slug)
    if p:
        svc.edit_page(act, p["id"], {"op": "append", "text": markdown}, source="app")
        return {"doc_id": p["id"], "status": "appended"}
    payload: Dict[str, Any] = {"space": space, "wiki": w, "title": slug, "body": markdown,
                               "props": {"project_slug": slug}}
    pr = project_id_for(slug)
    if pr:
        payload["project_id"] = pr
    created = svc.create_page(act, payload, source="app")
    return {"doc_id": created["id"], "status": "created"}
