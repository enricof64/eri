# Vendored renderers of the artifact viewer (SPEC §18)

Inlined into the sandboxed viewer document by `../render.py`; never loaded
from a CDN at runtime.

| File | Version | License | Origin |
|---|---|---|---|
| `mermaid.tiny.js` | @mermaid-js/tiny 12.1.0 | MIT (`LICENSE.mermaid`; bundles DOMPurify, lodash, d3… under their MIT/ISC/Apache-2.0 notices kept inside the file) | `npm pack @mermaid-js/tiny@12.1.0` → `dist/mermaid.tiny.js` |
| `marked.umd.js` | marked 18.1.0 | MIT (`LICENSE.marked`) | `npm pack marked@18.1.0` → `lib/marked.umd.js` (source-map comment removed) |
| `chart.js` | — | this repository's license | written here: minimal SVG chart renderer |
| `openui-bundle.min.js`, `openui-styles.css` | @openuidev/browser-bundle 0.2.1 | MIT (`LICENSE.openui`; bundles React and the OpenUI renderer/components) | `npm pack @openuidev/browser-bundle@0.2.1` → `dist/` (issue #354: `ui` cards of `mostra_ui`) |
| `maplibre-gl.js`, `maplibre-gl.css` | maplibre-gl 5.24.0 | BSD-3-Clause (`LICENSE.maplibre`) | `cdn.jsdelivr.net/npm/maplibre-gl@5.24.0/dist/` (the files the viewer used to load from the CDN; sha384 `5+cfbwT0…` and `uTttxo/a…` verified equal to the SRI it pinned). Map artifacts (SPEC §102), inlined by `render._map_page`; tiles reach the sandboxed frame through the web chat (`eri-brain-dashboard/js/chat/map-tiles-channel.js`) |

The *tiny* build of mermaid leaves out mindmap, architecture diagrams and
KaTeX; flowcharts, sequence, class, state, ER, Gantt, pie, journey, git and
timeline diagrams are in.

sha256 (first 16 hex chars) at vendoring time (2026-10-07):

```
mermaid.tiny.js  143c1b9345c45963  2 811 019 B
marked.umd.js    7e0ef62ccce57ed7     47 186 B
openui-bundle.min.js  bba936ff93f31a29  3 230 025 B   (2026-10-21)
openui-styles.css     93b69b218203bd05    396 572 B   (2026-10-21)
maplibre-gl.js        ab1e70d59ec40465  1 056 837 B   (2026-12-02)
maplibre-gl.css       45a9b07a9189ce56     70 024 B   (2026-12-02)
```

Updating: replace the file, update this table and the hashes, and run
`tests/test_artifacts.py` plus a manual render of each type.
