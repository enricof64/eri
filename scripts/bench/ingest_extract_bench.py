#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Text extraction time of eri-brain-ingest on the repo's own PDF fixtures (no network, no OCR).

  docker run --rm --network none -v <repo>/eri-brain-ingest/fixtures:/fx:ro -v $PWD:/bench:ro \
     --entrypoint python <eri-brain-ingest image> /bench/ingest_extract_bench.py [REPEAT]
Uses ingest.extract_text (the code the connectors call). Prints ms per file (p50 of REPEAT runs), chars, pages.
scan_ocr.pdf is skipped: it needs the OCR service (network).
"""
import asyncio, glob, json, os, sys, time

sys.path.insert(0, "/app")
os.environ.setdefault("OCR_PROXY_URL", "http://127.0.0.1:9")   # unreachable on purpose: no OCR in this bench
import ingest  # noqa: E402


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 2)


async def one(data, name):
    t = time.perf_counter()
    txt = await ingest.extract_text(data, name)
    ms = (time.perf_counter() - t) * 1000
    pages = None
    try:
        pages = len(ingest.PDF_PAGES.get() or [])
    except Exception:  # noqa: BLE001
        pass
    return ms, len(txt or ""), pages


def main():
    rep = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    out = {}
    for f in sorted(glob.glob("/fx/*.pdf")):
        name = os.path.basename(f)
        if "scan" in name:
            continue
        data = open(f, "rb").read()
        runs = [asyncio.run(one(data, name)) for _ in range(rep)]
        out[name] = {"bytes": len(data), "p50_ms": pct([r[0] for r in runs], 50), "max_ms": round(max(r[0] for r in runs), 1),
                     "chars": runs[0][1], "pages": runs[0][2]}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
