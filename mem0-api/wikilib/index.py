# SPDX-License-Identifier: AGPL-3.0-only
"""The index of the vault (SPEC §806.3): wikis, pages, links and versions.

Two stores with one contract: `MemoryWikiIndex` (dicts, tests) and
`PgWikiIndex` (migration 0025; its SQL also runs offline on SQLite in
tests/wiki_sqlite_pg.py). Everything except the versions can be rebuilt from the
files; the service never trusts a row over a file.

A store does no access control and no parsing: it keeps what the service gives it.
"""
from __future__ import annotations

import copy
import json
import threading
from typing import Any, Callable, Dict, List, Optional


class PathTaken(Exception):
    """put_page: another page already holds (space, wiki, path)."""


class IdTaken(Exception):
    """put_page: the id belongs to a page in another space. An id never changes space (SEC V6-C1): the
    row of one person's page is never overwritten by text that happens to carry its id."""


# ── helpers ───────────────────────────────────────────────────────────────────

def _jl(v: Any, default: Any) -> Any:
    if isinstance(v, (list, dict)):
        return v
    try:
        x = json.loads(v or "")
        return x if isinstance(x, type(default)) else default
    except (TypeError, ValueError):
        return default


PAGE_FIELDS = ("id", "space", "wiki", "path", "title", "hash", "rev", "created", "updated", "type", "status",
               "project_id", "graph", "order", "aliases", "tags", "props", "body", "size", "deleted_at")


