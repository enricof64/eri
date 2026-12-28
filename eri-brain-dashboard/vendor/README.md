# `vendor/`: third-party libraries served from here, not from a CDN

Before, the dashboard loaded Leaflet and `leaflet.heat` from `unpkg.com` and D3 from
`cdnjs.cloudflare.com`. Two consequences:

1. every opening of the Map or the Graph told two third parties *when*
   someone is using this Second Brain, in a product that presents itself as
   "no data leaves your server". This is the main reason;
2. two sections out of sixteen stopped working if a CDN was unreachable
   or withdrew a version, i.e. the published image was not self-sufficient,
   even though it was tagged as if it were.

It was **not** done for offline-first, which the UI refactoring plan (§1.6) gives
as the reason: this dashboard is declaredly *online-only*: `sw.js` is a
kill switch that deletes the caches and unregisters, because a service worker that
cached the shell served expired authenticated pages. Without a network nothing works
anyway, tiles or no tiles. It is worth saying, because it is the difference between
a motivation that holds up in review and one that crumbles at the first question.

The OpenStreetMap tile server was the worst of the three cases and is not solved
by vendoring: since SPEC §825 the Map tab draws the basemap from this installation's own
tiles by default (see `docs/operate/map.md`).

## What is here, where it comes from, how it was verified

| Path | Version | Licence | Origin |
|---|---|---|---|
| `leaflet/` | 1.9.4 | BSD-2-Clause | `unpkg.com/leaflet@1.9.4/dist/` |
| `leaflet-heat/` | 0.2.0 | BSD-2-Clause | `unpkg.com/leaflet.heat@0.2.0/dist/` |
| `d3/` | 7.8.5 | ISC | `cdnjs.cloudflare.com/ajax/libs/d3/7.8.5/` |
| `3d-force-graph/` | 1.80.0 (bundles three.js 0.183) | MIT | `npm pack 3d-force-graph@1.80.0`, `dist/3d-force-graph.min.js`, unchanged. Used by the 3D graph (SPEC 808). Its `ngraph` engine builds code with `new Function`, which our CSP forbids: only the default d3-force-3d engine is used, never `forceEngine('ngraph')` |
| `qrcode-generator/` | 2.0.4 | MIT | `cdn.jsdelivr.net/npm/qrcode-generator@2.0.4/dist/qrcode.mjs` |
| `protomaps-leaflet/` | 5.1.0 | BSD-3-Clause | `npm pack protomaps-leaflet@5.1.0`, `dist/protomaps-leaflet.js`, unchanged. Draws the self-hosted vector basemap (labels on canvas, no eval, no blob worker) in the Map tab (SPEC §825) |
| `maplibre-gl/` | 5.24.0 | BSD-3-Clause | `npm pack maplibre-gl@5.24.0`: `dist/maplibre-gl-csp.js`, `dist/maplibre-gl-csp-worker.js`, `dist/maplibre-gl.css`, unchanged (the CSP build: the worker is a same-origin file, so `worker-src 'self'` is enough). Loaded only for an external *style* provider |
| `maplibre-gl-leaflet/` | 0.1.4 | ISC | `npm pack @maplibre/maplibre-gl-leaflet@0.1.4`, `leaflet-maplibre-gl.js`, unchanged. ISC, like D3 above, is permissive and carries only the copyright notice (`LICENSE`) |
| `pdfjs/` | 6.5.438 | Apache-2.0 (the JBIG2 fallback is BSD-3-Clause, PDFium; the JPEG 2000 one BSD-2-Clause, OpenJPEG: their licences are in `pdfjs/wasm/`) | `npm pack pdfjs-dist@6.5.438` (sha512 `vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA==`): `legacy/build/pdf.min.mjs`, `legacy/build/pdf.worker.min.mjs` (stored here as `pdf.min.mjs` and `pdf.worker.min.mjs`), `wasm/jbig2_nowasm_fallback.js`, `wasm/openjpeg_nowasm_fallback.js` and the licences, unchanged. Draws PDF previews and thumbnails in ERI Files (SPEC 0993), on a canvas only |

`sha256`, first 16 hex characters, at vendoring time (2026-07-29):

