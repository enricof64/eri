## 892. Live voice speech style (2026-12-11, branch `voice-live-prompt`)

**Why.** In ERI Chat's voice mode (the orb: the person talks, ERI answers aloud, the screen shows only the orb and the reasoning) the model answered as in a text chat: Markdown tables and lists, which the voice then read cell by cell, header first. The system prompt of the `chat` client is the text-chat style (§114.2: «light Markdown, small tables»), and it is shared by the typed and the spoken turns of the same conversation.

### 892.1 The three reply modes

| Mode | Where it comes from | What tells the model |
|---|---|---|
| **text** | a typed turn (client `chat`) | `STYLE_CHAT` in the system prompt (§114.2), unchanged |
| **pill** | the side-key assistant (client `assist`), the dialer's pill | `STYLE_VOICE` in the system prompt (§114.2, §853.2): one or two short sentences, no Markdown. Unchanged |
| **live** | a spoken turn (audio in) of a chat client with the voice on (`hello.tts` true): ERI Chat's voice mode, the car call, the iOS orb | a block in the **user message** of that turn (this section) |

The mode is decided **on the server**, with no new client field: `ws.run_text_turn` marks a turn live when it came from `audio_end` (an STT result), the connection has `tts` on and `prompt.style_for(client)` is `chat`. The mark is the per-turn context key `voice_live` (like `share`, never merged into the connection's context, so a typed turn on the same socket does not carry it). A client that sends `voice_live` in its own context on a REST turn changes nothing: the block is added only for a spoken turn (`input_kind == "voice"`).

### 892.2 The block (`assist/voice_style.py`)

`[Live voice conversation: …]`, English, in `_compose_message` right after `VOICE_NOTE`. It says: the answer is spoken to a person who cannot look at the screen; for this turn it replaces the text-chat style; speech as short paragraphs of connected sentences; no tables, no bullet or numbered lists, no Markdown, no headings, no emoji, no raw URLs, no code; answer first, then the why; numbers and currencies as a person says them, rounded when precision is not needed, comparisons as sentences; somewhat fuller than a pill answer but conversational; the user's language; never read out citations, ids or source markers; if the content needs a table or a long structure, say so in a sentence and offer to prepare it as a document.

- **Cache.** The system prompt and the tool block are not touched, so they stay byte-identical for the typed and the spoken turns of one conversation (tests compare them). The block sits in the user message, which changes every turn anyway; the history keeps `asked` only (§114.4), so a later typed turn does not see it.
- **Pill vs live.** The pill stays very short (§853.2); live is conversational and fuller. Two distinct blocks, no overlap: the pill's lives in the system prompt of the `assist` client, the live one in the turn of the `chat` client.
- **Config.** `VOICE_LIVE_STYLE` (default `1`; `0` removes the block everywhere). There is no per-person switch: it is a correctness fix for spoken output, not a preference.

### 892.3 A consulted specialist (the relay)

`consult_agent` with the default relay (§154.3) puts the specialist's answer straight into the reply and the voice. The specialist runs with the `chat` client, so it also believed tables were fine. In a live turn (`ToolContext.live_voice`) the same block is appended to the specialist's brief (foreground consults, relay or not). A direct chat with an agent (the owner's ERI Finance case) is an ordinary spoken turn: the block is in its user message.

### 892.4 «I'll prepare it as an artifact while we talk»

What existed: `consult_agent(background=true)` queues a job of origin `consult` (§154.5); its answer lands in the chat as a `background_task` message (a push when nobody looks) and, when the person has not written since, ONE follow-through turn finishes the request (§151.A). What did **not** work: the specialist's sub-turn has no conversation binding (§117), so the `artifact` tool answers «not available» to it; and in a live conversation the person keeps talking, so the follow-through is skipped (`last_user_turn` is newer than the job), leaving the report message and the push.

What is added (`consult.py`): optional `as_artifact` on `consult_agent`, **only with `background=true`** (ignored otherwise: no conversation, WhatsApp, a long job's step). The job meta records it; `run_job` appends a short brief («saved as a DOCUMENT, read on screen: headings and tables are fine»), and after the sub-turn **the job itself saves the answer as a markdown artifact** of the conversation, titled `<agent>: <topic>` (`server_texts.consult_doc_title`) — the same way `extract.py` stores its tables. The report message says «Document ready: «title» (id …)» followed by the first 1200 characters, so the follow-through turn (when it does run) and a reader have the substance. If saving fails the answer stays the report as before. The live block offers the move only when `consult_agent` is offered (a specialist exists and this is not a closed profile); without it, and when `artifact` is offered (a direct chat with an agent), the block says to write it with the artifact tool, which does block the turn until written.

How it lands: the artifact is in `GET /v1/history/conversations/{cid}/artifacts` and the `background_task` note is appended to the conversation (`conversation_updated`). Whether the apps refresh their artifact panel on that event or only on opening the conversation was not verified here (no client change in this section).

### 892.5 The voice's last defence (`ws.Speaker`, `speech_text.table_sentences`)

The live socket sends one piece per line, so a table reached `speakable` row by row: the header row was spoken as a row. Now: a buffer that starts with `|` is cut only at line ends (`split_sentences`, and no first-piece cut), the feeder holds the lines of a table until it ends (any non-table piece, or the end of the answer), then speaks it as sentences with the header and the separator consumed, one sentence per data row (`Label: Column value; Column value.`), at most `VOICE_TABLE_MAX_ROWS` (default 8, `0` = all) followed by «the other N rows are on the screen» (`server_texts.voice_table_more`, en/it/fr). `Speaker.pieces` and everything shown on screen are unchanged; only the string sent to the engine differs (§853). `POST /v1/app/speech` (the read-aloud button) already receives whole text and keeps its §853.5 behaviour, without the row cap.

### 892.6 What the apps must do

Nothing for the live-mode block: ERI Chat (Android, car call, iOS orb) already opens its voice socket with `client: "chat"` and `tts: true`. A client that sends audio with `tts: true` and `client: "chat"` while NOT in a live conversation (none known) would be treated as live. The panel refresh of §892.4 is the only client follow-up worth checking.

### 892.7 Environment

| Variable | Default | Meaning |
|---|---|---|
| `VOICE_LIVE_STYLE` | `1` | `0` = no live-voice block, no note in specialist briefs |
| `VOICE_TABLE_MAX_ROWS` | `8` | rows of a table the live voice reads (0 = all) |

### 892.8 Tests

`tests/test_voice_live.py`: mode selection (live / pill / text), the per-turn mark set by the socket only for a spoken chat turn with the voice on, the block present in a live turn and absent in a typed turn and in the pill, system prompt and tools byte-identical live vs typed, the history without the block, the consult brief, `as_artifact` (job meta, brief, saved artifact, report), the Speaker streaming a table in chunks of 1/3/7/1000 characters, the row cap, the end-of-answer flush.
