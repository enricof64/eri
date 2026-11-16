## 149. ERI Code: an image attached to a follow-up reaches the model directly (2026-11-02, branch `fix/code-followup-images`)

**Incident.** While ERI Code (`eri-high`, a vision model) was mid-task on an unrelated PR, the phone sent a
follow-up with a screenshot of an app error (`"Mi è ricomparso questo errore…"`, `delivery: follow_up`). The agent
never looked at it: it hallucinated an unrelated conversation about a non-existent PR #8, burned several
`host_exec` calls chasing it, and only in the end said «l'agente del telefono ha descritto azioni mai successe» —
about its own fabrication, not the real screenshot.

**Root cause.** `code-runner/code_runner/sessions.py`'s `submit()` only ever told the model, in text, that an
image was waiting in `.uploads/` and that it should open it with its own read tool (`_attachment_note`,
`"Read them with your read tool — images reach the model."`) — for the first message of a task *and* for a
follow-up/steer sent mid-task alike. The Pi RPC protocol (`@earendil-works/pi-coding-agent`,
`dist/modes/rpc/rpc-mode.js`) accepts an `images` field on `prompt`, `steer` **and** `follow_up` — base64 data +
`mimeType`, turned into a real `{type: "image", ...}` content block next to the user's text
(`agent-session.js _normalizePromptImages`) — but `code-runner/code_runner/engine.py`'s `PiEngine.prompt/steer/
follow_up` never sent it. The model's own read tool was the *only* path an image ever reached it; a model
mid-task, given a short, ambiguous follow-up text and a bare mention of a file, reliably skipped the tool call and
filled the gap from its own context instead of asking or looking.

**Fix.** `Engine.prompt/steer/follow_up` (and `PiEngine`'s RPC calls) now take an optional `images` parameter and
forward it on the wire. `Manager._attachment_images` reads an image attachment's bytes once and base64-encodes
them (mimetype by extension); `submit()` builds this list whenever the session's current model sees images, and
passes it to whichever delivery path actually runs — `eng.follow_up`/`eng.steer` for a message sent mid-task,
`eng.prompt` for the first message of a run or a resumed queued one (`Session.queued_images`, kept index-aligned
with `queued_texts`). The attachment note no longer tells a vision model to call its read tool for an image — it
says the image was "sent directly to you"; a read-tool instruction remains only for non-image attachments and for
a model without vision (SPEC: the exact same path, first message or follow-up, no difference). `VISION_NOTE`
(the system prompt line) was reworded to match.

Tests: `code-runner/tests/test_sessions.py::test_follow_up_image_reaches_engine_directly` (a follow-up's image
lands on the engine's wire payload, base64 + mimetype, with the new note wording);
`code-runner/tests/test_vision.py::TestAttachmentNote` (the note says "sent directly to you" for an image with a
vision model, keeps the read-tool wording for a mixed/non-image attachment or a non-vision model).

