#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Import SiYuan notebooks into the native wiki (SPEC §806.10, W8), keeping the hierarchy, dates, images and ids.

WHY THIS EXISTS
---------------
The built-in `POST /v1/wiki/wikis/{space}/{slug}/import-siyuan` route is a one-shot: it is not idempotent (a second
run lands under `imported-<date>/`), carries no images, no SiYuan id and no order. This script is the complete,
re-runnable version, so the SiYuan container can be retired once everything lives in the wiki.

HOW IT WORKS
------------
* SiYuan is read through an allow-list of READ-ONLY endpoints (`READ_ONLY_ENDPOINTS`); nothing else can be called.
* Every document becomes a page with a **deterministic ULID** derived from its SiYuan id, so a re-run finds the same
  pages. The SiYuan id is kept as `source_id` in the front matter; `source_updated` and `source_sha` (hash of the
  converted body) tell a re-run whether SiYuan changed and whether someone edited the page in ERI meanwhile.
* A document with children becomes `<slug>/_index.md` (a page that is also a folder, SPEC §806.4); order comes from
  `listDocsByPath` (the order SiYuan shows) as `order:`.
* Writes go through the wiki API only (`/v1/internal/wiki/...`, as a person, with that person's permissions): new pages
  and images travel in the same zip the `import` route reads, so the service writes and indexes them under its lock.
  Changed pages are updated with `PUT /page/{id}` and `If-Match`; a page edited in ERI since the import is never
  overwritten (reported as `diverged`).
* Dry run is the default. `--apply` writes. Every applied run writes a manifest (`<state-dir>/<run>.json`) listing the
  page ids it created; `rollback` deletes exactly those.
* Heavy runs can be gated: `--night` (22:00-06:30, never 02:20-04:30), `--max-load`, `--min-avail-gb`, checked
  before every batch; a failed gate waits, it never skips.

Usage (see docs and PLAN):  siyuan_to_wiki.py plan|import|verify|rollback --notebook NAME ...
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "mem0-api"))
from wikilib import fm  # noqa: E402  (front matter writer/reader shared with the server, so the files are byte-compatible)

READ_ONLY_ENDPOINTS = frozenset({
    "/api/system/version", "/api/notebook/lsNotebooks", "/api/query/sql", "/api/export/exportMdContent",
    "/api/filetree/listDocsByPath", "/api/file/getFile",
})
ASSET_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"}      # what the wiki serves (no svg: it can carry script)
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
SY_ID = r"\d{14}-[a-z0-9]{7}"
REFERENCE_PAGES = 100            # a top-level folder with more pages than this is a manual (SPEC §808.4 rule 3)
ZIP_PAGES = 150                  # pages per request
ZIP_BYTES = 20 * 1024 * 1024     # the server refuses a zip above 32 MiB
SOURCE_KEYS = ("source", "source_id", "source_box", "source_hpath", "source_updated", "source_sha")

# Where each notebook goes unless --map says otherwise: notebook name -> (space, slug, kind). Names are matched
# case-insensitively; a notebook without a rule is skipped with a message (never guessed). The defaults are
# example names: pass your own with --map (a person's space is `personal:<user id>`).
DEFAULT_MAP = {
    "notes": ("shared:household", "notes", "server"),
    "projects": ("personal:alice", "projects", "custom"),
    "home": ("shared:household", "home", "home"),
}


class ImportError_(RuntimeError):
    pass


# ── pure helpers (tested) ─────────────────────────────────────────────────────

def parse_sy_time(s: str) -> str:
    """`20260817054253` -> `2026-08-17T05:42:53` ('' when malformed)."""
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})", str(s or ""))
    return "{}-{}-{}T{}:{}:{}".format(*m.groups()) if m else ""


def _b32(n: int, width: int) -> str:
    out = ""
    for _ in range(width):
        out = CROCKFORD[n & 31] + out
        n >>= 5
    return out


