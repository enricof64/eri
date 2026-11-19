## 423. Agents: proposals inbox and human-only completion (2026-11-19, branch `feat/agents-w3-proposals-close`)

Work package W3 of `docs/design/2026-11-19-agents-proactive-contracts.md`. Builds on §264 (autonomy levels, `agent_proposals`) and §66 (the agents' door to work tickets). **Everything is behind three flags, OFF by default; off = today's behaviour, byte for byte.** Nothing here ever executes a proposal or closes a ticket by itself.

### 423.1 Flags

| Flag | Default | Effect |
|---|---|---|
| `AGENT_PROPOSALS_INBOX` | `0` | `GET /v1/agents/proposals/summary` exists; the proposals list gains `age_s`; `GET /v1/agents/tools` → `autonomy.proposals_inbox: true` (key absent when off); the web Studio shows the «Proposals» tab. |
| `AGENT_PROPOSALS_PUSH` | `0` | One push per run that created proposals, to the person the run acted for, not inside their quiet hours (proactive prefs). The proposal stays in the inbox and the morning digest either way. |
| `AGENT_PROPOSED_DONE` | `0` | Human-only completion, 423.3. |

Flags are read at call time (`proposals_inbox.py`, `agent_gateway.proposed_done_enabled`). Clients never infer a flag: the web Studio and the apps read `autonomy.proposals_inbox` from the catalogue. The push is scheduled from `autonomy.add_proposal` (fire and forget, no-op without a running loop); its texts, like the «proposed done» push, are in `user_texts` (it/en/fr).

### 423.2 Inbox

- `GET /v1/agents/proposals/summary` → `{"pending":3,"by_agent":[{"agent_id","name","pending","oldest"}]}`: pending proposals this person may decide, in the current space only (`person` = the member the run acted for; a personal agent is invisible in a work space). Flag off: 404 `agents.proposals_inbox_off`.
- `GET /v1/agents/proposals` rows already carry `label` and `agent_name`; with the flag on they also carry `age_s`.
- Deciding is unchanged and server-side only: `POST /v1/agents/proposals/{id}/approve|reject` needs the strong approver (the owner's app token or a real web login), the person the run acted for, and is claimed once (second click: 409 `agents.proposal_decided`). A non-owner gets 404, a weak token 403 `agents.proposal_forbidden`. No model-callable tool touches proposals (canary tests).
- Web: Studio → «Proposals» (`js/chat/proposals.js` model, `proposals-ui.js` panel), grouped by agent, the frozen call as readable lines, Approve / Reject, the server's refusal shown as text. The tab shows only when the catalogue says `proposals_inbox`; `/?studio=proposals` opens it. Panels register through `js/chat/studio-panels.js` (one `registerPanel` call in `studio-ui.js`); other packages add their own tab the same way.
- A proposal status the client does not know renders as «open» and has no buttons.
- Apps: `AgentProposal`, `ProposalSummary`, `ProposalState` and `AgentsApi.proposalSummary/proposals/approveProposal/rejectProposal` (additive, `ignoreUnknownKeys`). The Agents → Proposals screen is not part of this change.
- Morning digest: the line «proposals waiting» already exists (`agents/autonomy.digest_lines`, §264); unchanged.

### 423.3 Human-only completion

With `AGENT_PROPOSED_DONE=1`, in the agents' gateway (`/v1/work/agent/*`, every caller is an agent token) a `transition` whose target status is in category `done` or `cancelled`:

- is **never executed and never turned into an approval card**, whatever the space's policy says for `close` (`allow`, `approve`, `deny`);
- moves the ticket to the first status of category `review` (no `review` status in the project: the first `started` one plus the label `proposed-done`), comments `proposed done: <note>` (optional `note` in the body, 500 characters), and pushes the ticket's reporter and assignee (else the token's person) once;
- answers `202 {"state":"proposed_done","ticket":"ERI-12","moved_to":"In review"}`; asking again on a ticket already in `review` or labelled changes nothing;
- if the space policy for `transition` is `approve`, the move itself waits for the person as an ordinary approval (`approval_pending`); still nothing is closed.

Belt and braces: `_write` refuses any `close` operation from the gateway while the flag is on (`403 agent.close_human_only`). A person closes from the normal ticket UI (a human principal; unchanged). A personal token is still refused by the gateway. Flag off: today's behaviour (`close` defaults to an approval card, an owner may set `allow`).

Not done here: the link from a group to the agent's home conversation, ERI Task items (the task backend's ability to hold a «proposed done» marker was not verified), the «proposed done» chip on ticket views, the apps' Proposals screen (models and client only), and the comment of a move that waits for approval (it is not posted when the person approves later).
