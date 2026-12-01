# SPDX-License-Identifier: AGPL-3.0-only
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "mem0-ingest"))
import sys, glob, os, re, collections, time, bisect, tempfile, json
from extractors import epub as epub_text
def old(data):
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup
    with tempfile.NamedTemporaryFile(suffix='.epub', delete=False) as f:
        f.write(data); tmp = f.name
    try:
        book = epub.read_epub(tmp, options={'ignore_ncx': True})
        parts = []
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            soup = BeautifulSoup(item.content, 'html.parser')
            parts.append(soup.get_text())
        return '\n'.join(parts).strip(), [i.get_name() for i in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)]
    finally:
        os.unlink(tmp)
def words(t): return [w.lower() for w in re.findall(r"\w+", t)]
def f1(a, b):
    ca, cb = collections.Counter(a), collections.Counter(b); i = sum((ca & cb).values())
    return 2 * i / (len(a) + len(b) or 1)
def glued(a, b):
    """words of a absent from b's vocabulary but splittable into two b words"""
    vb = set(b); n = 0
    for w in set(a) - vb:
        if len(w) > 3 and any(w[:i] in vb and w[i:] in vb for i in range(2, len(w) - 1)): n += 1
    return n
rows = []
for f in (sorted(glob.glob("epubs/*.epub")) if __name__ == "__main__" else []):
    data = open(f, "rb").read()
    t = time.perf_counter()
    try: a, items = old(data); err_a = ""
    except Exception as e: a, items, err_a = "", [], type(e).__name__
    ta = time.perf_counter() - t
    t = time.perf_counter()
    try: b = epub_text.epub_text(data); err_b = ""
    except Exception as e: b, err_b = "", type(e).__name__ + str(e)[:80]
    tb = time.perf_counter() - t
    import zipfile
    with zipfile.ZipFile(f) as z: order = epub_text.reading_order(z)
    same_order = [os.path.basename(x) for x in items] == [os.path.basename(x) for x in order]
    wa, wb = words(a), words(b)
    ca, cb = collections.Counter(wa), collections.Counter(wb)
    lost = sum((ca - cb).values()); extra = sum((cb - ca).values())
    r = dict(epub=os.path.basename(f), chars_old=len(a), chars_new=len(b), words_old=len(wa), words_new=len(wb), wordF1=round(f1(wa, wb), 4),
             lost_words=lost, extra_words=extra, glued_old=glued(wa, wb), glued_new=glued(wb, wa), docs_old=len(items), docs_new=len(order),
             same_doc_order=same_order, ms_old=round(ta * 1000), ms_new=round(tb * 1000), err_old=err_a, err_new=err_b)
    rows.append(r); print(json.dumps(r))
    if lost: print("   lost sample:", [w for w, _ in (ca - cb).most_common(10)])
    if extra: print("   extra sample:", [w for w, _ in (cb - ca).most_common(10)])
json.dump(rows, open("out/epub.json", "w"))
