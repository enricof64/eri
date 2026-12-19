#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates the RAG vectors (D0 of the data plane, rust-plan §5.1-5.3) from eri-rag-api/ragcore.py.

    python3 shared/rag-golden/gen.py          # rewrite chunks.jsonl, keys.jsonl, rrf.jsonl
    python3 shared/rag-golden/gen.py --check  # exit 1 when a file is stale

chunks.jsonl  text (+ page starts) -> chunks with their (start, end) in CODE POINTS and their pages
keys.jsonl    ingest request parts -> out.job (job_key) / out.logical (logical_job_key)
rrf.jsonl     vector and full-text hit lists -> fused order and the displayed score

The traps a second implementation must reproduce: offsets in code points, Python's `str.strip()`
(it also strips \\x1c-\\x1f and \\x85), the order of equal RRF scores (vector hits first, stable
sort) and `round()` half to even. All text is synthetic.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "eri-rag-api"))
import ragcore as rc  # noqa: E402


def _para(seed: str, n: int) -> str:
    words = ["contratto", "fattura", "échéance", "città", "naïve", "Straße", "😀", "dossier", "IBAN",
             "bolletta", "garanzia", "résumé", "perché", "più", "voilà"]
    out = []
    for i in range(n):
        out.append(words[(i * 7 + len(seed)) % len(words)])
    return seed + " " + " ".join(out)


def texts():
    long_words = " ".join(f"parola{i}" for i in range(400))
    sentences = ". ".join(_para(f"Frase {i}", 9) for i in range(40)) + "."
    paragraphs = "\n\n".join(_para(f"Paragrafo {i}", 30) for i in range(12))
    return [
        ("empty", ""),
        ("short_dropped", "troppo corto"),
        ("exactly_min", "x" * 41),
        ("one_chunk_accents", _para("Città di Parigi, échéance", 20)),
        ("no_boundary", long_words),
        ("sentences", sentences),
        ("paragraphs", paragraphs),
        ("crlf", paragraphs.replace("\n", "\r\n")),
        ("nbsp_and_controls", ("\xa0\x1c\x1d" + _para("Inizio", 120) + "\x1e\x1f\x85\n\n"
                               + _para("Seconda parte", 150) + " \xa0")),
        ("emoji_dense", "😀🎉" * 300 + ". " + "fine " * 50),
        ("question_marks", "? ".join(_para(f"Domanda {i}", 12) for i in range(30))),
        ("newline_only", "\n".join(_para(f"riga {i}", 6) for i in range(60))),
    ]


PAGE_STARTS = {
    "paragraphs": [[0, 1], [700, 2], [1500, 3], [2600, 4]],
    "sentences": [[0, 1], [5, 2], [5, 3], [-1, 4], [900, True], [1200, 7]],   # malformed pairs dropped
    "nbsp_and_controls": [[0, 1], [10, 2], [1000, 3]],
}


def chunk_cases():
    out = []
    for name, text in texts():
        spans = rc.chunk_spans(text)
        starts = rc.normalize_page_starts(PAGE_STARTS.get(name))
        out.append({"fn": "chunk_spans", "name": name, "text": text, "page_starts_in": PAGE_STARTS.get(name),
                    "page_starts": starts,
                    "out": [{"chunk": c, "start": a, "end": b,
                             "pages": list(rc.chunk_pages(starts, a, b)) if rc.chunk_pages(starts, a, b) else None}
                            for c, a, b in spans]})
    return out


def key_cases():
    out = []
    for user, source, doc_id, pv, ch, text, part in [
            ("alice", "nextcloud", "/remote.php/dav/files/alice/Docs/a b.pdf", "v1", "abc123", "testo", 0),
            ("alice", "nextcloud", "/remote.php/dav/files/alice/Docs/a b.pdf", "v1", "abc123", "testo", 3),
            ("alice", "paperless", "42", "v2", "", "testo senza hash", 0),
            ("bob", "affine", "doc:ü/é", "v1", "", "città 😀", 1),
            ("family", "hinotes", "", "v1", "h", "", 0)]:
        out.append({"fn": "job_keys", "user": user, "source": source, "doc_id": doc_id,
                    "pipeline_version": pv, "content_hash": ch, "text": text, "part_index": part,
                    "out": {"job": rc.job_key(user, source, doc_id, pv, ch, text, part),
                            "logical": rc.logical_job_key(user, source, doc_id, part)}})
    return out


def _hits(ids, scores):
    return [{"id": i, "score": s} for i, s in zip(ids, scores)]


def rrf_cases():
    cases = [
        ("both_legs", _hits("abcd", [0.9, 0.8, 0.7, 0.6]), _hits("cxa", [0.5, 0.4, 0.3])),
        ("ties_vector_first", _hits("ab", [0.5, 0.5]), _hits("cd", [0.2, 0.2])),   # a,c tie; b,d tie
        ("fts_only", [], _hits("pqr", [0.3, 0.2, 0.1])),
        ("vector_only", _hits("pq", [0.31, 0.3]), []),
        ("same_rank_both", _hits("ab", [0.7, 0.6]), _hits("ba", [0.9, 0.8])),
        ("long_lists", _hits([f"v{i}" for i in range(16)], [1 - i / 100 for i in range(16)]),
         _hits([f"v{i}" for i in range(15, -1, -2)] + [f"f{i}" for i in range(8)], [0.1] * 16)),
    ]
    out = []
    for name, vec, fts in cases:
        merged = rc.rrf_fuse(vec, fts)
        out.append({"fn": "rrf_fuse", "name": name, "vec": vec, "fts": fts,
                    "out": [{"id": m["row"]["id"], "rrf": m["rrf"], "score": rc.hit_score(m)} for m in merged]})
    for x in (0.12345, 0.12355, 0.98765, 0.5, 2.5, 0.016393442622950822 * 60):
        out.append({"fn": "round4", "x": x, "out": round(x, 4)})
    return out


def _render(rows):
    return "".join(json.dumps(c, sort_keys=True, ensure_ascii=False) + "\n" for c in rows)


def files():
    return {"chunks.jsonl": _render(chunk_cases()), "keys.jsonl": _render(key_cases()),
            "rrf.jsonl": _render(rrf_cases())}


if __name__ == "__main__":
    out = files()
    if "--check" in sys.argv:
        stale = [n for n, body in out.items() if not (HERE / n).exists() or (HERE / n).read_text(encoding="utf-8") != body]
        for n in stale:
            print(f"stale: shared/rag-golden/{n} (run python3 shared/rag-golden/gen.py and commit it)")
        sys.exit(1 if stale else 0)
    for n, body in out.items():
        (HERE / n).write_text(body, encoding="utf-8")
        print(f"wrote {HERE / n} ({body.count(chr(10))} cases)")
