# SPDX-License-Identifier: AGPL-3.0-only
"""Hybrid search over the shards: FTS5 + dense, RRF, optional cross-encoder rerank, excerpt, attribution."""
from __future__ import annotations

import logging
import math
import re
import time
from pathlib import Path
from typing import Callable, Optional

import httpx
import numpy as np

from .licence import copy_flag
from .shard import Shard
from .so import TAG_BASES, tag_language
from .textconv import best_window, truncate_keep_code

log = logging.getLogger("docs-index")
RRF_K = 60
EXCERPT_CHARS = 550
FAMILIES = {"stackoverflow": ["so", "so-hot"], "so": ["so", "so-hot"], "stackexchange": ["se"], "se": ["se"], "devdocs": ["devdocs"],
            "man": ["man"], "mdn": ["mdn"], "pep": ["pep"], "tldr": ["tldr"], "ours": ["ours"], "rfc": ["rfc"]}
_STOP = {"the", "a", "an", "of", "to", "in", "is", "are", "how", "do", "does", "what", "why", "can", "i", "my", "and", "or",
         "for", "with", "on", "it", "this", "that", "be", "from", "as", "by", "at", "use", "using", "when"}
_WORD = re.compile(r"[A-Za-z_#+][A-Za-z0-9_#+]*|\d+(?:\.\d+)*")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
FAMILIES["xcode"] = ["swiftui-xcode"]
FAMILIES["official"] = ["official"]                   # local-only shard built on a Mac with Xcode (xcode.py)


def query_terms(q: str) -> list[str]:
    """Lower-cased terms, camelCase split in parts too (the index has them), stop words dropped."""
    out: list[str] = []
    for w in _WORD.findall(q):
        parts = [w] + ([p for p in _CAMEL.split(w) if len(p) > 2] if _CAMEL.search(w) else [])
        for p in parts:
            p = p.lower()
            if p not in _STOP and p not in out:
                out.append(p)
    return out[:24]


def fts_match(terms: list[str]) -> str:
    """OR of quoted terms, prefix for words of 4+ letters; bm25 sorts the best-covered first."""
    qs = []
    for t in terms:
        t = t.replace('"', "")
        if not t:
            continue
        qs.append(f'"{t}"*' if len(t) >= 4 and t.isalpha() else f'"{t}"')
    return " OR ".join(qs)


def public_url(u: dict) -> str:
    src, book, path = u["source"], u.get("book") or "", u.get("url_path") or ""
    if path.startswith("http"):
        return path
    if src in ("so", "so-hot"):
        return f"https://stackoverflow.com/{path}"
    if src == "se":
        return f"https://{book.replace('se-', '')}.stackexchange.com/{path}"
    if src == "devdocs":
        return f"https://devdocs.io/{book}/{path.split('#')[0]}"
    if src == "man":
        return f"https://www.mankier.com/{path}"
    if src == "pep":
        return f"https://peps.python.org/{path}"
    return path


SOURCE_LABEL = {"so": "Stack Overflow", "so-hot": "Stack Overflow", "se": "Stack Exchange", "devdocs": "DevDocs", "mdn": "MDN Web Docs",
                "man": "mankier man pages", "pep": "Python PEP", "tldr": "tldr-pages", "ours": "Project docs"}


SOURCE_LABEL["swiftui-xcode"] = "Xcode documentation"
SOURCE_LABEL["official"] = "Official docs"
SOURCE_LABEL["rfc"] = "RFC"


def attribution(u: dict) -> str:
    """One deterministic line for the Sources footer, built from index fields only."""
    label = SOURCE_LABEL.get(u["source"], u["source"])
    if u["source"] in ("so", "so-hot", "se"):
        site = "Stack Overflow" if u["source"] != "se" else f"Stack Exchange {u.get('book', '').replace('se-', '')}"
        return f"{site} post {u['id'].split(':')[-1]} by {u.get('author') or 'unknown'}, {u.get('licence') or 'unknown licence'} ({u['url']})"
    book = u.get("book") or ""
    return f"{label} {book}: {u.get('title', '')}, {u.get('licence') or 'unknown licence'} ({u['url']})".replace("  ", " ")


