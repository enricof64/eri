# SPDX-License-Identifier: AGPL-3.0-only
"""OCR_MAX_SIDE benchmark: one variant per process (fresh OpenVINO state).

  python ocr_max_side.py dims <imgdir>
  python ocr_max_side.py run <variant> <imgdir> <out.json>    variant: orig | noise | cap<N>
  python ocr_max_side.py compare <outdir>

Prints numbers only: never a file name, never recognised text.
"""
import io
import json
import os
import resource
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def rss_mb():
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) // 1024
    return 0


def maxrss_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024


def images(d):
    return sorted(os.path.join(d, x) for x in os.listdir(d))


def variant_bytes(data, variant):
    from PIL import Image, ImageOps
    import ocr_image
    if variant in ("orig", "orig2"):
        return data, None
    if variant == "noise":
        # a change that should not matter: upright, re-encoded once, same size
        with Image.open(io.BytesIO(data)) as im:
            img = ocr_image._flat(ImageOps.exif_transpose(im))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=95, subsampling=0)
            return out.getvalue(), img.size
    if variant.startswith("cap"):
        b, info = ocr_image.shrink(data, int(variant[3:]))
        return b, (info[2], info[3]) if info else None
    raise SystemExit(f"unknown variant {variant}")


def result_text(result):
    data = result.json if hasattr(result, "json") else result
    if callable(data):
        data = data()
    if isinstance(data, str):
        data = json.loads(data)
    data = data.get("res", data) if isinstance(data, dict) else {}
    texts = data.get("rec_texts") or []
    texts = [str(t).strip() for t in texts if str(t).strip()]
    scores = [float(s) for s in (data.get("rec_scores") or []) if isinstance(s, (int, float))]
    return "\n".join(texts), (sum(scores) / len(scores) if scores else 0.0)


