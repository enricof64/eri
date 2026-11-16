# README GIFs

`run.sh` rebuilds `docs/assets/live-brain.gif` and `docs/assets/vision-action.gif` (10 s, looping, 720 px wide,
12.5 fps, one global 256-colour palette). Frames are captured in a disposable `browser-agent` container started with
`--network none` (every non-localhost request is also aborted), then assembled on the host with Pillow.

    scripts/readme-gifs/run.sh [browser-agent image]

## live-brain.gif (`capture_live.py`)
The real dashboard (`mem0-dashboard/`, served from localhost), Grafo tab, Full graph, Live layer on its **Demo**
source. Everything shown is the **synthetic** demo of SPEC 221 (`live-brain-demo.js`: 15 "Person N" and 45 "Topic N"
nodes, scripted events); every `/api/` call is stubbed with empty data. Playwright's fake clock steps the page
80 ms per frame, so the capture is repeatable (same script, same frames; the GIF bytes may differ by a few bytes between runs). At 8.0 s the script clicks Engineer. The bottom caption is added by
the capture script, it is not part of the product.

## vision-action.gif (`capture_vision.py`)
Page: `docs/design/assets/set-of-marks/pages/p02_icons.html` (synthetic, icon-only buttons).
- Real: the DOM read (`browser_agent.snapshot.SNAPSHOT_JS` with `find`: 0 matches, 0 of 6 elements named), the
  0..1000 to CSS pixel conversion (`browser_agent.grounding.to_client`, `rel1000`), the `elementFromPoint` hit test,
  the mouse click and the page's own handler (`window.__result`).
- Illustrative: the model's point is **not a model answer**: it is the centre of `#trash` computed on the page, i.e.
  what a correct answer would be (the design note measured 15/15 on these pages at another viewport; this one is
  zoomed, so those answers do not transfer). The synthetic page has no visible reaction to a click: the green toast
  only displays the page's real `__result` flag. The overlay (stage chips,
  crosshair, outline, captions) is drawn by the capture script. No model is called.
