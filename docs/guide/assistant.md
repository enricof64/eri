# The assistant, ERI Code and the agents

Moved out of the README: what brain-assist does, ERI Code (experimental) and the packaged agents.

## The assistant

`brain-assist` is a FastAPI service and the single gateway for the apps: one
host, one token. What it does today, all verifiable in
[`docs/brain-assist/SPEC.md`](../brain-assist/SPEC.md):

- **Agents, an agent gallery and the Agent Studio** — custom agents with their
  own prompt, model, tools and starters, private, shared or public; the Studio
  builds them (templates, «help me write it», tools grouped by source, a test
  chat on the unsaved agent, versions, export/import in the packaged-preset
  JSON) and manages their tool sources; Open WebUI agents can be imported (§17).
- **Tool routing** — a fast rule-based router prefetches predictable read-only
  answers and escalates hard questions (§1.4). By default every turn sees all
  the tools, in a stable order, to keep the prompt cache warm.
- **Lazy-loaded tool packs, for smaller prompts on local models** — with
  `TOOL_PACKS=on` the chat and the voice pill keep a small fixed core of tools
  and load the rest on demand: the router preloads the pack a request obviously
  needs, otherwise the model calls `load_tools(pack)` and then `use_tool(name,
  args)`. On a local model this matters because every tool schema is prompt:
  the plain chat offers 52 tools, about 12,000 tokens of schemas, and a cold
  prefix costs seconds of prefill on a consumer GPU; a small core is
  about half of that and each extra pack costs one index line (~15 tokens). The
  load never breaks the cached prefix and never grants a permission (a pack only
  makes visible a tool the person already has). Off by default and measured, not
  assumed: the A/B accuracy eval is still pending (§180).
- **Tool servers** — each person can connect remote MCP servers and OpenAPI
  tool servers; their tools become available to the assistant and to the agents
  that allow them, behind an SSRF guard and with secrets encrypted (§19).
- **Approvals** — anything that writes asks first: an approval card in the
  conversation or a notification on the phone; once decided, the conversation
  resumes by itself (§15, §26). `ask_user` lets the model ask a structured
  question mid-turn (§22.1).
- **Artifacts** — pages and documents the model produces, rendered as untrusted
  output (§18).
- **Long conversations** — a token budget per turn, a rolling summary of the
  oldest turns, context usage shown in the clients (§34).
- **Skills** — text-only guidance in the Agent Skills format that shapes how the
  assistant works for each person: built-in, install-wide or personal, always in
  the prompt or read on request; the built-in «ADHD / focus» skill (short, actionable,
  one step at a time, no guilt) is off until you choose it; skills can be
  imported from a GitHub URL after review, text only (§42).
- **Sources and reasoning** — numbered inline citations pointing at what a tool
  really returned, and a collapsible reasoning block (§37).
- **Time** — in-chat timers (§33), scheduled tasks (§20), check-ins that re-ask a
  question until answered (used for medication reminders), and a morning brief
  with a planning agent, *ERI Agenda* (§35).
- **Tasks** — one task model behind a `TaskBackend`, per person: CalDAV VTODO
  on the bundled Radicale (`--profile calendar`), their Nextcloud or any CalDAV
  server, linked from *Connected modules*; shared household lists. A person
  who already runs Vikunja can use it instead (optional, per person, see the
  connectors table below); ERI does not ship or install it. ERI, the
  ERI Task app, the dashboard, `/v1/today` and the MCP task tools all read the
  caller's own store (§36, §36.11, [ADR 0001](../adr/0001-eri-task-backbone.md)).
- **Channels** — the web chat in the dashboard, the Android apps, an
  OpenAI-compatible API, and WhatsApp through `wa-bridge` (§8,
  [`whatsapp-pairing.md`](../brain-assist/whatsapp-pairing.md)).
- **Voice** — speech-to-text and text-to-speech through any OpenAI-compatible
  `/audio/transcriptions` and `/audio/speech` endpoint, streamed sentence by
  sentence, with barge-in on the phone.
- **Notifications** — UnifiedPush, no Firebase (§4.A).
- **Models you choose** — each person can add their own API key (Anthropic,
  OpenRouter and other OpenAI-compatible providers), keep it private or share it
  with the household with a monthly budget per person (§200); sampling profiles
  (precise / balanced / creative) tuned for local Qwen models in thinking and
  non-thinking mode (§199); when the local model is busy for more than 30 seconds
  the assistant offers, with a card, to answer on an API model instead — nothing
  leaves the server without a click.
- **Safe restarts and retries** — effectful tools carry idempotency keys, so a
  re-sent turn never repeats an email or a purchase (§218); a restart drains the
  turns in flight instead of cutting them (§217); suspended turns can survive a
  restart behind a flag (§219).
- **Fewer questions** — a deterministic approval policy (off by default, no
  model in the loop, destructive classes never auto-approved), an expiry reminder
  and de-duplication of repeated approval requests (§225).