```
leaflet/leaflet.js              db49d009c841f5ca   147 552 B
leaflet/leaflet.css             a783710282418482    14 806 B
leaflet/images/layers.png       1dbbe9d028e292f3       696 B
leaflet/images/layers-2x.png    066daca850d8ffbe     1 259 B
leaflet/images/marker-icon.png  574c3a5cca85f411     1 466 B
leaflet/images/marker-icon-2x   00179c4c1ee830d3     2 464 B
leaflet/images/marker-shadow    264f5c640339f042       618 B
leaflet-heat/leaflet-heat.js    eb952aae5806a110     5 158 B
protomaps-leaflet/protomaps-leaflet.js        26af014f7b1af308   128 171 B   (2026-12-03)
maplibre-gl/maplibre-gl-csp.js                a1f1847bac64aa00   971 665 B   (2026-12-03)
maplibre-gl/maplibre-gl-csp-worker.js         f950e7b15c49c8b9   457 880 B   (2026-12-03)
maplibre-gl/maplibre-gl.css                   ab1e70d59ec40465    70 024 B   (2026-12-03)
maplibre-gl-leaflet/leaflet-maplibre-gl.js    1e6cf8cb3eb5fd90     9 296 B   (2026-12-03)
d3/d3.min.js                    d6b03aefc9f6c44c   279 633 B
qrcode-generator/qrcode.mjs     ea91d7118a539528    51 907 B   (2026-10-06)
pdfjs/pdf.min.mjs                             522ad2c83bc8a001   537 769 B   (2026-12-20)
pdfjs/pdf.worker.min.mjs                      b4c8353ded0d88d2 1 327 591 B   (2026-12-20)
pdfjs/wasm/jbig2_nowasm_fallback.js           70150223396487e1   132 439 B   (2026-12-20)
pdfjs/wasm/openjpeg_nowasm_fallback.js        2855f1590e7fd7ab   338 458 B   (2026-12-20)
```

`qrcode-generator` (Kazuhiko Arase, MIT: the licence header is in the
file) was downloaded from jsdelivr and from unpkg and compared byte for byte:
identical. It is loaded as an ESM module with a dynamic `import()` only in
Settings → "Connect the app" (`js/tabs/collega-app.js`). Verified by
decoding with zxing-cpp a QR generated by the library: identical text.

The four code files were **re-downloaded from jsdelivr and compared byte
for byte** with the copy from unpkg/cdnjs: identical. It is not a signature by the author,
but a tampered file would have had to be tampered consistently on two independent
CDNs. A checksum published by the author would be better; the cross-comparison
is what can be done without trusting a value remembered from memory.

`images/` is not optional: `leaflet.css` references the PNGs with paths relative
to itself, so without that directory the marker icons return 404 and the
map shows invisible pins, a failure that is seen only by opening the section.

### pdf.js: how it is used, and why it is safe enough (2026-12-20)

The **legacy** build is vendored, not the modern one: the modern 6.x build needs `Uint8Array.prototype.toHex` and friends (Chrome 140, Safari 18.2), the legacy one carries its polyfills and also runs on the node that runs the tests. Cost: about 60 KB more.

`js/files/pdf.js` loads `pdfjs/pdf.min.mjs` with a dynamic `import()` and points the worker at `pdfjs/pdf.worker.min.mjs`
(same origin, so `script-src 'self'` and `worker-src 'self'` are enough; nginx serves `.mjs` as JavaScript). 6.5.438 is
far above the fix of CVE-2024-4367 (arbitrary JavaScript on opening a PDF, https://github.com/advisories/GHSA-wgrm-67xf-hhpq, patched in 4.2.67), and 6.x has no `eval`/`new Function`
path at all. Settings: scripting and XFA off, `disableFontFace` (glyphs are painted as paths, no font object), no system
fonts, `useWasm:false` with `wasmUrl` on the vendored directory (the CSP has no `wasm-unsafe-eval`; the pure JavaScript
decoders for JBIG2 and JPEG 2000 are `import()`ed from there), the bytes are fetched by the page with a size cap and passed
as an array, so pdf.js itself fetches nothing. Only a canvas is drawn: no text layer, no annotation layer, so nothing in a
PDF is clickable. **Not vendored on purpose:** `cmaps/` (CJK text that needs a non-embedded font falls back to a default
face), `standard_fonts/` (the 14 base fonts fall back to a default face), `wasm/*.wasm`, `quickjs-eval.*` (PDF scripting),
`iccs/`, `image_decoders/`, `web/` (the viewer UI). Two origins were compared as for the others: `npm pack` and
`cdn.jsdelivr.net/npm/pdfjs-dist@6.5.438/` give byte-identical files.

## Updating a library

Update by hand, on purpose: there is no `package.json` and there must not be.
The project's constraint is *no npm at runtime*, and an automatic update
of a dependency served to the browser is exactly what vendoring avoids.

1. download the new files from **two** independent origins and compare them;
2. update version and checksum in this table;
3. carry over the licence if it changed;
4. open the section that uses it and check it by hand: Map for Leaflet, Graph
   for D3. There are no automated tests for these sections.

## Why not an ESM `import`

None of the three is distributed as an ESM module in the version served here:
they are loaded as `<script>` and appear on `window` (`window.L`,
`window.d3`). The loaders in `mappa.js` and `grafo.js` therefore remain tag
injectors, only the `src` changes. Converting them to ESM is a job of its own, and is not what
this change is buying.

## Full checksums

`SHA256SUMS` lists the full sha256 of every file under `vendor/` (the 16-character prefixes above
are kept as history). CI (`scripts/third-party-check.py --check`) fails when a file differs, is
missing or is not listed. After replacing or adding a vendored file, regenerate the list from this
folder:

```
find . -type f ! -name README.md ! -name SHA256SUMS | sed 's|^\./||' | LC_ALL=C sort | xargs sha256sum > SHA256SUMS
```

and update the table and the register in `docs/dev/third-party.md`.