class DocsIndex:
    def __init__(self, directory: str | Path, *, embed: Optional[Callable[[str], np.ndarray]] = None,
                 embed_name: Optional[str] = None, rerank_url: str = "", rerank_model: str = "reranker",
                 rerank_topn: int = 20):
        self.dir = Path(directory)
        self.embed, self.embed_name = embed, embed_name
        self.rerank_url, self.rerank_model, self.rerank_topn = rerank_url.rstrip("/"), rerank_model, rerank_topn
        self.shards: dict[str, Shard] = {}
        self.dense_disabled: dict[str, str] = {}
        self.reload()

    def reload(self) -> None:
        self.shards = {}
        for p in sorted(self.dir.glob("*.manifest.json")):
            src = p.name[: -len(".manifest.json")]
            if (self.dir / f"{src}.sqlite").exists():
                try:
                    sh = Shard(self.dir, src)
                except Exception as e:                       # one bad shard must not take the rest down
                    log.warning("shard %s unreadable: %s", src, e)
                    continue
                self.shards[src] = sh
                if sh.embedder and self.embed_name and sh.embedder != self.embed_name:
                    self.dense_disabled[src] = f"embedder mismatch {sh.embedder} != {self.embed_name}"
                    log.warning("shard %s: dense leg disabled (%s)", src, self.dense_disabled[src])
        if "so" in self.shards and "so-hot" in self.shards:       # the hot tier is a subset of the full shard
            self.shards.pop("so-hot").db.close()

    # ------------------------------------------------------------------------------------
    def _eligible(self, source: Optional[str]) -> tuple[list[str], Optional[str]]:
        if not source:
            return list(self.shards), None
        s = source.lower()
        if s in FAMILIES:
            return [x for x in FAMILIES[s] if x in self.shards], None
        return list(self.shards), s     # a book id: all shards, filtered by book

    @staticmethod
    def _lang_boost(u: dict, lang: Optional[str]) -> float:
        if not lang:
            return 1.0
        tags = (u.get("tags") or "").split()
        if lang in (u.get("book") or "") or any(tag_language(t) == lang for t in tags) or lang in tags:
            return 1.25
        return 1.0

    def search(self, query: str, source: Optional[str] = None, lang: Optional[str] = None,
               kind: Optional[str] = None, limit: int = 3) -> dict:
        t0 = time.time()
        limit = max(1, min(4, int(limit)))
        terms = query_terms(query)
        names, book = self._eligible(source)
        match = fts_match(terms)
        qvec = None
        mode = "keyword"
        if self.embed is not None and any(n not in self.dense_disabled and self.shards[n].vec is not None and self.shards[n].embedder for n in names):
            try:
                qvec = self.embed(query)
                mode = "hybrid"
            except Exception as e:                           # embedder down: keyword only, say so
                log.warning("query embedding failed (%s): keyword only", e)
        ranked: dict[tuple[str, int], float] = {}
        for n in names:
            sh = self.shards[n]
            legs = []
            if match:
                legs.append([(r, s) for r, s in sh.fts_topk(match, 120 if (book or kind) else 40)])
            if qvec is not None and n not in self.dense_disabled:
                legs.append(sh.dense_topk(qvec, 120 if (book or kind) else 40))
            for leg in legs:
                rank = 0
                for rid, _ in leg:
                    if book or kind:
                        row = sh.db.execute("SELECT book, kind FROM unit WHERE rowid=?", (rid,)).fetchone()
                        if row is None or (book and row[0] != book and not (row[0] or "").endswith(book)) or (kind and row[1] != kind):
                            continue
                    rank += 1
                    ranked[(n, rid)] = ranked.get((n, rid), 0.0) + 1.0 / (RRF_K + rank)
                    if rank >= 40:
                        break
        cands = []
        now_year = time.gmtime().tm_year
        for (n, rid), s in ranked.items():
            u = self.shards[n].get(rid)
            if u is None:
                continue
            boost = self._lang_boost(u, lang)
            boost *= 1.0 + 0.15 * (1 if u.get("accepted") else 0) + 0.04 * math.log10(1 + max(int(u.get("score") or 0), 0))
            if u.get("year") and now_year - int(u["year"]) > 8:
                boost *= 0.93
            cands.append((s * boost, u))
        cands.sort(key=lambda x: -x[0])
        cands = cands[: self.rerank_topn]
        reranked = False
        if self.rerank_url and len(cands) > 1:
            try:
                r = httpx.post(f"{self.rerank_url}/rerank", timeout=20, json={
                    "model": self.rerank_model, "query": query, "top_n": len(cands),
                    "documents": [f"{u['title']}\n{u['text'][:1200]}" for _, u in cands]})
                r.raise_for_status()
                order = [(x["index"], x["relevance_score"]) for x in r.json()["results"]]
                cands = [cands[i] for i, _ in sorted(order, key=lambda t: -t[1])]
                reranked = True
            except Exception as e:                           # silent fallback to the RRF order
                log.warning("rerank skipped: %s", e)
        out = []
        for _, u in cands[:limit]:
            out.append(self.result(u, terms))
        return {"mode": mode + ("+rerank" if reranked else ""), "results": out,
                "ms": int((time.time() - t0) * 1000), "shards": names}

    def result(self, u: dict, terms: list[str]) -> dict:
        u["url"] = public_url(u)
        text = u["text"]
        if u["kind"] == "qa" and "\nA" in text:
            text = text[text.index("\nA") + 1:]
        return {
            "id": u["id"], "title": u["title"], "source": u["source"], "source_label": SOURCE_LABEL.get(u["source"], u["source"]),
            "book": u.get("book"), "kind": u["kind"],
            "accepted": bool(u.get("accepted")), "score": u.get("score"), "year": u.get("year"),
            "licence": u.get("licence"), "author": u.get("author"), "url": u["url"],
            "copy": copy_flag(u.get("licence")), "excerpt": best_window(text, terms, EXCERPT_CHARS),
            "attribution": attribution(u),
        }

    # ------------------------------------------------------------------------------------
    def open(self, uid: str, part: Optional[str] = None, max_chars: int = 2000) -> Optional[dict]:
        max_chars = max(500, min(4000, int(max_chars or 2000)))
        src = None
        for n, sh in self.shards.items():
            if uid.startswith(("so:",)) and n != "so":
                continue
            row = sh.db.execute("SELECT rowid FROM unit WHERE id=?", (uid,)).fetchone()
            if row:
                src = (sh, int(row[0]))
                break
        if src is None:
            return None
        sh, rid = src
        u = sh.get(rid)
        if part in ("next", "prev") and u.get("kind") != "qa":
            nxt = sh.get(rid + (1 if part == "next" else -1))
            if nxt and nxt["doc"] == u["doc"]:
                u = nxt
        text = u["text"]
        if u["kind"] == "qa" and part:
            m = re.search(r"\nA2 \(.*", text, re.S) if part in ("a2", "next") else None
            if part == "q":
                text = text.split("\nA", 1)[0]
            elif m:
                text = text[m.start() + 1:]
        u["url"] = public_url(u)
        return {"id": u["id"], "title": u["title"], "source": u["source"], "source_label": SOURCE_LABEL.get(u["source"], u["source"]),
                "kind": u["kind"], "licence": u.get("licence"),
                "author": u.get("author"), "url": u["url"], "copy": copy_flag(u.get("licence")),
                "accepted": bool(u.get("accepted")), "score": u.get("score"), "year": u.get("year"),
                "text": truncate_keep_code(text, max_chars), "attribution": attribution(u)}

    def stats(self) -> dict:
        return {"shards": {n: {"units": s.manifest["units"], "embedder": s.embedder, "built": s.manifest.get("built"),
                               "dense": n not in self.dense_disabled and s.vec is not None}
                           for n, s in self.shards.items()},
                "dense_disabled": self.dense_disabled}
