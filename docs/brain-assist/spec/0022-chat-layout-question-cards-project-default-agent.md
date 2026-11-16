## 22. Chat layout, question cards, project default agent (2026-10-07, branch `feat/eri-chat-layout-claude`)

The chat apps (Android `app-chat`, web Chat tab) follow the layout of the Claude app: a side
panel with the app name and search, primary entries (Projects, Code — placeholder for a future
coding agent —, Artifacts, Scheduled, Agents), then **Recent** = every conversation newest
first (category filters moved into search / a filter chip), a kind icon per row and a dot for
running (server) or unread (client-side, last-seen per conversation) chats, and a bottom bar
with the user's avatar and «+ New chat». The agent is picked like a model, from a dropdown in
the conversation's top bar: the assistant or a custom agent (`PATCH …/conversations/{id}`
`agent_id`). Reasoning is not a menu entry: the composer's «Reason» toggle (lightbulb, on/off)
sends the reasoning model as the turn's `model` for whoever answers, assistant or agent; it
starts off in a new chat and is remembered per conversation on the client. A chat saved by
the former «ERI · Reason» entry (no agent, conversation `model` = the reasoning model) opens as
the assistant with the toggle on; no server change.

Open WebUI (whose question cards inspired §22.1) is under the «Open WebUI License» (BSD-3 plus
branding clauses) since v0.6.6: no code was copied, everything here is a reimplementation.

### 22.1 The `ask_user` server tool
`ask_user(questions=[{title, question, options:[{label, description}], allow_other, multi}])`
(1–8 questions since §111, ≤6 options; `allow_other` defaults to true). Offered to chat clients only, right
after `artifact` (same `ARTIFACT_CLIENTS` rule), with a short fixed description: the tool block
stays identical across turns (prompt cache). Like `artifact` it is an output channel: every
custom agent may use it whatever its tool list (it is not in `/v1/agents/tools`; a literal
`ask_user` in an agent's list is still accepted). Before 2026-10-13 it was offered to an agent
chat but refused (`tool.not_offered`) when the agent's list did not name it.

- The call **ends the turn**: no further model step. The questions (`{id: "ask_…", questions}`)
  are stored on the assistant message (`messages[].ask`), returned in `done.ask` (WebSocket,
  with `expect_followup: true`) and in the REST `/v1/assist` answer. An invalid call goes back
  to the model as a tool error, like `artifact`.
- The answer is the **next user turn**: `text` (WebSocket) or `/v1/assist` with
  `ask_answer: {ask_id, answers:[{title, selected:[labels], other}], cancelled?}`. The server
  rewrites the user message from it — one line per question, `Title: label, label, other`
  (`Title: —` when empty) — so every client produces the same text for the model, and keeps the
  structure on the user message (`messages[].ask_answer`).
- A card is answerable while its message is the last of the active branch (no running turn, not
  read-only): it can be answered after the app was closed. When the context is rebuilt from the
  archive, the card reaches the model as text («Questions shown to the user: …»).

### 22.2 Project default agent
`projects.default_agent_id` (migration 6; `POST`/`PATCH /v1/history/projects` field, `null`
clears, someone else's agent is 404). `POST /v1/history/conversations` in a project without
`agent_id` uses it (`agent_id: "none"` forces the plain assistant); an agent deleted since is
ignored, never an error.

### 22.3 Lists
- `GET /v1/artifacts?limit=&before=` — every artifact the caller can read across conversations,
  most recently updated first, with `conversation_title`; `next_before` is the `updated_at`
  cursor. Artifacts of deleted or hidden conversations are left out.
- Conversation rows carry `running` (a turn of it is running now, §16.8).