class MemoryWikiIndex:
    def __init__(self):
        self._lock = threading.RLock()
        self.wikis: Dict[tuple, Dict[str, Any]] = {}
        self.pages: Dict[str, Dict[str, Any]] = {}
        self.links: Dict[str, List[Dict[str, Any]]] = {}
        self.vers: List[Dict[str, Any]] = []
        self._vid = 0

    # wikis
    def put_wiki(self, w: Dict[str, Any]) -> None:
        with self._lock:
            self.wikis[(w["space"], w["slug"])] = copy.deepcopy(w)

    def get_wiki(self, space: str, slug: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.wikis.get((space, slug)))

    def list_wikis(self, spaces: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [w for w in self.wikis.values() if spaces is None or w["space"] in spaces]
            return copy.deepcopy(sorted(rows, key=lambda w: (w["space"], w["slug"])))

    def delete_wiki(self, space: str, slug: str) -> None:
        with self._lock:
            self.wikis.pop((space, slug), None)
            for pid in [p["id"] for p in self.pages.values() if p["space"] == space and p["wiki"] == slug]:
                self.delete_page(pid)

    # pages
    def put_page(self, row: Dict[str, Any]) -> None:
        with self._lock:
            for p in self.pages.values():
                if (p["id"] != row["id"] and p["space"] == row["space"] and p["wiki"] == row["wiki"]
                        and p["path"] == row["path"] and p.get("deleted_at") is None
                        and row.get("deleted_at") is None):
                    raise PathTaken(row["path"])
            cur = self.pages.get(row["id"])
            if cur is not None and cur["space"] != row["space"]:
                raise IdTaken(row["id"])
            self.pages[row["id"]] = copy.deepcopy({k: row.get(k) for k in PAGE_FIELDS})

    def get_page(self, pid: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.pages.get(pid))

    def page_by_path(self, space: str, wiki: str, path: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for p in self.pages.values():
                if (p["space"], p["wiki"], p["path"]) == (space, wiki, path) and p.get("deleted_at") is None:
                    return copy.deepcopy(p)
        return None

    def list_pages(self, space: Optional[str] = None, wiki: Optional[str] = None,
                   project_id: Optional[str] = None, deleted: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [p for p in self.pages.values()
                    if (space is None or p["space"] == space) and (wiki is None or p["wiki"] == wiki)
                    and (project_id is None or p.get("project_id") == project_id)
                    and ((p.get("deleted_at") is not None) == deleted)]
            return copy.deepcopy(sorted(rows, key=lambda p: (p["space"], p["wiki"], p["path"])))

    def delete_page(self, pid: str) -> None:
        with self._lock:
            self.pages.pop(pid, None)
            self.links.pop(pid, None)
            self.vers = [v for v in self.vers if v["page_id"] != pid]

    # links
    def set_links(self, src: str, links: List[Dict[str, Any]]) -> None:
        with self._lock:
            self.links[src] = copy.deepcopy(links)

    def links_from(self, src: str) -> List[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.links.get(src, []))

    def links_to(self, target_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            out = []
            for src, ls in self.links.items():
                for ln in ls:
                    if ln.get("target_id") == target_id:
                        out.append({**copy.deepcopy(ln), "src": src})
            return out

    # versions
    def add_version(self, page_id: str, rev: int, text: str, who: str, source: str, conflict: bool, at: int) -> int:
        with self._lock:
            self._vid += 1
            self.vers.append({"id": self._vid, "page_id": page_id, "rev": rev, "text": text, "who": who,
                              "source": source, "conflict": bool(conflict), "at": at})
            return self._vid

    def _owns(self, page_id: str, space: Optional[str]) -> bool:
        """A version row is only ever read through the page that owns it: when `space` is given the page must live there."""
        if space is None:
            return True
        p = self.pages.get(page_id)
        return p is not None and p["space"] == space

    def versions(self, page_id: str, space: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if not self._owns(page_id, space):
                return []
            rows = [v for v in self.vers if v["page_id"] == page_id]
            return [{k: v[k] for k in ("id", "rev", "who", "source", "conflict", "at")} | {"size": len(v["text"])}
                    for v in sorted(rows, key=lambda v: -v["id"])]

    def get_version(self, page_id: str, vid: int, space: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self._owns(page_id, space):
                return None
            for v in self.vers:
                if v["page_id"] == page_id and v["id"] == vid:
                    return copy.deepcopy(v)
        return None

    def drop_versions(self, page_id: str, ids: List[int]) -> None:
        with self._lock:
            s = set(ids)
            self.vers = [v for v in self.vers if not (v["page_id"] == page_id and v["id"] in s)]


# ── Postgres ──────────────────────────────────────────────────────────────────

_PCOLS = ("id, space, wiki, path, title, hash, rev, created, updated, type, status, project_id, graph, ord, "
          "aliases, tags, props, body, size, deleted_at")
_WCOLS = "space, slug, title, kind, icon, graph, project_id, meta, created, updated"


def _page(r) -> Dict[str, Any]:
    return {"id": r[0], "space": r[1], "wiki": r[2], "path": r[3], "title": r[4], "hash": r[5], "rev": int(r[6]),
            "created": int(r[7]), "updated": int(r[8]), "type": r[9] or "", "status": r[10] or "",
            "project_id": r[11], "graph": bool(r[12]), "order": r[13],
            "aliases": _jl(r[14], []), "tags": _jl(r[15], []), "props": _jl(r[16], {}),
            "body": r[17] or "", "size": int(r[18] or 0), "deleted_at": r[19]}


def _wiki(r) -> Dict[str, Any]:
    return {"space": r[0], "slug": r[1], "title": r[2], "kind": r[3], "icon": r[4] or "", "graph": r[5],
            "project_id": r[6], "meta": _jl(r[7], {}), "created": int(r[8]), "updated": int(r[9])}


class PgWikiIndex:
    """Postgres index (migration 0025): one connection per call, one transaction per change."""

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    def _run(self, fn):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                out = fn(cur)
            conn.commit()
            return out
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # wikis
    def put_wiki(self, w: Dict[str, Any]) -> None:
        def run(cur):
            cur.execute(
                f"INSERT INTO wiki_wikis ({_WCOLS}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (space, slug) DO UPDATE SET title=EXCLUDED.title, kind=EXCLUDED.kind, "
                "icon=EXCLUDED.icon, graph=EXCLUDED.graph, project_id=EXCLUDED.project_id, "
                "meta=EXCLUDED.meta, updated=EXCLUDED.updated",
                (w["space"], w["slug"], w["title"], w["kind"], w.get("icon", ""), w.get("graph", "auto"),
                 w.get("project_id"), json.dumps(w.get("meta") or {}), w["created"], w["updated"]))
        self._run(run)

    def get_wiki(self, space: str, slug: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_WCOLS} FROM wiki_wikis WHERE space=%s AND slug=%s", (space, slug))
            r = cur.fetchone()
            return _wiki(r) if r else None
        return self._run(run)

    def list_wikis(self, spaces: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_WCOLS} FROM wiki_wikis ORDER BY space, slug")
            return [_wiki(r) for r in cur.fetchall() if spaces is None or r[0] in spaces]
        return self._run(run)

    def delete_wiki(self, space: str, slug: str) -> None:
        def run(cur):
            cur.execute("SELECT id FROM wiki_pages WHERE space=%s AND wiki=%s", (space, slug))
            for (pid,) in cur.fetchall():
                for t, c in (("wiki_links", "src"), ("wiki_page_versions", "page_id")):
                    cur.execute(f"DELETE FROM {t} WHERE {c}=%s", (pid,))
            cur.execute("DELETE FROM wiki_pages WHERE space=%s AND wiki=%s", (space, slug))
            cur.execute("DELETE FROM wiki_wikis WHERE space=%s AND slug=%s", (space, slug))
        self._run(run)

    # pages
    def put_page(self, row: Dict[str, Any]) -> None:
        def run(cur):
            cur.execute("SELECT space FROM wiki_pages WHERE id=%s", (row["id"],))
            held = cur.fetchone()
            if held and held[0] != row["space"]:
                raise IdTaken(row["id"])
            if row.get("deleted_at") is None:
                cur.execute("SELECT id FROM wiki_pages WHERE space=%s AND wiki=%s AND path=%s "
                            "AND deleted_at IS NULL AND id<>%s", (row["space"], row["wiki"], row["path"], row["id"]))
                if cur.fetchone():
                    raise PathTaken(row["path"])
            vals = (row["id"], row["space"], row["wiki"], row["path"], row["title"], row["hash"], row["rev"],
                    row["created"], row["updated"], row.get("type", ""), row.get("status", ""),
                    row.get("project_id"), bool(row.get("graph", True)), row.get("order"),
                    json.dumps(row.get("aliases") or []), json.dumps(row.get("tags") or []),
                    json.dumps(row.get("props") or {}), row.get("body", ""), int(row.get("size", 0)),
                    row.get("deleted_at"))
            cur.execute(
                f"INSERT INTO wiki_pages ({_PCOLS}) VALUES ({','.join(['%s'] * 20)}) "
                "ON CONFLICT (id) DO UPDATE SET wiki=EXCLUDED.wiki, path=EXCLUDED.path, "
                "title=EXCLUDED.title, hash=EXCLUDED.hash, rev=EXCLUDED.rev, updated=EXCLUDED.updated, "
                "type=EXCLUDED.type, status=EXCLUDED.status, project_id=EXCLUDED.project_id, "
                "graph=EXCLUDED.graph, ord=EXCLUDED.ord, aliases=EXCLUDED.aliases, tags=EXCLUDED.tags, "
                "props=EXCLUDED.props, body=EXCLUDED.body, size=EXCLUDED.size, deleted_at=EXCLUDED.deleted_at "
                "WHERE wiki_pages.space = EXCLUDED.space",           # race-proof twin of the check above: space never changes
                vals)
        self._run(run)

    def get_page(self, pid: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_PCOLS} FROM wiki_pages WHERE id=%s", (pid,))
            r = cur.fetchone()
            return _page(r) if r else None
        return self._run(run)

    def page_by_path(self, space: str, wiki: str, path: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_PCOLS} FROM wiki_pages WHERE space=%s AND wiki=%s AND path=%s "
                        "AND deleted_at IS NULL", (space, wiki, path))
            r = cur.fetchone()
            return _page(r) if r else None
        return self._run(run)

    def list_pages(self, space: Optional[str] = None, wiki: Optional[str] = None,
                   project_id: Optional[str] = None, deleted: bool = False) -> List[Dict[str, Any]]:
        def run(cur):
            q, a = [f"SELECT {_PCOLS} FROM wiki_pages WHERE deleted_at IS " + ("NOT NULL" if deleted else "NULL")], []
            for col, v in (("space", space), ("wiki", wiki), ("project_id", project_id)):
                if v is not None:
                    q.append(f"AND {col}=%s")
                    a.append(v)
            cur.execute(" ".join(q) + " ORDER BY space, wiki, path", tuple(a))
            return [_page(r) for r in cur.fetchall()]
        return self._run(run)

    def delete_page(self, pid: str) -> None:
        def run(cur):
            cur.execute("DELETE FROM wiki_links WHERE src=%s", (pid,))
            cur.execute("DELETE FROM wiki_page_versions WHERE page_id=%s", (pid,))
            cur.execute("DELETE FROM wiki_pages WHERE id=%s", (pid,))
        self._run(run)

    # links
    def set_links(self, src: str, links: List[Dict[str, Any]]) -> None:
        def run(cur):
            cur.execute("DELETE FROM wiki_links WHERE src=%s", (src,))
            for ln in links:
                cur.execute("INSERT INTO wiki_links (src, kind, target_id, target_text, anchor) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (src, ln["kind"], ln.get("target_id"), ln["target_text"], ln.get("anchor", "")))
        self._run(run)

    def links_from(self, src: str) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute("SELECT kind, target_id, target_text, anchor FROM wiki_links WHERE src=%s ORDER BY id", (src,))
            return [{"kind": r[0], "target_id": r[1], "target_text": r[2], "anchor": r[3] or ""}
                    for r in cur.fetchall()]
        return self._run(run)

    def links_to(self, target_id: str) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute("SELECT src, kind, target_id, target_text, anchor FROM wiki_links "
                        "WHERE target_id=%s ORDER BY id", (target_id,))
            return [{"src": r[0], "kind": r[1], "target_id": r[2], "target_text": r[3], "anchor": r[4] or ""}
                    for r in cur.fetchall()]
        return self._run(run)

    # versions
    def add_version(self, page_id: str, rev: int, text: str, who: str, source: str, conflict: bool, at: int) -> int:
        def run(cur):
            cur.execute("INSERT INTO wiki_page_versions (page_id, rev, text, who, source, conflict, at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                        (page_id, rev, text, who, source, bool(conflict), at))
            return int(cur.fetchone()[0])
        return self._run(run)

    def versions(self, page_id: str, space: Optional[str] = None) -> List[Dict[str, Any]]:
        def run(cur):
            if space is None:
                cur.execute("SELECT id, rev, who, source, conflict, at, LENGTH(text) FROM wiki_page_versions "
                            "WHERE page_id=%s ORDER BY id DESC", (page_id,))
            else:                       # never trust page_id alone: the page must live in the space the caller was checked against
                cur.execute("SELECT v.id, v.rev, v.who, v.source, v.conflict, v.at, LENGTH(v.text) "
                            "FROM wiki_page_versions v JOIN wiki_pages p ON p.id = v.page_id "
                            "WHERE v.page_id=%s AND p.space=%s ORDER BY v.id DESC", (page_id, space))
            return [{"id": int(r[0]), "rev": int(r[1]), "who": r[2], "source": r[3], "conflict": bool(r[4]),
                     "at": int(r[5]), "size": int(r[6] or 0)} for r in cur.fetchall()]
        return self._run(run)

    def get_version(self, page_id: str, vid: int, space: Optional[str] = None) -> Optional[Dict[str, Any]]:
        def run(cur):
            if space is None:
                cur.execute("SELECT id, page_id, rev, text, who, source, conflict, at FROM wiki_page_versions "
                            "WHERE page_id=%s AND id=%s", (page_id, vid))
            else:
                cur.execute("SELECT v.id, v.page_id, v.rev, v.text, v.who, v.source, v.conflict, v.at "
                            "FROM wiki_page_versions v JOIN wiki_pages p ON p.id = v.page_id "
                            "WHERE v.page_id=%s AND v.id=%s AND p.space=%s", (page_id, vid, space))
            r = cur.fetchone()
            return None if not r else {"id": int(r[0]), "page_id": r[1], "rev": int(r[2]), "text": r[3],
                                       "who": r[4], "source": r[5], "conflict": bool(r[6]), "at": int(r[7])}
        return self._run(run)

    def drop_versions(self, page_id: str, ids: List[int]) -> None:
        def run(cur):
            for i in ids:
                cur.execute("DELETE FROM wiki_page_versions WHERE page_id=%s AND id=%s", (page_id, i))
        self._run(run)