def det_ulid(source_id: str, created: str, box: str = "") -> str:
    """A stable ULID: 48-bit time from the document's creation, 80 random bits from a hash of its SiYuan id."""
    try:
        ms = int(dt.datetime.strptime(created, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    except ValueError:
        ms = 0
    h = int.from_bytes(hashlib.sha256(f"siyuan:{box}:{source_id}".encode()).digest()[:10], "big")
    return _b32(ms & ((1 << 48) - 1), 10) + _b32(h, 16)


def sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _fences(lines: List[str]) -> List[bool]:
    """True for every line inside a fenced code block (the fence lines themselves count as inside)."""
    inside, fence, out = False, "", []
    for ln in lines:
        m = re.match(r"^\s{0,3}(```+|~~~+)", ln)
        if m and (not inside or m.group(1)[0] == fence):
            fence = m.group(1)[0] if not inside else ""
            inside = not inside
            out.append(True)
        else:
            out.append(inside)
    return out


def _outside_code(line: str, fn: Callable[[str], str]) -> str:
    """Apply `fn` to the parts of a line that are not inline code."""
    return "".join(p if i % 2 else fn(p) for i, p in enumerate(re.split(r"(`[^`\n]*`)", line)))


_IMG = re.compile(r"(!?\[[^\]]*\])\(\s*<?assets/([^)>\s]+)>?(\s+\"[^\"]*\")?\s*\)")
_BLOCK_REF = re.compile(r"\(\(\s*(" + SY_ID + r")\s+(?:\"([^\"]*)\"|'([^']*)')\s*\)\)")
_SY_LINK = re.compile(r"\[([^\]]*)\]\(siyuan://blocks/(" + SY_ID + r")[^)]*\)")
_IAL = re.compile(r"^\{:\s[^}]*\}\s*$")
_IAL_INLINE = re.compile(r"\{:\s[^}]*\}")


def strip_export_front(md: str) -> Tuple[Dict[str, str], str]:
    """SiYuan's `exportMdContent` starts with `title/date/lastmod` front matter: parse and drop it."""
    lines, body = fm.split(md)
    if lines is None:
        return {}, md
    meta = {k: str(v) for k, v in fm.parse_front(lines).items() if not isinstance(v, fm.Raw)}
    return meta, body


def convert_markdown(md: str, title: str, *, page_dir: str, resolve_ref: Callable[[str], Optional[Tuple[str, str]]],
                     asset_ok: Callable[[str], bool]) -> Tuple[str, Dict[str, Any]]:
    """SiYuan export -> wiki body. Returns (body, facts).

    * drops the export front matter and a leading `# <title>` that repeats the page title;
    * removes U+200B around inline code and kramdown attribute lines (`{: id=...}`);
    * `((id "text"))` and `[text](siyuan://blocks/id)` -> `[[id:<ULID>|text]]` when the target was imported (the id form is
      exact even when titles repeat), else the plain text, counted in `facts["broken_refs"]`;
    * `![](assets/x.png)` -> a path relative to the page (`../../_assets/siyuan/x.png`); an asset that cannot be imported
      (type not served, missing) keeps its original text and is listed in `facts["bad_assets"]`.
    Code blocks and inline code are never rewritten. `page_dir` is the page's folder inside the wiki ('' = root)."""
    _meta, body = strip_export_front(md)
    body = body.replace("\u200b", "")
    lines = body.split("\n")
    inside = _fences(lines)
    facts: Dict[str, Any] = {"assets": [], "bad_assets": [], "refs": 0, "broken_refs": [], "h1_dropped": False}
    up = "../" * len([p for p in page_dir.split("/") if p])

    def img(m: "re.Match[str]") -> str:
        name = urllib.parse.unquote(m.group(2))
        if os.path.splitext(name)[1].lower() not in ASSET_EXT or not asset_ok(name):
            facts["bad_assets"].append(name)
            return m.group(0)
        if name not in facts["assets"]:
            facts["assets"].append(name)
        return f"{m.group(1)}({up}_assets/siyuan/{urllib.parse.quote(name)}{m.group(3) or ''})"

    def ref_to(block_id: str, text: str) -> str:
        r = resolve_ref(block_id)
        facts["refs"] += 1
        if not r:
            facts["broken_refs"].append(block_id)
            return text
        return f"[[id:{r[0]}|{text or r[1]}]]"

    def conv(part: str) -> str:
        part = _BLOCK_REF.sub(lambda m: ref_to(m.group(1), m.group(2) or m.group(3) or ""), part)
        part = _SY_LINK.sub(lambda m: ref_to(m.group(2), m.group(1)), part)
        part = _IMG.sub(img, part)
        return _IAL_INLINE.sub("", part)

    out: List[str] = []
    for ln, code in zip(lines, inside):
        if code:
            out.append(ln)
        elif _IAL.match(ln):
            continue
        else:
            out.append(_outside_code(ln, conv))
    text = "\n".join(out).strip("\n")
    first, _, rest = text.partition("\n")
    if first.strip() == f"# {title}".strip():
        text, facts["h1_dropped"] = rest.lstrip("\n"), True
    return text.rstrip() + "\n", facts


def norm_len(text: str) -> int:
    """Length of the text with Markdown noise and whitespace removed: what the length-diff check compares."""
    t = re.sub(r"\[\[id:[0-9A-Z]{26}\|([^\]]*)\]\]", r"\1", text)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    return len(re.sub(r"[\s#*_`>|\\-]+", "", t.replace("\u200b", "")))


def build_nodes(docs: List[Dict[str, Any]], order: Dict[str, int]) -> Dict[str, Dict[str, Any]]:
    """{id: node} from SiYuan rows (`path` is `/<parentId>/<id>.sy`). `parent` is the parent's id or ''."""
    nodes: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        parts = [p for p in str(d["path"]).split("/") if p]
        pid = parts[-2] if len(parts) > 1 else ""
        nodes[d["id"]] = dict(d, parent=pid, children=[], title=(d.get("content") or "").strip() or "Untitled")
    for n in nodes.values():
        if n["parent"] in nodes:
            nodes[n["parent"]]["children"].append(n["id"])
        else:
            n["parent"] = ""
    for n in nodes.values():
        n["children"].sort(key=lambda c: (order.get(c, 10 ** 9), c))
    return nodes


def roots_of(nodes: Dict[str, Dict[str, Any]]) -> List[str]:
    return sorted((i for i, n in nodes.items() if not n["parent"]), key=lambda i: nodes[i].get("order", 10 ** 9))


def subtree(nodes: Dict[str, Dict[str, Any]], root: str) -> List[str]:
    out, stack = [], [root]
    while stack:
        i = stack.pop()
        out.append(i)
        stack.extend(reversed(nodes[i]["children"]))
    return out


def layout(nodes: Dict[str, Dict[str, Any]], ids: List[str], base: str = "") -> Dict[str, str]:
    """Vault path (`a/b/_index.md`, `a/b/leaf.md`) of every node in `ids`, siblings kept unique. `ids` is one tree
    (its roots have no parent inside `ids`)."""
    inside = set(ids)
    paths: Dict[str, str] = {}

    def place(i: str, directory: str, taken: set) -> None:
        n = nodes[i]
        stem = fm.slugify(n["title"], "page")[:80] or "page"
        cand, k = stem, 2
        while cand.lower() in taken or cand.startswith("_"):
            cand, k = f"{stem}-{k}", k + 1
        taken.add(cand.lower())
        kids = [c for c in n["children"] if c in inside]
        here = f"{directory}{cand}"
        if kids:
            paths[i] = f"{here}/_index.md"
            sib: set = set()
            for c in kids:
                place(c, f"{here}/", sib)
        else:
            paths[i] = f"{here}.md"

    top: set = set()
    for i in ids:
        if nodes[i]["parent"] not in inside:
            place(i, base, top)
    return paths


def split_reference_roots(nodes: Dict[str, Dict[str, Any]], threshold: int = 0,
                          explicit: Tuple[str, ...] = ()) -> List[str]:
    """Top-level documents that get their own reference wiki: the ones named explicitly (`--reference-root`) and, only when
    `threshold` > 0 (`--auto-reference`), those whose subtree has more pages than that. Off by default: a big folder of
    generated server documents is not a manual."""
    out = []
    for r in roots_of(nodes):
        if r in explicit or (threshold and len(subtree(nodes, r)) > threshold):
            out.append(r)
    return out


def bulk_roots(nodes: Dict[str, Dict[str, Any]], threshold: int = REFERENCE_PAGES) -> List[str]:
    """Top-level documents with more than `threshold` pages under them. The graph keeps them out today (SPEC §808.4 rule 3,
    evaluated at snapshot time on SiYuan); on a native page the same decision has to be written down as `graph: false`."""
    return [r for r in roots_of(nodes) if len(subtree(nodes, r)) > threshold]


def render_page(node: Dict[str, Any], page_id: str, body: str, *, reference: bool, order: int,
                tags: List[str], aliases: List[str], project: str = "", graph_off: bool = False) -> str:
    front: Dict[str, Any] = {"id": page_id, "title": node["title"]}
    c, u = parse_sy_time(node.get("created", "")), parse_sy_time(node.get("updated", ""))
    if c:
        front["created"] = c[:10]
    if u:
        front["updated"] = u[:10]
    if tags:
        front["tags"] = tags
    if aliases:
        front["aliases"] = aliases
    if reference:
        front["type"] = "reference"
    if reference or graph_off:
        front["graph"] = False
    if project:
        front["project"] = project
    front["order"] = order
    front["source"] = "siyuan"
    front["source_id"] = node["id"]
    front["source_box"] = node.get("box", "")
    front["source_hpath"] = node.get("hpath", "")
    front["source_updated"] = u
    front["source_sha"] = sha16(body)
    if reference:
        front["import_kind"] = "manual"
    return fm.render(front, body)


def sy_tags(raw: str) -> List[str]:
    return [t for t in re.split(r"[\s,#]+", raw or "") if t]


def in_night_window(now: dt.datetime) -> bool:
    """22:00-06:30, and never 02:20-04:30 (backups and the SiYuan-neighbour jobs)."""
    m = now.hour * 60 + now.minute
    if 2 * 60 + 20 <= m < 4 * 60 + 30:
        return False
    return m >= 22 * 60 or m < 6 * 60 + 30


def read_gate() -> Tuple[float, float]:
    load = float(open("/proc/loadavg").read().split()[0])
    avail = 0.0
    for ln in open("/proc/meminfo"):
        if ln.startswith("MemAvailable:"):
            avail = int(ln.split()[1]) / 1048576.0
    return load, avail


def gate_ok(*, night: bool, max_load: float, min_avail_gb: float, now: Optional[dt.datetime] = None,
            sample: Callable[[], Tuple[float, float]] = read_gate) -> Tuple[bool, str]:
    now = now or dt.datetime.now()
    if night and not in_night_window(now):
        return False, f"outside the night window ({now:%H:%M})"
    load, avail = sample()
    if load > max_load:
        return False, f"load {load:.1f} > {max_load}"
    if avail < min_avail_gb:
        return False, f"available memory {avail:.1f} GB < {min_avail_gb}"
    return True, "ok"


# ── SiYuan (read-only) and the wiki API ───────────────────────────────────────

class SiYuan:
    def __init__(self, url: str, token: str, assets_dir: str = "", opener: Optional[Callable[..., Any]] = None):
        self.url, self.token, self.assets_dir = url.rstrip("/"), token, assets_dir
        self.opener = opener or urllib.request.urlopen

    def call(self, path: str, body: Dict[str, Any]) -> Any:
        if path not in READ_ONLY_ENDPOINTS:
            raise ImportError_(f"refused: {path} is not on the read-only allow-list")
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(),
                                     {"Authorization": f"Token {self.token}", "Content-Type": "application/json"})
        d = json.load(self.opener(req, timeout=120))
        if d.get("code") != 0:
            raise ImportError_(f"SiYuan {path}: {d.get('msg')}")
        return d.get("data")

    def notebooks(self) -> List[Dict[str, Any]]:
        return self.call("/api/notebook/lsNotebooks", {})["notebooks"]

    def docs(self, box: str) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        while True:
            stmt = ("SELECT id, box, hpath, path, content, created, updated, alias, tag, ial FROM blocks "
                    f"WHERE type='d' AND box='{box}' ORDER BY id LIMIT 500 OFFSET {len(rows)}")
            page = self.call("/api/query/sql", {"stmt": stmt}) or []
            rows += page
            if len(page) < 500:
                return rows

    def order(self, box: str, nodes: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
        """Position of each document among its siblings, as SiYuan lists them."""
        out: Dict[str, int] = {}
        paths = {"/"} | {n["path"][:-3] for n in nodes.values() if n["children"]}
        for p in sorted(paths):
            files = (self.call("/api/filetree/listDocsByPath", {"notebook": box, "path": p}) or {}).get("files") or []
            for k, f in enumerate(files, 1):
                out[f["id"]] = k
        return out

    def export(self, doc_id: str) -> str:
        return (self.call("/api/export/exportMdContent", {"id": doc_id}) or {}).get("content") or ""

    def asset(self, name: str) -> Optional[bytes]:
        if self.assets_dir:
            p = os.path.join(self.assets_dir, name)
            if os.path.dirname(os.path.realpath(p)) != os.path.realpath(self.assets_dir):
                return None
            return open(p, "rb").read() if os.path.isfile(p) else None
        req = urllib.request.Request(self.url + "/api/file/getFile", json.dumps({"path": f"/data/assets/{name}"}).encode(),
                                     {"Authorization": f"Token {self.token}", "Content-Type": "application/json"})
        try:
            return self.opener(req, timeout=120).read()
        except urllib.error.HTTPError:
            return None


class WikiApi:
    def __init__(self, base: str, token: str, as_user: str, opener: Optional[Callable[..., Any]] = None):
        self.base, self.token, self.as_user = base.rstrip("/"), token, as_user
        self.opener = opener or urllib.request.urlopen

    def req(self, method: str, path: str, *, data: Any = None, raw: Optional[bytes] = None,
            params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Any]:
        q = {"as_user": self.as_user, **(params or {})}
        url = f"{self.base}{urllib.parse.quote(path, safe='/:')}?{urllib.parse.urlencode(q)}"
        body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
        h = {"Authorization": f"Bearer {self.token}", **(headers or {})}
        if data is not None:
            h["Content-Type"] = "application/json"
        try:
            r = self.opener(urllib.request.Request(url, body, h, method=method), timeout=300)
            raw_out = r.read()
            code = r.status
        except urllib.error.HTTPError as e:
            raw_out, code = e.read(), e.code
        try:
            return code, json.loads(raw_out) if raw_out else None
        except ValueError:
            return code, raw_out

    def ok(self, *a: Any, **k: Any) -> Any:
        code, d = self.req(*a, **k)
        if code >= 400:
            raise ImportError_(f"wiki API {a[0]} {a[1]}: HTTP {code} {str(d)[:200]}")
        return d

    def ensure_wiki(self, space: str, slug: str, title: str, kind: str, graph: str) -> bool:
        have = {(w["space"], w["slug"]) for w in self.ok("GET", "/wikis")["wikis"]}
        if (space, slug) in have:
            return False
        self.ok("POST", "/wikis", data={"space": space, "slug": slug, "title": title, "kind": kind, "graph": graph})
        return True

    def pages(self, space: str, slug: str) -> List[Dict[str, Any]]:
        return self.ok("GET", "/pages", params={"space": space, "wiki": slug})["pages"]


def zip_bytes(entries: List[Tuple[str, bytes]]) -> bytes:
    """A zip the import route reads. Everything sits under one wrapper folder: the route strips a single common root,
    so without the wrapper a batch that happens to share one top folder would lose it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, blob in entries:
            z.writestr("w/" + name, blob)
    return buf.getvalue()


def batches(items: List[Tuple[str, bytes]], max_items: int, max_bytes: int) -> List[List[Tuple[str, bytes]]]:
    out: List[List[Tuple[str, bytes]]] = []
    cur: List[Tuple[str, bytes]] = []
    size = 0
    for it in items:
        if cur and (len(cur) >= max_items or size + len(it[1]) > max_bytes):
            out.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += len(it[1])
    if cur:
        out.append(cur)
    return out


# ── the import itself ─────────────────────────────────────────────────────────

class Importer:
    def __init__(self, sy: SiYuan, wiki: WikiApi, *, apply: bool, state_dir: str, log: Callable[[str], None] = print,
                 gate: Optional[Callable[[], None]] = None, project_map: Optional[Dict[str, str]] = None,
                 sleep: Callable[[float], None] = time.sleep, pause: float = 0.0, run_id: str = ""):
        self.sy, self.wiki, self.apply, self.state_dir, self.log = sy, wiki, apply, state_dir, log
        self.gate, self.project_map, self.sleep, self.pause = gate or (lambda: None), project_map or {}, sleep, pause
        self.run_id = run_id or time.strftime("%Y%m%d-%H%M%S")
        self.manifest: Dict[str, Any] = {"run": self.run_id, "created": [], "updated": [], "wikis": [], "assets": []}

    # -- planning -------------------------------------------------------------
    def groups(self, nb: Dict[str, Any], target: Tuple[str, str, str], explicit_ref: Tuple[str, ...],
               threshold: int, bulk: int = REFERENCE_PAGES) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
        """The notebook's documents split into target wikis: the notebook itself, plus one reference wiki per manual.
        Pages under a bulk folder (more than `bulk` pages) outside a manual are flagged `graph: false` (graph parity)."""
        docs = self.sy.docs(nb["id"])
        nodes = build_nodes(docs, {})
        order = self.sy.order(nb["id"], nodes)
        for i, n in nodes.items():
            n["order"] = order.get(i, 10 ** 9)
        for n in nodes.values():
            n["children"].sort(key=lambda c: (nodes[c]["order"], c))
        space, slug, kind = target
        refs = split_reference_roots(nodes, threshold, explicit_ref)
        groups: List[Dict[str, Any]] = []
        in_ref: set = set()
        for r in refs:
            ids = subtree(nodes, r)
            in_ref.update(ids)
            groups.append({"space": space, "slug": fm.slugify(nodes[r]["title"], "manual")[:40], "kind": "reference",
                           "graph": "exclude", "title": nodes[r]["title"], "ids": ids, "reference": True})
        rest = [i for i in nodes if i not in in_ref]
        off: set = set()
        for r in bulk_roots(nodes, bulk):
            if r not in in_ref:
                off.update(subtree(nodes, r))
        groups.insert(0, {"space": space, "slug": slug, "kind": kind, "graph": "auto", "title": nb["name"],
                          "ids": sorted(rest, key=lambda i: (nodes[i]["order"], i)), "reference": False, "graph_off": off})
        return nodes, groups

    def run_notebook(self, nb: Dict[str, Any], target: Tuple[str, str, str], *, explicit_ref: Tuple[str, ...] = (),
                     threshold: int = 0, limit: int = 0) -> Dict[str, Any]:
        nodes, groups = self.groups(nb, target, explicit_ref, threshold)
        id_info: Dict[str, Tuple[str, str]] = {}
        for g in groups:
            for i in g["ids"]:
                id_info[i] = (det_ulid(i, parse_sy_time(nodes[i].get("created", "")), nodes[i].get("box", "")), nodes[i]["title"])
        block_root: Dict[str, str] = {}

        def resolve(bid: str) -> Optional[Tuple[str, str]]:
            if bid in id_info:
                return id_info[bid]
            if bid not in block_root:
                rows = self.sy.call("/api/query/sql", {"stmt": f"SELECT root_id FROM blocks WHERE id='{bid}'"}) or []
                block_root[bid] = rows[0]["root_id"] if rows else ""
            return id_info.get(block_root[bid])

        report: Dict[str, Any] = {"notebook": nb["name"], "box": nb["id"], "source_docs": len(nodes), "wikis": []}
        for g in groups:
            report["wikis"].append(self.run_group(g, nodes, id_info, resolve, limit))
        return report

    def run_group(self, g: Dict[str, Any], nodes: Dict[str, Dict[str, Any]], id_info: Dict[str, Tuple[str, str]],
                  resolve: Callable[[str], Optional[Tuple[str, str]]], limit: int) -> Dict[str, Any]:
        space, slug = g["space"], g["slug"]
        existing: Dict[str, Dict[str, Any]] = {}
        wiki_exists = any((w["space"], w["slug"]) == (space, slug) for w in self.wiki.ok("GET", "/wikis")["wikis"])
        if wiki_exists:
            for p in self.wiki.pages(space, slug):
                sid = (p.get("props") or {}).get("source_id")
                if sid:
                    existing[sid] = p
        paths = layout(nodes, g["ids"])
        rep: Dict[str, Any] = {"space": space, "slug": slug, "kind": g["kind"], "docs": len(g["ids"]), "new": 0, "updated": 0,
                               "unchanged": 0, "diverged": [], "assets": 0, "bad_assets": [], "broken_refs": [],
                               "wiki_created": False, "errors": []}
        asset_names: Dict[str, None] = {}
        new_pages: List[Tuple[str, bytes]] = []
        changes: List[Tuple[Dict[str, Any], str, Dict[str, Any]]] = []
        todo = 0
        for i in g["ids"]:
            n = nodes[i]
            have = existing.get(i)
            upd = parse_sy_time(n.get("updated", ""))
            if have and (have.get("props") or {}).get("source_updated") == upd:
                rep["unchanged"] += 1
                continue
            if limit and todo >= limit:
                continue
            todo += 1
            page_dir = os.path.dirname(paths[i])
            body, facts = convert_markdown(self.sy.export(i), n["title"], page_dir=page_dir, resolve_ref=resolve,
                                           asset_ok=lambda name: self.sy.asset(name) is not None)
            rep["bad_assets"] += [f"{n['title']}: {a}" for a in facts["bad_assets"]]
            rep["broken_refs"] += [f"{n['title']}: {b}" for b in facts["broken_refs"]]
            for a in facts["assets"]:
                asset_names[a] = None
            text = render_page(n, id_info[i][0], body, reference=g["reference"], order=n["order"],
                               tags=sy_tags(n.get("tag", "")), aliases=sy_tags(n.get("alias", "")),
                               project=self.project_map.get(i, ""), graph_off=i in g.get("graph_off", ()))
            if have:
                changes.append((have, body, n))
            else:
                new_pages.append((paths[i], text.encode("utf-8")))
        rep["assets"] = len(asset_names)
        rep["new"], rep["updated_candidates"] = len(new_pages), len(changes)
        if not self.apply:
            return rep
        rep["wiki_created"] = self.wiki.ensure_wiki(space, slug, g["title"], g["kind"], g["graph"])
        if rep["wiki_created"]:
            self.manifest["wikis"].append({"space": space, "slug": slug})
        self.upload_assets(space, slug, list(asset_names), rep)
        for chunk in batches(new_pages, ZIP_PAGES, ZIP_BYTES):
            self.gate()
            q = {"dry_run": "true"}
            dry = self.wiki.ok("POST", f"/wikis/{space}/{slug}/import", raw=zip_bytes(chunk), params=q)
            if dry.get("collisions") or dry.get("skipped"):
                raise ImportError_(f"{slug}: the server would not take this batch as is: {json.dumps(dry)[:300]}")
            self.wiki.ok("POST", f"/wikis/{space}/{slug}/import", raw=zip_bytes(chunk), params={"dry_run": "false"})
            self.manifest["created"] += [{"space": space, "slug": slug, "path": n, "id": self.page_id(n, chunk)}
                                         for n, _b in chunk]
            self.save_manifest()
            self.log(f"  {slug}: +{len(chunk)} pages")
            self.sleep(self.pause)
        for have, body, n in changes:
            self.update_page(have, body, n, rep)
        return rep

    @staticmethod
    def page_id(path: str, chunk: List[Tuple[str, bytes]]) -> str:
        text = dict(chunk)[path].decode("utf-8")
        return str(fm.parse(text)[0].get("id") or "")

    def upload_assets(self, space: str, slug: str, names: List[str], rep: Dict[str, Any]) -> None:
        items: List[Tuple[str, bytes]] = []
        for a in names:
            blob = self.sy.asset(a)
            if blob is not None:
                items.append((f"siyuan/{a}", blob))
        for chunk in batches(items, 400, ZIP_BYTES):
            self.gate()
            self.wiki.ok("POST", f"/wikis/{space}/{slug}/import", raw=zip_bytes(chunk), params={"dry_run": "false"})
            self.manifest["assets"] += [{"space": space, "slug": slug, "path": f"_assets/{n}"} for n, _b in chunk]
        self.save_manifest()

    def update_page(self, have: Dict[str, Any], body: str, n: Dict[str, Any], rep: Dict[str, Any]) -> None:
        cur = self.wiki.ok("GET", f"/page/{have['id']}")
        if sha16(cur.get("body") or "") != (cur.get("props") or {}).get("source_sha"):
            rep["diverged"].append(n["title"])            # someone edited it in ERI: theirs wins, always
            return
        props = dict(cur.get("props") or {})
        props.update(source_updated=parse_sy_time(n.get("updated", "")), source_sha=sha16(body),
                     source_hpath=n.get("hpath", ""))
        code, d = self.wiki.req("PUT", f"/page/{have['id']}", data={"title": n["title"], "body": body, "props": props},
                                headers={"If-Match": cur["etag"]})
        if code >= 400:
            rep["errors"].append(f"{n['title']}: HTTP {code}")
            return
        rep["updated"] += 1
        self.manifest["updated"].append({"id": have["id"], "prev_rev": cur["rev"]})
        self.save_manifest()

    def save_manifest(self) -> None:
        os.makedirs(self.state_dir, exist_ok=True)
        tmp = os.path.join(self.state_dir, f".{self.run_id}.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, indent=1)
        os.replace(tmp, os.path.join(self.state_dir, f"{self.run_id}.json"))

    # -- rollback -------------------------------------------------------------
    def rollback(self, manifest_path: str) -> Dict[str, int]:
        m = json.load(open(manifest_path, encoding="utf-8"))
        done = {"deleted": 0, "missing": 0}
        for c in reversed(m.get("created", [])):
            if not c.get("id"):
                continue
            if not self.apply:
                done["deleted"] += 1
                continue
            code, _ = self.wiki.req("DELETE", f"/page/{c['id']}")
            if code == 404:
                done["missing"] += 1
                continue
            self.wiki.req("DELETE", f"/page/{c['id']}/purge")
            done["deleted"] += 1
        return done

    # -- verification ---------------------------------------------------------
    def verify(self, nb: Dict[str, Any], target: Tuple[str, str, str], *, explicit_ref: Tuple[str, ...] = (),
               threshold: int = 0, sample: int = 3, diff_ratio: float = 0.35) -> Dict[str, Any]:
        nodes, groups = self.groups(nb, target, explicit_ref, threshold)
        out: Dict[str, Any] = {"notebook": nb["name"], "source_docs": len(nodes), "wikis": []}
        id_info = {i: (det_ulid(i, parse_sy_time(nodes[i].get("created", "")), nodes[i].get("box", "")), nodes[i]["title"])
                   for i in nodes}
        for g in groups:
            space, slug = g["space"], g["slug"]
            pages = {(p.get("props") or {}).get("source_id"): p for p in self.wiki.pages(space, slug)}
            w: Dict[str, Any] = {"space": space, "slug": slug, "expected": len(g["ids"]), "found": 0, "missing": [],
                                 "length_outliers": [], "unresolved_links": [], "assets_missing": [], "not_excluded": [],
                                 "parent_mismatch": [], "samples": []}
            wiki_pages = {p["id"]: p for p in pages.values()}
            body_cache: Dict[str, str] = {}
            paths = layout(nodes, g["ids"])
            for i in g["ids"]:
                p = pages.get(i)
                if not p:
                    w["missing"].append(nodes[i]["title"])
                    continue
                w["found"] += 1
                if p["id"] != id_info[i][0]:
                    w.setdefault("id_drift", []).append(nodes[i]["title"])
                par = nodes[i]["parent"]
                if par in nodes and par in id_info and pages.get(par) and not p["path"].startswith(
                        os.path.dirname(pages[par]["path"]) + "/"):
                    w["parent_mismatch"].append(nodes[i]["title"])
                if g["reference"] and (p.get("graph") is not False):
                    w["not_excluded"].append(nodes[i]["title"])
            sel = [i for i in g["ids"] if pages.get(i)]
            for i in sel:
                p = pages[i]
                raw_md = self.sy.export(i)
                want, facts = convert_markdown(raw_md, nodes[i]["title"], page_dir=os.path.dirname(paths[i]),
                                               resolve_ref=lambda b: id_info.get(b), asset_ok=lambda a: True)
                body_cache[i] = want
                full = self.wiki.ok("GET", f"/page/{p['id']}")
                # length of what SiYuan exports (minus its own front matter and the repeated title) against what the wiki holds
                raw_body = strip_export_front(raw_md)[1].replace(f"# {nodes[i]['title']}", "", 1)
                a, b = norm_len(raw_body), norm_len(full.get("body") or "")
                if a and abs(a - b) / a > diff_ratio:
                    w["length_outliers"].append({"title": nodes[i]["title"], "source": a, "wiki": b})
                if g["reference"] and full.get("graph_eligible") is not False:
                    w["not_excluded"].append(nodes[i]["title"])
                for ln in self.wiki.ok("GET", f"/page/{p['id']}/outgoing")["links"]:
                    if not ln.get("resolved", ln.get("target_id")):
                        w["unresolved_links"].append({"page": nodes[i]["title"], "target": ln.get("target_text") or ln.get("text")})
                for a_name in facts["assets"]:
                    code, _ = self.wiki.req("GET", f"/wikis/{space}/{slug}/assets/siyuan/{a_name}")
                    if code != 200:
                        w["assets_missing"].append(a_name)
            for i in sel[:sample]:
                full = self.wiki.ok("GET", f"/page/{pages[i]['id']}")
                d = list(difflib.unified_diff(body_cache[i].splitlines(), (full.get("body") or "").splitlines(),
                                              "siyuan-converted", "wiki", lineterm="", n=1))
                w["samples"].append({"title": nodes[i]["title"], "diff_lines": len(d), "diff": d[:12]})
            w["ok"] = not (w["missing"] or w["assets_missing"] or w["not_excluded"] or w["parent_mismatch"])
            out["wikis"].append(w)
            del wiki_pages
        return out


# ── command line ──────────────────────────────────────────────────────────────

def parse_map(items: List[str]) -> Dict[str, Tuple[str, str, str]]:
    out = dict(DEFAULT_MAP)
    for it in items or []:
        name, _, rest = it.partition("=")
        sp, _, tail = rest.rpartition("/")
        sl, _, kind = tail.partition(":")
        if not name or not sp or not sl:
            raise SystemExit(f"--map {it!r}: expected NAME=space/slug[:kind], e.g. Casa=shared:family/casa:home")
        out[name.strip().lower()] = (sp, sl, kind or "custom")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["plan", "import", "verify", "rollback"])
    ap.add_argument("--notebook", action="append", default=[], help="notebook name (repeatable); default: all with a rule")
    ap.add_argument("--map", action="append", default=[], help="NAME=space/slug[:kind] overrides DEFAULT_MAP")
    ap.add_argument("--reference-root", action="append", default=[], help="SiYuan doc id to treat as a manual (own reference wiki)")
    ap.add_argument("--auto-reference", type=int, default=0, metavar="N",
                    help="also give every top-level folder with more than N pages its own reference wiki (default off)")
    ap.add_argument("--project-map", help="JSON file {siyuan doc id: pr_...} to set `project:` on pages")
    ap.add_argument("--siyuan-url", default=os.getenv("SIYUAN_URL", "http://127.0.0.1:6806"))
    ap.add_argument("--assets-dir", default=os.getenv("SIYUAN_ASSETS_DIR", ""),
                    help="read assets from this directory (the workspace `data/assets` of your SiYuan; env SIYUAN_ASSETS_DIR); empty = through the API")
    ap.add_argument("--wiki-url", default=os.getenv("WIKI_API_URL", "http://127.0.0.1:8050/v1/internal/wiki"))
    ap.add_argument("--as-user", default=os.getenv("WIKI_AS_USER", ""),
                    help="user id the pages are written as (env WIKI_AS_USER; required)")
    ap.add_argument("--state-dir", default=os.getenv("WIKI_IMPORT_STATE_DIR", "./wiki-import-state"),
                    help="where manifests and state are kept (env WIKI_IMPORT_STATE_DIR)")
    ap.add_argument("--manifest", help="rollback: the run manifest to undo")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--limit", type=int, default=0, help="at most N documents per wiki this run (small batches)")
    ap.add_argument("--pause", type=float, default=2.0, help="seconds between batches (lets the RAG queue drain)")
    ap.add_argument("--night", action="store_true", help="only 22:00-06:30, never 02:20-04:30")
    ap.add_argument("--max-load", type=float, default=20.0)
    ap.add_argument("--min-avail-gb", type=float, default=12.0)
    ap.add_argument("--max-wait", type=int, default=6 * 3600, help="seconds a failed gate may wait before the run stops")
    ap.add_argument("--report", help="write the JSON report here")
    a = ap.parse_args(argv)
    if not a.as_user:
        ap.error("--as-user (or WIKI_AS_USER) is required")

    sy_token = os.getenv("SIYUAN_TOKEN", "")
    wiki_token = os.getenv("WIKI_API_TOKEN", "")
    if not sy_token or not wiki_token:
        raise SystemExit("set SIYUAN_TOKEN and WIKI_API_TOKEN in the environment (never on the command line)")
    sy = SiYuan(a.siyuan_url, sy_token, a.assets_dir)
    wiki = WikiApi(a.wiki_url, wiki_token, a.as_user)

    def gate() -> None:
        waited = 0
        while True:
            ok, why = gate_ok(night=a.night, max_load=a.max_load, min_avail_gb=a.min_avail_gb)
            if ok:
                return
            if waited >= a.max_wait:
                raise ImportError_(f"gate still closed after {waited}s ({why}); re-run to resume")
            print(f"  gate closed: {why}; waiting")
            time.sleep(60)
            waited += 60

    pmap = json.load(open(a.project_map)) if a.project_map else {}
    imp = Importer(sy, wiki, apply=a.apply, state_dir=a.state_dir, gate=gate, project_map=pmap, pause=a.pause)
    if a.command == "rollback":
        if not a.manifest:
            raise SystemExit("rollback needs --manifest")
        print(json.dumps(imp.rollback(a.manifest)))
        return 0
    rules = parse_map(a.map)
    wanted = {n.lower() for n in a.notebook}
    results = []
    for nb in sy.notebooks():
        key = nb["name"].lower()
        if (wanted and key not in wanted) or nb.get("closed"):
            continue
        if key not in rules:
            print(f"skip {nb['name']}: no rule (use --map)")
            continue
        print(f"== {nb['name']} -> {rules[key][0]}/{rules[key][1]} ({'APPLY' if a.apply else 'dry run'})")
        refs = tuple(a.reference_root)
        if a.command == "verify":
            results.append(imp.verify(nb, rules[key], explicit_ref=refs, threshold=a.auto_reference))
        else:
            results.append(imp.run_notebook(nb, rules[key], explicit_ref=refs, threshold=a.auto_reference, limit=a.limit))
    out = json.dumps(results, indent=1, ensure_ascii=False)
    if a.report:
        os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
        open(a.report, "w", encoding="utf-8").write(out)
    print(out if len(out) < 6000 else out[:6000] + "\n... (see --report)")
    if a.command == "import" and a.apply:
        print(f"manifest: {os.path.join(a.state_dir, imp.run_id + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
