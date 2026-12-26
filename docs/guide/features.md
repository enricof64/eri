# What ERI can do, and what it needs

Moved out of the README. ERI Chat is the assistant, ERI Brain the memory layer under it ([ERI Chat](eri-chat.md)). The feature table (what each feature needs and which provider supplies it), what is stable and what is experimental, and the four memory layers.

## What you get

The install comes in sizes (`./install.sh --profile memory|essential|full`: memory alone in 2 containers, essential
with the assistant, full with web search, calendar and file conversion; see
[Modular install](../operate/modular-core.md)). The **core** needs only Docker and an OpenAI-compatible model endpoint, and
gives chat, memories, documents, the MCP server and weather; it has **no**
web search, calendar or tasks until you add them (`./install.sh --profile full`
adds those three plus file conversion: nothing of yours behind them). The rest needs a **provider** (a service you run, linked by each person under
*Settings → My links*) or an optional **module** (a compose profile or
a side service).

| Feature | Needs | Provider |
|---|---|---|
| Chat with ERI (web), agents, skills, timers, artifacts | core | — |
| Memories, journal, unified search (`/v1/ask`) | core | — |
| Document search (hybrid RAG, embeddings) | core; the documents come from the sources below | — |
| MCP server for AI clients (Claude, Cursor…) | core | — |
| Weather, reading a web page | core | Open-Meteo (no key) |
| Tasks (ERI Task, task tools, morning brief) | a task store | `calendar` profile (a bundled CalDAV server), or Nextcloud (CalDAV), or any CalDAV server; optionally your own Vikunja (`backend = vikunja`, per person) |
| Calendar, «Today» | CalDAV | `calendar` profile (bundled, Radicale), or any CalDAV server; Nextcloud credentials are reused |
| Files: «save this to my cloud», project folders, indexing of your files | a file provider: a WebDAV server or a plain folder (Nextcloud is one WebDAV provider with extras) | `webdav` (generic), `nextcloud` and `local_folder` are available; real-server testing so far is Nextcloud and `rclone serve webdav` ([SPEC §784](../brain-assist/spec/0784-standard-providers-without-nextcloud.md), block B); ERI's own file system is [ERI Files](eri-files.md), and public links to its files are [ERI Share](eri-share.md), and the Android file manager that lists the Downloads of all your devices is [ERI Archive](eri-archive.md); attachments in chat work without any of it |
| Notes (ERI Note) | nothing: ERI's own notes store (`notes_backend`: `internal`); or Nextcloud Notes if you link it; or plain files in your own Files space ([Notes and wiki on Files](notes-and-wiki.md)) | works without Nextcloud (SPEC §246) |
| Scanned documents | Paperless-ngx | — |
| Photos | Immich | — |
| Contacts | Monica | **today: Monica is the only CRM.** CardDAV is planned, not available yet (SPEC §784) |
| E-mail | IMAP + SMTP | any mail provider |
| WhatsApp | `whatsapp` profile (`wa-bridge`) | — |
| Home (lights, climate, cameras) | Home Assistant | — |
| Recipes and meal plan *(experimental)* | `chef` profile + Mealie | — |
| Finance *(experimental)* | `finance` profile + Wealthfolio; the monthly plan is explained in [Budget and cash](finance-budget.md) | — |
| Health *(experimental)* | `health` profile + Open Wearables | — |
| Web search, deep research | `search` profile (a bundled SearXNG) or your own `SEARXNG_URL`; how it picks a provider and reads a page: [ERI Search](eri-search.md) | — |
| Voice | STT/TTS endpoint | any OpenAI-compatible audio API |
| Hand you a file as a card with Preview and Download (`send_file`): from Nextcloud, Paperless, the chat or an earlier document | Nextcloud/Paperless connected; the attachment gate for files from outside the chat | — |
| Report a gap in its own tools to the coding side as a ticket (`ticket_report`, every agent, a few per day, nothing starts) | A project named by `AGENT_TICKET_PROJECT` (default `eri`) in a work space you can write tickets in | — |
| Convert files to PDF (`convert_file`) | `convert` profile (a bundled Gotenberg) | — |
| Better ranking of search results | `rerank` profile | — |
| ERI Code *(experimental)* | overlay `docker-compose.code.yml` | — |
| Login for several people; «Sign in with…» in the apps and CLI | `auth` profile + OIDC | any OIDC provider (Pocket ID, Keycloak, Authentik…) |

Without OIDC the apps and the `eri` CLI still pair with a code from the
dashboard.

**ERI does not depend on Nextcloud.** Every capability sits behind a standard (CalDAV, CardDAV, WebDAV,
IMAP/SMTP, OIDC) and Nextcloud is one provider among the others. Providers are pluggable:
tasks go through a `TaskBackend` ([ADR 0001](../adr/0001-eri-task-backbone.md)),
sources and accounts are connectors (one file each, see [Connectors](connectors-and-models.md#connectors)),
sign-in is any OIDC provider ([ADR 0007](../adr/0007-pluggable-sign-in-for-apps-and-cli.md)).
**Files** go through one interface with three providers (generic WebDAV, Nextcloud, a server folder); only Nextcloud has been
used against a real server so far. Two things are still Nextcloud-only: shared task lists and the note folders of work projects. To add a provider, start from
[CONTRIBUTING.md](../../CONTRIBUTING.md) and [`docs/dev/`](../dev/README.md).

### Stable and experimental

**Stable** — the core: memories, documents and search (RAG), journal, tasks,
chat and the assistant, the dashboard and the Android apps (ERI Chat and ERI Brain are the most proven on a real phone; the
light companions and personal extras less so: [testing status](../../apps/brain-android/docs/testing-status.md)). Upgrades keep
their APIs and stored data working; a change that breaks them is documented in
the [upgrade guide](../operate/upgrade.md).

**Opt-in** — proactive agents (autonomy `off|read|inbox|propose`, shadow mode first, a storm guard of 12 triggers
per hour and 60 per day per person) are off until the operator turns them on; see
[ERI Chat](eri-chat.md#proactive-agents-and-crews).

**Experimental** — the **Finance**, **Health** and **Chef** agents
(`finance-agent`, `health-agent`, `chef-agent`), **ERI Code**, **Crews** and the
phone's offline mode. They work
and are in daily use, but their APIs, tool names and stored data can change
or be dropped between releases without a migration path, and there is no
guarantee of correctness. Do not rely on them for decisions that matter
(money, health), and keep your own copy of anything you enter there. The
dashboard marks the Finance and Health sections with a **BETA** badge: it
means the same thing.

---

## What it remembers

Four layers, queried separately or all at once through a single endpoint
(`POST /v1/ask`, exposed as the `ask_brain` MCP tool).

| Layer | What it holds | How it is searched |
|---|---|---|
| **Memories** | Short durable facts about a person, with tags, category and validity dates | Vector search over pgvector |
| **Documents** | Everything the connectors bring in, chunked and embedded | **Hybrid**: pgvector cosine + PostgreSQL full-text, merged with Reciprocal Rank Fusion, then re-scored by a cross-encoder reranker |
| **Coding sessions** | A per-project journal of development work | Semantic search, newest first |
| **Journal** | Dated entries of what happened — including **voice notes**, transcribed and analysed on arrival | By date range or semantically |

The hybrid search matters more than it sounds: pure vector search is bad at
exact tokens. An invoice number, a surname, a serial — full-text finds those,
the vectors find the paraphrases, RRF merges the two rankings, and the
cross-encoder decides the final order.
