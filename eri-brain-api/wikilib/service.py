# SPDX-License-Identifier: MPL-2.0
"""The wiki service (SPEC §806): vault files + index + access, with no import from `notes_*`.

One class, `WikiService`, used by the REST router (`routes.py`), by brain-assist's tools
(through the internal routes) and by the importers (`transfer.py`). Every public method
takes the **actor** first and checks the home's access before it reads or writes; a page
of someone else's home is a plain 404.

Writes are serialised by one lock: the server is the single writer of the vault for ERI
clients (SPEC §806.3). Before overwriting a file the service compares the disk with the
indexed hash; if the file changed outside ERI, the disk text wins and the incoming text
survives as a version marked `conflict` (answer 409).
"""
from __future__ import annotations

import difflib
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from brain_core.scopes import spaces as sp

from . import fm
from .access import PROJECT_RE
from .index import IdTaken, PathTaken
from .vault import (MAX_PAGE_BYTES, SLUG_RE, FsVault, MemVault, VaultError, clean_rel, pages_in, sha,
                    wiki_dir, space_dir)

KINDS = ("server", "home", "work-project", "product", "reference", "custom")
GRAPH_POLICIES = ("auto", "include", "exclude")
MAX_PAGES_PER_WIKI = 5000
TRASH_DAYS = 30
RETAIN_ALL_DAYS = 30
RETAIN_CAP = 200
MAX_EMBED_DEPTH = 3
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_/-]{0,39}$")
_ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SECRET = re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsbmcp_[A-Za-z0-9]{16,}|\bsk-[A-Za-z0-9]{20,}"
                     r"|\bAKIA[0-9A-Z]{16}\b|\bghp_[A-Za-z0-9]{30,}|\bxox[abp]-[A-Za-z0-9-]{20,})")



def _has_secret(front: Dict[str, Any], body: str) -> bool:
    """The assistant never writes a credential: not in the body, not in the title, tags, aliases or any other property."""
    if _SECRET.search(body):
        return True
    for v in front.values():
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, str) and _SECRET.search(x):
                return True
    return False


BUILTIN_TEMPLATES: Dict[str, str] = {
    "note": "# {{title}}\n\n{{ask: What is this page about?}}\n",
    "runbook": ("# {{title}}\n\n## When to use this\n\n{{ask: When is this runbook needed?}}\n\n## Steps\n\n1. \n\n"
                "## Checks\n\n## Rollback\n"),
    "meeting": "# {{title}}\n\nDate: {{date}}\n\n## Attendees\n\n## Notes\n\n## Decisions\n\n## Actions\n",
    "decision": ("# {{title}}\n\nDate: {{date}}\n\n## Context\n\n{{ask: What problem is being decided?}}\n\n"
                 "## Decision\n\n## Consequences\n"),
    "daily": "# {{title}}\n\n## Plan\n\n## Notes\n",
}


class WikiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


def _ve(e: VaultError) -> WikiError:
    return WikiError(e.status, e.code, e.message)


def _iso(ts: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))


def _tags(v: Any) -> List[str]:
    out: List[str] = []
    for t in (v if isinstance(v, list) else [v] if v else []):
        s = str(t).strip().lstrip("#").lower()
        if s and _TAG_RE.match(s) and s not in out:
            out.append(s)
    return out[:30]


def _aliases(v: Any) -> List[str]:
    out: List[str] = []
    for a in (v if isinstance(v, list) else [v] if v else []):
        s = re.sub(r"\s+", " ", str(a).strip())[:200]
        if s and s not in out:
            out.append(s)
    return out[:30]


