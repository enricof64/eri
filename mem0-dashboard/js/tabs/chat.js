// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab Chat — the web version of the assistant's chat app (mirrors the Android
 * «app-chat»): conversation history on the left, a streamed conversation on
 * the right.
 *
 * Server: brain-assist, through nginx at `/assist/` (see js/chat/client.js for
 * why there is no token in the browser). Contract: docs/brain-assist/SPEC.md
 *   §16  history  — projects, conversations, categories, search, branches,
 *                   regenerate, promote, export (REST /v1/history/…)
 *   §1.3 turns    — WebSocket /v1/assist/ws, `hello {client:"chat"}`,
 *                   `text {conversation_id, parent_id?, model?}`, streamed
 *                   `text_delta` → `done {conversation_id, message_id}`
 *   §13  files    — `file` / `file_start…file_end` before the `text`
 *   §17  agents   — the agent gallery (the «Agenti» page, also opened by the
 *                   header's agent button), badge, starters, editor
 *                   (REST /v1/agents/…; helpers in js/chat/agents.js and
 *                   js/chat/gallery.js)
 *   §25  code     — the «Code» page (ERI Code sessions): js/chat/code-ui.js
 *   §17.7 studio  — the «Studio» page where agents are built and managed, and
 *                   its tool sources (MCP / OpenAPI, §19.8): js/chat/studio-ui.js
 *   §22  layout   — side panel like the Claude app (Projects, Code,
 *                   Artifacts, Scheduled, Agents, then every conversation),
 *                   question cards (`ask_user`, helpers in js/chat/ask.js)
 *   §33  timers   — timer cards with a live countdown (`timer`, helpers in
 *                   js/chat/timers.js); REST /v1/timers/{id}/{action}
 *
 * Identity: the chat is ALWAYS the signed-in person (OIDC), never the
 * dashboard's "active archive" chip — that chip chooses which memories you
 * browse, while a conversation is something you say. Shared-account
 * conversations (family…) appear because the person is a member (§16.6).
 *
 * The assistant's name comes from `/v1/me` → `assistant_name`, else the
 * translated fallback: nothing about one installation is written here.
 *
 * This file is the entry point only: the page itself lives in js/chat/page/
 * (core state · boot · data · turns · actions · render · messages · cards ·
 * main · events). Other files keep importing these four functions from here.
 */
export { init, openLater, refresh, spaceChanged } from '../chat/page/boot.js';
