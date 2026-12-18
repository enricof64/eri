# ERI Chat

ERI Chat is the assistant you talk to every day. It is one product with several parts: **projects** (the
board, tickets and linked folders, sometimes called ERI Work: it is a view, not a separate app) and **ERI Code**
(the coding agent). The **QuERI** command line (`eri`) is the same coding agent in a terminal.

ERI Chat runs on top of ERI Brain: it needs a running ERI server (the `brain-assist` service, which uses the
memory layer). To install one, see [Install](../install/README.md); the memory layer is described in
[ERI Brain](../self-hosting.md). Two parts work without a server: `eri` in a terminal (the model can be local or
your own API key, and the Brain is optional) and the phone app's on-device mode, which is a reduced version
without your data.

![A short ERI Chat demo: a question, a memory search and a weather check, an answer that cites its memory source, the tool steps, and the projects page (synthetic data)](../assets/eri-chat.webp)

*The web client, recorded from the real page with synthetic data ([how](../../scripts/readme-gifs/README.md)).*

> **Placeholder: phone screenshots.** Phone screenshots of ERI Chat (conversation, agents gallery, a project, an
> ERI Code session) are not in the repository yet. Add them under `docs/assets/` with synthetic data only.

## Where it runs

| Client | State (verified in the repository) |
|---|---|
| Web | The **Chat** tab of the dashboard (`http://<host>:8769`). Served by your own server. |
| Android | `ERI Chat` is released as an APK on [GitHub Releases](https://github.com/enricof64/eri/releases) (tags `chat-v1.1.N`), signed with the project's release key, with `SHA256SUMS`. Install and update with [Obtainium](obtainium.md) (stable by default, dev builds are opt-in pre-releases). Many parts were run on an emulator only: [testing status](../../apps/brain-android/docs/testing-status.md). |
| iOS | Internal TestFlight testing on physical devices (Brain, Chat, Note, Task); not on the App Store and not yet a daily driver. |
| Desktop (macOS, Windows) | `ERI Chat` as a Tauri shell around the web client, GitHub **pre-release**, unsigned: [`apps/eri-desktop`](../../apps/eri-desktop/README.md). |
| Terminal | QuERI, the `eri` command, below. |

Android Auto (a voice call with ERI in the car) is in ERI Chat only.

**The other apps.** ERI Brain is the memory layer on the server *and* the hub app on the phone: it holds your
server profile and the other apps of the same signature can reuse it (**Use the ERI Brain profile**, confirmed
each time). Every app can also pair and run on its own. ERI Note and ERI Task are light companions (notes and
tasks); ERI Message (a client for your own Matrix server) and ERI Telefono (a secondary dialer) are optional
Android-only extras. See [Android apps](modules/android-apps.md).

## What you can do

- **Chat by projects.** Conversations live in projects; a project has instructions, a default agent and
  linked folders ([Spaces and projects](spaces-and-projects.md)).
- **Ask your memory.** ERI searches your memories, documents, agenda and the web, and cites what a tool
  really returned.
- **Agents.** Your own agents with their own prompt, model, tools and starters, built in the Studio
  ([the assistant and agents](assistant.md)).
- **Files, voice, artifacts.** Attachments, voice in and out (any OpenAI-compatible audio API), pages and
  documents as artifacts ([Using ERI](using-eri.md)).
- **Approvals.** Anything that writes or sends asks first, on the chat card or as a phone notification.
- **Temporary chat** that saves nothing, and **bring-your-own-key** cloud models, only on your click.
- **Models.** Any OpenAI-compatible endpoint, local or cloud ([connectors and models](connectors-and-models.md)).

## ERI Work

Work is the view of your projects as a body of work: tickets assigned to you, pull requests to review,
the project board, members and linked folders. There is no separate Work app and no work mode: it is part
of the project and space model ([Spaces and projects](spaces-and-projects.md), [ADR 0008](../adr/0008-the-project-is-the-unit.md)).

## ERI Code (experimental)

A coding agent driven from the chat or the terminal. It runs in a sandbox container started by
`code-runner`; it is off unless you add the overlay `docker-compose.code.yml`. It is listed as
**experimental** in [Stable and experimental](features.md#stable-and-experimental).
Details: [the assistant, ERI Code and the agents](assistant.md#eri-code-experimental).

![The ERI Code page with sessions in different states (running, queued, waiting for approval, interrupted, archived, done), the new-session form, and a chat turn that ends with a multi-question card (synthetic data)](../assets/eri-code-tasks.webp)

*The Code page lists every long-running task with its status; the multi-question card is the assistant's `ask_user` tool in the chat (up to 8 questions, one page each), not a feature of the Code agent itself. Recorded from the real page with synthetic data ([how](../../scripts/readme-gifs/README.md)).*

### QuERI, the `eri` command line

`eri` is ERI Code in a terminal (package `@enricof64/eri`, version 0.5.0, Node.js 22.19 or newer). It works
without an ERI server if you give it a local model or your own API key. Install and setup:
[ERI CLI](modules/eri-cli.md).

## Proactive agents and Crews

Everything in this section is opt-in: off by default and enabled by the server's operator. A write or a send
from an autonomous run is never executed on its own: it waits for your approval on a chat card or a phone
notification. The facts below were
checked against the code under `brain-assist/assist/` (`agents/autonomy.py`, `agents/triggers.py`,
`schedules/capability.py`, `proactive/agent_events.py`, `proactive/prefs.py`, `proactive/store.py`,
`crews/`).

![The agents gallery, then ERI consulting two specialist agents with their own tool calls, then a Crew run with each member's state (synthetic data)](../assets/eri-chat-agents.webp)

*The gallery and the consult cards are ERI Chat; the Crew run is the Crew section of the web dashboard. Recorded from the real pages with synthetic data ([how](../../scripts/readme-gifs/README.md)).*

### Agent autonomy

What an **unattended** run of an agent (a schedule or a trigger) may do. It is stored on the agent and
changed only by its editor, never by a tool the model can call.

| Level | In the run |
|---|---|
| `off` | Not autonomous. Triggers refuse it. |
| `read` | Read-only tools only. |
| `inbox` | Read-only tools plus three inbox tools (add a task, a journal note, open a ticket), capped. Needs `SCHEDULES_INBOX=1`; otherwise it is held at `read`. |
| `propose` | Read and write tools, but a write is never executed: it becomes a proposal the person approves or rejects. |

Per-run caps of an autonomous run, which can only be lowered by environment: **8 steps, 600 s, 60 000
tokens** (`AGENT_AUTONOMY_MAX_STEPS`, `AGENT_AUTONOMY_MAX_RUNTIME_S`, `AGENT_AUTONOMY_MAX_TOKENS`).

### Schedules

A scheduled job has a capability class: `read`, `inbox` or `propose` (only with `SCHEDULES_INBOX=1`; off,
a stored class is ignored).

### Triggers

A trigger wakes one agent. Kinds: `webhook` (signed with HMAC-SHA256, replay-protected, reachable from the
LAN or VPN only), `event` and `mail` (a second switch, `AGENT_MAIL_TRIGGER`). The master switch
`AGENT_TRIGGERS_ENABLED` has three modes:

- `off` (default): the routes answer 404.
- `shadow`: a trigger is verified, counted and recorded; the agent never runs.
- `on`: the agent runs, at its own autonomy level.

Defaults: **12 triggers per hour and 60 per day** per person (`AGENT_TRIGGERS_PER_HOUR`,
`AGENT_TRIGGERS_PER_DAY`), a **30 s cooldown** after an event is handled, and **30 days** of history.
The person's **quiet hours (22:30 to 07:30)** delay a trigger until they end; they apply to event triggers
only, not to cron schedules or Crews. The payload is data, never
instructions.

### Crews (Experimental)

A Crew is a team of agents with one lead. Needs `CREWS=1`.

- **Flows:** `pipeline`, `fanout` or `review_loop` (1 to 3 rounds, default 2).
- **Slot kinds:** `chat` (a stored agent), `coding` (an ERI Code session; `CREWS_CODE_SLOTS`) or
  `remote` (one prompt to your own `eri` machine, explicit opt-in).
- **Consent per slot:** `classic` (ask for each action), `plan`, `semi_auto`, `full_auto`. A chat slot can
  only be `classic`. An automatic crew must be confirmed by a person.
- A crew can be scheduled, but not if it has a `semi_auto` or `full_auto` member, a remote member or a human
  gate.
- **Cost:** a scheduled Crew run records no tokens or steps and is not bound by the autonomy caps above;
  **scheduled Crews have no cost cap yet** (see the roadmap). Do not schedule one you would not run by hand.
- Crews are **Experimental**: the API and the stored data can change between releases. A real-runner check
  of the coding slot: [crews-real-runner-check.md](../operate/crews-real-runner-check.md).

Specifications: SPEC 264 (autonomy), 424 (schedule checks), 425 (roster), 426 (triggers), 854 (Crews),
880 (capability classes), in [`docs/brain-assist/spec/`](../brain-assist/spec/).

## Mail and settings

Agents can have their own mailboxes. The agents' mailboxes view in the Mail client is read-only (a record of
what each agent did with each mail, with Approve and Reject only for a reply draft that is still waiting:
[Mail client](../operate/mail-client.md)), and `mail_read` reads a long message page by page with `offset`.
The server's operator can change module toggles, modes, mailboxes and retention from the dashboard (System,
Instance) instead of the environment; a variable set in the environment wins and locks the field
([configuration](../operate/configuration.md#settings-you-can-change-from-the-ui-spec-8378)).

## Configuration

Every environment variable is documented in the [configuration reference](../operate/configuration.md).
