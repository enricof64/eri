# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §156: backfill_pages.py — chunks of an indexed PDF get their pages
from their text alone, written through PATCH /v1/documents/pages only (never
/v1/ingest). Offline: eri-rag-api and the PDF store are doubles."""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from test_support import _run, load_ingest
from test_pages import make_pdf, page_lines

HERE = Path(__file__).resolve().parent
ING = load_ingest()
sys.modules["ingest"] = ING
_spec = importlib.util.spec_from_file_location("_backfill_pages_under_test", HERE / "backfill_pages.py")
BF = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BF)

from extractors import pdf as pdfx  # noqa: E402


def _chunks_of(text: str):
    """Chunks as eri-rag-api cuts them (800 chars, 100 overlap)."""
    out, start = [], 0
    while start < len(text):
        end = min(start + 800, len(text))
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = end - 100
    return [{"index": i, "text": t} for i, t in enumerate(out)]


def test_map_chunks_of_a_generated_pdf():
    data = make_pdf([page_lines(n) for n in (1, 2, 3, 4)])
    pdf_pages = [(i + 1, t) for i, t in enumerate(pdfx.page_texts(data))]
    text = "\n".join(t for _n, t in pdf_pages).strip()
    chunks = _chunks_of(text)
    got = BF.map_chunks(chunks, pdf_pages)
    assert all(got)
    assert got[0][0] == 1 and got[-1][1] == 4
    for c, (a, b) in zip(chunks, got):
        first = int(c["text"].split("Pagina ")[1].split(" ")[0])
        # the chunk may begin at the tail of the page before its first «Pagina N»
        assert a <= first <= b and a >= first - 1
    assert any(b > a for a, b in got)            # a chunk spans two pages


def test_map_chunks_fills_a_gap_between_neighbours():
    pdf_pages = [(1, "alfa beta gamma delta epsilon zeta eta theta iota kappa"),
                 (2, "lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega")]
    chunks = [{"index": 0, "text": "alfa beta gamma delta epsilon zeta"},
              {"index": 1, "text": "testo rovinato dall'estrazione, irriconoscibile"},
              {"index": 2, "text": "omicron pi rho sigma tau upsilon"}]
    assert BF.map_chunks(chunks, pdf_pages) == [(1, 1), (1, 2), (2, 2)]
    lost_ends = [{"index": 0, "text": "intestazione diversa nel testo di Paperless"}, chunks[0],
                 chunks[2], {"index": 3, "text": "pie' di pagina che il PDF non ha mai avuto"}]
    assert BF.map_chunks(lost_ends, pdf_pages) == [(1, 1), (1, 1), (2, 2), (2, 2)]


class _Rag:
    def __init__(self, docs):
        self.docs, self.patches, self.posts = docs, [], []

    async def __call__(self, c, method, path, **kw):
        if method == "GET" and path == "/v1/sources":
            p = kw["params"]
            return {"sources": [{"doc_id": d["doc_id"], "content_hash": "h", "chunks": len(d["chunks"])}
                                for d in self.docs if d["user_id"] == p["user_id"] and d["source"] == p["source"]]}
        if method == "GET" and path == "/v1/document":
            d = next(d for d in self.docs if d["doc_id"] == kw["params"]["doc_id"])
            return {"doc_id": d["doc_id"], "chunks": d["chunks"], "content_hash": "h"}
        if method == "PATCH" and path == "/v1/documents/pages":
            self.patches.append(kw["json"])
            return {"updated_chunks": len(kw["json"]["items"][0]["chunks"])}
        self.posts.append(path)
        raise AssertionError(f"unexpected {method} {path}")


def _args(**kw):
    base = dict(source=["nextcloud"], doc_id=None, dry_run=False, limit=0, sleep=0, max_mb=60,
                min_coverage=0.6, ocr=False, state="/nonexistent/should-not-be-needed.json")
    base.update(kw)
    return argparse.Namespace(**base)


def _world(monkeypatch, tmp_path, chunks_with_pages=False):
    data = make_pdf([page_lines(n) for n in (1, 2, 3)])
    text = "\n".join(pdfx.page_texts(data)).strip()
    chunks = _chunks_of(text)
    if chunks_with_pages:
        for c in chunks:
            c["page_start"] = c["page_end"] = 1
    rag = _Rag([{"user_id": "alice", "source": "nextcloud",
                 "doc_id": "/remote.php/dav/files/alice-nc/Docs/c.pdf", "chunks": chunks}])
    monkeypatch.setattr(BF, "_rag", rag)
    monkeypatch.setattr(BF, "be_gentle", lambda: None)
    monkeypatch.setattr(ING, "all_users", lambda: ["alice"])
    monkeypatch.setattr(ING, "refresh_shared_config", lambda: None)
    monkeypatch.setattr(ING, "connections", lambda s: [("alice", {"url": "http://nc", "user": "alice-nc",
                                                                  "password": "pw"})])

    async def _download(c, url, cap, **kw):
        assert url == "http://nc/remote.php/dav/files/alice-nc/Docs/c.pdf"
        return data
    monkeypatch.setattr(BF, "_download", _download)
    monkeypatch.setattr(BF.httpx, "AsyncClient", _NullClient)
    return rag, chunks


class _NullClient:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def test_dry_run_writes_nothing(monkeypatch, tmp_path):
    rag, _ = _world(monkeypatch, tmp_path)
    assert _run(BF.run(_args(dry_run=True))) == 0
    assert rag.patches == [] and rag.posts == []


def test_run_writes_pages_and_only_through_the_pages_route(monkeypatch, tmp_path):
    rag, chunks = _world(monkeypatch, tmp_path)
    assert _run(BF.run(_args(state=str(tmp_path / "s.json")))) == 0
    (body,) = rag.patches
    item = body["items"][0]
    assert item["content_hash"] == "h" and item["user_id"] == "alice"
    assert len(item["chunks"]) == len(chunks)
    assert item["chunks"][0]["page_start"] == 1 and item["chunks"][-1]["page_end"] == 3
    assert rag.posts == []


def test_a_document_already_done_is_skipped(monkeypatch, tmp_path):
    rag, _ = _world(monkeypatch, tmp_path, chunks_with_pages=True)
    assert _run(BF.run(_args(state=str(tmp_path / "s.json")))) == 0
    assert rag.patches == []
