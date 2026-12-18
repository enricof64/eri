# README GIF

`run.sh` rebuilds `docs/assets/live-brain.webp` and `docs/assets/eri-chat.webp` (`run.sh IMAGE chat` or `run.sh IMAGE live` for only one) (an animated WebP converted from the intermediate GIF) (10 s, looping, 720 px wide,
12.5 fps, one global 256-colour palette). Frames are captured in a disposable `browser-agent` container started with
`--network none` (every non-localhost request is also aborted), then assembled on the host with Pillow.

    scripts/readme-gifs/run.sh [browser-agent image]

## live-brain.gif (`capture_live.py`)
The real dashboard (`eri-brain-dashboard/`, served from localhost), Grafo tab, Full graph, Live layer on its **Demo**
source. Everything shown is the **synthetic** demo of SPEC 221 (`live-brain-demo.js`: 15 "Person N" and 45 "Topic N"
nodes, scripted events); every `/api/` call is stubbed with empty data. Playwright's fake clock steps the page
80 ms per frame, so the capture is repeatable (same script, same frames; the GIF bytes may differ by a few bytes between runs). At 8.0 s the script clicks Engineer. The bottom caption is added by
the capture script, it is not part of the product.

## eri-chat.webp (`capture_chat.py`)
The real chat page (`eri-brain-dashboard/chat.html`, served from localhost), 960x600 scaled to 720 px, 8 fps, about 12 s.
Every `/assist/` and `/api/` call is stubbed with **synthetic** data (a person called Alex, "Sample Project", three
invented conversations); the WebSocket to the assistant is replaced by a scripted one that streams the same messages the
server sends (tool steps, text deltas, `done`), so the transcript, the step timeline, the source chip and the projects
page are the product's own rendering. The fake clock makes the capture repeatable. The strip at the top is a caption
added by the script, not part of the product.
