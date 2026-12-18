# Shrinking images before OCR (`OCR_MAX_SIDE`): benchmark

Question from the owner: cap the longest side of an image before it reaches
paddle-ocr, *"if there is no impact and it improves performance"*. The cap is
in [`eri-brain-ingest/extractors/ocr_image.py`](../../eri-brain-ingest/extractors/ocr_image.py).

The cap keeps the aspect ratio and never upscales. The EXIF orientation is
applied first. Photos stay JPEG at quality 95 without chroma subsampling;
scans stay lossless PNG. Anything that cannot be decoded is sent unchanged.

**Verdict: it ships OFF (`OCR_MAX_SIDE` unset or 0).** Against the
full-resolution output, the change on real documents is larger than the
measurement noise, so the "equal within noise" rule is not met.

Against ground truth, on synthetic pages, it is equal or better. It also cuts
the OCR service's peak memory by 1.9–2.8 GB. `OCR_MAX_SIDE=3000` is a
reasonable opt-in for a memory-tight host; the numbers are below.

## Where images reach OCR

- `eri-brain-ingest` → `ocr-proxy` → `paddle-ocr` (PP-OCRv6 medium, OpenVINO, CPU).
- **Images** (`_extract_image_ocr`) were sent at their original size. Phone
  photos are 12–48 MP, and scans are up to 14 000 px on the longest side.
- **Scanned PDFs** are rendered at 150 dpi (an A4 is 1240×1754). The cap
  only touches pages larger than that (posters, drawings).
- `eri-rag-api` does not call OCR.
- `ocr-proxy` and `paddle-ocr` are local images outside this repository.
  This change is on the sending side only.

## Method

- **Service**: a separate container of the production image
  `paddle-ocr:1.1.0-memfix`.
  - It used a copy of the models, with no network, 8 threads and a 10 GB
    memory cap, with the same pipeline flags as `server.py`.
  - It ran with no other heavy job on the host.
- **One variant per process**: fresh OpenVINO state each time, because the
  runtime's memory ratchets up to the largest input it has seen.
- **Peak memory** is the process `ru_maxrss`.
- **Time** is the sum of `predict()` calls.
- **Variants**:
  - `orig`: the bytes as they are today.
  - `orig2`: the same again, a determinism check.
  - `noise`: upright, re-encoded once as JPEG q95 at full size. It is a
    change that should not matter, and it gives the noise floor.
  - `capN`: the shrink at N px.
- **Real set**: 45 document-like images (scans, photos, receipts, cards)
  from a real Nextcloud archive (contents never published), the source ingest reads images from.
  - Images stored in Paperless arrive as PDFs, which take the 150 dpi path.
  - The images were copied read-only to a private temp dir under anonymous
    names and deleted afterwards. No names or text appear here.
  - Longest side: median 2163 px, maximum 14 028 px. 20 images are over
    3000 px and 5 are over 4000 px.
- **Synthetic set (ground truth)**: 16 pages of fictional Italian text with
  amounts, dates and codes, at 6, 8, 10 and 12 pt.
  - A4 scans at 300 and 600 dpi.
  - Phone-like photos at 4000×3000 and 8000×6000: page slightly rotated,
    blurred, noisy, JPEG q85.
- **Metrics**:
  - CER is the Levenshtein distance divided by the reference length,
    after whitespace normalisation.
  - Token F1 is the multiset of lower-cased tokens.
  - On the real set the reference is `orig`; on the synthetic set it is
    the truth.

Scripts: [`tools/ocr_max_side.py`](tools/ocr_max_side.py) (run and compare),
[`tools/ocr_max_side_synth.py`](tools/ocr_max_side_synth.py) (pages and truth),
[`tools/ocr_max_side_detail.py`](tools/ocr_max_side_detail.py) (per-image numbers).

## Results: real set (45 images; 20 are resized at 2500 and 3000, 24 at 2000)

