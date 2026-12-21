# SPDX-License-Identifier: MPL-2.0
"""HTTP service: the only thing eri-coding-mcp (and later brain-assist) talks to. No internet access needed."""
from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from fastapi.responses import FileResponse

from .embedder import Embedder
from .profiles import PROFILES, pack_listing, servable
from .search import DocsIndex

INDEX_DIR = os.getenv("DOCS_INDEX_DIR", "/index")
TOKEN = os.getenv("DOCS_INDEX_TOKEN", "")


def make_index() -> DocsIndex:
    emb = None
    name = None
    url = os.getenv("EMBED_BASE_URL", "")
    if url:
        e = Embedder(url, os.getenv("EMBED_MODEL", "local-embed"), os.getenv("EMBED_API_KEY", "none"), timeout=20, retries=1,
                     embed_id=os.getenv("DOCS_EMBED_ID", "bge-m3-fp16"))
        emb, name = e.embed_one, e.name
    return DocsIndex(INDEX_DIR, embed=emb, embed_name=name, rerank_url=os.getenv("RERANK_URL", ""),
                     rerank_model=os.getenv("RERANK_MODEL", "local-rerank"))


app = FastAPI(title="docs-index", docs_url=None, redoc_url=None)
_state: dict = {}


def index() -> DocsIndex:
    if "i" not in _state:
        _state["i"] = make_index()
    return _state["i"]


def auth(authorization: Optional[str] = Header(None)) -> None:
    if TOKEN and not hmac.compare_digest((authorization or "").removeprefix("Bearer ").encode(), TOKEN.encode()):
        raise HTTPException(401, "bad token")


class SearchReq(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    source: Optional[str] = Field(None, max_length=60)
    lang: Optional[str] = Field(None, max_length=30)
    kind: Optional[str] = Field(None, pattern="^(qa|ref|guide)$")
    limit: int = Field(3, ge=1, le=4)


class OpenReq(BaseModel):
    id: str = Field(min_length=1, max_length=300)
    part: Optional[str] = Field(None, max_length=20)
    max_chars: int = Field(2000, ge=500, le=4000)


@app.get("/health")
def health() -> dict:
    i = index()
    return {"status": "ok" if i.shards else "empty", "shards": len(i.shards)}


@app.get("/v1/stats", dependencies=[Depends(auth)])
def stats() -> dict:
    return index().stats()


@app.post("/v1/search", dependencies=[Depends(auth)])
def search(req: SearchReq) -> dict:
    i = index()
    if not i.shards:
        return {"mode": "none", "results": [], "note": "no offline docs index on this machine"}
    return i.search(req.query, req.source, req.lang, req.kind, req.limit)


@app.post("/v1/open", dependencies=[Depends(auth)])
def open_unit(req: OpenReq) -> dict:
    r = index().open(req.id, req.part, req.max_chars)
    if r is None:
        raise HTTPException(404, "unknown id")
    return r


@app.get("/v1/manifest", dependencies=[Depends(auth)])
def manifest() -> dict:
    p = Path(INDEX_DIR) / "manifest.json"
    return json.loads(p.read_text()) if p.exists() else {"shards": {}}


@app.post("/v1/reload", dependencies=[Depends(auth)])
def reload() -> dict:
    index().reload()
    return index().stats()


@app.get("/v1/pack", dependencies=[Depends(auth)])
def pack(profile: str = "lite") -> dict:
    """What a laptop may download for a profile (shards flagged local_only are never listed)."""
    if profile not in PROFILES:
        raise HTTPException(404, f"unknown profile (one of: {', '.join(PROFILES)})")
    return pack_listing(INDEX_DIR, profile)


@app.get("/v1/file/{name}", dependencies=[Depends(auth)])
def file(name: str) -> FileResponse:
    """One shard file, with HTTP Range (resumable); the name is validated and local_only shards are refused."""
    p = servable(INDEX_DIR, name)
    if p is None:
        raise HTTPException(404, "no such file")
    return FileResponse(p, media_type="application/octet-stream", filename=name)
