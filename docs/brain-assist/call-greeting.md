# Spoken greeting at the start of a voice call

When a person starts a voice call with their assistant, the assistant opens with a short spoken line, so they
know the line is connected and it is listening. The server says it (same TTS voice as every answer), so every
client that asks gets it.

## Protocol

- `ready.features` lists `greet` when the server supports it.
- The client sends `{"type": "greet", "turn_id": "...", "hour": 0..23}` right after `ready` (once per call; `hour`
  is the phone's local hour, optional).
- The server answers like a turn: `text_done`, `audio_start`, binary voice frames, `audio_end`, `done`
  (`done.greeting: true`). When nothing is to be said (style `off`, no TTS, a second `greet` on the same
  connection, a temporary chat) it sends a bare `done` (`greeting: false`).
- The line is not stored in any conversation and calls no model. A client that does not know the feature simply
  never sends `greet`.
- A reconnect inside the same call must not greet again: the client asks once per call, and the server also
  refuses a second `greet` on one connection.

Android: `AssistVoiceSession.startCall()` does this (ERI Telefono's call with the assistant). ERI Chat's voice
mode is a chat conversation and does not greet.

## Settings (per person, `GET/PUT /v1/app/chat/prefs`)

| Field | Values | Default |
|-------|--------|---------|
| `call_greeting` | `informal`, `formal`, `playful`, `off` ("" resets) | `informal` |
| `call_greeting_phrase` | own phrase, up to 80 characters; `{name}` becomes the first name ("" clears) | none |

The custom phrase wins over the style when set; `off` wins over everything. They are edited on the web
(Settings > Chat) and read by the server. Lines are localised it/en/fr (the person's content language, else the
server's) and may use the first word of the profile display name and the time of day (formal style).
Code: `brain-assist/assist/call_greeting.py`, handler `_greet` in `assist/voice/ws.py`.

## The assistant's name in ERI Telefono

The Favourites tile and the call screen show the person's assistant name (`/v1/me` `assistant_name`, cached in
the profile and refreshed on resume and when Favourites or the keypad open), falling back to `ERI` while it is
unknown. A future setup with several named assistants only needs another source for the name; nothing here
assumes there is one.
