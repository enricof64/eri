## 872. Agents report a gap to the coding side: `ticket_report` (2026-12-11, branch `feat/agent-ticket-tool`)

Incident of 2026-12-11: ERI Finance could not record three government bonds in Wealthfolio (the market-data lookup does not know them). The agent
explained the problem to the person and had no way to leave it where the code is worked on; the person had to remember it. Every agent should be able to
say «this is broken or missing» in a place that is read, without being able to start anything.

### 872.1 The tool

Off unless `AGENT_TICKET_REPORT=1`: turning it on adds one tool to the tool block of every open chat (plain ERI and agents), so the prompt prefix is recomputed once. Off, nothing changes.

`ticket_report(title, description, area?, severity?)` (`assist/tickets/report.py`). `description`: what failed, what the agent tried, the exact error. `severity`:
`low` | `normal` (default) | `high`, mapped to the ticket priority `low` | `medium` | `high`. `area`: a short topic (e.g. `wealthfolio`), kept as the label `area:<topic>`.
It only CREATES a ticket (type `bug`). No assignee is ever set, so no hand-off (SPEC §427) wakes an agent: nothing starts.

### 872.2 Where the ticket goes

The ticket store is the work-space one (SPEC §59): `POST /v1/internal/spaces/<space>/projects/<project>/tickets` of mem0-api through `tickets.client.call`,
AS the person speaking (`as_user`), with `via=eri:<agent id>` (`eri` for plain ERI). The person's own membership and project rights decide; a refusal comes back
to the model as plain text. The project is the one named by `AGENT_TICKET_PROJECT` (key, slug or name; default `eri`) among the projects the person reaches
(`code_task.candidates`, the same list as `code_task`, ADR 0008). No match: «No ticket project for the coding side is set up for this person.» Labels:
`agent-report`, `agent:<name>`, `channel:<channel>`; the body ends with a line naming the agent, the channel and the severity. The server idempotency key is
derived from the person and the title.

### 872.3 Limits

- `AGENT_TICKETS_PER_DAY` (default 5; 0 = the tool is not offered): tickets per agent AND person in 24 hours. Over it the model is told to say the problem in the chat.
- `AGENT_TICKETS_DEDUPE_DAYS` (default 7; 0 = off): the same title (accents, case and punctuation ignored) is not created again for the person; the model is told the
  key of the first one. A refused or failed try does not use up the title or the day.
- Ledger: `agent_tickets.sqlite` in the data directory (`AGENT_TICKETS_STORE`): person, agent, title hash, ticket key, time. No text is stored; rows older than 40 days go.
- Title 120 characters, description 4000.

### 872.4 What is refused or masked

A credential-looking string (the token shapes of `code/cli_sync`, a bearer value, a secret-named `key=value`), an IBAN with valid check digits and a card number
that passes the Luhn check are REFUSED, never sent. An ISIN, a fund or bond code and a price are NOT (they look like an IBAN to the general redactor, so the check
digits decide). E-mail addresses and phone numbers are replaced by `[email]` and `[phone]`.

### 872.5 Who gets it

Baseline tool (SPEC §868.4): added to `DEFAULT` of `agents/baseline.py` with the same exclusions (closed channel profiles, channel tokens, non-owner channel roles,
eval turns, consulted sub-turns, builder agents, `baseline_tools: false`). It is NOT in `CANONICAL`: `ticket_report.offer` appends it at the very tail of the open-profile
block (after the history tools) for plain ERI and for every agent alike, so the tool block with and without an agent stays byte-identical (SPEC §17.3). Offered only to a
person's own profile in the personal space: never `family`, `secretary`, a `channel:` token or a work-space turn (work spaces have `ticket_create`, SPEC §59). Flag off, it is
offered to nobody and the baseline name is inert. Undo log: reversible by `ticket_trash`, like `ticket_create`; idempotency `key` on the title; eval: an `EXCEPTIONS` entry
(an eval run must never open a ticket).
