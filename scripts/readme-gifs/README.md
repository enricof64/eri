# README GIF

`run.sh` rebuilds `live-brain.webp`, `eri-chat.webp`, `eri-chat-agents.webp` and `eri-code-tasks.webp` in `docs/assets/` (`run.sh IMAGE chat|live|agents|code` for only one) (an animated WebP converted from the intermediate GIF) (10 s, looping, 720 px wide,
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

## eri-chat-agents.webp (`capture_chat_agents.py`)
12.5 s. The real agents gallery (`chat.html`, synthetic agents), then a turn in which ERI consults two specialist agents:
the consult cards (`consult-card.js`) are drawn by the page from scripted `consult_agent` steps, with each specialist's
own tool calls. Then a cut to the real Crew section of the dashboard (`index.html`, `/v1/crews` stubbed): a crew with two
members and a lead runs a goal; the run is a time-lapse (clock steps 3x). Shared helpers are in `demo_common.py`.

## eri-code-tasks.webp (`capture_code_tasks.py`)
13.5 s. The real Code page (`code-ui-home.js`): six synthetic sessions (running, queued, waiting for approval, interrupted
by a restart, archived workspace, done), then the new-session form (mode, first message). Then a chat turn that ends with
the multi-question card (`ask.js`, the assistant's `ask_user`, one page per question). Not shown: an open Code session
(see below).

Both scripts use Playwright clock times as `datetime`s: a bare number is read as seconds, which made every "ago" text
20 million days.

Known limit: opening an ERI Code session in the chat view throws `C.permOf is not a function`
(`js/chat/code-ui-live.js` line 117 calls a function `code.js` does not define; the value is unused). Until that is
fixed the session screen (progress, Resume button) cannot be rendered for real, so it is not in the demo.