def cmd_dims(d):
    from PIL import Image, ImageOps
    rows = []
    for p in images(d):
        try:
            with Image.open(p) as im:
                w, h = ImageOps.exif_transpose(im).size
                rows.append(max(w, h))
        except Exception:  # noqa: BLE001
            rows.append(-1)
    rows.sort()
    print(json.dumps({"n": len(rows), "unreadable": rows.count(-1),
                      "longest_side_px": {"min": rows[0], "p50": rows[len(rows) // 2], "max": rows[-1]},
                      "over_2500": sum(1 for r in rows if r > 2500), "over_3000": sum(1 for r in rows if r > 3000),
                      "over_4000": sum(1 for r in rows if r > 4000)}))


def cmd_run(variant, d, out):
    threads = int(os.getenv("OCR_THREADS", "8"))
    t0 = time.perf_counter()
    from paddleocr import PaddleOCR
    ocr = PaddleOCR(device="cpu", enable_hpi=True, cpu_threads=threads,
                    engine_config={"hpi": {"backend": "openvino", "backend_config": {"cpu_num_threads": threads}}},
                    use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False)
    build_s = time.perf_counter() - t0
    base_rss = rss_mb()
    rows = []
    for i, p in enumerate(images(d)):
        data = open(p, "rb").read()
        try:
            t = time.perf_counter()
            b, size = variant_bytes(data, variant)
            prep = time.perf_counter() - t
        except Exception as e:  # noqa: BLE001
            rows.append({"i": i, "error": type(e).__name__})
            continue
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            f.write(b)
            f.flush()
            t = time.perf_counter()
            try:
                res = list(ocr.predict(f.name))
            except Exception as e:  # noqa: BLE001
                rows.append({"i": i, "error": type(e).__name__})
                continue
            dt = time.perf_counter() - t
        parsed = [result_text(r) for r in res]
        text = "\n".join(x for x, _ in parsed if x)
        conf = parsed[0][1] if parsed else 0.0
        rows.append({"i": i, "bytes_in": len(data), "bytes_sent": len(b), "resized_to": size,
                     "prep_s": round(prep, 4), "ocr_s": round(dt, 3), "conf": round(conf, 4),
                     "rss_mb": rss_mb(), "maxrss_mb": maxrss_mb(), "text": text})
        print(f"{variant} {i:03d} ocr={dt:6.2f}s rss={rss_mb()}MiB", flush=True)
    json.dump({"variant": variant, "build_s": round(build_s, 1), "base_rss_mb": base_rss,
               "peak_rss_mb": maxrss_mb(), "rows": rows}, open(out, "w"))


# ── comparison ──────────────────────────────────────────────────────────────

def norm(s):
    return " ".join(s.split())


def lev(a, b):
    try:
        from rapidfuzz.distance import Levenshtein
        return Levenshtein.distance(a, b)
    except ImportError:
        pass
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(ref, hyp):
    ref, hyp = norm(ref), norm(hyp)
    if not ref:
        return 0.0 if not hyp else 1.0
    return lev(ref, hyp) / len(ref)


def token_f1(ref, hyp):
    from collections import Counter
    r, h = Counter(ref.lower().split()), Counter(hyp.lower().split())
    if not r and not h:
        return 1.0
    common = sum((r & h).values())
    if common == 0:
        return 0.0
    p, rc = common / sum(h.values()), common / sum(r.values())
    return 2 * p * rc / (p + rc)


def stats(xs):
    xs = sorted(xs)
    if not xs:
        return {}
    n = len(xs)
    return {"n": n, "mean": round(sum(xs) / n, 4), "median": round(xs[n // 2], 4),
            "p90": round(xs[min(n - 1, int(n * 0.9))], 4), "worst": round(xs[-1], 4)}


def cmd_compare(outdir):
    runs = {}
    for f in sorted(os.listdir(outdir)):
        if f.endswith(".json"):
            r = json.load(open(os.path.join(outdir, f)))
            runs[r["variant"]] = r
    ref = {row["i"]: row for row in runs["orig"]["rows"] if "text" in row}
    report = {}
    for v, r in runs.items():
        rows = [row for row in r["rows"] if "text" in row and row["i"] in ref]
        resized = [row for row in rows if row.get("resized_to")] if v.startswith("cap") else rows
        c_all = [cer(ref[row["i"]]["text"], row["text"]) for row in rows]
        f_all = [token_f1(ref[row["i"]]["text"], row["text"]) for row in rows]
        c_rs = [cer(ref[row["i"]]["text"], row["text"]) for row in resized]
        f_rs = [token_f1(ref[row["i"]]["text"], row["text"]) for row in resized]
        report[v] = {
            "images": len(rows), "errors": sum(1 for row in r["rows"] if "error" in row),
            "resized": len(resized) if v.startswith("cap") else None,
            "ocr_time_s_total": round(sum(row["ocr_s"] for row in rows), 1),
            "ocr_time_s_resized": round(sum(row["ocr_s"] for row in resized), 1),
            "ocr_time_s_resized_orig": round(sum(ref[row["i"]]["ocr_s"] for row in resized), 1),
            "prep_s_total": round(sum(row["prep_s"] for row in rows), 2),
            "peak_rss_mb": r["peak_rss_mb"], "base_rss_mb": r["base_rss_mb"],
            "final_rss_mb": rows[-1]["rss_mb"] if rows else None,
            "bytes_sent_total_mb": round(sum(row["bytes_sent"] for row in rows) / 2**20, 1),
            "chars_total": sum(len(norm(row["text"])) for row in rows),
            "mean_conf": round(sum(row["conf"] for row in rows) / max(1, len(rows)), 4),
            "cer_vs_orig_all": stats(c_all), "token_f1_vs_orig_all": stats(f_all),
            "cer_vs_orig_resized": stats(c_rs), "token_f1_vs_orig_resized": stats(f_rs),
        }
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "dims":
        cmd_dims(a[1])
    elif a[0] == "run":
        cmd_run(a[1], a[2], a[3])
    elif a[0] == "compare":
        cmd_compare(a[1])
