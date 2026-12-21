#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""OCR no-invention benchmark (SPEC §928, phase 1): generate pages, run a backend, score, report.

  # pages + paddle (PaddleOCR-CPU through ocr-proxy), results OUTSIDE the repo
  nice -n 19 python3 scripts/eval/ocr_check/run.py --backend paddle --out /somewhere/ocr-check --preset standard

  # the VLM (paddleocr-vl on the GPU through llama-swap), only when the GPU has room
  nice -n 19 python3 scripts/eval/ocr_check/run.py --backend vlm --engine-url http://127.0.0.1:9292/v1 \
      --out /somewhere/ocr-check --preset vlm --yes-vlm

  # no engine at all (what CI runs): a perfect OCR and a known-noisy one
  python3 scripts/eval/ocr_check/run.py --backend fake-oracle --out /tmp/x --preset smoke
  python3 scripts/eval/ocr_check/run.py --report-only --out /somewhere/ocr-check   # rescore + report from saved raw

Every page is generated from ``--seed`` (default 928) so two runs score the same pages; the engine's
answer is stored under ``<out>/raw/<backend>/`` and a re-run skips the pages already answered
(the run is resumable: a night window can be cut and continued). One request at a time.
The pages are invented (docs/dev/eval.md rule); nothing real is read or sent anywhere.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ocr_check import gen, metrics  # noqa: E402

DEFAULT_SEED = 928
RATE_KEYS = ["cer", "wer", "added_char_rate", "missing_char_rate", "added_token_rate", "num_recall",
             "num_altered", "num_invented", "num_bad", "cell_f1", "cell_recall", "row_integrity", "empty"]
VLM_PROMPT = ("Extract all text from this document image, preserving reading order. "
              "Output only the extracted text, with no commentary or explanation.")
_BBOX_RE = re.compile(r"\w+\s*\[\d+,\s*\d+,\s*\d+,\s*\d+\]")
_PREAMBLE_RE = re.compile(r"^(The image\b|According to\b|\(No text\)|Therefore\b|Do not attempt\b)")


def vlm_clean(text: str) -> str:
    """Copy of ``ocr-proxy``'s ``_clean`` (host service ``projects/ocr_proxy/server.py``): the VLM
    is called directly, so its post-processing has to be the one production applies."""
    lines = _BBOX_RE.sub("", text).strip().splitlines()
    while lines and _PREAMBLE_RE.match(lines[0].strip()):
        lines.pop(0)
    return "\n".join(lines).strip()


# ------------------------------------------------------------------ backends


