## 893. Pill: continue in Chat (2026-12-11, branch `feat/pill-chat-handoff`)

The pill (client `assist`) answers in a few words. When the answer deserves more, the server tells the client and adds one short line suggesting the full chat. The conversation itself needs nothing new: it is already stored and can be opened from Chat.

### 893.1 What already existed (not changed)

- A pill turn is a normal stored turn (not ephemeral) of the person, in the day's «quick requests» conversation (category `assistant`, §16.5). `POST /v1/history/conversations/{id}/promote` moves the exchange into a real `chat` conversation of the same owner (§16.5); Chat loads any conversation by id.
- Android: the pill panel shows a «Continue in Chat» button after a stored exchange (`VoiceState.canContinueInChat`), which starts `ContinueInChatActivity`: unlock if needed, promote, then `brain://chat/<id>` to the Chat app, or a card linking ERI Chat's GitHub releases (`ChatLink.DOWNLOAD_URL`) when Chat is not installed.

### 893.2 The `handoff` object

For client `assist`, the WebSocket `done` frame (and the REST `POST /v1/assist` reply when the session's client is `assist`) carries, when the turn has a stored conversation:

`handoff: {conversation_id, link: "brain://chat/<id>", suggest: bool, reasons: [...], hint?: "<line>"}`

`suggest` is true when any of these holds (`assist/chat_handoff.py`, thresholds in env):

| reason | rule |
|---|---|
| `artifact` | the turn wrote an artifact |
| `table` | the answer contains a Markdown table (separator row) |
| `long` | answer length >= `PILL_HANDOFF_MIN_ANSWER_CHARS` |
| `tools` | the turn ran >= `PILL_HANDOFF_MIN_TOOL_CALLS` tool steps (the explicit tool signal; `0` disables) |
| `deep` | the question is >= `PILL_HANDOFF_MIN_QUESTION_CHARS` characters |

A temporary chat (§713) has no conversation: no `handoff`.

### 893.3 The hint line

When `suggest` is true (and the turn is a plain answer: no question card, confirmation, mail or secret card), the WebSocket server appends ONE line to the visible reply: a `text_delta` at the end, the same text in `text_done`, and the same line goes to the voice, so it is spoken once. The text is `server_texts.pill_handoff_hint` in the person's language (it/en/fr, `person_language`), never hard-coded. `done.handoff.hint` carries it.

- **Not stored.** The stored answer is the model's own, so Chat shows it without the line, and the spoken pieces kept for `played` (§161) exclude it.
- **Prompt cache.** Nothing is added to the system prompt, the tool block or the user message: the cacheable prefix is untouched. The REST path adds the object only, no line.
- `PILL_HANDOFF_HINT=0` removes the line; the object stays.

### 893.4 Apps

No client change is needed for the line. A client may use `handoff.suggest` to emphasise the existing button; not done here (Android policy: change as little as possible). iOS: later.

### 893.5 Environment

| Variable | Default | Meaning |
|---|---|---|
| `PILL_HANDOFF_HINT` | `1` | `0` = no hint line |
| `PILL_HANDOFF_MIN_ANSWER_CHARS` | `500` | long answer |
| `PILL_HANDOFF_MIN_QUESTION_CHARS` | `280` | in-depth question |
| `PILL_HANDOFF_MIN_TOOL_CALLS` | `4` | tool-heavy turn (`0` = off) |

### 893.6 Tests

`tests/test_chat_handoff.py`: each reason, thresholds from env, no object without a conversation, localisation, and on the socket: the long answer gets the object, one line shown and spoken once, not stored; a short answer gets neither the line nor `suggest`. Not verified: a real device.
