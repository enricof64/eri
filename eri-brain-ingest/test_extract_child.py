# SPDX-License-Identifier: MPL-2.0
"""Extraction in a limited child process, and the streamed content_hash (RAM fallback of the eri-rust plan).

The two properties that matter: the hash is bit-identical to the old whole-file formula (it is the identity of the
indexed chunks: a different hash re-embeds them), and a child that dies takes one file with it, never the ingest."""
from __future__ import annotations

import asyncio
import hashlib
import os
import random
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from test_support import ING, _async_stub, _FakeWebDAV, _IngestCase, _run

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
EC = ING.extract_child


def _whole(b: bytes) -> str:
    return hashlib.md5(b.decode(errors="ignore").encode()).hexdigest()


def test_streamed_hash_equals_the_whole_file_formula_at_every_boundary(tmp_path):
    rng = random.Random(7)
    samples = [b"\xed\xa0\x80", b"\xe2\x82\xac" * 5, "🙂è".encode() * 9, b"\xf0\x9f\x99", b"\xef\xbb\xbfx\xc0\xaf",
               bytes(rng.randrange(256) for _ in range(5000)),
               bytes(rng.choice(b"\xc3\xa9\xe2\x82\xac\xf0\x9f\x99\x82a\n") for _ in range(3000))]
    samples += [p.read_bytes() for p in sorted(FIX.iterdir())]
    f = tmp_path / "x"
    for b in samples:
        f.write_bytes(b)
        for chunk in (1, 2, 3, 5, 7, 64, 4096, 1 << 20):
            assert ING.md5_utf8_ignore_file(str(f), chunk) == _whole(b), (len(b), chunk)


@pytest.fixture
def child_env(monkeypatch):
    # the child is a fresh interpreter: it needs packages/ on its path (in the image /app/packages is added by
    # ingest_core/__init__) and no network
    pp = os.pathsep.join([str(HERE.parent / "packages"), os.environ.get("PYTHONPATH", "")])
    monkeypatch.setenv("PYTHONPATH", pp)
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.invalid")
    yield
    asyncio.run(EC.close())


def _copy(tmp_path, name):
    p = tmp_path / ("in-" + name)
    p.write_bytes((FIX / name).read_bytes())
    return str(p)


def test_the_child_extracts_what_the_process_would(tmp_path, child_env):
    path = _copy(tmp_path, "prose_it.pdf")
    async def in_process():
        return await ING.extract_text((FIX / "prose_it.pdf").read_bytes(), "Relazione.pdf"), ING.PDF_PAGES.get()
    inline, inline_pages = asyncio.run(in_process())
    assert inline_pages, "the fixture must have page texts, or this test proves nothing"

    async def go():
        text = await EC.extract_file(path, "Relazione.pdf")
        return text, ING.PDF_PAGES.get()
    text, pages = asyncio.run(go())
    assert text == inline and len(text) > 100
    assert [tuple(p) for p in pages] == [tuple(p) for p in inline_pages], "page numbers must survive the process hop"
    assert not os.path.exists(path + ".txt"), "the text file of the child is removed"


def test_one_child_per_file_by_default(tmp_path, child_env):
    path = _copy(tmp_path, "table.pdf")

    async def go():
        await EC.extract_file(path, "a.pdf")
        first_gone = EC._worker.proc is None
        await EC.extract_file(path, "b.pdf")
        return first_gone
    assert asyncio.run(go()), "after its file the child exits: its memory goes back to the system"


def test_a_child_over_its_memory_limit_dies_alone(tmp_path, child_env, monkeypatch):
    monkeypatch.setenv("INGEST_EXTRACT_MAX_MB", "40")        # less than the interpreter needs
    path = _copy(tmp_path, "table.pdf")
    with pytest.raises(EC.ExtractCrashed):
        asyncio.run(EC.extract_file(path, "a.pdf"))
    monkeypatch.setenv("INGEST_EXTRACT_MAX_MB", "3072")
    assert asyncio.run(EC.extract_file(path, "a.pdf")), "the next file gets a new, healthy child"


def test_a_slow_file_is_killed_at_the_timeout(tmp_path, child_env, monkeypatch):
    monkeypatch.setattr(EC, "timeout_s", lambda: 0.001)
    path = _copy(tmp_path, "table.pdf")
    with pytest.raises(EC.ExtractCrashed, match="child killed"):
        asyncio.run(EC.extract_file(path, "a.pdf"))
    assert EC._worker.proc is None


class TestNextcloudCrash(_IngestCase):
    """A file that kills the extractor is retried a few times, then left alone until its ETag changes; the other
    files of the pass are indexed normally."""

    BASE = "/remote.php/dav/files/alice"
    CFG = {"url": "http://nc.test", "user": "alice", "password": "p"}

    def setUp(self):
        super().setUp()
        tree = {f"{self.BASE}/": "d", f"{self.BASE}/bad.pdf": "e1", f"{self.BASE}/good.md": "e2"}
        self.ingested, self.extracted = [], []

        async def _download(client, url, suffix):
            path = os.path.join(self.dir, url.rsplit("/", 1)[-1])
            with open(path, "wb") as fh:
                fh.write(b"contenuto del file " * 50)
            return path, 950, "h", 200

        async def _extract(path, fname, media=False):
            self.extracted.append(fname)
            if fname == "bad.pdf":
                raise ING.ExtractCrashed("limit")
            return "testo estratto abbastanza lungo " * 5

        async def _ingest(text, source, title, doc_id="", *a, **k):
            self.ingested.append(doc_id)
            return True
        self.patch("httpx", _FakeWebDAV(tree))
        self.patch("_download_to_temp", _download)
        self.patch("_extract", _extract)
        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _async_stub(result={}))
        self.patch("enqueue_weekly_distill", _async_stub())

    def test_crash_is_counted_and_capped(self):
        for _ in range(4):
            _run(ING._ingest_nextcloud_one("alice", self.CFG))
        self.assertEqual(self.extracted.count("bad.pdf"), ING.EXTRACT_MAX_ATTEMPTS)
        st = ING.load_state()[f"nc:{self.BASE}/bad.pdf"]
        self.assertEqual((st["status"], st["attempts"]), ("extract-failed", ING.EXTRACT_MAX_ATTEMPTS))
        self.assertIn(f"{self.BASE}/good.md", self.ingested)
        # the left-out document makes the source `degraded` with its reason (_run_source reads this list)
        self.assertTrue(any(d == f"{self.BASE}/bad.pdf" for d, _ in ING._enqueue_failures))
