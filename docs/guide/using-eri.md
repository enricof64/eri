# Using ERI

This page is the tour of what you use every day. Install first with the
[quickstart](../install/quickstart.md). Then open the dashboard at
http://localhost:8769. The names below are the ones in the dashboard menu.

## Chat

The **Chat** tab is where you talk to ERI. Write in the box (*Message ERI…*)
and press **Send**; **Stop** cancels an answer. ERI can search your memories,
documents, agenda and the web, and it uses the tools you connect.

- **Files:** attach up to 5 files per message, 50 MB each. Drop them on the
  chat to attach them.
- **Reason:** turns on the model's reasoning. The reasoning shows in its own
  collapsible block.
- **Regenerate** writes a new answer. The earlier ones stay under *Answer
  versions*.
- **Conversations** can be renamed, pinned, archived, exported as Markdown,
  moved to a project or to a new chat. Deleting moves them to the trash, where
  they stay for 30 days.
- **Voice** needs a speech-to-text and text-to-speech endpoint (any
  OpenAI-compatible audio API, see the [quickstart](../install/quickstart.md)).
- **Morning brief:** in the chat menu, *ERI Agenda* sends a daily brief. You
  pick the time, the days and the sections.

## Agents, skills and scheduled tasks

- **Agents** (sidebar: *Agents*, button *New agent*): your own assistant with
  its own instructions, model (*Automatic*, *Fast*, *Reasoning*), tools (*All
  my tools*, *No tools*, *Only these*), starter prompts and reference
  documents. *Who can use it* is *Only me* or *Everyone on this server*.
  Packaged agents (Chef, Finance, Health) are experimental and need their
  profile and service, see [modules](modules/README.md) and
  [stable and experimental](features.md#stable-and-experimental).
- **Skills** (*Studio → Skills*): short text guidance that shapes how ERI
  works for you. The built-in *ADHD / focus* skill (*Settings → Chat → Response style:
  Focus*) is off until you choose it, in the first-run flow or in Settings. You can import a skill from a GitHub URL after reading it.
- **Scheduled tasks** (sidebar: *Scheduled*, button *New task*): a prompt that
  runs on a set time (every day, some days of the week, every N hours, or a
  cron expression). *Run now* starts it and *History* lists its runs. Tools
  that change data still ask for your approval on the phone.

## Projects

In the sidebar, *Projects* groups related chats. A project has a name, a
description, **Instructions** (how ERI behaves in its chats), a colour and a
*Default agent* for new chats. Its chats start with those instructions
applied. *Linked folders* lets the assistant search and read the files of
chosen Nextcloud folders, but only in that project's chats. This needs
Nextcloud connected.

## Artifacts

When ERI makes a web page, a chart, a diagram, an SVG image, a document, some
code or a PDF, it opens as an **artifact** in a side panel. The sidebar
*Artifacts* lists them all. Each artifact has *Preview* and *Code* tabs,
*Download*, *Open full screen*, and versions (v1, v2…). Artifacts are shown as
untrusted output: treat them like any file from the web.

ERI can also **create Word (.docx), Excel (.xlsx) and PowerPoint (.pptx) files**
("make me a spreadsheet of these expenses, with totals"). They appear as a
download card in the side panel; open them with Word, Excel, PowerPoint or
LibreOffice. Spreadsheets can contain formulas over their own cells; formulas
that reach outside the workbook are refused.

## Memories and journal

ERI keeps four layers: memories, documents, coding sessions and the journal.
The first two are the ones you see day to day.

- **Memories** tab: short facts about you, grouped by category (filter *All*).
  They come from documents, from the AI agents, or from you with **+ Memory**.
  Each one has *Edit the memory* and *Delete the memory* (asked for
  confirmation). The *Conflicting facts* section lists facts that have more than
  one live value, so you decide whether they are the same fact or two facts.
- **Journal** tab: dated entries from the agents, the nightly digests, the
  voice diary, or **New entry**. Filter by *Last 7 days*, *Last 30 days*,
  *Digests only* or *Voice only*. *Delete entry* removes one.
- **Voice diary:** inside the Journal tab, *Start recording* or *Upload an
  audio file*. The transcription runs on your server: the audio does not leave
  it.

## Search

The **Search** tab (*Ask the brain…*) asks one question to every layer at once.
Use the filter *All layers* or pick one layer. Each result has a relevance
score. When the model writes a synthesised answer, it lists the sources it
drew from, and each source links back to the result.

## Agenda and tasks

These need a CalDAV provider. Nextcloud is the default; any CalDAV server
works. See [Nextcloud and CalDAV](modules/nextcloud-caldav.md).

- **Agenda** tab: the weekly agenda, with *Day*, *Week* and *Month* views and
  **+ Event**. Tap a calendar to hide or show it.
- **Tasks** tab: the *Open tasks* board, in columns *Overdue*, *Today*, *THIS
  WEEK*, *LATER* and *No date*. Use **Add**, mark a task as done, or delete it.
  Without a linked task store the tab says so: link Nextcloud (another CalDAV server, or your own
  Vikunja) under *Settings → My links*.

## Apps

ERI is one server with a few small clients, in three tiers. You do not need all of them:
start with ERI Chat or the web UI.

- **Core:** **ERI Chat** (the assistant you talk to every day: chat by project, agents,
  artifacts and voice) and **ERI Brain** (the hub app: the Today view, the side-key
  assistant and your server profile, which the other apps can reuse). The web UI and its
  desktop wrapper are core too.
- **Light companions** (optional): **ERI Note** (notes on your Nextcloud Notes or ERI's
  own notes store, offline first) and **ERI Task** (tasks on CalDAV).
- **Personal extras** (optional, Android only): **ERI Message**, a client for your own
  Matrix server, and **ERI Telefono**, a secondary dialer.

Every app can pair and run on its own. On iOS only Brain, Chat, Note and Task exist, in
internal TestFlight testing, and they are not yet a daily driver.

To pair a phone, open *Settings → Link the app*. The QR code works
once, within 5 minutes. In the app, choose *Scan a QR*. Details and install
steps: [Android apps](modules/android-apps.md). The assistant itself, with its agents, ERI Code
and the opt-in proactive agents and Crews, is described in [ERI Chat](eri-chat.md).

## Connecting an AI client (MCP)

ERI Brain exposes your memories and tools to AI clients such as Claude Code,
the Claude desktop and web apps, and Cursor. Two endpoints, both with a bearer
token that you create in the dashboard:

| Endpoint | What it gives the client |
|---|---|
| `http://<host>:8767/mcp` | Personal: memories, journal, documents, contacts, tasks |
| `http://<host>:8768/mcp` | Coding: session journal and code graph |

A good client calls `how_this_brain_works` once, `search_memories` at the start
of a conversation, and `log_coding_session` at the end of a development
session. See [Connecting an AI client](authentication.md#connecting-an-ai-client).
