# SPDX-License-Identifier: MPL-2.0
"""SPEC §938: the child process that rasterises a PDF for the artifact card. Run by `pdf_preview.py`, never imported by the
server: a crash, a hang or a memory blow-up of the PDF library kills this process only.

Standalone on purpose (stdlib + pypdfium2 + Pillow, no `assist` import) and started with `-s -P`. Protocol: the PDF on stdin,
`pages width quality budget_s max_b64_bytes` in argv, ONE JSON line on stdout:
`{"total": n, "pages": ["<base64 JPEG>", ...], "reason": null | "encrypted" | "unreadable" | "empty" | "unavailable"}`.
No network, no JavaScript (the form environment is never initialised, so nothing of the PDF runs), no OCR."""
import base64
import io
import json
import sys
import time

MAX_PX_HEIGHT = 3000       # a page taller than this (relative to its width) is scaled down: bounds the bitmap
MAX_PAGES_SCANNED = 100000
# (width px, JPEG quality) from the requested one downwards; the first that fits the page's fair share of the budget wins
TIERS = ((10000, 100), (800, 60), (640, 50), (520, 40), (420, 35))


def _out(total: int, pages: list, reason: "str | None") -> None:
    sys.stdout.write(json.dumps({"total": total, "pages": pages, "reason": reason}) + "\n")
    sys.stdout.flush()


def main(argv: list) -> int:
    max_pages, width, quality, budget, max_b64 = int(argv[1]), int(argv[2]), int(argv[3]), float(argv[4]), int(argv[5])
    t0 = time.monotonic()
    data = sys.stdin.buffer.read()
    try:
        import pypdfium2 as pdfium  # type: ignore
        from PIL import Image  # noqa: F401  (to_pil needs it)
    except Exception:  # noqa: BLE001
        _out(0, [], "unavailable")
        return 0
    try:
        doc = pdfium.PdfDocument(data)
    except Exception as e:  # noqa: BLE001
        pw = "password" in str(e).lower()
        _out(0, [], "encrypted" if pw else "unreadable")
        return 0
    pages: list = []
    used = 0
    try:
        total = len(doc)
        if total < 1 or total > MAX_PAGES_SCANNED:
            _out(total, [], "empty" if total < 1 else "unreadable")
            return 0
        n = min(total, max_pages)
        for i in range(n):
            if pages and time.monotonic() - t0 > budget:
                break
            page = doc[i]
            try:
                w, h = page.get_size()
                if not (w > 0 and h > 0):
                    break
                # Every page is shown: when the pages left would not fit the byte budget at the normal size, this page
                # is drawn smaller / more compressed (a tier of TIERS) instead of dropping pages at the end.
                fair = (max_b64 - used) // max(1, n - i)
                b64 = ""
                for tw, tq in TIERS:
                    tw, tq = min(tw, width), min(tq, quality)
                    scale = min(tw / w, MAX_PX_HEIGHT / h)
                    img = page.render(scale=scale).to_pil().convert("RGB")
                    buf = io.BytesIO()
                    img.save(buf, "JPEG", quality=tq, optimize=True)
                    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                    if len(b64) <= fair:
                        break
            finally:
                page.close()
            if used + len(b64) > max_b64:
                break
            pages.append(b64)
            used += len(b64)
        _out(total, pages, None if pages else "unreadable")
    except Exception:  # noqa: BLE001
        _out(len(doc) if pages else 0, pages, None if pages else "unreadable")
    finally:
        doc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
