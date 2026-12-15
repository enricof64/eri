# SPDX-License-Identifier: MPL-2.0
"""SPEC §938: a page-by-page preview of a PDF artifact, drawn into the artifact card.

The viewer's WebView (and the web chat's frame) cannot show a PDF: `object-src 'none'`, no plugins (SPEC §81). So the
SERVER rasterises the first pages and `render.document` embeds them as `<img src="data:image/jpeg;base64,…">`, which the
existing policy already allows (`img-src data:`); the CSP and the WebView policy are not touched. No client release is needed.

Safety: the PDF is parsed by pypdfium2 in a CHILD process (`pdf_raster_worker.py`, started with `-s -P`, an empty environment,
an address-space limit and a hard timeout), so a crash or hang of the library cannot take brain-assist down. Nothing of the
PDF executes (no form environment, no JavaScript), nothing is fetched. The bytes were attachment-gate scanned when they
entered the conversation; this module never reads a file, only the artifact version's bytes it is handed.

Cache: the result is kept per content hash (sha256 of the bytes + the settings) in a small byte-bounded LRU, so one version
is rasterised once however often the card is opened, and the same file sent twice costs one render. Restart = cold cache.
A render that fails is cached too (a negative entry), so a broken PDF is not retried on every open."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import List, Optional

log = logging.getLogger("assist.pdf_preview")

WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pdf_raster_worker.py")
MEM_LIMIT = 3 * 1024 * 1024 * 1024         # RLIMIT_AS of the child
_ENTRY_OVERHEAD = 256


def _num(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return min(max(v, lo), hi)


def settings() -> dict:
    """Read at every render, so a change of the environment needs no restart of the code path (a restart of the process anyway)."""
    return {"pages": int(_num("ARTIFACT_PDF_PREVIEW_PAGES", 1000, 0, 5000)),         # a safety ceiling, 0 = off
            "max_bytes": int(_num("ARTIFACT_PDF_PREVIEW_MAX_BYTES", 32_000_000, 100_000, 128_000_000)),   # of the HTML
            "width": int(_num("ARTIFACT_PDF_PREVIEW_WIDTH", 1000, 300, 2000)),
            "quality": int(_num("ARTIFACT_PDF_PREVIEW_QUALITY", 70, 30, 95)),
            "timeout_s": _num("ARTIFACT_PDF_PREVIEW_TIMEOUT_S", 60, 2, 600),
            "max_input": int(_num("ARTIFACT_PDF_PREVIEW_MAX_INPUT_MB", 25, 1, 200)) * 1024 * 1024,
            "cache_bytes": int(_num("ARTIFACT_PDF_PREVIEW_CACHE_MB", 96, 1, 1024)) * 1024 * 1024}


@dataclass(frozen=True)
class Preview:
    pages: tuple = ()               # base64 JPEG strings, in order
    total: int = 0                  # pages of the PDF
    reason: Optional[str] = None    # why there are no pages: off | too_large | encrypted | unreadable | empty | too_slow | unavailable

    @property
    def truncated(self) -> bool:
        return bool(self.pages) and len(self.pages) < self.total


class _Cache:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.items: "OrderedDict[str, Preview]" = OrderedDict()
        self.size = 0

    @staticmethod
    def _cost(p: Preview) -> int:
        return _ENTRY_OVERHEAD + sum(len(x) for x in p.pages)

    def get(self, key: str) -> Optional[Preview]:
        with self.lock:
            p = self.items.get(key)
            if p is not None:
                self.items.move_to_end(key)
            return p

    def put(self, key: str, p: Preview, cap: int) -> None:
        cost = self._cost(p)
        if cost > cap:
            return
        with self.lock:
            old = self.items.pop(key, None)
            if old is not None:
                self.size -= self._cost(old)
            self.items[key] = p
            self.size += cost
            while self.size > cap and self.items:
                _k, ev = self.items.popitem(last=False)
                self.size -= self._cost(ev)


_cache = _Cache()
_render_lock = threading.Semaphore(2)     # at most two children at once: a burst of opens must not starve the server


def clear_cache() -> None:
    with _cache.lock:
        _cache.items.clear()
        _cache.size = 0


def _limits() -> None:  # runs in the child before exec (POSIX only)
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except Exception:  # noqa: BLE001
        pass


def _run_worker(data: bytes, cfg: dict) -> Preview:
    # The HTML cap is on base64 bytes; keep 64 KB for the card around the pages.
    budget_b64 = max(0, cfg["max_bytes"] - 64 * 1024)
    argv = [sys.executable, "-s", "-P", WORKER, str(cfg["pages"]), str(cfg["width"]), str(cfg["quality"]),
            str(cfg["timeout_s"]), str(budget_b64)]
    env = {"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8"}
    # `-s -P`: no user site, the script directory is not put on sys.path; a deliberately set PYTHONPATH (a --target dir) is kept
    for k in ("PYTHONPATH", "LD_LIBRARY_PATH"):          # interpreter plumbing only, never a secret
        if os.environ.get(k):
            env[k] = os.environ[k]
    try:
        with _render_lock:
            cp = subprocess.run(argv, input=data, capture_output=True, env=env, cwd="/",
                                timeout=cfg["timeout_s"] + 5, preexec_fn=_limits)
    except subprocess.TimeoutExpired:
        return Preview(reason="too_slow")
    except Exception as e:  # noqa: BLE001
        log.warning("pdf preview: cannot start the rasteriser: %s", e)
        return Preview(reason="unavailable")
    if cp.returncode != 0 or not cp.stdout or len(cp.stdout) > cfg["max_bytes"] + 1024 * 1024:
        return Preview(reason="unreadable")       # a crash (e.g. a hostile PDF) or a memory limit: the card, no preview
    try:
        out = json.loads(cp.stdout.decode("ascii", "replace").strip().splitlines()[-1])
        pages = tuple(str(x) for x in out.get("pages") or ())
        return Preview(pages=pages, total=int(out.get("total") or 0), reason=out.get("reason") if not pages else None)
    except (ValueError, IndexError, TypeError):
        return Preview(reason="unreadable")


def preview(data: Optional[bytes]) -> Preview:
    """The pages of this PDF, or the reason there are none. Never raises. Blocking (run it off the event loop)."""
    cfg = settings()
    if cfg["pages"] < 1 or not data:
        return Preview(reason="off")
    if len(data) > cfg["max_input"]:
        return Preview(reason="too_large")
    if not bytes(data[:1024]).lstrip().startswith(b"%PDF-") and b"%PDF-" not in bytes(data[:1024]):
        return Preview(reason="unreadable")
    key = hashlib.sha256(bytes(data)).hexdigest() + "|" + "|".join(str(cfg[k]) for k in ("pages", "max_bytes", "width", "quality"))
    got = _cache.get(key)
    if got is not None:
        return got
    result = _run_worker(bytes(data), cfg)
    if result.reason != "unavailable":
        _cache.put(key, result, cfg["cache_bytes"])
    return result


# The one-line reason shown under the card when there are no pages, and the truncation note. Same languages as PDF_HINT.
REASON = {
    "encrypted": {"it": "Anteprima non disponibile: il PDF è protetto da password.",
                  "en": "No preview: the PDF is password protected.",
                  "fr": "Aperçu indisponible : le PDF est protégé par un mot de passe."},
    "unreadable": {"it": "Anteprima non disponibile: il PDF non si può leggere.",
                   "en": "No preview: the PDF cannot be read.",
                   "fr": "Aperçu indisponible : le PDF est illisible."},
    "empty": {"it": "Anteprima non disponibile: il PDF non ha pagine.",
              "en": "No preview: the PDF has no pages.",
              "fr": "Aperçu indisponible : le PDF n'a aucune page."},
    "too_large": {"it": "Anteprima non disponibile: il PDF è troppo grande.",
                  "en": "No preview: the PDF is too large.",
                  "fr": "Aperçu indisponible : le PDF est trop volumineux."},
    "too_slow": {"it": "Anteprima non disponibile: il PDF è troppo complesso.",
                 "en": "No preview: the PDF is too complex.",
                 "fr": "Aperçu indisponible : le PDF est trop complexe."},
    "unavailable": {"it": "Anteprima non disponibile su questo server.",
                    "en": "No preview on this server.",
                    "fr": "Aperçu indisponible sur ce serveur."},
}
# Only past the safety ceilings (pages, bytes, time): the normal experience is every page, no note.
TRUNCATED = {"it": "Pagine {n} di {total}: il file è molto lungo, scaricalo per vederlo tutto.",
             "en": "Pages {n} of {total}: the file is very long, download it to see all of it.",
             "fr": "Pages {n} sur {total} : le fichier est très long, téléchargez-le pour tout voir."}
PAGE_ALT = {"it": "Pagina {i} di {total}", "en": "Page {i} of {total}", "fr": "Page {i} sur {total}"}

PREVIEW_CSS = """
.pages{max-width:1000px;margin:0 auto 24px;display:flex;flex-direction:column;gap:12px;align-items:center}
.pages img{display:block;width:100%;height:auto;background:#fff;border:1px solid var(--line);border-radius:4px}
.pages .note{color:var(--muted);font-size:13px;text-align:center;margin:0}
.card.wide{max-width:1000px}
"""


def reason_text(reason: str, lang: str) -> str:
    d = REASON.get(reason)
    return "" if d is None else d.get(lang, d["en"])


def pages_html(p: Preview, lang: str) -> str:
    """The `<div class=pages>` block: inline `data:image/jpeg` images only (the CSP's `img-src data:`), alt text escaped."""
    import html as _html
    imgs = []
    for i, b64 in enumerate(p.pages, 1):
        alt = _html.escape(PAGE_ALT.get(lang, PAGE_ALT["en"]).format(i=i, total=p.total))
        imgs.append(f'<img alt="{alt}" loading="lazy" src="data:image/jpeg;base64,{b64}">')
    if p.truncated:
        imgs.append('<p class="note">' + _html.escape(TRUNCATED.get(lang, TRUNCATED["en"]).format(
            n=len(p.pages), total=p.total)) + "</p>")
    return '<div class="pages">' + "".join(imgs) + "</div>"
