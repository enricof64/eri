# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §156: a cited Brain source opens the original PDF at its page."""
import httpx

from conftest import bearer
from assist import extract, sources
from assist.tools import brain_tools

PDF = b"%PDF-1.4\n% test\n"


def _tok(fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    return bearer("sbmcp_e")


def _doc(source, doc_id, pages=True):
    chunks = [{"index": 0, "text": "Premessa"}, {"index": 1, "text": "Canone mensile"}]
    if pages:
        chunks[0].update(page_start=1, page_end=1)
        chunks[1].update(page_start=4, page_end=5)
    return {"doc_id": doc_id, "title": "Contratto", "source": source, "file_type": "text",
            "chunks": chunks}


def _rag(fake, doc, seen=None):
    def h(r):
        if seen is not None:
            seen.append(dict(r.url.params))
        return httpx.Response(200, json=doc) if doc else httpx.Response(404, json={"detail": "no"})
    fake.routes["GET rag/v1/document"] = h


def _paperless(fake, body=PDF, calls=None):
    fake.routes["GET mem0/v1/internal/connections/paperless"] = lambda r: httpx.Response(
        200, json={"config": {"url": "http://paperless:8000", "token": "PLTOK"}})

    def dl(r):
        if calls is not None:
            calls.append(r)
        return httpx.Response(200, content=body, headers={"content-type": "application/pdf"})
    fake.routes["GET paperless/api/documents/7/download/"] = dl


def test_document_says_where_its_pdf_is(client, fake):
    h = _tok(fake)
    _rag(fake, _doc("paperless", "paperless:7"))
    d = client.get("/v1/app/document?doc_id=paperless:7", headers=h).json()
    assert d["file_url"] == "/v1/app/document/file?doc_id=paperless%3A7&user_id=erin"
    assert d["chunks"][1]["page_start"] == 4


def test_no_pdf_no_file_url(client, fake):
    h = _tok(fake)
    _rag(fake, _doc("paperless", "paperless:7", pages=False))       # pages unknown, file_type text
    assert "file_url" not in client.get("/v1/app/document?doc_id=paperless:7", headers=h).json()
    _rag(fake, _doc("siyuan", "siyuan:x"))
    assert "file_url" not in client.get("/v1/app/document?doc_id=siyuan:x", headers=h).json()
    _rag(fake, _doc("nextcloud", "/remote.php/dav/files/erin-nc/Docs/note.md"))
    assert "file_url" not in client.get("/v1/app/document",
                                        params={"doc_id": "/remote.php/dav/files/erin-nc/Docs/note.md"},
                                        headers=h).json()


def test_paperless_pdf_streamed_with_the_server_token(client, fake):
    h = _tok(fake)
    seen, calls = [], []
    _rag(fake, _doc("paperless", "paperless:7"), seen)
    _paperless(fake, calls=calls)
    r = client.get("/v1/app/document/file?doc_id=paperless:7", headers=h)
    assert r.status_code == 200, r.text[:200]
    assert r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline;")
    assert r.headers["cache-control"].startswith("private")
    assert calls[0].headers["authorization"] == "Token PLTOK"
    assert seen[0]["user_id"] == "erin"                     # the access check ran as the caller


def test_unreadable_document_never_reaches_the_store(client, fake):
    h = _tok(fake)
    calls = []
    _rag(fake, None)
    _paperless(fake, calls=calls)
    assert client.get("/v1/app/document/file?doc_id=paperless:7", headers=h).status_code == 404
    assert client.get("/v1/app/document/file?doc_id=paperless:7&user_id=bob", headers=h).status_code == 403
    assert calls == []


def test_not_a_pdf_is_refused(client, fake):
    h = _tok(fake)
    _rag(fake, _doc("paperless", "paperless:7"))
    _paperless(fake, body=b"<html>login</html>")
    assert client.get("/v1/app/document/file?doc_id=paperless:7", headers=h).status_code == 415


def test_nextcloud_pdf_from_the_account_that_owns_the_path(client, fake):
    h = _tok(fake)
    did = "/remote.php/dav/files/erin-nc/Docs/Contratto%20casa.pdf"
    _rag(fake, _doc("nextcloud", did))
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(200, json={
        "users": {"bob": {"url": "http://nc", "user": "bob-nc", "password": "x"},
                  "erin": {"url": "http://nc", "user": "erin-nc", "password": "pw"}}})
    got = []

    def dav(r):  # the fake routes by the decoded path; the request keeps %20
        got.append(r)
        return httpx.Response(200, content=PDF)
    fake.routes["GET nc/remote.php/dav/files/erin-nc/Docs/Contratto casa.pdf"] = dav
    d = client.get("/v1/app/document", params={"doc_id": did}, headers=h).json()
    assert d["file_url"].startswith("/v1/app/document/file?doc_id=")
    r = client.get(d["file_url"], headers=h)
    assert r.status_code == 200 and r.content == PDF, (r.text[:200], fake.paths())
    assert got and got[0].headers["authorization"].startswith("Basic ")
    assert got[0].url.raw_path.endswith(b"Contratto%20casa.pdf")


def test_source_keeps_page_end_and_the_model_sees_the_page():
    ts = sources.TurnSources()
    text = brain_tools._fmt_ask([{"layer": "document", "id": "paperless:7", "user_id": "erin",
                                  "text": "Il canone mensile è 40 €",
                                  "meta": {"title": "Offerta", "source": "paperless", "doc_id": "paperless:7",
                                           "chunk_index": 3, "page": 12, "page_start": 12, "page_end": 13}}],
                                ts=ts)
    assert "p. 12-13" in text.splitlines()[0]
    s = ts.get(1)
    assert (s["page"], s["page_end"]) == (12, 13)
    clean = sources.sanitize([dict(s, n=1)])[0]
    assert (clean["page"], clean["page_end"]) == (12, 13)
    one = sources.sanitize([{"n": 1, "kind": "brain", "doc_id": "d", "page": 3, "page_end": 3}])[0]
    assert one["page"] == 3 and "page_end" not in one


def test_extraction_evidence_carries_the_page_of_the_quote():
    chunks = [{"index": 0, "text": "Intestazione", "page_start": 1},
              {"index": 5, "text": "Il canone mensile è 40 €", "page_start": 3, "page_end": 3}]
    assert extract.chunk_page(chunks, 5) == 3
    assert extract.chunk_page(chunks, 9) is None
    assert extract.chunk_page([{"index": 0, "text": "x"}], 0) is None
    fields = [{"name": "canone"}]
    rows = [{"doc_id": "paperless:1", "title": "Offerta", "source": "paperless", "user_id": "erin",
             "quotes": {"canone": "canone mensile"}, "values": {"canone": "40"}, "chunk": 5, "page": 3}]
    assert extract.evidence_sources(fields, rows)[0]["page"] == 3
    assert "(p. 3)" in extract.evidence(fields, rows)