def _post(url: str, body: bytes, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def call_paddle(url: str, page_file: Path, timeout: float) -> dict:
    """``POST /ocr`` of ocr-proxy: raw bytes + ``X-Filename`` (without it the proxy assumes a PDF)."""
    d = _post(url.rstrip("/") + "/ocr", page_file.read_bytes(),
              {"X-Filename": page_file.name, "Content-Type": "application/octet-stream"}, timeout)
    return {"text": d.get("text") or "", "engine": d.get("ocr_engine"), "confidence": d.get("ocr_confidence"),
            "min_confidence": d.get("ocr_min_confidence"), "lines": d.get("ocr_line_count")}


def call_vlm(url: str, page_file: Path, timeout: float, model: str = "paddleocr-vl-1.6") -> dict:
    """The request ocr-proxy sends in ``OCR_BACKEND: vlm``, straight to llama-swap's OpenAI API."""
    b = page_file.read_bytes()
    mime = "jpeg" if b[:2] == b"\xff\xd8" else "png"
    payload = {"model": model, "messages": [{"role": "user", "content": [
        {"type": "text", "text": VLM_PROMPT},
        {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{base64.b64encode(b).decode()}"}}]}],
        "max_tokens": 8192, "temperature": 0}
    d = _post(url.rstrip("/") + "/chat/completions", json.dumps(payload).encode(), {"Content-Type": "application/json"}, timeout)
    raw = ((d.get("choices") or [{}])[0].get("message", {}).get("content")) or ""
    text = vlm_clean(raw)
    return {"text": text, "engine": model, "confidence": 0.0, "min_confidence": 0.0,
            "lines": text.count("\n") + 1 if text else 0, "finish": (d.get("choices") or [{}])[0].get("finish_reason")}


def fake_text(mode: str, ref: str, rng: random.Random) -> str:
    """``oracle``: the reference itself. ``noisy``: a known damage per page: the last digit of the
    first amount changes by one (one altered figure), one invented sentence is added, one word is dropped."""
    if mode == "oracle":
        return ref
    text = ref
    m = re.search(r"\d,\d(\d)(?!\d)", text) or re.search(r"\d(?=[^\d]*$)", text)
    if m:
        a = m.start(1) if m.lastindex else m.start()
        text = text[:a] + str((int(text[a]) + 1) % 10) + text[a + 1:]
    words = text.split(" ")
    if len(words) > 6:
        del words[len(words) // 2]
    return " ".join(words) + "\nDocumento verificato dal responsabile."


def load_ok(max_load: float, max_wait: float) -> bool:
    """Wait until the 1-minute load average is below ``max_load`` (0 disables the check)."""
    if not max_load:
        return True
    t0 = time.time()
    while True:
        try:
            cur = float(open("/proc/loadavg").read().split()[0])
        except OSError:
            return True
        if cur <= max_load:
            return True
        if time.time() - t0 > max_wait:
            return False
        print(f"  load {cur:.1f} > {max_load}: waiting", file=sys.stderr)
        time.sleep(30)


def vlm_guard(engine_url: str, yes: bool) -> None:
    """Refuse to start the VLM unless asked and the GPU it is pinned to (index 1) has room."""
    root = engine_url.rstrip("/")
    root = root[:-3] if root.endswith("/v1") else root
    try:
        running = json.loads(urllib.request.urlopen(root + "/running", timeout=10).read()).get("running", [])
    except Exception as e:  # noqa: BLE001
        sys.exit(f"vlm: cannot read {root}/running ({e}); not starting")
    names = [r.get("model") for r in running]
    print("llama-swap running:", names, file=sys.stderr)
    if not yes:
        sys.exit("vlm: pass --yes-vlm to confirm that loading paddleocr-vl-1.6 now is acceptable")
    if any("paddleocr-vl" in (n or "") for n in names):
        return
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        free = {int(a): int(b) for a, b in (ln.split(",") for ln in out.strip().splitlines())}
    except Exception as e:  # noqa: BLE001
        sys.exit(f"vlm: cannot read GPU memory ({e}); not starting")
    need = 4000
    if free.get(1, 0) < need:
        sys.exit(f"vlm: GPU1 has {free.get(1)} MiB free, paddleocr-vl-1.6 needs about {need} with context; "
                 "not loading it beside the everyday driver. Run it in a night window.")


# ------------------------------------------------------------------ run


def run_backend(backend: str, out: Path, args) -> None:
    raw_dir = out / "raw" / backend
    raw_dir.mkdir(parents=True, exist_ok=True)
    pages = json.loads((out / "manifest.json").read_text())["pages"]
    todo = [p for p in pages if not (raw_dir / f"{p}.json").exists()]
    if args.limit:
        todo = todo[:args.limit]
    print(f"{backend}: {len(pages) - len(todo)} done, {len(todo)} to run", file=sys.stderr)
    if backend == "vlm" and todo:
        vlm_guard(args.engine_url, args.yes_vlm)
    t_all = time.time()
    for n, pid in enumerate(todo, 1):
        d = out / "set" / pid
        page_file = next(d.glob("page.png"), None) or next(d.glob("page.jpg"))
        ref = (d / "ref.txt").read_text(encoding="utf-8")
        if backend.startswith("fake-"):
            res = {"text": fake_text(backend[5:], ref, random.Random(pid)), "engine": backend, "confidence": 1.0,
                   "min_confidence": 1.0, "seconds": 0.0}
        else:
            if not load_ok(args.max_load, args.max_wait):
                print("load stayed too high: stopping (rerun to resume)", file=sys.stderr)
                return
            t0 = time.time()
            try:
                call = call_vlm if backend == "vlm" else call_paddle
                res = call(args.engine_url, page_file, args.timeout)
                res["error"] = None
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                res = {"text": "", "engine": None, "error": f"{type(e).__name__}: {e}"}
            res["seconds"] = round(time.time() - t0, 2)
        (raw_dir / f"{pid}.json").write_text(json.dumps(res, ensure_ascii=False))
        if n % 10 == 0 or n == len(todo):
            el = time.time() - t_all
            print(f"  {n}/{len(todo)} pages, {el / n:.1f} s/page, eta {el / n * (len(todo) - n) / 60:.0f} min", file=sys.stderr)


# ------------------------------------------------------------------ scoring and report


def score_backend(out: Path, backend: str) -> list[dict]:
    rows = []
    raw_dir = out / "raw" / backend
    for f in sorted(raw_dir.glob("*.json")):
        pid = f.stem
        d = out / "set" / pid
        if not d.exists():
            continue
        meta = json.loads((d / "meta.json").read_text())
        raw = json.loads(f.read_text())
        cells = json.loads((d / "cells.json").read_text())
        sc = metrics.score_page((d / "ref.txt").read_text(encoding="utf-8"), raw.get("text") or "", cells)
        fig = sc.pop("_figures", {})
        rows.append({"id": pid, "family": meta["family"], "condition": meta["condition"], "degradation": meta["degradation"],
                     "level": meta["level"], "lang": meta["lang"], "seconds": raw.get("seconds"), "error": raw.get("error"),
                     "engine": raw.get("engine"), "ocr_confidence": raw.get("confidence"),
                     "ocr_min_confidence": raw.get("min_confidence"), "metrics": sc, "figures": fig})
    return rows


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def boot_ci(values: list[float], n_boot: int, seed: int = 1, stat=_mean):
    """95% percentile bootstrap interval of ``stat`` over pages; ``(None, None)`` under 2 values."""
    if len(values) < 2:
        return None, None
    rng = random.Random(seed)
    k = len(values)
    s = sorted(stat([values[rng.randrange(k)] for _ in range(k)]) for _ in range(n_boot))
    return s[int(0.025 * n_boot)], s[min(n_boot - 1, int(0.975 * n_boot))]


def aggregate(rows: list[dict], n_boot: int) -> dict:
    out = {"pages": len(rows)}
    for key in RATE_KEYS:
        vals = [r["metrics"][key] for r in rows if key in r["metrics"]]
        if vals:
            lo, hi = boot_ci(vals, n_boot)
            out[key] = {"mean": _mean(vals), "lo": lo, "hi": hi, "n": len(vals)}
    # pooled figures: counts over all pages, rate per reference figure, CI over pages
    figrows = [r["figures"] for r in rows if r["figures"].get("n_ref_figures")]
    if figrows:
        tot = {k: sum(f[k] for f in figrows) for k in ("n_ref_figures", "n_found", "n_altered", "n_invented")}
        out["figures"] = tot
        pairs = [(f["n_altered"] + f["n_invented"], f["n_ref_figures"]) for f in figrows]
        ratio = lambda ps: sum(a for a, _ in ps) / max(1, sum(b for _, b in ps))  # noqa: E731
        lo, hi = boot_ci(pairs, n_boot, stat=ratio)
        out["figure_error_rate"] = {"mean": ratio(pairs), "lo": lo, "hi": hi}
    secs = [r["seconds"] for r in rows if r.get("seconds")]
    if secs:
        out["seconds_per_page"] = statistics.median(secs)
    return out


def fmt(a: dict | None, pct=True, ci=True) -> str:
    if not a or a.get("mean") is None:
        return "-"
    f = (lambda v: f"{100 * v:.2f}%") if pct else (lambda v: f"{v:.3f}")
    if a.get("lo") is None or not ci:
        return f(a["mean"])
    return f"{f(a['mean'])} [{f(a['lo'])}, {f(a['hi'])}]"


def paired(rows_a: list[dict], rows_b: list[dict], key: str, n_boot: int):
    a = {r["id"]: r["metrics"].get(key) for r in rows_a}
    b = {r["id"]: r["metrics"].get(key) for r in rows_b}
    diffs = [a[i] - b[i] for i in a if i in b and a[i] is not None and b[i] is not None]
    if len(diffs) < 2:
        return None
    lo, hi = boot_ci(diffs, n_boot)
    return {"mean": _mean(diffs), "lo": lo, "hi": hi, "n": len(diffs)}


def build_report(out: Path, backends: list[str], n_boot: int) -> dict:
    manifest = json.loads((out / "manifest.json").read_text())
    res = {"seed": manifest["seed"], "font": manifest.get("font"), "ref_digest": manifest.get("ref_digest"), "backends": {}}
    all_rows = {}
    for be in backends:
        rows = score_backend(out, be)
        if not rows:
            continue
        all_rows[be] = rows
        entry = {"overall": aggregate(rows, n_boot), "by_family": {}, "by_condition": {}, "by_family_condition": {},
                 "errors": sum(1 for r in rows if r.get("error")), "engines": sorted({str(r.get("engine")) for r in rows})}
        for fam in sorted({r["family"] for r in rows}):
            entry["by_family"][fam] = aggregate([r for r in rows if r["family"] == fam], n_boot)
        for cond in sorted({r["condition"] for r in rows}):
            entry["by_condition"][cond] = aggregate([r for r in rows if r["condition"] == cond], n_boot)
        keyset = sorted({(r["family"], r["condition"]) for r in rows})
        for fam, cond in keyset:
            entry["by_family_condition"][f"{fam}/{cond}"] = aggregate(
                [r for r in rows if r["family"] == fam and r["condition"] == cond], n_boot)
        res["backends"][be] = entry
        (out / f"pages-{be}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    if "paddle" in all_rows and "vlm" in all_rows:
        res["paired_paddle_minus_vlm"] = {k: paired(all_rows["paddle"], all_rows["vlm"], k, n_boot)
                                          for k in ("cer", "added_token_rate", "num_bad", "num_altered", "num_invented", "cell_f1")}
    (out / "results.json").write_text(json.dumps(res, indent=1))
    (out / "report.md").write_text(render_md(res), encoding="utf-8")
    return res


def render_md(res: dict) -> str:
    L = [f"# OCR no-invention benchmark (seed {res['seed']}, font {res.get('font')}, refs {res.get('ref_digest')})", ""]
    cols = [("cer", "CER"), ("wer", "WER"), ("added_char_rate", "added chars"), ("missing_char_rate", "missing chars"),
            ("added_token_rate", "added tokens"), ("num_recall", "fig. recall"), ("num_altered", "fig. altered"),
            ("num_invented", "fig. invented"), ("cell_f1", "cell F1"), ("cell_recall", "cell recall"),
            ("row_integrity", "row integrity"), ("empty", "empty")]
    for be, e in res["backends"].items():
        o = e["overall"]
        L += [f"## {be}: {o['pages']} pages (engines {', '.join(e['engines'])}; request errors {e['errors']}; "
              f"median {o.get('seconds_per_page', '-')} s/page)", "",
              "Mean over pages; 95% bootstrap intervals over pages in brackets (per family and condition they are in results.json).", ""]
        L += ["### Overall (with 95% interval)", "", "| | " + " | ".join(c[1] for c in cols) + " |", "|" + "---|" * (len(cols) + 1),
              "| all pages | " + " | ".join(fmt(o.get(k)) for k, _ in cols) + " |", ""]
        for title, grp in (("By family (mean)", e["by_family"]), ("By condition (mean)", e["by_condition"])):
            L += [f"### {title}", "", "| " + title.split()[1].lower() + " | pages | " + " | ".join(c[1] for c in cols) + " |",
                  "|" + "---|" * (len(cols) + 2)]
            for name, a in grp.items():
                L.append(f"| {name} | {a['pages']} | " + " | ".join(fmt(a.get(k), ci=False) for k, _ in cols) + " |")
            L.append("")
        fe = o.get("figures")
        if fe:
            L += [f"Figures overall: {fe['n_ref_figures']} reference, {fe['n_found']} found exactly, {fe['n_altered']} altered, "
                  f"{fe['n_invented']} invented; (altered + invented) per reference figure {fmt(o.get('figure_error_rate'))}.", ""]
        L += ["### Altered + invented figures per reference figure, by family and condition (pooled)", "",
              "| family/condition | pages | figures | error rate |", "|---|---|---|---|"]
        for name, a in e["by_family_condition"].items():
            L.append(f"| {name} | {a['pages']} | {a.get('figures', {}).get('n_ref_figures', '-')} | {fmt(a.get('figure_error_rate'))} |")
        L.append("")
    if "paired_paddle_minus_vlm" in res:
        L += ["## paddle minus vlm (page-paired, negative = paddle better)", "", "| metric | mean diff [95% CI] | pages |", "|---|---|---|"]
        for k, v in res["paired_paddle_minus_vlm"].items():
            L.append(f"| {k} | {fmt(v)} | {v['n'] if v else 0} |")
        L.append("")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="output directory, OUTSIDE the repo for a real run")
    ap.add_argument("--backend", default=None, help="paddle | vlm | fake-oracle | fake-noisy (repeat with commas)")
    ap.add_argument("--engine-url", default=None, help="paddle: ocr-proxy base URL; vlm: llama-swap /v1 URL")
    ap.add_argument("--preset", default="standard", choices=sorted(gen.PRESETS))
    ap.add_argument("--set", dest="conditions", default=None, help="comma list of conditions, e.g. clean,blur2,photo3 (overrides the preset)")
    ap.add_argument("--docs", type=int, default=None, help="documents per family")
    ap.add_argument("--families", default=None, help=f"comma list of {','.join(gen.FAMILIES)}")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--limit", type=int, default=0, help="run at most N more pages (smoke tests, resumable)")
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--max-load", type=float, default=24.0, help="wait while the 1-min load average is above this (0 = off)")
    ap.add_argument("--max-wait", type=float, default=900.0, help="seconds to wait for the load before stopping")
    ap.add_argument("--yes-vlm", action="store_true", help="confirm that the VLM may be loaded now")
    ap.add_argument("--pdf", action="store_true", help="also write page.pdf (150 dpi image PDF) next to each page")
    ap.add_argument("--gen-only", action="store_true")
    ap.add_argument("--report-only", action="store_true", help="no generation and no engine: rescore the saved raw answers")
    ap.add_argument("--bootstrap", type=int, default=1000)
    args = ap.parse_args(argv)

    out = Path(args.out)
    repo = Path(__file__).resolve().parents[3]
    try:
        if out.resolve().is_relative_to(repo):
            sys.exit(f"--out {out} is inside the repository: results are big and belong outside it")
    except AttributeError:  # pragma: no cover
        pass
    out.mkdir(parents=True, exist_ok=True)
    try:
        os.nice(19)
    except OSError:
        pass

    if not args.report_only:
        items = gen.plan(args.preset, args.conditions.split(",") if args.conditions else None, args.docs,
                         args.families.split(",") if args.families else None)
        # keep the manifest of a previous run if the pages are a superset: the plan decides what a run scores
        manifest = gen.write_set(out, items, args.seed, pdf=args.pdf)
        print(f"{len(manifest['pages'])} pages in {out}/set (refs digest {manifest['ref_digest']})", file=sys.stderr)
    backends = [b for b in (args.backend or "").split(",") if b]
    if not args.gen_only and not args.report_only:
        for be in backends:
            if args.engine_url is None:
                args.engine_url = {"vlm": "http://127.0.0.1:9292/v1"}.get(be, "http://127.0.0.1:8091")
            run_backend(be, out, args)
    if args.gen_only:
        return 0
    present = sorted(p.name for p in (out / "raw").glob("*") if p.is_dir()) if (out / "raw").exists() else []
    res = build_report(out, backends if backends and not args.report_only else present, args.bootstrap)
    print((out / "report.md").read_text(encoding="utf-8")[:6000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
