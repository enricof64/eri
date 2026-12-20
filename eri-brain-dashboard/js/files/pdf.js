// SPDX-License-Identifier: MPL-2.0
/**
 * PDF in ERI Files (F2b): preview and thumbnails, drawn in the BROWSER by the vendored pdf.js (vendor/pdfjs/,
 * Apache-2.0). The server never decodes a PDF: it only hands over the bytes of `/content` (an attachment, never
 * sniffed), so a hostile PDF can only hurt the sandbox of the page that opens it, and the page is hardened:
 *  - no scripting, no XFA forms, no annotation layer and no text layer (nothing clickable, nothing that can
 *    navigate: the page is painted on a canvas only);
 *  - no dynamic code evaluation (pdf.js 6 has none), the worker is the same-origin file (`worker-src 'self'`), glyphs are drawn as
 *    paths (`disableFontFace`) so no font is built and `font-src` is not involved, no system fonts;
 *  - WebAssembly is off (the CSP has no `wasm-unsafe-eval`): the JBIG2 and JPEG 2000 decoders use the pure
 *    JavaScript fallbacks that sit next to the worker, loaded from this origin;
 *  - the bytes are fetched here, with a size cap and an abort signal, and handed to pdf.js as an array: pdf.js
 *    never fetches anything by itself (no range requests, no URL it could be told to follow).
 * Not shown: form fields, links, comments, layers, embedded files; JPEG 2000/JBIG2 are slower; CJK text that
 * relies on non-embedded fonts falls back to a default face (no cmaps, no standard fonts are vendored).
 */
const BASE = '/vendor/pdfjs/';
/** Largest PDF the viewer fetches (bytes). Bigger ones are offered as a download. */
export const PREVIEW_MAX_BYTES = 60 * 1024 * 1024;
/** Largest PDF a thumbnail is made from: a list full of 60 MB files must not download 60 MB per row. */
export const THUMB_MAX_BYTES = 12 * 1024 * 1024;
/** Most pixels (width x height) of one drawn page. */
export const MAX_CANVAS_PIXELS = 16 * 1024 * 1024;

let lib = null;
export function loadPdfjs() {
  lib ??= import(`${BASE}pdf.min.mjs`).then(m => { m.GlobalWorkerOptions.workerSrc = `${BASE}pdf.worker.min.mjs`; return m; });
  return lib;
}

/** Reads a response body up to `max` bytes; `null` when it is longer (the rest is never read). */
export async function readCapped(resp, max) {
  const declared = Number(resp.headers.get('Content-Length'));
  if (Number.isFinite(declared) && declared > max) { resp.body?.cancel?.(); return null; }
  const reader = resp.body.getReader();
  const parts = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) { await reader.cancel(); return null; }
    parts.push(value);
  }
  const out = new Uint8Array(n);
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.byteLength; }
  return out;
}

/** Fits a page of `w` x `h` (PDF points) into `cssWidth` css pixels at `dpr`, never above MAX_CANVAS_PIXELS. */
export function pageScale(w, h, cssWidth, dpr = 1) {
  let s = (Math.max(1, cssWidth) * Math.max(1, dpr)) / Math.max(1, w);
  const px = w * s * h * s;
  if (px > MAX_CANVAS_PIXELS) s *= Math.sqrt(MAX_CANVAS_PIXELS / px);
  return s;
}

/** Opens `url` (credentials as for any fetch to this origin). Resolves `{ doc }`, or `{ tooLarge: true }`. */
export async function openPdf(url, { signal, maxBytes = PREVIEW_MAX_BYTES } = {}) {
  const [pdfjs, r] = await Promise.all([loadPdfjs(), fetch(url, { signal })]);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const data = await readCapped(r, maxBytes);
  if (!data) return { tooLarge: true };
  const task = pdfjs.getDocument({
    data, isEvalSupported: false, enableScripting: false, enableXfa: false, disableFontFace: true, useSystemFonts: false,
    useWasm: false, wasmUrl: `${BASE}wasm/`, stopAtErrors: false, maxImageSize: 16 * 1024 * 1024, verbosity: 0,
  });
  signal?.addEventListener('abort', () => { task.destroy().catch(() => {}); }, { once: true });
  return { doc: await task.promise };
}

/** Draws page `n` (1-based) into `canvas` at `cssWidth`. Returns the render task (`.cancel()`, `.promise`). */
export async function drawPage(doc, n, canvas, cssWidth, dpr = globalThis.devicePixelRatio || 1) {
  const page = await doc.getPage(n);
  const base = page.getViewport({ scale: 1 });
  const viewport = page.getViewport({ scale: pageScale(base.width, base.height, cssWidth, dpr) });
  canvas.width = Math.max(1, Math.floor(viewport.width));
  canvas.height = Math.max(1, Math.floor(viewport.height));
  canvas.style.width = `${Math.floor(viewport.width / dpr)}px`;
  canvas.style.height = `${Math.floor(viewport.height / dpr)}px`;
  return page.render({ canvas, viewport });
}

/** A JPEG object URL of page 1, `edge` px on its long side; `undefined` if the PDF cannot be shown (the row keeps its icon). */
export async function pdfThumb(url, signal, edge = 128) {
  let doc;
  try {
    const o = await openPdf(url, { signal, maxBytes: THUMB_MAX_BYTES });
    if (!o.doc) return undefined;
    doc = o.doc;
    if (signal?.aborted) return undefined;
    const page = await doc.getPage(1);
    const base = page.getViewport({ scale: 1 });
    const viewport = page.getViewport({ scale: edge / Math.max(base.width, base.height) });
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.floor(viewport.width));
    canvas.height = Math.max(1, Math.floor(viewport.height));
    // a JPEG has no alpha: paint the page on white
    const task = page.render({ canvas, viewport, background: '#ffffff' });
    signal?.addEventListener('abort', () => task.cancel(), { once: true });
    await task.promise;
    const blob = await new Promise(res => canvas.toBlob(res, 'image/jpeg', 0.8));
    canvas.width = 0;
    return blob && !signal?.aborted ? URL.createObjectURL(blob) : undefined;
  } catch { return undefined; } finally { doc?.loadingTask.destroy().catch(() => {}); }
}
