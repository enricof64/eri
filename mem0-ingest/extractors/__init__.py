# SPDX-License-Identifier: AGPL-3.0-only
"""Text extractors for document formats that need more than a decode.

All three run on permissively licensed libraries only, so the published
mem0-ingest image carries no copyleft terms:

* ``pdf``  — PDFium via pypdfium2 (Apache-2.0/BSD-3-Clause), pdfminer.six (MIT)
  as a per-page fallback; optional pymupdf (AGPL) with ``PDF_TEXT_ENGINE=pymupdf``.
* ``epub`` — zipfile + the OPF spine + BeautifulSoup (MIT).
* ``msg``  — olefile (BSD-2-Clause); optional extract-msg (GPL) with
  ``MSG_ENGINE=extract-msg``.

Benchmarks against the libraries they replace: docs/benchmarks/pdf-epub-msg.md.
"""
