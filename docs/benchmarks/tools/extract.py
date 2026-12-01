# SPDX-License-Identifier: AGPL-3.0-only
"""Run one PDF extractor over every sample; write per-page text + timing.
Usage: python extract.py <lib> <pdfdir> <outjson>"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "mem0-ingest"))
import sys, os, io, json, time, resource, signal, glob

lib, pdfdir, out = sys.argv[1:4]

class TO(Exception): pass
def _alarm(*a): raise TO()
signal.signal(signal.SIGALRM, _alarm)

def ex_pymupdf(data):
    import fitz
    d = fitz.open(stream=data, filetype="pdf")
    return [p.get_text() for p in d]

def ex_pypdfium2(data):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    pages = []
    for i in range(len(pdf)):
        pg = pdf[i]
        tp = pg.get_textpage()
        pages.append(tp.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n"))
        tp.close(); pg.close()
    pdf.close()
    return pages

def ex_pdfminer(data):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer
    pages = []
    for layout in extract_pages(io.BytesIO(data)):
        pages.append("".join(el.get_text() for el in layout if isinstance(el, LTTextContainer)))
    return pages

def _pm(data, **kw):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer, LAParams
    pages = []
    for layout in extract_pages(io.BytesIO(data), laparams=LAParams(**kw)):
        pages.append("".join(el.get_text() for el in layout if isinstance(el, LTTextContainer)))
    return pages

def ex_pdfminer_all(data): return _pm(data, all_texts=True)
def ex_pdfminer_noflow(data): return _pm(data, all_texts=True, boxes_flow=None)

def ex_ship(data):
    from extractors import pdf as pdf_text
    return pdf_text.page_texts(data)

def ex_mupdf_clean(data):
    from extractors import pdf as pdf_text
    return [pdf_text.clean(p) for p in pdf_text._pymupdf_pages(data)]

def ex_pypdf(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    return [(p.extract_text() or "") for p in r.pages]

MAPERR = [None]
fn = globals()["ex_" + lib]
res = {}
rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
for f in sorted(glob.glob(os.path.join(pdfdir, "*.pdf"))):
    data = open(f, "rb").read()
    k = os.path.basename(f)[:-4]
    t = time.perf_counter()
    signal.alarm(180)
    try:
        pages = fn(data); err = ""
    except TO:
        pages = []; err = "timeout"
    except Exception as e:
        pages = []; err = type(e).__name__ + ": " + str(e)[:200]
    signal.alarm(0)
    res[k] = {"pages": pages, "secs": time.perf_counter() - t, "err": err, "maperr": MAPERR[0]}
json.dump({"lib": lib, "maxrss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
           "rss0_mb": rss0 / 1024, "docs": res}, open(out, "w"))
print(lib, "done", sum(v["secs"] for v in res.values()), "s", sum(1 for v in res.values() if v["err"]), "errors")