- **Getting to know you** — import the facts another assistant already knows
  about you with an export prompt, check them one by one (right / wrong / old)
  before anything is saved, with every inference going to a review queue (§220).
- **Watch the memory think** *(opt-in)* — the **Live Brain View** lights up, on the
  dashboard's graph, the memories being recalled while the assistant answers:
  owner-only, ids and labels only, no text (§221).
- **A browser that can look** *(opt-in)* — the browser agent reads pages more
  completely (icon-only buttons, shadow DOM, covered elements) and, only after the
  page's structure fails, can look at a screenshot and point; the point is always
  resolved to a real element and goes through the same policy and approvals as
  any click; never for logins or payments (§223).

- **Proactive agents and Crews** *(opt-in; Crews experimental)* — agents that react to mail, events and webhooks,
  with an autonomy level, a shadow mode and a storm guard, and teams of agents on one goal; every write waits for
  your approval. Details: [ERI Chat](eri-chat.md#proactive-agents-and-crews).
- **Projects you can share** — a work project can be shared with chosen people,
  with its own chats, tasks and tickets, and a project page that links its chat,
  Brain and wiki; each person keeps their own personal space
  ([`docs/guide/spaces-and-projects.md`](../guide/spaces-and-projects.md),
  §804, §809).
- **A native wiki** — pages, sub-pages and wikis with a visual editor, in the
  dashboard and the apps; content from SiYuan can be imported, and the SiYuan
  connector stays optional (§806).
- **ERI Architect** *(off by default)* — an owner-only agent that drafts other
  agents and registers tool servers from a chat, with an approval card for
  every change; Studio of the web dashboard and the desktop app only
  ([`docs/operate/eri-architect.md`](../operate/eri-architect.md), §811).
- **Offline technical docs search** *(experimental)* — `docs-index/`, a local
  index of public documentation for the coding agent; it never opens a socket
  to the internet (§781).

The assistant's display name defaults to *ERI* and is set with `ASSISTANT_NAME`.

### ERI Code *(experimental)*

A Claude-Code-like coding agent driven from the chat, local models by default
(§25, §27, §28). `brain-assist` never runs code: it talks to `code-runner`,
which starts one sandbox container per prompt (the Pi engine in RPC mode,
read-only root, no capabilities, network limited to a model egress) through
`code-docker-proxy`, the only container that touches the Docker socket and
which validates every create request against an allowlist. Host access, when
enabled, goes through a separate broker (`code-hostd`) with every mutating step
approved on the phone. It is restricted to the owners listed in `CODE_OWNERS`,
is not in `docker-compose.yml`, and has only run on one installation.

---

## Agents

Packaged agents are an agent preset plus a small **OpenAPI tool server**: the
model decides *what* to do, the server does the plumbing of one product and
answers in compact text. Each ships a `scripts/register.py` that registers the
server and the preset in brain-assist, and runs under its own compose profile.

The Chef, Finance and Health agents are **experimental** (see
[Stable and experimental](features.md#stable-and-experimental)): their tools and data can
change between releases.

| Agent | Tool server | What it does |
|---|---|---|
| **Chef** *(experimental)* | [`integrations/mealie/`](../../integrations/mealie/) | A sous-chef on [Mealie](https://mealie.io/): recipes, meal plan, shopping list, scaling and cooking arithmetic, a cited cooking manual, recipes read from a video link (§30) |
| **Finance** *(experimental)* | [`integrations/portfolio-tracker/`](../../integrations/portfolio-tracker/) | Portfolio from [Wealthfolio](https://wealthfolio.app/), cash flow from a bank-transactions table read through a `SELECT`-only role, what-if arithmetic; one write (record an activity), always confirmed |
| **Health** *(experimental)* | [`integrations/open-wearables/`](../../integrations/open-wearables/) | Sleep, HRV, activity and trends from Open Wearables (optionally fed by `noop-bridge`), lab results, medications and supplements with interaction checks, a cited health manual, deterministic symptom triage. Per-person data encrypted at rest (AES-256-GCM, per-person derived keys) ([README](../../integrations/open-wearables/README.md)) |
| **Agenda** | built into brain-assist | Morning brief, free slots, events and tasks, meeting prep (§35) |
| **Media** | `media-agent` — separate project, not in this repository | Films, series, music and downloads across Jellyfin and the *arr stack; brain-assist already supports it as a broker client (§31.4) |

**Agents act only with the caller's own credentials.** No agent holds a
service account. On every call brain-assist sends a short-lived **signed
identity** (`X-Brain-Identity`: an Ed25519 JWS bound to that one server, two
minutes, public keys at `GET /v1/broker/jwks`) and, only to servers the operator
trusts, the caller's **own** connector configuration — never anybody else's.
A person who has not linked, say, their Mealie account gets "connect your
account", not the administrator's. Verifying the identity is a few lines with
[`packages/brain_core/broker.py`](../../packages/brain_core/broker.py); a minimal
server is in [`integrations/broker-example/`](../../integrations/broker-example/).
The contract is SPEC §32.
