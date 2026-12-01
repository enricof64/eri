# SPDX-License-Identifier: AGPL-3.0-only
"""Render the pages that trigger the OCR fallback with pymupdf (current) and
PDFium (proposed), send both to ocr-proxy, compare OCR text."""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "mem0-ingest"))
import json, sys, time, io, re, collections, glob, os
import requests, numpy as np
from PIL import Image
from extractors import pdf as pdf_text
import fitz
OCR = os.getenv("OCR", "http://ocr-proxy:8091")
cmp = json.load(open("out/compare.json"))["rows"]
sparse = sorted({r["doc"] for r in cmp if r["lib"] == "pymupdf_c" and r["sparse"]})
def W(t): return collections.Counter(w.lower() for w in re.findall(r"\w+", t))
def f1(a, b):
    i = sum((a & b).values()); return 2 * i / (sum(a.values()) + sum(b.values()) or 1)
res = []
for k in sparse:
    data = open(f"pdfs/{k}.pdf", "rb").read()
    d = fitz.open(stream=data, filetype="pdf")
    with pdf_text.PdfPages(data) as P:
        for i in range(min(len(d), 3)):
            t = time.perf_counter(); a = d[i].get_pixmap(dpi=150).tobytes("png"); ta = time.perf_counter() - t
            t = time.perf_counter(); b = P.render_png(i, 150); tb = time.perf_counter() - t
            ia, ib = np.asarray(Image.open(io.BytesIO(a)).convert("L"), dtype=np.int16), np.asarray(Image.open(io.BytesIO(b)).convert("L"), dtype=np.int16)
            same = ia.shape == ib.shape
            mad = float(np.abs(ia - ib).mean()) if same else None
            oa = requests.post(f"{OCR}/ocr", headers={"X-Filename": "p.png"}, data=a, timeout=300).json()
            ob = requests.post(f"{OCR}/ocr", headers={"X-Filename": "p.png"}, data=b, timeout=300).json()
            ta_, tb_ = oa.get("text") or "", ob.get("text") or ""
            res.append(dict(doc=k, page=i, size=ia.shape, same_size=same, mean_abs_px_diff=mad, t_mupdf=ta, t_pdfium=tb,
                            png_kb=(len(a) // 1024, len(b) // 1024), ocr_words=(sum(W(ta_).values()), sum(W(tb_).values())),
                            ocr_f1=f1(W(ta_), W(tb_)), conf=(oa.get("ocr_confidence"), ob.get("ocr_confidence"))))
            print(json.dumps(res[-1]))
json.dump(res, open("out/render.json", "w"))
