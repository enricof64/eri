## 428. Web UI for the agents plan: Triggers panel, board entry, outcome badge everywhere (2026-11-19, branch `feat/agents-ui-web`)

Closes the web gaps left by W0-W7 (§420-§427). Everything is shown only when the server says so in the catalogue (`GET /v1/agents/tools`, block `autonomy`), never by probing a route; with every flag off the web is byte for byte as before. **Not run in a browser**: the work was done without one, so the pages are covered by model tests, linters and a read-through only (see 428.6).

### 428.1 Capability flags (backend, additive)

`autonomy` gains two keys, **only while on**: `triggers` (`shadow` or `on`, plus `mail_trigger: true` when the e-mail trigger is on; this was `triggers.capabilities()`, written in §426 but never added to the payload) and `handoff_record: true` (`AGENT_HANDOFF_RECORD`). Test: absent while off, present while on.

### 428.2 «Triggers» panel (§426)

`mem0-dashboard/js/chat/studio-triggers.js` (+ `-model.js`), a Studio tab after Roster, visible only with `autonomy.triggers`. Pick one of your own agents (work-space agents have no triggers yet), then: the list (name, kind, switched on/off, **shadow or live** label from the server's `mode`, last fired, rate, fields, allowed senders or sources, the webhook path, the agent's mail address), **create** (webhook / event / e-mail; the mail kind is offered only with `mail_trigger`; created switched off), **secret shown once** in a box with a Copy button and «I have copied it» (kept in memory only: not in storage or a URL, dropped when the agent is changed or the Studio is left), **rotate** (new secret once, plus «the previous secret stops working in 10 minutes»; the list shows «rotating» while the old one lives), switch on/off, delete (both ask first), and the server's counters (bad signature, expired, replayed, rate limited…) as a collapsed line. The webhook hint says it is reachable from the local network or the **VPN** only, which is the edge's rule (§426.3), not the panel's. Server refusals (`triggers.*`, 14 codes) become plain sentences; an unknown code shows the server's own text.

### 428.3 Orphaned triggers (backend, §426.6 item 5)

`AgentStore.delete()` (the permanent delete: trash expiry and `DELETE /v1/agents/trash/{id}`) now also removes the agent's `agent_hooks` and their `agent_hook_seen` digests. The trash itself keeps them, so a restored agent has its triggers back; while an agent sits in the trash its hooks already refuse at fire time. **Left as it was:** the hidden schedule row (`kind='trigger'`) of a hook is not removed by `triggers.delete()` either; it has no `next_run` and runs nowhere, so it is inert but counts toward `SCHEDULES_MAX_PER_USER`.

### 428.4 Board entry (§427)

A Studio tab «Board» (`studio-board.js`), visible only with `autonomy.handoff_record`: the five columns in words (To do, In progress, In review, Blocked, Done), the rule «Done only when a person closed the ticket», and an «Open the board» button that opens the dashboard section `lavagna-agente` (it needs a work space; without one the tab says so). The section itself is unchanged and still answers its own precise `tickets.handoff_off` when the server has the feature off.

### 428.5 Outcome badge in every place, and the links

- One function in `chat.js` (`outcomeCheckHtml`) draws the badge for the history row, a grouped item **and now the approval card** (`cleanCard` carries `outcome_check`); a grouped outcome shows a header line («N acted on something other than what you approved» red, or «N could not be verified» amber) and a group with a red row opens itself. Amber stays collapsed, green is one line. There is no other web list that renders an approval outcome (the Serve a te section lists only waiting items); the **batch** result strip is written when the decision is made, before the action runs, so it has no verdict yet.
- Roster row: «Review N proposals» opens the Proposals tab (only with `proposals_inbox`). Serve a te: an agent-proposal row opens the chat on the Studio's Proposals tab. `/?studio=roster|notes|triggers|board` are valid Studio links.

### 428.6 Tests, and what is NOT verified

`tests/studio-triggers.test.mjs` (model, flag, strings en/it with equal placeholders, «VPN»), additions to `outcome-badge`, `serve-a-te` and `settings-link` tests, and in `brain-assist/tests/test_agent_triggers.py` the flag payload and the permanent-delete cleanup. **Not verified:** nothing was opened in a browser (layout, the clipboard button, the confirm dialogs, the redirect of «Open the board» through `localStorage` `sb-tab` are untested); no live server; the amber/red badge on the approval **card** is only exercised by the model (the card of an executed approval leaves the chat quickly, §26.5). Android/iOS are another package's.
