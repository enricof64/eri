# SPDX-License-Identifier: MPL-2.0
"""shared/rag-golden/ replayed against ragcore (and through server.py, which re-exports it).

The files are the contract for a second implementation of the chunker, the job keys and the
rank fusion (rust-plan-data-plane §5.1-5.3). Regenerate with `python3 shared/rag-golden/gen.py`."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

import ragcore as rc
import test_search as ts

GOLDEN = Path(__file__).resolve().parent.parent / "shared" / "rag-golden"
_spec = importlib.util.spec_from_file_location("_rag_golden_gen", GOLDEN / "gen.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def _cases(name):
    # split on "\n" only: the texts hold \x1c, \x85 and  , which str.splitlines() also splits on
    return [json.loads(x) for x in (GOLDEN / name).read_text(encoding="utf-8").split("\n") if x]


def test_golden_files_are_current():
    for name, body in gen.files().items():
        assert (GOLDEN / name).read_text(encoding="utf-8") == body, \
            f"shared/rag-golden/{name} is stale: run python3 shared/rag-golden/gen.py"


@pytest.mark.parametrize("case", _cases("chunks.jsonl"), ids=lambda c: c["name"])
def test_chunks(case):
    starts = rc.normalize_page_starts(case["page_starts_in"])
    assert starts == case["page_starts"]
    got = []
    for c, a, b in ts.srv.chunk_spans(case["text"]):
        pages = rc.chunk_pages(starts, a, b)
        got.append({"chunk": c, "start": a, "end": b, "pages": list(pages) if pages else None})
        assert case["text"][a:b].strip() == c
    assert got == case["out"]


@pytest.mark.parametrize("case", _cases("keys.jsonl"), ids=lambda c: c["source"])
def test_job_keys(case):
    args = (case["user"], case["source"], case["doc_id"], case["pipeline_version"], case["content_hash"],
            case["text"], case["part_index"])
    assert rc.job_key(*args) == case["out"]["job"]
    assert rc.logical_job_key(case["user"], case["source"], case["doc_id"], case["part_index"]) == case["out"]["logical"]


@pytest.mark.parametrize("case", _cases("rrf.jsonl"), ids=lambda c: c.get("name") or str(c.get("x")))
def test_rrf_and_rounding(case):
    if case["fn"] == "round4":
        assert round(case["x"], 4) == case["out"]
        return
    merged = rc.rrf_fuse(case["vec"], case["fts"])
    assert [{"id": m["row"]["id"], "rrf": m["rrf"], "score": rc.hit_score(m)} for m in merged] == case["out"]