def _scalar_props(front: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in front.items():
        if k in fm.RESERVED or isinstance(v, fm.Raw):
            continue
        out[str(k)[:60]] = v
    return out


def graph_eligible(page: Dict[str, Any], wiki: Dict[str, Any]) -> bool:
    """Hook for the graph (SPEC §808.4): a page is a graph node unless it, or its wiki, says no.
    `reference` wikis are excluded by default; `include` on the wiki overrides that."""
    if not page.get("graph", True):
        return False
    pol = wiki.get("graph", "auto")
    if pol == "exclude":
        return False
    if pol == "auto" and wiki.get("kind") == "reference":
        return False
    return True


def graph_attrs(row: Dict[str, Any], wiki: Dict[str, Any]) -> Dict[str, str]:
    """What §808's `graph_exclusions.decide` reads for a wiki page (attribute form). Calls the graph's own
    `attrs_from_front_matter` hook when it is present (branch of SPEC §808), else the same mapping."""
    fmatter: Dict[str, Any] = {}
    if not graph_eligible(row, wiki):
        fmatter["graph"] = False
    if wiki.get("kind") == "reference":
        fmatter["reference"] = True
    for k in ("import_kind", "source_pages"):
        if (row.get("props") or {}).get(k) is not None:
            fmatter[k] = row["props"][k]
    try:
        from brain_api.graph_exclusions import attrs_from_front_matter as hook
        return hook(fmatter)
    except Exception:                                           # noqa: BLE001 — §808 not merged yet
        names = {"graph": "custom-graph", "reference": "custom-reference",
                 "import_kind": "custom-import-kind", "source_pages": "custom-source-pages"}
        return {names[k]: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in fmatter.items()}


def public(row: Dict[str, Any], wiki: Optional[Dict[str, Any]] = None, *, body: bool = True) -> Dict[str, Any]:
    out = {k: row.get(k) for k in ("id", "space", "wiki", "path", "title", "rev", "created", "updated", "type",
                                   "status", "project_id", "graph", "order", "aliases", "tags", "props", "size")}
    out["etag"] = f'"{row["rev"]}"'
    if body:
        out["body"] = row.get("body", "")
    if wiki is not None:
        out["graph_eligible"] = graph_eligible(row, wiki)
        out["graph_attrs"] = graph_attrs(row, wiki)
    return out


def _rev_of(if_match: Any) -> Optional[int]:
    s = str(if_match or "").strip()
    if s.startswith("W/"):
        s = s[2:]
    s = s.strip('"')
    return int(s) if s.isdigit() else None


class WikiService:
    def __init__(self, vault, index, access, clock: Optional[Callable[[], int]] = None, *,
                 ocr: Optional[Callable[[bytes, str], str]] = None,
                 semantic: Optional[Callable[[Any, str, int], List[str]]] = None,
                 daily_blocks: Optional[Callable[[Any, str], List[Dict[str, Any]]]] = None,
                 rag: Any = None,
                 siyuan: Optional[Callable[[str], List[Tuple[str, str]]]] = None,
                 siyuan_allowed: Optional[Callable[[Any], bool]] = None,
                 max_pages: int = MAX_PAGES_PER_WIKI,
                 shared: Any = None):
        self.vault, self.index, self.access = vault, index, access
        self.shared = shared        # wikilib.share.SharedWikis: Files grants that make a Files-backed wiki visible (SPEC 1001, W3)
        self.clock = clock or (lambda: int(time.time()))
        self.ocr, self.semantic, self.daily_blocks = ocr, semantic, daily_blocks
        self.rag = rag                              # wikilib.rag.RagSync: the `wiki` source of the document RAG
        if rag is not None and semantic is None:
            self.semantic = self._rag_semantic
        self.siyuan = siyuan                       # (box) -> [(human path, Markdown)]: the read-only SiYuan connector
        self.siyuan_allowed = siyuan_allowed or (lambda act: False)
        self.max_pages = max_pages
        self.lock = threading.RLock()

    # ── the `wiki` RAG source (best effort, never fails a write) ──────────────
    def _rag_push(self, row: Dict[str, Any]) -> None:
        if self.rag is None or row.get("deleted_at") is not None:
            return
        try:
            w = self.index.get_wiki(row["space"], row["wiki"]) or {}
            self.rag.push(row, w, graph_eligible(row, w))
        except Exception:                                           # noqa: BLE001
            pass

    def _rag_drop(self, row: Dict[str, Any]) -> None:
        if self.rag is not None:
            try:
                self.rag.drop(row)
            except Exception:                                       # noqa: BLE001
                pass

    def _rag_semantic(self, act, q: str, limit: int) -> List[str]:
        from .rag import rag_scope
        return self.rag.search([rag_scope(s) or "" for s in self.access.spaces_of(act)], q, limit)

    # ── access helpers ───────────────────────────────────────────────────────
    def _can(self, act, w: Dict[str, Any], *, write: bool = False) -> bool:
        """The space rules, or (Files-backed wikis only) a Files grant on the wiki folder: the max of the two."""
        if self.access.can(act, w["space"], w.get("project_id"), write=write):
            return True
        rec = (w.get("meta") or {}).get("store")
        if self.shared is None or not rec:
            return False
        role = self.shared.role(act, w["space"], str(rec.get("item_uid") or ""))
        return role == "write" or (role == "read" and not write)

    def _wiki(self, act, space: str, slug: str, *, write: bool = False) -> Dict[str, Any]:
        w = self.index.get_wiki(space, slug)
        if not w or not self._can(act, w):
            raise WikiError(404, "wiki.not_found", "wiki not found")
        if write and not self._can(act, w, write=True):
            raise WikiError(403, "wiki.forbidden", "you can read this wiki but not change it")
        return w

    def _page(self, act, pid: str, *, write: bool = False, deleted: bool = False
              ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        row = self.index.get_page(str(pid or ""))
        if not row or (row.get("deleted_at") is not None) != deleted:
            raise WikiError(404, "wiki.not_found", "page not found")
        w = self._wiki(act, row["space"], row["wiki"], write=write)
        return row, w

    def _readable_wikis(self, act, space: Optional[str] = None) -> List[Dict[str, Any]]:
        spaces = self.access.spaces_of(act)
        if space is not None:
            spaces = [s for s in spaces if s == space]
        out = [w for w in self.index.list_wikis(spaces) if self.access.can(act, w["space"], w.get("project_id"))]
        if self.shared is not None:
            have = {(w["space"], w["slug"]) for w in out}
            for sp_, item in self.shared.granted(act):
                if space is not None and sp_ != space:
                    continue
                for w in self.index.list_wikis([sp_]):
                    if ((w["space"], w["slug"]) not in have and ((w.get("meta") or {}).get("store") or {}).get("item_uid") == item
                            and self._can(act, w)):
                        out.append(w)
                        have.add((w["space"], w["slug"]))
        return out

    # ── wikis ────────────────────────────────────────────────────────────────
    def _wiki_public(self, act, w: Dict[str, Any]) -> Dict[str, Any]:
        n = len(self.index.list_pages(w["space"], w["slug"]))
        return {"space": w["space"], "slug": w["slug"], "title": w["title"], "kind": w["kind"], "icon": w["icon"],
                "graph": w["graph"], "project_id": w.get("project_id"), "pages": n,
                "writable": self._can(act, w, write=True),
                "store": "files" if (w.get("meta") or {}).get("store") else "vault"}

    def list_wikis(self, act) -> List[Dict[str, Any]]:
        return [self._wiki_public(act, w) for w in self._readable_wikis(act)]

    def get_wiki(self, act, space: str, slug: str) -> Dict[str, Any]:
        return self._wiki_public(act, self._wiki(act, space, slug))

    def _write_wiki_file(self, w: Dict[str, Any]) -> None:
        front = {"title": w["title"], "kind": w["kind"], "icon": w["icon"], "graph": w["graph"]}
        if w.get("project_id"):
            front["project"] = w["project_id"]
        self.vault.write(f"{wiki_dir(w['space'], w['slug'])}/.wiki.yml", "\n".join(fm.dump_front(front)) + "\n")

    def create_wiki(self, act, space: str, slug: str, title: str, kind: str = "custom", icon: str = "",
                    project_id: Optional[str] = None, graph: str = "auto") -> Dict[str, Any]:
        try:
            wiki_dir(space, slug)
        except VaultError as e:
            raise _ve(e)
        if kind not in KINDS:
            raise WikiError(422, "wiki.bad_kind", f"kind: {', '.join(KINDS)}")
        if graph not in GRAPH_POLICIES:
            raise WikiError(422, "wiki.bad_graph", f"graph: {', '.join(GRAPH_POLICIES)}")
        title = re.sub(r"\s+", " ", str(title or "")).strip()[:120]
        if not title:
            raise WikiError(422, "wiki.bad_title", "title: 1-120 characters")
        pid = project_id or None
        if pid is not None:
            if not PROJECT_RE.match(pid):
                raise WikiError(422, "wiki.bad_project", "project: pr_<id>")
            if not self.access.project_readable(act, pid):
                raise WikiError(404, "wiki.not_found", "project not found")
        if kind == "work-project" and not sp.is_work_space_id(space):
            raise WikiError(422, "wiki.bad_kind", "work-project wikis live in a work space")
        if not self.access.can(act, space, pid, write=True):
            if self.access.can(act, space, pid):
                raise WikiError(403, "wiki.forbidden", "you can read this space but not change it")
            raise WikiError(404, "wiki.not_found", "space not found")
        with self.lock:
            if self.index.get_wiki(space, slug):
                raise WikiError(409, "wiki.exists", "a wiki with this slug already exists here")
            now = self.clock()
            w = {"space": space, "slug": slug, "title": title, "kind": kind, "icon": str(icon or "")[:8],
                 "graph": graph, "project_id": pid, "meta": {}, "created": now, "updated": now}
            try:
                self._write_wiki_file(w)
            except VaultError as e:
                raise _ve(e)
            self.index.put_wiki(w)
        return self._wiki_public(act, w)

    def update_wiki(self, act, space: str, slug: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            w = self._wiki(act, space, slug, write=True)
            if "title" in payload:
                t = re.sub(r"\s+", " ", str(payload["title"] or "")).strip()[:120]
                if not t:
                    raise WikiError(422, "wiki.bad_title", "title: 1-120 characters")
                w["title"] = t
            if "icon" in payload:
                w["icon"] = str(payload["icon"] or "")[:8]
            if "graph" in payload:
                if payload["graph"] not in GRAPH_POLICIES:
                    raise WikiError(422, "wiki.bad_graph", f"graph: {', '.join(GRAPH_POLICIES)}")
                w["graph"] = payload["graph"]
            if "kind" in payload:
                if payload["kind"] not in KINDS:
                    raise WikiError(422, "wiki.bad_kind", f"kind: {', '.join(KINDS)}")
                w["kind"] = payload["kind"]
            if "project_id" in payload:
                pid = payload["project_id"] or None
                if pid is not None and (not PROJECT_RE.match(str(pid)) or not self.access.project_readable(act, pid)):
                    raise WikiError(404, "wiki.not_found", "project not found")
                # write on BOTH ends: the project the wiki leaves (already checked above, kept explicit) and the one it
                # joins; detaching it (None) lifts it to the whole work space, which takes a space-level write right
                if (not self.access.can(act, space, w.get("project_id"), write=True)
                        or not self.access.can(act, space, pid, write=True)):
                    raise WikiError(403, "wiki.forbidden", "you cannot write in that project")
                w["project_id"] = pid
            w["updated"] = self.clock()
            self._write_wiki_file(w)
            self.index.put_wiki(w)
        return self._wiki_public(act, w)

    # ── parsing a file into an index row ─────────────────────────────────────
    def _new_id(self) -> str:
        return sp.new_ulid(self.clock() * 1000)

    def _row_from(self, w: Dict[str, Any], path: str, text: str, old: Optional[Dict[str, Any]],
                  *, front_over: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
        """(index row, front matter dict, body) of the file text at `path`."""
        front, body = fm.parse(text)
        if front_over:
            front.update(front_over)
        pid = str(front.get("id") or "").strip()
        if old and pid != old["id"]:
            pid = old["id"]                      # a file never renames the page it already is (SEC V6-C1)
        elif not _ULID_RE.match(pid):
            pid = self._new_id()
        elif not old:
            held = self.index.get_page(pid)      # the id may be taken by a page elsewhere (trash included): never adopt it
            if held and (held["space"], held["wiki"]) != (w["space"], w["slug"]):
                pid = self._new_id()
        stem = path.rsplit("/", 1)[-1][:-3]
        if stem == "_index" and "/" in path:
            stem = path.rsplit("/", 2)[-2]
        title = fm.title_of(front, body, stem.replace("-", " ").title())
        proj = str(front.get("project") or "").strip()
        now = self.clock()
        order = front.get("order")
        graph = front.get("graph")
        h = sha(text)
        row = {
            "id": pid, "space": w["space"], "wiki": w["slug"], "path": path, "title": title, "hash": h,
            "rev": (old["rev"] + (0 if old["hash"] == h else 1)) if old else 1,
            "created": (old or {}).get("created", now), "updated": now if not old or old["hash"] != h else old["updated"],
            "type": str(front.get("type") or "")[:60], "status": str(front.get("status") or "")[:60],
            "project_id": proj if PROJECT_RE.match(proj) else None,
            "graph": graph if isinstance(graph, bool) else True,
            "order": order if isinstance(order, int) and not isinstance(order, bool) else None,
            "aliases": _aliases(front.get("aliases")), "tags": _tags(front.get("tags")),
            "props": _scalar_props(front), "body": body, "size": len(text.encode("utf-8")), "deleted_at": None,
        }
        return row, front, body

    # ── names and links ──────────────────────────────────────────────────────
    @staticmethod
    def _names(row: Dict[str, Any]) -> List[str]:
        stem = row["path"][:-3]
        out = [row["title"], *row["aliases"], stem]
        if stem.endswith("/_index"):
            out.append(stem[: -len("/_index")])
        out.append(stem.rsplit("/", 1)[-1])
        return [fm.norm(x) for x in out if x]

    def _name_map(self, space: str) -> Dict[str, List[Dict[str, Any]]]:
        m: Dict[str, List[Dict[str, Any]]] = {}
        for p in self.index.list_pages(space):
            seen = set()
            for n in self._names(p):
                if n not in seen:
                    seen.add(n)
                    m.setdefault(n, []).append(p)
        return m

    @staticmethod
    def _resolve(name_map: Dict[str, List[Dict[str, Any]]], space_pages: Dict[str, Dict[str, Any]],
                 target: str, from_wiki: str) -> Optional[str]:
        if target.lower().startswith("id:"):
            x = target[3:].strip()
            return x if x in space_pages else None
        cands = name_map.get(fm.norm(target), [])
        # a path form (`folder/page`) is exact and beats a title that happens to look the same
        exact = [c for c in cands if fm.norm(c["path"][:-3]) == fm.norm(target)]
        if len(exact) == 1:
            return exact[0]["id"]
        same = [c for c in cands if c["wiki"] == from_wiki]
        pool = same or cands
        ids = {c["id"] for c in pool}
        return next(iter(ids)) if len(ids) == 1 else None            # ambiguous: shown, never guessed

    def _links_for(self, row: Dict[str, Any], name_map, space_pages) -> List[Dict[str, Any]]:
        out = []
        for ln in fm.extract_links(row["body"]):
            tid = self._resolve(name_map, space_pages, ln["target"], row["wiki"])
            out.append({"kind": ln["kind"], "target_id": tid, "target_text": ln["target"], "anchor": ln["anchor"]})
        return out

    def _relink(self, space: str, only: Optional[str] = None) -> None:
        pages = self.index.list_pages(space)
        by_id = {p["id"]: p for p in pages}
        nm = self._name_map(space)
        for p in pages:
            if only is None or p["id"] == only:
                self.index.set_links(p["id"], self._links_for(p, nm, by_id))

    # ── the one write path ───────────────────────────────────────────────────
    def _stamp(self, w: Dict[str, Any], front: Dict[str, Any], row: Dict[str, Any], *,
               touch: bool = True) -> Dict[str, Any]:
        front = dict(front)
        front["id"] = row["id"]
        front["title"] = row["title"]
        front.setdefault("created", _iso(row["created"]))
        if touch or "updated" not in front:
            front["updated"] = _iso(self.clock())
        for k, v in (("aliases", row["aliases"]), ("tags", row["tags"])):
            if v:
                front[k] = v
            else:
                front.pop(k, None)
        for k in ("type", "status"):
            if row[k]:
                front[k] = row[k]
            else:
                front.pop(k, None)
        if row["project_id"]:
            front["project"] = row["project_id"]
        else:
            front.pop("project", None)
        if row["graph"] is False:
            front["graph"] = False
        else:
            front.pop("graph", None)
        if row["order"] is not None:
            front["order"] = row["order"]
        else:
            front.pop("order", None)
        return front

    def _commit(self, act, w: Dict[str, Any], path: str, front: Dict[str, Any], body: str,
                old: Optional[Dict[str, Any]], *, source: str, who: str, old_path: Optional[str] = None,
                rename_alias: bool = True) -> Dict[str, Any]:
        """Write `path` from (front, body) and index it. Caller holds the lock and has checked access."""
        if source == "assistant" and _has_secret(front, body):
            raise WikiError(422, "wiki.secret", "the text looks like a secret or credential; not written")
        if len(body.encode("utf-8")) > MAX_PAGE_BYTES:
            raise WikiError(413, "wiki.too_large", "a page is at most 512 KiB")
        rel_dir = wiki_dir(w["space"], w["slug"])
        try:
            clean_rel(path)
        except VaultError as e:
            raise _ve(e)
        if not old and len(self.index.list_pages(w["space"], w["slug"])) >= self.max_pages:
            raise WikiError(507, "wiki.wiki_full", "this wiki reached its page limit")
        row, front2, _b = self._row_from(w, path, fm.render(front, body), old)
        # a rename keeps the old title as an alias so links written with it still resolve
        if old and rename_alias and fm.norm(old["title"]) != fm.norm(row["title"]):
            if fm.norm(old["title"]) not in {fm.norm(a) for a in row["aliases"]}:
                row["aliases"] = [*row["aliases"], old["title"]][:30]
        front2 = self._stamp(w, front2, row, touch=False)
        text = fm.render(front2, body)
        if old and path == old["path"] and sha(text) == old["hash"]:
            return old                                    # nothing changed: no new revision
        front2 = self._stamp(w, front2, row, touch=True)
        text = fm.render(front2, body)
        row.update(props=_scalar_props(front2), hash=sha(text), size=len(text.encode("utf-8")), body=body,
                   rev=(old["rev"] + 1) if old else 1, updated=self.clock())
        holder = self.index.page_by_path(w["space"], w["slug"], path)
        if holder and holder["id"] != row["id"]:
            raise WikiError(409, "wiki.exists", "a page already has this path")
        try:
            self.vault.write(f"{rel_dir}/{path}", text)
            if old_path and old_path != path:
                self.vault.delete(f"{rel_dir}/{old_path}")
            self.index.put_page(row)
        except VaultError as e:
            raise _ve(e)
        except PathTaken:
            raise WikiError(409, "wiki.exists", "a page already has this path")
        self.index.add_version(row["id"], row["rev"], text, who, source, False, self.clock())
        self._prune(row["id"])
        names_changed = (not old or old["title"] != row["title"] or old["aliases"] != row["aliases"]
                         or old["path"] != row["path"])
        self._relink(w["space"], None if names_changed else row["id"])
        if old and old["space"] != row["space"]:
            self._rag_drop(old)
        self._rag_push(row)
        return row

    def _prune(self, pid: str) -> None:
        vs = self.index.versions(pid)                 # newest first
        now = self.clock()
        keep, seen_days, drop = [], set(), []
        for v in vs:
            day = v["at"] // 86400
            if now - v["at"] <= RETAIN_ALL_DAYS * 86400:
                keep.append(v)
            elif day not in seen_days:
                seen_days.add(day)
                keep.append(v)
            else:
                drop.append(v["id"])
        drop += [v["id"] for v in keep[RETAIN_CAP:]]
        if drop:
            self.index.drop_versions(pid, drop)

    def _adopt_disk(self, w: Dict[str, Any], old: Dict[str, Any], text: str, who: str) -> Dict[str, Any]:
        """The file changed outside ERI: index it as the current page (a `scan` version)."""
        row, _f, _b = self._row_from(w, old["path"], text, old)
        row["rev"] = old["rev"] + 1
        self.index.put_page(row)
        self.index.add_version(row["id"], row["rev"], text, who or "scan", "scan", False, self.clock())
        self._relink(w["space"])
        self._rag_push(row)
        return row

    def _guard_disk(self, w: Dict[str, Any], old: Dict[str, Any], incoming: str, who: str) -> None:
        """Both survive: the disk text becomes the page, the incoming one a `conflict` version."""
        cur = self.vault.read(f"{wiki_dir(w['space'], w['slug'])}/{old['path']}")
        if cur is None or sha(cur[0]) == old["hash"]:
            return
        row = self._adopt_disk(w, old, cur[0], "")
        self.index.add_version(row["id"], row["rev"], incoming, who, "app", True, self.clock())
        raise WikiError(409, "wiki.conflict", "the page changed on disk; your text was kept as a conflict version",
                        {"page": public(row, w)})

    # ── pages: read ──────────────────────────────────────────────────────────
    def get_page(self, act, pid: str) -> Dict[str, Any]:
        row, w = self._page(act, pid)
        return public(row, w)

    def list_pages(self, act, space: Optional[str] = None, wiki: Optional[str] = None,
                   project: Optional[str] = None) -> List[Dict[str, Any]]:
        if project:
            return self.pages_for_project(act, project)
        out = []
        for w in self._readable_wikis(act, space):
            if wiki and w["slug"] != wiki:
                continue
            out += [public(p, w, body=False) for p in self.index.list_pages(w["space"], w["slug"])]
        return out

    def tree(self, act, space: str, slug: str) -> List[Dict[str, Any]]:
        w = self._wiki(act, space, slug)
        rows = self.index.list_pages(space, slug)
        nodes: Dict[str, Dict[str, Any]] = {}
        roots: List[Dict[str, Any]] = []

        def folder(path: str) -> Dict[str, Any]:
            if path not in nodes:
                n = {"id": None, "title": path.rsplit("/", 1)[-1], "path": path, "folder": True, "order": None,
                     "children": []}
                nodes[path] = n
                parent = path.rsplit("/", 1)[0] if "/" in path else ""
                (folder(parent)["children"] if parent else roots).append(n)
            return nodes[path]

        for p in rows:
            d = p["path"][:-3]
            is_index = d.endswith("/_index") or d == "_index"
            node_path = d[: -len("/_index")] if d.endswith("/_index") else ("" if d == "_index" else d)
            if is_index and node_path:
                n = folder(node_path)
                n.update(id=p["id"], title=p["title"], folder=False, order=p["order"], page_path=p["path"],
                         graph=p["graph"], type=p["type"])
            elif not is_index:
                n = {"id": p["id"], "title": p["title"], "path": d, "folder": False, "order": p["order"],
                     "page_path": p["path"], "graph": p["graph"], "type": p["type"], "children": []}
                nodes[d] = n
                parent = d.rsplit("/", 1)[0] if "/" in d else ""
                (folder(parent)["children"] if parent else roots).append(n)

        def key(n):
            return (n["order"] is None, n["order"] if n["order"] is not None else 0, fm.norm(n["title"]))

        def sort(ns):
            ns.sort(key=key)
            for n in ns:
                sort(n["children"])
        sort(roots)
        return roots

    # ── pages: create / update / move / delete ──────────────────────────────
    def _free_path(self, w: Dict[str, Any], directory: str, stem: str) -> str:
        base = f"{directory}/{stem}" if directory else stem
        n, cand = 1, f"{base}.md"
        while (self.index.page_by_path(w["space"], w["slug"], cand)
               or self.index.page_by_path(w["space"], w["slug"], f"{base}/_index.md")):
            n += 1
            cand = f"{base}-{n}.md"
            if n > 500:
                raise WikiError(409, "wiki.exists", "too many pages with this name")
        return cand

    def _ensure_folder(self, w: Dict[str, Any], parent: Dict[str, Any], who: str) -> str:
        """The folder a child of `parent` goes in; a leaf page `x.md` becomes `x/_index.md` first."""
        if parent["path"].endswith("/_index.md") or parent["path"] == "_index.md":
            return parent["path"][: -len("/_index.md")] if "/" in parent["path"] else ""
        d = parent["path"][:-3]
        new = f"{d}/_index.md"
        cur = self.vault.read(f"{wiki_dir(w['space'], w['slug'])}/{parent['path']}")
        front, body = fm.parse(cur[0]) if cur else ({"id": parent["id"]}, parent["body"])
        self._commit(None, w, new, front, body, parent, source="app", who=who, old_path=parent["path"],
                     rename_alias=False)
        return d

    def create_page(self, act, payload: Dict[str, Any], *, source: str = "app") -> Dict[str, Any]:
        space, slug = str(payload.get("space") or ""), str(payload.get("wiki") or "")
        who = getattr(act, "user_id", "")
        with self.lock:
            w = self._wiki(act, space, slug, write=True)
            title = re.sub(r"\s+", " ", str(payload.get("title") or "")).strip()[:200]
            if not title:
                raise WikiError(422, "wiki.bad_title", "title: 1-200 characters")
            body, slots = str(payload.get("body") or ""), []
            if payload.get("template"):
                body, slots = self._apply_template(w, str(payload["template"]), title, str(payload.get("date") or ""))
            directory = ""
            if payload.get("parent"):
                parent, _pw = self._page(act, str(payload["parent"]), write=True)
                if (parent["space"], parent["wiki"]) != (space, slug):
                    raise WikiError(422, "wiki.bad_parent", "the parent is in another wiki")
                directory = self._ensure_folder(w, parent, who)
            elif payload.get("directory"):
                try:
                    directory = clean_rel(str(payload["directory"]).strip("/"))
                except VaultError as e:
                    raise _ve(e)
            if directory.split("/")[0] in ("_assets", "_templates", "_views"):
                raise WikiError(422, "wiki.bad_path", "reserved folder")
            path = self._free_path(w, directory, fm.slugify(payload.get("slug") or title))
            front: Dict[str, Any] = {}
            row_over = self._front_from_payload(act, payload, w)
            front.update(row_over)
            if "graph" not in front and (w["graph"] == "exclude" or (w["graph"] == "auto" and w["kind"] == "reference")):
                front["graph"] = False
            front["title"] = title
            tmp_row, f2, _b = self._row_from(w, path, fm.render(front, body), None)
            f2 = self._stamp(w, f2, tmp_row)
            row = self._commit(act, w, path, f2, body, None, source=source, who=who)
        out = public(row, w)
        if slots:
            out["slots"] = slots
        return out

    def _front_from_payload(self, act, payload: Dict[str, Any], w: Dict[str, Any]) -> Dict[str, Any]:
        f: Dict[str, Any] = {}
        if "tags" in payload:
            f["tags"] = _tags(payload["tags"])
        if "aliases" in payload:
            f["aliases"] = _aliases(payload["aliases"])
        for k in ("type", "status"):
            if k in payload:
                f[k] = str(payload[k] or "")[:60]
        if "order" in payload:
            o = payload["order"]
            if o is not None and (not isinstance(o, int) or isinstance(o, bool)):
                raise WikiError(422, "wiki.bad_order", "order: an integer")
            f["order"] = o
        if "graph" in payload:
            if not isinstance(payload["graph"], bool):
                raise WikiError(422, "wiki.bad_graph", "graph: true or false")
            f["graph"] = payload["graph"]
        if "project_id" in payload:
            pr = payload["project_id"] or ""
            if pr and (not PROJECT_RE.match(str(pr)) or not self.access.project_readable(act, str(pr))):
                raise WikiError(404, "wiki.not_found", "project not found")
            if pr and not self.access.can(act, w["space"], str(pr), write=True):
                raise WikiError(403, "wiki.forbidden", "you cannot write in that project")   # a page is never hung on a project you only read
            f["project"] = pr
        if isinstance(payload.get("props"), dict):
            for k, v in payload["props"].items():
                if str(k) in fm.RESERVED:
                    continue
                if isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(x, (str, int, float, bool)) for x in v)):
                    f[str(k)[:60]] = v
        return f

    def update_page(self, act, pid: str, payload: Dict[str, Any], if_match: Any = None, *,
                    source: str = "app") -> Dict[str, Any]:
        who = getattr(act, "user_id", "")
        with self.lock:
            row, w = self._page(act, pid, write=True)
            want = _rev_of(if_match)
            if if_match is not None and (want is None or want != row["rev"]):
                raise WikiError(412, "wiki.stale", "the page changed; reload it", {"page": public(row, w)})
            cur = self.vault.read(f"{wiki_dir(w['space'], w['slug'])}/{row['path']}")
            front, body = fm.parse(cur[0]) if cur else ({}, row["body"])
            if "title" in payload:
                t = re.sub(r"\s+", " ", str(payload["title"] or "")).strip()[:200]
                if not t:
                    raise WikiError(422, "wiki.bad_title", "title: 1-200 characters")
                front["title"] = t
            new_body = str(payload["body"]) if "body" in payload else body
            front.update(self._front_from_payload(act, payload, w))
            incoming = fm.render(front, new_body)
            self._guard_disk(w, row, incoming, who)
            if "body" in payload or any(k in payload for k in ("title", "tags", "aliases", "type", "status", "order",
                                                                "graph", "project_id", "props")):
                row2 = self._commit(act, w, row["path"], front, new_body, row, source=source, who=who)
            else:
                row2 = row
        return public(row2, w)

    def edit_page(self, act, pid: str, op: Dict[str, Any], *, source: str = "assistant") -> Dict[str, Any]:
        """Assistant-shaped edits (SPEC §806.10): `append` text, or `replace_section` under a heading."""
        with self.lock:
            row, w = self._page(act, pid, write=True)
            body = row["body"]
            kind = op.get("op")
            if kind == "append":
                add = str(op.get("text") or "")
                if not add.strip():
                    raise WikiError(422, "wiki.bad_edit", "text: not empty")
                new = body.rstrip("\n") + "\n\n" + add.strip("\n") + "\n"
            elif kind == "replace_section":
                head, text = str(op.get("heading") or "").strip(), str(op.get("text") or "")
                lines = body.split("\n")
                hs = fm.headings(body)
                hit = next((h for h in hs if fm.norm(h["text"]) == fm.norm(head)), None)
                if not hit:
                    raise WikiError(404, "wiki.no_heading", "heading not found in this page")
                end = len(lines)
                for h in hs:
                    if h["line"] > hit["line"] and h["level"] <= hit["level"]:
                        end = h["line"]
                        break
                new = "\n".join(lines[: hit["line"] + 1] + ["", text.strip("\n"), ""] + lines[end:])
            else:
                raise WikiError(422, "wiki.bad_edit", "op: append | replace_section")
            return self.update_page(act, pid, {"body": new}, None, source=source)

    def move_page(self, act, pid: str, *, parent: Optional[str] = None, wiki: Optional[str] = None,
                  root: bool = False) -> Dict[str, Any]:
        """Change a page's place in the tree, or its home wiki (same space). Links are by id: nothing breaks."""
        who = getattr(act, "user_id", "")
        with self.lock:
            row, w = self._page(act, pid, write=True)
            dest = w
            if wiki and wiki != row["wiki"]:
                dest = self._wiki(act, row["space"], wiki, write=True)
            directory = ""
            if parent:
                par, _pw = self._page(act, parent, write=True)
                if (par["space"], par["wiki"]) != (dest["space"], dest["slug"]):
                    raise WikiError(422, "wiki.bad_parent", "the parent is in another wiki")
                subtree = self._subtree(row)
                if par["id"] in {p["id"] for p in subtree}:
                    raise WikiError(422, "wiki.bad_parent", "a page cannot move under itself")
                directory = self._ensure_folder(dest, par, who)
                row = self.index.get_page(pid) or row
            elif not root and dest is w:
                raise WikiError(422, "wiki.bad_move", "give a parent, a wiki, or root=true")
            moved = self._subtree(row)
            old_dir = row["path"][: -len("/_index.md")] if row["path"].endswith("/_index.md") else None
            leaf_stem = fm.slugify(row["title"])
            if old_dir is not None:
                stem = old_dir.rsplit("/", 1)[-1]
                new_dir = self._free_path(dest, directory, stem)[:-3]
                for p in moved:
                    suffix = p["path"][len(old_dir):]
                    self._relocate(p, dest, new_dir + suffix, who)
            else:
                new_path = self._free_path(dest, directory, leaf_stem)
                self._relocate(row, dest, new_path, who)
            self._relink(row["space"])
            return public(self.index.get_page(pid), dest)

    def duplicate_page(self, act, pid: str, title: Optional[str] = None, *, source: str = "app") -> Dict[str, Any]:
        """A copy of one page (never of its children), next to the original: same folder, same text, tags, type, status
        and plain properties; no aliases (they belong to the original's name) and a fresh id. Title defaults to «<title> (copy)»."""
        with self.lock:
            row, w = self._page(act, pid, write=True)
            front, body = self._front_body(row)
            t = re.sub(r"\s+", " ", str(title or "")).strip()[:200] or f"{row['title']} (copy)"[:200]
            directory = row["path"].rsplit("/", 1)[0] if "/" in row["path"] else ""
            if row["path"].endswith("/_index.md"):                   # a folder page lives one level up
                directory = directory.rsplit("/", 1)[0] if "/" in directory else ""
            parent = self.index.page_by_path(w["space"], w["slug"], f"{directory}/_index.md") if directory else None
            payload: Dict[str, Any] = {"space": w["space"], "wiki": w["slug"], "title": t, "body": body, "tags": list(row["tags"])}
            if parent and parent.get("deleted_at") is None:
                payload["parent"] = parent["id"]
            for k in ("type", "status"):
                if row.get(k):
                    payload[k] = row[k]
            if row.get("project_id"):
                payload["project_id"] = row["project_id"]
            extra = {k: v for k, v in (row.get("props") or {}).items() if k not in fm.RESERVED}
            if extra:
                payload["props"] = extra
            return self.create_page(act, payload, source=source)

    def _subtree(self, row: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not row["path"].endswith("/_index.md"):
            return [row]
        pre = row["path"][: -len("/_index.md")] + "/"
        return [p for p in self.index.list_pages(row["space"], row["wiki"]) if p["path"].startswith(pre)]

    def _relocate(self, row: Dict[str, Any], dest: Dict[str, Any], new_path: str, who: str) -> None:
        src_dir = wiki_dir(row["space"], row["wiki"])
        dst_dir = wiki_dir(dest["space"], dest["slug"])
        cur = self.vault.read(f"{src_dir}/{row['path']}")
        text = cur[0] if cur else fm.render({"id": row["id"], "title": row["title"]}, row["body"])
        try:
            self.vault.write(f"{dst_dir}/{new_path}", text)
            self.vault.delete(f"{src_dir}/{row['path']}")
        except VaultError as e:
            raise _ve(e)
        old_row = row
        row = dict(row, space=dest["space"], wiki=dest["slug"], path=new_path, updated=self.clock())
        self.index.put_page(row)
        if old_row["space"] != row["space"]:
            self._rag_drop(old_row)
        self._rag_push(row)

    def delete_page(self, act, pid: str) -> None:
        """A delete is a human act and goes to the wiki trash for 30 days (SPEC §806.10)."""
        with self.lock:
            row, w = self._page(act, pid, write=True)
            for p in self._subtree(row):
                self._trash_one(w, p)
            self._relink(row["space"])

    def _trash_one(self, w: Dict[str, Any], p: Dict[str, Any]) -> None:
        d = wiki_dir(p["space"], p["wiki"])
        cur = self.vault.read(f"{d}/{p['path']}")
        text = cur[0] if cur else fm.render({"id": p["id"], "title": p["title"]}, p["body"])
        self.vault.write(f"{d}/.trash/{p['id']}.md", text)
        self.vault.delete(f"{d}/{p['path']}")
        self.index.put_page(dict(p, deleted_at=self.clock()))
        self.index.set_links(p["id"], [])
        self._rag_drop(p)

    def trash(self, act, space: str, slug: str) -> List[Dict[str, Any]]:
        w = self._wiki(act, space, slug, write=True)
        self._purge_old(w)
        return [{"id": p["id"], "title": p["title"], "path": p["path"], "deleted_at": p["deleted_at"]}
                for p in self.index.list_pages(space, slug, deleted=True)]

    def restore_page(self, act, pid: str) -> Dict[str, Any]:
        with self.lock:
            row, w = self._page(act, pid, write=True, deleted=True)
            d = wiki_dir(row["space"], row["wiki"])
            cur = self.vault.read(f"{d}/.trash/{row['id']}.md")
            if cur is None:                       # the file went missing: the last version has the text
                vs = self.index.versions(row["id"], row["space"])
                v = self.index.get_version(row["id"], vs[0]["id"], row["space"]) if vs else None
                text = v["text"] if v else fm.render({"id": row["id"], "title": row["title"]}, row["body"])
            else:
                text = cur[0]
            path = row["path"]
            if self.index.page_by_path(row["space"], row["wiki"], path):
                path = self._free_path(w, path.rsplit("/", 1)[0] if "/" in path else "", fm.slugify(row["title"]))
            self.vault.write(f"{d}/{path}", text)
            self.vault.delete(f"{d}/.trash/{row['id']}.md")
            r2, _f, _b = self._row_from(w, path, text, dict(row, deleted_at=None))
            r2["rev"] = row["rev"] + 1
            self.index.put_page(r2)
            self.index.add_version(r2["id"], r2["rev"], text, getattr(act, "user_id", ""), "restore", False, self.clock())
            self._rag_push(r2)
            self._relink(row["space"])
            return public(r2, w)

    def purge_page(self, act, pid: str) -> None:
        with self.lock:
            row, w = self._page(act, pid, write=True, deleted=True)
            self.vault.delete(f"{wiki_dir(row['space'], row['wiki'])}/.trash/{row['id']}.md")
            self.index.delete_page(row["id"])

    def _purge_old(self, w: Dict[str, Any]) -> None:
        cut = self.clock() - TRASH_DAYS * 86400
        for p in self.index.list_pages(w["space"], w["slug"], deleted=True):
            if (p["deleted_at"] or 0) < cut:
                self.vault.delete(f"{wiki_dir(p['space'], p['wiki'])}/.trash/{p['id']}.md")
                self.index.delete_page(p["id"])

    # ── versions ─────────────────────────────────────────────────────────────
    def versions(self, act, pid: str) -> List[Dict[str, Any]]:
        row, _w = self._page(act, pid)
        return self.index.versions(row["id"], row["space"])

    def version(self, act, pid: str, vid: int) -> Dict[str, Any]:
        row, _w = self._page(act, pid)
        v = self.index.get_version(row["id"], int(vid), row["space"])
        if not v:
            raise WikiError(404, "wiki.not_found", "version not found")
        return v

    def diff(self, act, pid: str, a: int, b: Optional[int] = None) -> Dict[str, Any]:
        row, _w = self._page(act, pid)
        va = self.index.get_version(row["id"], int(a), row["space"])
        if not va:
            raise WikiError(404, "wiki.not_found", "version not found")
        if b is None:
            vb_text, vb_label = fm.render(*self._front_body(row)), "current"
        else:
            vb = self.index.get_version(row["id"], int(b), row["space"])
            if not vb:
                raise WikiError(404, "wiki.not_found", "version not found")
            vb_text, vb_label = vb["text"], str(vb["id"])
        lines = list(difflib.unified_diff(va["text"].splitlines(), vb_text.splitlines(),
                                          fromfile=f"v{va['id']}", tofile=vb_label, lineterm=""))
        return {"from": va["id"], "to": vb_label, "diff": "\n".join(lines)}

    def _front_body(self, row: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        cur = self.vault.read(f"{wiki_dir(row['space'], row['wiki'])}/{row['path']}")
        return fm.parse(cur[0]) if cur else ({"id": row["id"], "title": row["title"]}, row["body"])

    def restore_version(self, act, pid: str, vid: int) -> Dict[str, Any]:
        """One-click undo: the old text becomes a NEW revision (history is never rewritten)."""
        who = getattr(act, "user_id", "")
        with self.lock:
            row, w = self._page(act, pid, write=True)
            v = self.index.get_version(row["id"], int(vid), row["space"])
            if not v:
                raise WikiError(404, "wiki.not_found", "version not found")
            front, body = fm.parse(v["text"])
            front["id"] = row["id"]
            cur_front, _cb = self._front_body(row)
            self._guard_disk(w, row, v["text"], who)
            row2 = self._commit(act, w, row["path"], front, body, row, source="restore", who=who, rename_alias=False)
            del cur_front
        return public(row2, w)

    # ── links, backlinks, mentions ───────────────────────────────────────────
    def _can_see(self, act, row: Dict[str, Any], cache: Dict[Tuple[str, str], bool]) -> bool:
        k = (row["space"], row["wiki"])
        if k not in cache:
            w = self.index.get_wiki(*k)
            cache[k] = bool(w and self._can(act, w))
        return cache[k]

    def backlinks(self, act, pid: str) -> List[Dict[str, Any]]:
        row, _w = self._page(act, pid)
        cache: Dict[Tuple[str, str], bool] = {}
        out, seen = [], set()
        for ln in self.index.links_to(row["id"]):
            src = self.index.get_page(ln["src"])
            if not src or src.get("deleted_at") is not None or src["id"] in seen or not self._can_see(act, src, cache):
                continue
            seen.add(src["id"])
            out.append({"id": src["id"], "title": src["title"], "wiki": src["wiki"], "space": src["space"],
                        "kind": ln["kind"], "snippet": self._snippet(src["body"], row)})
        return out

    def outgoing(self, act, pid: str) -> List[Dict[str, Any]]:
        row, _w = self._page(act, pid)
        cache: Dict[Tuple[str, str], bool] = {}
        out = []
        for ln in self.index.links_from(row["id"]):
            t = self.index.get_page(ln["target_id"]) if ln["target_id"] else None
            ok = bool(t and t.get("deleted_at") is None and self._can_see(act, t, cache))
            out.append({"kind": ln["kind"], "target_text": ln["target_text"], "anchor": ln["anchor"],
                        "id": t["id"] if ok else None, "title": t["title"] if ok else None,
                        "resolved": ok})
        return out

    @staticmethod
    def _snippet(body: str, target: Dict[str, Any], width: int = 120) -> str:
        names = [target["title"], *target["aliases"]]
        for ln in body.split("\n"):
            low = ln.lower()
            if "[[" in ln and any(n.lower() in low for n in names):
                return ln.strip()[:width]
        for ln in body.split("\n"):
            if "[[" in ln:
                return ln.strip()[:width]
        return ""

    def unlinked_mentions(self, act, pid: str, semantic: bool = False) -> List[Dict[str, Any]]:
        row, _w = self._page(act, pid)
        out = self._lexical_mentions(act, row)
        if semantic and self.rag is not None:                       # opt-in: pages about the same thing, not naming it
            try:
                ids = self._rag_semantic(act, f"{row['title']}\n{row['body'][:300]}", 12)
            except Exception:                                       # noqa: BLE001
                ids = []
            linked = {ln["src"] for ln in self.index.links_to(row["id"])} | {m["id"] for m in out} | {row["id"]}
            cache: Dict[Tuple[str, str], bool] = {}
            for i in ids:
                p = self.index.get_page(i)
                if p and i not in linked and p.get("deleted_at") is None and self._can_see(act, p, cache):
                    out.append({"id": p["id"], "title": p["title"], "wiki": p["wiki"], "text": "", "semantic": True,
                                "snippet": p["body"][:120].replace("\n", " ")})
        return out

    def _lexical_mentions(self, act, row: Dict[str, Any]) -> List[Dict[str, Any]]:
        names = [n for n in {row["title"], *row["aliases"]} if len(n) >= 3]
        if not names:
            return []
        pat = re.compile(r"(?<!\w)(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?!\w)",
                         re.I)
        linked = {ln["src"] for ln in self.index.links_to(row["id"])}
        cache: Dict[Tuple[str, str], bool] = {}
        out = []
        for p in self.index.list_pages(row["space"]):
            if p["id"] == row["id"] or p["id"] in linked or not self._can_see(act, p, cache):
                continue
            for _no, ln in fm._code_free(p["body"]):
                clean = re.sub(r"!?\[\[[^\]]*\]\]", lambda m: " " * len(m.group(0)), ln)
                m = pat.search(clean)
                if m:
                    out.append({"id": p["id"], "title": p["title"], "wiki": p["wiki"], "text": m.group(1),
                                "snippet": ln.strip()[:120]})
                    break
        return out

    def link_mention(self, act, src_id: str, target_id: str, text: str) -> Dict[str, Any]:
        """One click: turn the first plain mention of `text` in `src` into `[[Target|text]]`."""
        tgt, _tw = self._page(act, target_id)
        with self.lock:
            src, w = self._page(act, src_id, write=True)
            if not text or len(text) > 200:
                raise WikiError(422, "wiki.bad_text", "text: the mention to link")
            pat = re.compile(r"(?<!\w)" + re.escape(text) + r"(?!\w)", re.I)
            lines, done = src["body"].split("\n"), False
            fenced = {no for no, _l in fm._code_free(src["body"])}
            for i, ln in enumerate(lines):
                if i not in fenced:
                    continue
                masked = re.sub(r"!?\[\[[^\]]*\]\]", lambda m: " " * len(m.group(0)), ln)
                m = pat.search(masked)
                if m:
                    shown = ln[m.start():m.end()]
                    lines[i] = ln[:m.start()] + f"[[{tgt['title']}|{shown}]]" + ln[m.end():]
                    done = True
                    break
            if not done:
                raise WikiError(404, "wiki.no_mention", "that mention is no longer in the page")
            return self.update_page(act, src_id, {"body": "\n".join(lines)}, None)

    # ── search ───────────────────────────────────────────────────────────────
    @staticmethod
    def parse_query(q: str) -> Dict[str, Any]:
        """Operators: `tag:` `path:` `file:` `type:` `status:` `prop:key[=value]`, quoted phrases, `-term`."""
        out: Dict[str, Any] = {"terms": [], "neg": [], "tag": [], "path": [], "file": [], "type": [], "status": [],
                               "prop": []}
        for m in re.finditer(r'(-?)(?:(tag|path|file|type|status|prop):)?(?:"([^"]*)"|(\S+))', q or ""):
            neg, op, quoted, word = m.group(1), m.group(2), m.group(3), m.group(4)
            val = (quoted if quoted is not None else word or "").strip()
            if not val:
                continue
            if op:
                out[op].append(val.lstrip("#").lower() if op == "tag" else val)
            elif neg:
                out["neg"].append(val.lower())
            else:
                out["terms"].append(val.lower())
        return out

    def search(self, act, q: str, *, space: Optional[str] = None, wiki: Optional[str] = None,
               project: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        pq = self.parse_query(q)
        if project:
            pool = [(p, self.index.get_wiki(p["space"], p["wiki"]) or {}) for p in self._project_pages(act, project)]
        else:
            pool = [(p, w) for w in self._readable_wikis(act, space) if not wiki or w["slug"] == wiki
                    for p in self.index.list_pages(w["space"], w["slug"])]
        scored: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        for p, w in pool:
            s = self._score(p, pq)
            if s is not None:
                scored[p["id"]] = (s, p)
        if self.semantic and pq["terms"] and len(scored) < limit:
            try:
                ids = self.semantic(act, " ".join(pq["terms"]), limit)
            except Exception:                                         # noqa: BLE001 — the box still works without it
                ids = []
            allowed = {p["id"]: p for p, _w in pool}
            for rank, i in enumerate(ids):
                if i in allowed and i not in scored:                  # re-filtered by the same scope rule
                    scored[i] = (0.5 - rank * 0.01, allowed[i])
        hits = sorted(scored.values(), key=lambda t: (-t[0], fm.norm(t[1]["title"])))[:limit]
        return [{"id": p["id"], "title": p["title"], "space": p["space"], "wiki": p["wiki"], "path": p["path"],
                 "tags": p["tags"], "score": round(s, 2), "snippet": self._hit_snippet(p, pq)} for s, p in hits]

    @staticmethod
    def _score(p: Dict[str, Any], pq: Dict[str, Any]) -> Optional[float]:
        title, body = p["title"].lower(), p["body"].lower()
        names = [a.lower() for a in p["aliases"]]
        if any(t not in [x.lower() for x in p["tags"]] and not any(x.lower().startswith(t + "/") for x in p["tags"])
               for t in pq["tag"]):
            return None
        if any(t.lower() not in p["path"].lower() for t in pq["path"]):
            return None
        if any(f.lower() not in p["path"].rsplit("/", 1)[-1].lower() for f in pq["file"]):
            return None
        if any(t.lower() != p["type"].lower() for t in pq["type"]) or any(t.lower() != p["status"].lower() for t in pq["status"]):
            return None
        for pr in pq["prop"]:
            k, _, v = pr.partition("=")
            if k not in p["props"] or (v and str(p["props"][k]).lower() != v.lower()):
                return None
        if any(n in title or n in body for n in pq["neg"]):
            return None
        score = 0.0
        for t in pq["terms"]:
            n_body = body.count(t)
            if t in title:
                score += 5
            if any(t in a for a in names):
                score += 4
            if n_body:
                score += min(3.0, 1 + n_body * 0.25)
            if not (t in title or n_body or any(t in a for a in names)):
                return None
        if not pq["terms"]:
            score = 1.0
        return score

    @staticmethod
    def _hit_snippet(p: Dict[str, Any], pq: Dict[str, Any], width: int = 140) -> str:
        body = p["body"]
        for t in pq["terms"]:
            i = body.lower().find(t)
            if i >= 0:
                a = max(0, i - 40)
                return re.sub(r"\s+", " ", body[a:a + width]).strip()
        return re.sub(r"\s+", " ", body[:width]).strip()

    # ── project hub (SPEC §806.4b, §809) ─────────────────────────────────────
    def _project_pages(self, act, project_id: str) -> List[Dict[str, Any]]:
        """Pages linked to the project (their own `project:` or their wiki's), that the caller may read,
        provided the caller may read the project itself. A link never grants access."""
        if not self.access.project_readable(act, project_id):
            return []
        wikis = {(w["space"], w["slug"]): w for w in self._readable_wikis(act)}
        out = []
        for (sp_, slug), w in wikis.items():
            for p in self.index.list_pages(sp_, slug):
                if p.get("project_id") == project_id or w.get("project_id") == project_id:
                    out.append(p)
        return out

    def pages_for_project(self, act, project_id: str) -> List[Dict[str, Any]]:
        if not PROJECT_RE.match(project_id or "") or not self.access.project_readable(act, project_id):
            raise WikiError(404, "wiki.not_found", "project not found")
        return [public(p, self.index.get_wiki(p["space"], p["wiki"]) or {}, body=False)
                for p in self._project_pages(act, project_id)]

    def count_for_project(self, act, project_id: str) -> int:
        return len(self.pages_for_project(act, project_id))

    # ── templates and daily pages ────────────────────────────────────────────
    def _template_text(self, w: Dict[str, Any], name: str) -> Optional[str]:
        n = fm.slugify(name)
        cur = self.vault.read(f"{wiki_dir(w['space'], w['slug'])}/_templates/{n}.md")
        if cur is not None:
            return cur[0]
        return BUILTIN_TEMPLATES.get(n)

    def list_templates(self, act, space: str, slug: str) -> List[Dict[str, Any]]:
        w = self._wiki(act, space, slug)
        out = {n: {"name": n, "builtin": True} for n in BUILTIN_TEMPLATES}
        pre = wiki_dir(space, slug) + "/_templates/"
        for p in self.vault.listing(wiki_dir(space, slug)):
            if p.startswith(pre) and p.endswith(".md"):
                n = p[len(pre):-3]
                if "/" not in n:
                    out[n] = {"name": n, "builtin": False}
        del w
        return sorted(out.values(), key=lambda t: t["name"])

    def save_template(self, act, space: str, slug: str, name: str, text: str, *, source: str = "app") -> Dict[str, Any]:
        with self.lock:
            self._wiki(act, space, slug, write=True)
            if source == "assistant" and _SECRET.search(text):
                raise WikiError(422, "wiki.secret", "the text looks like a secret or credential; not written")
            n = fm.slugify(name)
            if not n or len(text.encode("utf-8")) > MAX_PAGE_BYTES:
                raise WikiError(422, "wiki.bad_template", "name and text (at most 512 KiB)")
            self.vault.write(f"{wiki_dir(space, slug)}/_templates/{n}.md", text)
        return {"name": n, "builtin": False}

    def _apply_template(self, w: Dict[str, Any], name: str, title: str, date: str) -> Tuple[str, List[str]]:
        t = self._template_text(w, name)
        if t is None:
            raise WikiError(404, "wiki.no_template", "template not found")
        d = date if _DATE_RE.match(date or "") else _iso(self.clock())
        slots: List[str] = []

        def ask(m):
            slots.append(m.group(1).strip())
            return f"<!-- fill: {m.group(1).strip()} -->"
        t = re.sub(r"\{\{\s*ask:\s*([^}]*?)\s*\}\}", ask, t)
        t = t.replace("{{title}}", title).replace("{{date}}", d)
        return t, slots

    def daily_page(self, act, space: str, slug: str, date: str = "") -> Dict[str, Any]:
        d = date if _DATE_RE.match(date or "") else _iso(self.clock())
        with self.lock:
            w = self._wiki(act, space, slug, write=True)
            path = f"daily/{d}.md"
            row = self.index.page_by_path(space, slug, path)
            if row:
                return {**public(row, w), "created_now": False}
            body, _s = self._apply_template(w, "daily", d, d)
            out = self.create_page(act, {"space": space, "wiki": slug, "title": d, "slug": d, "directory": "daily",
                                         "body": body, "type": "daily", "tags": ["daily"]})
            return {**out, "created_now": True}

    def daily_view(self, act, pid: str) -> List[Dict[str, Any]]:
        """Read-only blocks (Journal, tasks, calendar) of a daily page, from the injected hook."""
        row, _w = self._page(act, pid)
        if row["type"] != "daily" or not self.daily_blocks or row["space"] != f"personal:{getattr(act, 'user_id', '')}":
            return []                                             # read-only blocks of the person's OWN diary only
        try:
            return list(self.daily_blocks(act, row["title"]))
        except Exception:                                             # noqa: BLE001
            return []

    # ── embeds (transclusion), permission-checked per reader ─────────────────
    def render(self, act, pid: str) -> Dict[str, Any]:
        row, w = self._page(act, pid)
        embeds: List[Dict[str, Any]] = []
        body = self._expand(act, row, row["body"], 0, {row["id"]}, embeds)
        return {"id": row["id"], "title": row["title"], "body": body, "embeds": embeds}

    def _expand(self, act, row: Dict[str, Any], body: str, depth: int, stack: set, embeds: List[Dict[str, Any]]) -> str:
        pages = {p["id"]: p for p in self.index.list_pages(row["space"])}
        nm = self._name_map(row["space"])
        cache: Dict[Tuple[str, str], bool] = {}
        lines, out = body.split("\n"), []
        fence = ""
        for ln in lines:
            m = fm._FENCE.match(ln)
            if m:
                tok = m.group(2)[0]
                fence = tok if not fence else ("" if fence == tok else fence)
            if fence or "![[" not in ln:
                out.append(ln)
                continue

            def sub(mm):
                target, anchor = mm.group(1).strip(), (mm.group(2) or "").strip()
                tid = self._resolve(nm, pages, target, row["wiki"])
                t = pages.get(tid) if tid else None
                if not t and os.path.splitext(target)[1].lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"):
                    embeds.append({"target": target, "state": "attachment"})
                    return f"> *attachment: {target}*"
                if not t or t.get("deleted_at") is not None:
                    embeds.append({"target": target, "state": "missing"})
                    return f"> *page not found: {target}*"
                if not self._can_see(act, t, cache):
                    embeds.append({"target": target, "state": "not_shared"})
                    return "> *not shared*"
                if t["id"] in stack or depth >= MAX_EMBED_DEPTH:
                    embeds.append({"target": target, "id": t["id"], "state": "cycle"})
                    return f"> *{t['title']} (embedded already)*"
                text = fm.section(t["body"], anchor) if anchor else t["body"]
                if text is None:
                    embeds.append({"target": target, "id": t["id"], "state": "no_heading"})
                    return f"> *no heading «{anchor}» in {t['title']}*"
                text = self._expand(act, t, text, depth + 1, stack | {t["id"]}, embeds)
                embeds.append({"target": target, "id": t["id"], "state": "ok"})
                return "\n".join(["> **" + t["title"] + "**"] + ["> " + x for x in text.strip("\n").split("\n")])
            out.append(re.sub(r"!\[\[([^\[\]\n|#]+?)(?:#([^\[\]\n|]*))?(?:\|[^\[\]\n]*)?\]\]", sub, ln))
        return "\n".join(out)

    # ── views: a table of pages by property (SPEC §806.5, Bases without formulas) ─
    def query(self, act, *, space: Optional[str] = None, wiki: Optional[str] = None, filters: Optional[Dict[str, Any]] = None,
              sort: str = "title", desc: bool = False, columns: Optional[List[str]] = None, limit: int = 200) -> Dict[str, Any]:
        filters = filters or {}
        cols = [c for c in (columns or ["title", "type", "status", "tags", "updated"])][:12]
        rows = []
        for w in self._readable_wikis(act, space):
            if wiki and w["slug"] != wiki:
                continue
            for p in self.index.list_pages(w["space"], w["slug"]):
                ok = True
                for k, v in filters.items():
                    have = self._cell(p, k)
                    if isinstance(have, list):
                        ok = ok and str(v).lower() in [str(x).lower() for x in have]
                    else:
                        ok = ok and str(have).lower() == str(v).lower()
                if ok:
                    rows.append(p)
        rows.sort(key=lambda p: (str(self._cell(p, sort)).lower()), reverse=desc)
        return {"columns": cols, "rows": [{"id": p["id"], "wiki": p["wiki"], "cells": {c: self._cell(p, c) for c in cols}}
                                          for p in rows[:limit]]}

    @staticmethod
    def _cell(p: Dict[str, Any], key: str) -> Any:
        if key in ("title", "type", "status", "tags", "aliases", "updated", "created", "path", "wiki", "project_id"):
            return p.get(key) or ("" if key not in ("tags", "aliases") else [])
        return p["props"].get(key, "")

    def save_view(self, act, space: str, slug: str, name: str, spec: Dict[str, Any]) -> Dict[str, Any]:
        self._wiki(act, space, slug, write=True)
        n = fm.slugify(name)
        front: Dict[str, Any] = {"sort": str(spec.get("sort") or "title"), "desc": bool(spec.get("desc")),
                                 "columns": [str(c)[:60] for c in (spec.get("columns") or [])][:12]}
        for k, v in (spec.get("filters") or {}).items():
            front[f"filter.{str(k)[:60]}"] = str(v)[:200]
        self.vault.write(f"{wiki_dir(space, slug)}/_views/{n}.view.yml", "\n".join(fm.dump_front(front)) + "\n")
        return {"name": n}

    def list_views(self, act, space: str, slug: str) -> List[Dict[str, Any]]:
        self._wiki(act, space, slug)
        pre = wiki_dir(space, slug) + "/_views/"
        out = []
        for p in self.vault.listing(wiki_dir(space, slug)):
            if p.startswith(pre) and p.endswith(".view.yml"):
                cur = self.vault.read(p)
                f = fm.parse_front(cur[0].split("\n")) if cur else {}
                out.append({"name": p[len(pre):-len(".view.yml")], "sort": f.get("sort", "title"),
                            "desc": bool(f.get("desc")), "columns": f.get("columns") or [],
                            "filters": {k[7:]: v for k, v in f.items() if k.startswith("filter.")}})
        return out

    def run_view(self, act, space: str, slug: str, name: str) -> Dict[str, Any]:
        v = next((x for x in self.list_views(act, space, slug) if x["name"] == fm.slugify(name)), None)
        if not v:
            raise WikiError(404, "wiki.not_found", "view not found")
        return self.query(act, space=space, wiki=slug, filters=v["filters"], sort=v["sort"], desc=v["desc"],
                          columns=v["columns"] or None)

    # ── scan / rebuild: the files are the truth ──────────────────────────────
    def scan(self, act, space: str, slug: str, *, force: bool = False) -> Dict[str, Any]:
        """Reconcile the index with the vault for one wiki: new/changed/moved/removed files.
        `force` re-reads every file (`wiki rebuild`)."""
        with self.lock:
            w0 = self.index.get_wiki(space, slug)
            if w0 is not None:
                w = self._wiki(act, space, slug, write=True)
            else:
                if not self.access.can(act, space, None, write=True):
                    raise WikiError(404, "wiki.not_found", "wiki not found")
                w = self._discover_wiki(space, slug)
            return self._scan(w, force=force)

    def _discover_wiki(self, space: str, slug: str) -> Dict[str, Any]:
        d = wiki_dir(space, slug)
        cfg = self.vault.read(f"{d}/.wiki.yml")
        if cfg is None and not any(True for _ in self.vault.listing(d)):
            raise WikiError(404, "wiki.not_found", "wiki not found")
        w = self._wiki_from_cfg(space, slug, cfg[0] if cfg else "")
        self.index.put_wiki(w)
        return w

    def _wiki_from_cfg(self, space: str, slug: str, text: str) -> Dict[str, Any]:
        f = fm.parse_front(text.split("\n")) if text else {}
        now = self.clock()
        kind = f.get("kind") if f.get("kind") in KINDS else "custom"
        pr = str(f.get("project") or "")
        return {"space": space, "slug": slug, "title": str(f.get("title") or slug)[:120], "kind": kind,
                "icon": str(f.get("icon") or "")[:8],
                "graph": f.get("graph") if f.get("graph") in GRAPH_POLICIES else "auto",
                "project_id": pr if PROJECT_RE.match(pr) else None, "meta": {}, "created": now, "updated": now}

    def _scan(self, w: Dict[str, Any], *, force: bool) -> Dict[str, Any]:
        d = wiki_dir(w["space"], w["slug"])
        cfg = self.vault.read(f"{d}/.wiki.yml")
        if cfg is not None:
            fresh = self._wiki_from_cfg(w["space"], w["slug"], cfg[0])
            fresh["created"] = w["created"]
            fresh["meta"] = w.get("meta") or {}            # the store record (SPEC 1001, W2) lives only in the index
            self.index.put_wiki(fresh)
            w = fresh
        files = pages_in(self.vault.listing(d), d)
        existing = {p["path"]: p for p in self.index.list_pages(w["space"], w["slug"])}
        by_id = {p["id"]: p for p in self.index.list_pages(w["space"])}
        stats = {"added": 0, "changed": 0, "moved": 0, "removed": 0, "unchanged": 0}
        seen_ids = set()
        for rel in files:
            cur = self.vault.read(f"{d}/{rel}")
            if cur is None:
                continue
            text, h = cur[0], sha(cur[0])
            old = existing.get(rel)
            if old and old["hash"] == h and not force:
                stats["unchanged"] += 1
                seen_ids.add(old["id"])
                continue
            front, body = fm.parse(text)
            fid = str(front.get("id") or "")
            moved_from = None
            if not old and _ULID_RE.match(fid) and fid in by_id and by_id[fid]["wiki"] == w["slug"]:
                old, moved_from = by_id[fid], by_id[fid]["path"]
            if _ULID_RE.match(fid) and not (old and old["id"] == fid):
                held = self.index.get_page(fid)                         # an id owned elsewhere is never adopted (SEC V6-C1)
                if held and (held["space"], held["wiki"]) != (w["space"], w["slug"]):
                    front.pop("id", None)
                    fid = ""
            if old and not moved_from and _ULID_RE.match(fid) and fid != old["id"]:
                self.index.put_page(dict(old, deleted_at=self.clock()))   # another page now lives at this path
                old = None
            row, f2, _b = self._row_from(w, rel, text, old)
            if row["id"] in seen_ids:                                   # two files claim one id: the second gets a new one
                row["id"] = self._new_id()
                f2["id"] = row["id"]
                text = fm.render(self._stamp(w, f2, row), body)
                row["hash"] = sha(text)
                self.vault.write(f"{d}/{rel}", text)
            elif row["id"] != fid:                                       # an external file without a usable id: stamp it
                f2 = self._stamp(w, f2, row)
                text = fm.render(f2, body)
                row["hash"], row["size"] = sha(text), len(text.encode("utf-8"))
                self.vault.write(f"{d}/{rel}", text)
            try:
                self.index.put_page(row)
            except (PathTaken, IdTaken):
                continue
            seen_ids.add(row["id"])
            self._rag_push(row)
            self.index.add_version(row["id"], row["rev"], text, "", "scan" if old else "import", False, self.clock())
            self._prune(row["id"])
            stats["moved" if moved_from else ("changed" if old else "added")] += 1
        for rel, p in existing.items():
            if p["id"] not in seen_ids and rel not in files:
                self.index.put_page(dict(p, deleted_at=self.clock()))     # a vanished file lands in the trash, restorable
                self.index.set_links(p["id"], [])
                self._rag_drop(p)
                stats["removed"] += 1
        self._purge_old(w)
        self._relink(w["space"])
        return stats

    # ── background reconciliation (SPEC §806.3: «every few minutes and on demand») ──
    def scan_all(self, resync: bool = False) -> Dict[str, int]:
        """Reconcile every indexed wiki with the vault (external edits, moves, removals). No actor: a system job."""
        totals: Dict[str, int] = {}
        for w in self.index.list_wikis():
            try:
                with self.lock:
                    for k, v in self._scan(w, force=False).items():
                        totals[k] = totals.get(k, 0) + v
                    if resync:
                        for p in self.index.list_pages(w["space"], w["slug"]):
                            self._rag_push(p)
            except Exception:                                         # noqa: BLE001 — one broken wiki never stops the rest
                totals["errors"] = totals.get("errors", 0) + 1
        return totals
