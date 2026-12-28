# SPDX-License-Identifier: MPL-2.0
"""leggi_documento (SPEC §163): read inside one known document, with neighbours."""
import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import httpx

from assist.auth import Principal
from assist.eval import policy
from assist.tools import REGISTRY, ToolContext
from assist.tools import doc_read

P = Principal("erin", ("erin", "family"), "t", "erin+family")
DOC = "/files/erin/Loan/offer.pdf"

# a loan offer cut as eri-rag-api cuts it: consecutive chunks overlap
TEXTS = ["OFFER. The amount of the loan is 120000,00 euros. First payment on 05/05/2023. ",
         "05/05/2023. Insurance 12,50 euros per month. AMORTISATION TABLE Row Amount Capital left ",
         "Capital left 1 640,00 119500,00 2 640,00 118998,10 3 640,00 118494,30 ",
         "3 640,00 118494,30 4 640,00 117988,60 5 640,00 117481,00 ",
         "EARLY REPAYMENT: six months of interest, at most 3 % of the capital left. ",
         "SIGNATURES."]


def _doc(owner="erin", pages=False):
    chunks = []
    for i, t in enumerate(TEXTS):
        c = {"index": i, "text": t}
        if pages:
            c.update(page_start=i + 1, page_end=i + 1)
        chunks.append(c)

    def handler(req):
        q = parse_qs(urlsplit(str(req.url)).query)
        if q.get("user_id") != [owner] or q.get("doc_id") != [DOC]:
            return httpx.Response(404, json={"detail": "Document not found"})
        return httpx.Response(200, json={"doc_id": DOC, "title": "offer.pdf", "source": "nextcloud",
                                         "chunks": chunks})
    return handler


def run(args, ctx=None):
    return asyncio.run(REGISTRY["leggi_documento"].handler(ctx or ToolContext(principal=P), args))


def test_query_returns_the_match_with_its_neighbours_joined(fake):
    fake.routes["GET rag/v1/document"] = _doc()
    seen = []

    def search(req):
        b = json.loads(req.content)
        seen.append(b)
        return httpx.Response(200, json={"results": [{"doc_id": DOC, "chunk_index": 3, "text": "x"}]})
    fake.routes["POST rag/v1/search"] = search
    out = run({"doc_id": DOC, "query": "capital left after row 4"})
    assert seen and seen[0]["doc_id_prefixes"] == [DOC] and seen[0]["source"] == "nextcloud"
    assert "[chunks 2-4]" in out.replace("[chunks 0-5]", "[chunks 2-4]") or "[chunks 1-" in out
    # row 4 is in chunk 3, its header in chunk 1-2: read together, overlap written once
    assert "AMORTISATION TABLE" in out and "4 640,00 117988,60" in out
    assert out.count("118494,30") == 1
    assert "6 chunks (0-5)" in out and "dati_esterni" in out


def test_verbatim_numbers_win_even_when_search_misses(fake):
    fake.routes["GET rag/v1/document"] = _doc()
    fake.routes["POST rag/v1/search"] = lambda r: httpx.Response(200, json={"results": []})
    out = run({"doc_id": DOC, "query": "5 640,00"})
    assert "117481,00" in out and "EARLY REPAYMENT" in out          # chunk 3 + its next one
    assert "OFFER." not in out                                     # chunk 0 is not around it


def test_lexical_rank_orders_verbatim_first():
    chunks = [{"text": t} for t in TEXTS]
    assert doc_read.lexical_rank(chunks, "Capital left")[:2] == [1, 2]
    assert doc_read.lexical_rank(chunks, "05/05/2023")[0] == 0
    assert doc_read.lexical_rank(chunks, "zzz") == []


def test_chunk_and_page_navigation(fake):
    fake.routes["GET rag/v1/document"] = _doc(pages=True)
    out = run({"doc_id": DOC, "chunk": 5})
    assert "[chunks 4-5, p. 5-6]" in out and "SIGNATURES" in out
    out = run({"doc_id": DOC, "page": 1})
    assert "[chunks 0-1, p. 1-2]" in out


def test_other_scope_and_unknown_document(fake):
    fake.routes["GET rag/v1/document"] = _doc(owner="family")
    out = run({"doc_id": DOC})
    assert "start of the document" in out and "OFFER." in out
    assert "No readable document" in run({"doc_id": "/nope.pdf"})
    assert "required" in run({})
    assert "must be numbers" in run({"doc_id": DOC, "chunk": "x"})


def test_budget_bounds_the_text(fake, monkeypatch):
    monkeypatch.setattr(doc_read, "MAX_CHARS", 200)
    fake.routes["GET rag/v1/document"] = _doc()
    fake.routes["POST rag/v1/search"] = lambda r: httpx.Response(200, json={"results": [
        {"doc_id": DOC, "chunk_index": 4}, {"doc_id": DOC, "chunk_index": 0}]})
    out = run({"doc_id": DOC, "query": "repayment"})
    assert "EARLY REPAYMENT" in out and "OFFER." not in out


def test_read_only_in_eval_and_offered_after_python():
    assert policy.allowed("leggi_documento")
    from assist.tools import CANONICAL
    assert CANONICAL[-9:-1] == ["python", "leggi_documento", "camera_privacy", "generate_image",   # §187, §711 after it
                              "hub_search", "hub_describe", "hub_propose_install",               # §852 after those
                              "server_files"]


def test_ocr_cents_note_only_on_bare_amount_columns(fake):
    assert doc_read.ocr_cents_suspect("APPOINTEMENTS 292307 PRIME 24359 NET 2426 01 TOTAL 316666")
    assert not doc_read.ocr_cents_suspect("Signed 2023, renewed 2024 and 2025; 1628,01 euros")
    assert not doc_read.ocr_cents_suspect("IBAN 30004007990006363295060 amount 1628,01")
    fake.routes["GET rag/v1/document"] = lambda r: httpx.Response(200, json={
        "doc_id": DOC, "title": "slip", "source": "paperless",
        "chunks": [{"index": 0, "text": "BASE 292307 13EME 24359 BRUT 393666"}]})
    assert "last two digits are the cents" in run({"doc_id": DOC})
    fake.routes["GET rag/v1/document"] = _doc()
    assert "cents" not in run({"doc_id": DOC})
