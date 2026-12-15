# README GIF

`run.sh` rebuilds `docs/assets/live-brain.webp` (an animated WebP converted from the intermediate GIF) (10 s, looping, 720 px wide,
12.5 fps, one global 256-colour palette). Frames are captured in a disposable `browser-agent` container started with
`--network none` (every non-localhost request is also aborted), then assembled on the host with Pillow.

    scripts/readme-gifs/run.sh [browser-agent image]

## live-brain.gif (`capture_live.py`)
The real dashboard (`eri-brain-dashboard/`, served from localhost), Grafo tab, Full graph, Live layer on its **Demo**
source. Everything shown is the **synthetic** demo of SPEC 221 (`live-brain-demo.js`: 15 "Person N" and 45 "Topic N"
nodes, scripted events); every `/api/` call is stubbed with empty data. Playwright's fake clock steps the page
80 ms per frame, so the capture is repeatable (same script, same frames; the GIF bytes may differ by a few bytes between runs). At 8.0 s the script clicks Engineer. The bottom caption is added by
the capture script, it is not part of the product.