| Variant | Peak RSS | OCR time, resized images | Mean CER vs orig, resized | Median CER, resized | Worst token F1 | Mean confidence |
|---|---|---|---|---|---|---|
| orig | **7515 MB** | 116.9 s | — | — | — | 0.770 |
| orig2 | 7483 MB | (151 s total vs 194 s: ±25 % host noise) | 0 (deterministic) | 0 | 1.000 | 0.770 |
| noise (re-encode) | 7557 MB | — | **0.0066** | ≈0 | 0.913 | 0.756 |
| cap3000 | 5602 MB (−1.9 GB) | 118.2 s (same) | 0.030 | 0.015 | 0.725 | 0.772 |
| cap2500 | 4704 MB (−2.8 GB) | 75.5 s (−35 %) | 0.037 | 0.033 | 0.708 | 0.774 |
| cap2000 | 4011 MB (−3.5 GB) | 75.9 s* | 0.067 | 0.032 | 0.645 | 0.770 |

\* At 2000, 24 images are resized; their `orig` time is 132 s.

Reading the table:

- The text changes most on **300 and 600 dpi A4 scans** (3508 and 7016 px).
  Nine of the 20 resized images move by more than 1 % CER at 3000. The
  largest move is token F1 0.725, on a 600 dpi scan.
- Phone photos of 3500 px or less move very little: CER ≤ 0.008 at 3000.
- Recognition confidence does not drop at any cap.
- Without ground truth, the real set says the output **changes**, not that
  it gets **worse**.

## Results: synthetic set (ground truth)

| Variant | Mean CER vs truth | Mean token F1 | OCR time | Peak RSS |
|---|---|---|---|---|
| orig | 0.0010 | 0.990 | 250 s | 6120 MB |
| noise | 0.0010 | 0.989 | 250 s | 6121 MB |
| cap3000 | **0.0003** | 0.998 | 151 s | 5037 MB |
| cap2500 | **0.0002** | 0.999 | 175 s | 4026 MB |
| cap2000 | 0.0004 | 0.997 | 138 s | 3373 MB |

- Every cap is **equal or better** than full resolution. The photos gain the
  most: blur and noise at full resolution cost more than the lost pixels.
- At 2000 px, 6 pt text on a scan starts to lose characters (CER 0.0026 vs 0).
  That is why the floor is `MIN_MAX_SIDE` = 1000 px and 2000 is not
  suggested.

## Decision

- **Default: off.** The owner's rule was "only if equal within noise", and
  on real documents the text differs from today's by about 4.5× the
  re-encode noise floor (mean CER 0.030 vs 0.0066 on the resized images).
- On a known truth it is not worse, so the change is probably neutral or
  positive. "Probably" is not "measured on the real corpus", so nothing
  changes for anyone until the owner opts in.
- **Opt-in**: `OCR_MAX_SIDE=3000` in `.env` (eri-brain-ingest).
  - It cuts the OCR service's peak memory from 7.5 to 5.6 GB on this set,
    below the paddle-ocr `mem_limit` (11 GB) with a wider margin.
  - It leaves time unchanged (the detector already limits its own input to
    4000 px).
- `2500` also saves 35 % of OCR time on the large images, at a slightly
  larger text drift.
- To turn the default on later, the evidence would be a ground-truth check
  on real 300/600 dpi scans (a few pages transcribed by hand).

## Reproduce

```sh
# images (any folder of document photos/scans) and a copy of the paddle models
T=/tmp/ocr-bench; mkdir -p $T/out
for v in orig orig2 noise cap3000 cap2500 cap2000; do
  docker run --rm --network none -m 10g -v $T/models:/root/.paddlex -v $T/imgs:/imgs:ro \
    -v $T/out:/out -v $PWD/docs/benchmarks/tools:/code:ro -v $PWD/eri-brain-ingest/extractors/ocr_image.py:/code/ocr_image.py:ro \
    paddle-ocr:1.1.0-memfix python /code/ocr_max_side.py run $v /imgs /out/$v.json
done
docker run --rm -v $T/out:/out:ro -v $PWD/docs/benchmarks/tools:/code:ro paddle-ocr:1.1.0-memfix \
  python /code/ocr_max_side.py compare /out
```
