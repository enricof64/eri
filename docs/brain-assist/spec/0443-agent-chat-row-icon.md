## 443. Robot icon on the chats held with an agent (2026-11-24, branch `feat/agent-chat-icon`)

In the chat lists a conversation with an agent («ERI News», «ERI Agenda», subtitle = the agent's name) showed the same
speech-bubble as a normal chat. It now shows the robot, the one of the «Agents» action of the drawer.

- Rule: a chat is «with an agent» when its `agent_id` is non-blank, the very rule of the Agents segment (§437/§438,
  `AgentFilter.matches`): the assistant itself is bound to no agent. Shared helper `AgentFilter.isAgentChat` (Kotlin) and
  `isAgentChat` in `js/chat/agent-filter.js`.
- Android drawer (`HistoryPane.ConversationRow`): the robot replaces the bubble only for a plain chat (`RowKind.CHAT`) that is not
  spoken; voice chats, project, Code and the other kinds keep their icon.
- Shared list (iOS, `ChatScreens.ConversationRow`, which has no kind icon): a small robot before the title.
- Web (`convRowHtml`): the robot (`UI.agent`) for a plain agent chat, with `role="img"` and an aria-label.
- Accessible label, en/it: «Chat with an agent» / «Chat con un agente» (`row_agent_chat`, `list_agent_chat`, `tab.chat.kind.agent_chat`).
- Side fix: `convRowHtml` had a local `icon` that shadowed the imported `icon()`, so a pinned row threw; renamed to `ico`.
- Tests: `AgentFilterTest.agentChatIsOneBoundToANonBlankAgent`, `agent-filter.test.mjs`.
