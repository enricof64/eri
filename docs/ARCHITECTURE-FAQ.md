# Architecture FAQ: why ERI is built this way

The questions a self-hoster or a developer asks first, answered from what the
repository itself records. Rules for this page:

- Every answer names the file (or SPEC section) where the reason is written.
- If the repository does not record a reason, the answer says **not recorded**
  instead of guessing. Several of the most obvious "why" questions end that way,
  and that is deliberate: a plausible motive written after the fact is worse
  than a gap.
- The **trade-off** part is meant to be honest, including the places where a
  critic of the choice is right.
- Names, hosts and addresses are examples (`alice`, `example.org`).
- Last verified against `main` at `eec48c33e` (2026-12-18).
- The map of the code is [ARCHITECTURE.md](ARCHITECTURE.md); this page is the
  "why". When the two disagree, the code and ARCHITECTURE.md win: open a pull
  request against this page.

## Index

- **Origin and scope:** Q1 where ERI comes from · Q2 what ERI is not · Q3 many containers · Q4 Compose, not Kubernetes ·
  Q5 one repository · Q6 Unraid
- **Services:** Q7 `eri-brain-api` as the hub · Q8 `eri-rag-api` · Q9 `eri-brain-ingest` · Q10 dashboard ports ·
  Q11 the browser
- **MCP:** Q12 two MCP servers · Q13 one MCP image, up to four listeners, and how to publish them
- **Storage and search:** Q14 PostgreSQL only? · Q15 the mem0 library · Q16 Kuzu · Q17 hybrid search
- **Models:** Q18 any OpenAI-compatible endpoint · Q19 local-first and llama-swap ·
  Q20 local versus cloud quality, BYOK
- **Harness:** Q21 one harness, no agent framework · Q22 Hermes
- **Integrations:** Q23 Nextcloud, Immich, Monica, Vikunja versus standards
- **Messaging:** Q24 WhatsApp through whatsmeow · Q25 Matrix and Synapse
- **Clients:** Q26 Kotlin Multiplatform · Q27 iOS Swift shell · Q28 Tauri · Q29 dashboard without a build step ·
  Q30 settings are web-first
- **ERI Code and host power:** Q31 the pieces · Q32 phone approval · Q33 `code-hostd` · Q34 desktop computer control
- **Products:** Q35 Team edition and spaces
- **Privacy:** Q36 how it is enforced · Q37 scopes · Q38 telemetry
- **Project:** Q39 language policy · Q40 licence and contributions · Q41 AI-written code · Q42 CI runners
- **Limits:** Q43 known limits · Q44 running it small · Q45 where next
- **Add-ons, auth, channels:** Q46 add-ons · Q47 keys and tokens · Q48 apps and "ERI Work" · Q49 images and channels

## The services on one screen

ERI has three classes: the **core** (memory: API, document search, dashboard, MCP), the **assistant**
(`brain-assist`) and **add-ons** (optional agents such as Finance, Health and Chef). `./install.sh --profile`
picks `memory` (core only), `essential` (the default: core, assistant, ingest) or `full`. Container counts
(memory 2, 3 with documents; essential 4 with `--topology core`, 7 split today; full 8 core / 11 split) are kept
in [one table](operate/modular-core.md#counts). Everything else is a Compose profile or an overlay file. Ports are the host defaults of
[`docker-compose.yml`](../docker-compose.yml) and
[`docker-compose.code.yml`](../docker-compose.code.yml), bound to `127.0.0.1`
unless you change them; "none" means nothing is published on the host.

| Service | Port | Role | Why it is separate (see the question) |
|---|---|---|---|
| `postgres` (pgvector) | none | The main database: memories, documents, people, tokens, scopes | Only stateful part that matters (Q14) |
| `eri-core` (new memory installs) | 8050, 8769, 8767-8778 | One image that runs the roles `api`, `rag`, `dashboard`, `mcp` of the four rows below under a small supervisor | Fewer containers, one restart unit (`--topology core`; `split` keeps four containers) |
| `eri-brain-api` | 8050 | People, tokens, scopes, memories, journal, `/v1/ask` | Hub every other service depends on (Q7) |
| `eri-rag-api` | none | Chunks, hybrid search, rerank | Split not recorded (Q8) |
| `eri-brain-ingest` | none | Nightly connector import (not a role of `eri-core`) | Parses untrusted files (Q9) |
| `eri-mcp` | 8767 (Brain), 8768 (Coding) | The two MCP servers in one container and one process (`MCP_ENDPOINTS`): personal memory, and coding sessions + code graph; bearer tokens | Entry point for outside AI clients; run it twice for split exposure (Q12, Q13) |
| `brain-assist` | 8790 | The assistant and the gateway the apps talk to; absent in the `memory` profile | Single harness (Q21) |
| `eri-brain-dashboard` | 8769 (8770 internal) | Web UI and nginx reverse proxy | Identity by listening port (Q10) |
| `wa-bridge` (profile `whatsapp`) | none | WhatsApp linked device, Go | Own lifecycle (Q24) |
| `browser-agent` + `browser-egress` (profile `browser`) | none | Headless browser and its vetting proxy | Keeps a browser out of the process holding tokens (Q11) |
| `brain-auth` (profile `auth`) | 4180 | OIDC login in front of the dashboard | The only place identity headers are believed (Q10). The OAuth fronts of the MCP servers (8777, 8778) are listeners of `eri-mcp`, not containers (Q13) |
| `code-runner`, `code-docker-proxy`, `code-egress`, `code-sandbox` (overlay) | internal | ERI Code | Each holds one power (Q31) |
| `code-hostd` (overlay, profile `code-host`) | none | Root broker for server tools | Off by default, root (Q33) |

Optional extras (`reranker`, `searxng`, `radicale`/`caldav`, `gotenberg`, `codegraph`, the attachment gate and
the add-ons `chef-agent`, `finance-agent`, `health-agent`) are profiles, see
[`deploy/README.md`](deploy/README.md). The two explainers
[memory through MCP](how-it-works/memory-via-mcp.md) and [the full stack](how-it-works/full-stack.md) show how they connect.

---

## Scope and platform

### Q1. Where does ERI come from, and why is it more than a memory layer?

**Author's note.** The project began as a pure memory layer. The author kept moving between platforms
(ChatGPT, Gemini, Claude, then a local-model agent, Hermes and Open WebUI) and each time had to carry the
memories along and configure everything again. The idea was to keep memories in a place of their own, with a
"brain" on top, so that one brain could be connected, over MCP, to any harness or service. That still works
today. From there it grew into a platform: chat, agents, project management and tasks. The principle stayed:
external services plug in. Tasks work natively, and an external tracker can be linked instead; the system is
prepared for several models; the author's aim is an ecosystem where outside services sit behind or next to
the native modules.
**What is already in the repository.**
- The Brain as a connectable service: two MCP servers, memory and code (Q12, Q13).
- Connectors that pull outside services into the Brain, one file each ([`dev/connectors.md`](dev/connectors.md), Q23).
- Tasks behind a pluggable `TaskBackend`: CalDAV (any server) and Vikunja adapters, plus native storage
  ([ADR 0001](adr/0001-eri-task-backbone.md), `brain-assist/assist/tasks/`).
- Work tickets with native storage and external trackers as sync plugins: GitHub Issues exists today, and
  the provider interface says a new tracker is one module plus its registration
  ([ADR 0002](adr/0002-spaces-and-native-ticketing.md), `brain-assist/assist/tickets/providers/`).
- Any OpenAI-compatible model endpoint, several models per agent (Q18, Q20).
**Direction only, not in the code.** More plugged-in services and trackers, as one module each. The
repository also has a design for a native project board ([SPEC 778](brain-assist/spec/0778-kanban-project-board.md)).
**Trade-off.** A platform is a wider surface to maintain and to secure than a memory store; the scope
questions are Q2 and Q43, and the Team edition (Q35) is where the corporate-grade parts are meant to live.

### Q2. What is ERI not?

**Answer, from what the repository says.**
- **Not a hosted service.** It runs on the operator's machine with Docker Compose; the project
  has one maintainer and "no support SLA" ([`../README.md`](../README.md), [`../SECURITY.md`](../SECURITY.md)).
- **Not a model.** It needs an OpenAI-compatible endpoint you provide; `--with-models` can start a local
  one, off by default ([`install/models.md`](install/models.md), Q18).
- **Not a replacement for your file server, photo library, scanner archive or home automation.** The
  standard-providers design lists as non-goals "no new file UI, no sync engine, no replacement of
  Paperless / Immich / Home Assistant" ([SPEC 784](brain-assist/spec/0784-standard-providers-without-nextcloud.md)).
  ERI reads from them and writes through them (Q23).
- **Not only an MCP server.** MCP is the door for outside AI clients; the apps and the web chat use the
  assistant, `brain-assist` (Q12, Q21).
- **Not an app-store product yet.** The Android apps install through GitHub Releases and Obtainium, the
  iOS apps are in internal TestFlight testing, the desktop apps are a pre-release ([`ROADMAP.md`](ROADMAP.md)).
- **Not a promise of correctness or of a stable API for the experimental parts** (Q41, Q43).

**Trade-off.** Everything above is a limit someone may find disappointing; none is hidden, but the
README is the place to judge whether the scope fits you.
**See** [`../README.md`](../README.md), [`guide/features.md`](guide/features.md).

### Q3. Why several containers instead of one application?

**Why.** The repository records reasons per piece, not one general argument for
splitting. What it does record: the compose file is built so that nothing is
mandatory except the core services, and the rest are profiles you add
([`../docker-compose.yml`](../docker-compose.yml) header, "Optional profiles").
Five Python services share code from `shared/` and `packages/`, which is why
every image builds from the repository root.
**Update 2026-12.** The core services now also ship as **one image with roles** (`eri-core`, SPEC §950.11): a new
memory install is two containers (PostgreSQL and `eri-core`). The costs are recorded in
[modular-core.md](operate/modular-core.md#costs-honestly): one restart and rollback unit, one memory cgroup, and ingest
stays separate because it parses untrusted files.
**Trade-off.** More containers to start, update and back up in the split topology. A critic who
says a modular monolith would be simpler to run has a point for the core services;
the strongest recorded isolation reasons are for the optional, risky pieces
(browser, ERI Code, WhatsApp).
**Not recorded:** a document that argues "services over a monolith" in general.
**See** the per-service questions below; [`ARCHITECTURE.md`](ARCHITECTURE.md) section 1.

### Q4. Why Docker Compose and not Kubernetes?

**Why Compose fits this product.** This is a design argument, checked against the repository, not a history.
- ERI is installed by one person on one machine. The supported path is one command, `./install.sh`, over
  Docker Compose 2.24 or newer ([`install/quickstart.md`](install/quickstart.md)).
- The `essential` profile starts only the core services and everything else is an opt-in profile, so the
  smallest install is a handful of containers, sized in gigabytes of RAM and not in nodes
  ([`self-hosting.md`](self-hosting.md)).
- The documented targets are a single Linux host, macOS with Docker Desktop and a NAS such as Unraid; the
  same images and the same `docker-compose.yml` run on all of them ([`install/unraid.md`](install/unraid.md)).
- There is no cluster to build, secure, upgrade or pay for. For a household or a hobby project that
  operating cost would be larger than the product itself.
- The state is small and local: one PostgreSQL volume plus a few files, which the backup guide covers
  ([`deploy/backup-restore.md`](deploy/backup-restore.md)).

**Kubernetes, honestly.** *Pros:* horizontal scaling, high availability, controlled rolling rollouts, a
standard way to run several tenants. *Cons:* a high operating burden for a self-hoster, a larger attack and
failure surface, and nothing in the current product needs it: `brain-assist` runs one worker because sessions
live in memory ([`ARCHITECTURE.md`](ARCHITECTURE.md)), so scaling it out would need design work first.
**Trade-off.** With Compose there is one host only: no high availability, no horizontal scaling, and a deploy
recreates containers (made cheap for `brain-assist` by a graceful drain,
[`deploy/graceful-restart.md`](deploy/graceful-restart.md)). There are no Helm charts or Kubernetes manifests
in the repository; someone who runs a cluster writes their own from the compose file.
**For the Team edition** (Q35) Kubernetes can be reconsidered, for example with a Helm chart, if a team
deployment needs high availability.
**See** [`install/quickstart.md`](install/quickstart.md), [`operate/upgrade.md`](operate/upgrade.md).

### Q5. Why one repository for the servers, the apps, the CLI and the docs?

**Author's note.** The project started as a single small project, and managing everything in one repository was simpler. In the future there may be dedicated repositories for each application.
**Why (repository facts).** Not a recorded decision. What the repository does state that depends on it: a
behaviour change must update its SPEC section "in the same pull request" and CI checks the numbering
([`how-this-is-built.md`](how-this-is-built.md)); each service directory has the name of its Compose
service and its image, listed in `.github/images.json`; the Android, iOS and desktop apps share one
Kotlin/Rust core with the contract they call ([`ARCHITECTURE.md`](ARCHITECTURE.md)).
**Trade-off.** One release train for things that age at different speeds: the per-app release design
is a design proposal because today every release rebuilds and republishes all six Android apps
under one version ([`design/2026-12-05-per-app-releases.md`](design/2026-12-05-per-app-releases.md)). The repository is
large (more than 500 SPEC files), CI has to decide what a change touches, and a contributor who wants
one component still clones everything.
**See** [`ARCHITECTURE.md`](ARCHITECTURE.md), [`dev/ci-policy.md`](dev/ci-policy.md).

### Q6. Why does the documentation single out Unraid?

**Why.** **Not recorded.** The repository documents Unraid as one of three install targets next to
Linux and macOS, with the same images and the same `docker-compose.yml`; there is deliberately "no Unraid
image and no `compose.unraid.yml`" because the differences are one profile and host paths
([`install/unraid.md`](install/unraid.md)). ERI Code has an `unraid` platform setting so that the
sandbox protects `/mnt/user/...` and `/mnt/<pool>/...` as the same tree.
**Trade-off.** Nothing in ERI requires Unraid. The risk is the reverse: a platform-specific path
(host paths, pool names) that works on one machine and is only tested there; the install smoke test
runs on a clean Docker, not on every platform ([`how-this-is-built.md`](how-this-is-built.md)).
**See** [`install/README.md`](install/README.md).

---

## Services

### Q7. Why does everything go through `eri-brain-api`, and why does `brain-assist` call it over REST and not MCP?

**Why.** `eri-brain-api` owns people, tokens, scopes, connector credentials and the
memory and journal layers; it is "the service everything else depends on"
([`../docker-compose.yml`](../docker-compose.yml), eri-brain-api block;
[`dev/architecture.md`](dev/architecture.md)). The rule "brain-assist talks to
eri-brain-api over REST with a service token, never over MCP; MCP is for outside AI
clients" is stated in [`ARCHITECTURE.md`](ARCHITECTURE.md) and recorded as a
decision in [SPEC 0](brain-assist/spec/0000-decisioni-gia-prese-non-riaprire-senza-motivo.md).
**Trade-off.** Two doors to the same data (REST for ERI's own services, MCP for
others) that must stay consistent; and a single service whose failure stops
everything (the MCP servers refuse every handshake when it is down).
**Not recorded:** why REST was preferred over MCP for the internal path; only the
decision is written.
**See** [`dev/architecture.md`](dev/architecture.md), [SPEC 1](brain-assist/spec/0001-server-brain-assist.md).

### Q8. Why are `eri-rag-api` and `eri-brain-api` two services?

**Why.** **Not recorded.** What the files do say: `eri-rag-api` creates the
pgvector extension and the document tables and owns chunking, hybrid search and
rerank; writing to the document index takes the service credential only, so a
personal token cannot push text to the embedder
([`operate/hardening.md`](operate/hardening.md)).
**Trade-off.** Both must use the same embedding model, otherwise questions and
documents end up "in two different vector spaces and search returns plausible but
wrong results, with no error" (compose comment on `eri-rag-api`).
**See** [`../docker-compose.yml`](../docker-compose.yml), [`install/embeddings.md`](install/embeddings.md).

### Q9. Why is `eri-brain-ingest` its own container?

**Why.** It is the scheduled puller: it reads each person's connector credentials
from eri-brain-api and writes chunks through eri-rag-api
([`dev/architecture.md`](dev/architecture.md), [`dev/connectors.md`](dev/connectors.md)).
The compose header notes that its image installs libreoffice and ffmpeg and takes
minutes to build, which is a fact about the image, not a stated design reason.
**Trade-off.** It receives the whole `.env` on purpose, so that "adding a connector
stays one file" (compose comment); the cost is a service that holds many secrets.
**Not recorded:** an explicit "why separate".
**See** [`dev/connectors.md`](dev/connectors.md).

### Q10. Why does the dashboard have two ports and an nginx in front of the APIs?

**Why.** A proxy proves identity by setting a header, and a header is what an
attacker sends. "The only thing a client cannot lie about is which socket the
request came in through", so port 8769 never believes identity headers and port
8770 (not published on the host) does
([`deploy/reverse-proxy.md`](deploy/reverse-proxy.md) section 1).
**Trade-off.** Anything on the internal Docker network can reach 8770 and forge
an identity; the doc calls this "the residual trust boundary of the whole scheme".
The LAN port also has no login by design (the emergency route when OIDC is down);
since SPEC 321 it is narrowed to the primary person and is not an administrator.
**See** [`deploy/reverse-proxy.md`](deploy/reverse-proxy.md), [`deploy/oidc.md`](deploy/oidc.md).

### Q11. Why is the browser its own service?

**Why.** "brain-assist stays small and never runs a browser engine in the process
that holds every person's tokens." The browser sits only on an internal network
and every request goes through a proxy that refuses non-public addresses, so even
a compromised renderer has no route to the LAN
([ADR 0009](adr/0009-browser-agent-sandbox-and-approvals.md)).
**Trade-off.** ERI Code's egress proxy was not reused because it only talks to the
model and package registries; the browser needs the open web, so there is one more
image (about 1 GB). Steps that are hard to undo (payments, sends) need a phone approval.
**See** [ADR 0009](adr/0009-browser-agent-sandbox-and-approvals.md).

---

## MCP

### Q12. Why does the Brain expose two MCP servers, memory and code, and not one?

**Scope of the question.** This is about the two MCP servers ERI itself provides, not about MCP servers
in general. They are:
- the **memory server** (the `brain` listener of `eri-mcp`, "MCP server of the personal world": memories, documents, journal,
  tasks, contacts);
- the **code server** (the `coding` listener: coding sessions, the code graph and work tickets).

**Why.** The compose file calls one "the personal world" and the other "the code world"
([`../docker-compose.yml`](../docker-compose.yml) comments). The recorded difference in access: some tools
of the memory server are owner-only (`BRAIN_MCP_OWNERS`), while the whole code server is owner-only
(`CODING_OWNERS`). They are entry points for **outside** AI clients; ERI's own apps and web chat go through
`brain-assist` instead (Q7, Q21). The code server also reads the `repos` and `graphs` volumes for the code graph.
**Trade-off.** A client configures two endpoints and two tokens. A single server with per-tool permissions
would be simpler for the client.
**Not recorded:** an explicit statement that access, volumes or something else is why they were split.
**See** the `eri-mcp` block of [`../docker-compose.yml`](../docker-compose.yml) and [modular-core.md](operate/modular-core.md#one-mcp-image-and-how-to-split-it).

### Q13. How are the MCP servers run, and how do I publish them?

On a core-topology install the `mcp` role of `eri-core` is this process; an internet-facing MCP belongs in its own container of the same image (`--separate-mcp`, `docker-compose.core-mcp.yml`).

**Topology, as the compose file defines it.** Two servers, ONE image (`eri-mcp`), one container, one process, up to
four listeners (`python -m eri_mcp`; `MCP_ENDPOINTS` names the servers, default `brain,coding`):

| Listener | Auth mode | Container port | Host port (default `127.0.0.1`) |
|---|---|---|---|
| `brain` (memory) | `bearer` | 8766 | 8767 |
| `coding` (code) | `bearer` | 8767 | 8768 |
| `brain-oauth` | OIDC OAuth, only when configured | 8776 | 8777 |
| `coding-oauth` | OIDC OAuth, only when configured | 8777 | 8778 |

**Why one process can hold both modes now.** A remote client such as claude.ai's custom connector wants OAuth
with Dynamic Client Registration; local clients (Claude Code, scripts) want a bare bearer. Until 2026-12 that took
four containers, because the auth mode was a process-wide global chosen at startup (`AUTH_MODE`). Each server is now
built by a factory with its own auth, so the two modes (and the two servers) are listeners of one process. The host
ports and the tokens are unchanged: no client is reconfigured. This server also "does NOT read the whole .env",
only the variables listed for it (compose comment).

**What sharing a process costs, and the way out.** The network boundary is still per listener (publish only the
ports you want), but the process boundary is not: the coding listener mounts the repos and the graphs and runs
graphify. If the Brain listener is exposed to the internet, run the same image twice
(`docker-compose.mcp-split.yml`: `MCP_ENDPOINTS=brain` without the volumes, and `MCP_ENDPOINTS=coding`). A server that is
not named is never imported.

**Authentication, as documented.**
1. Bearer mode: the client sends `Authorization: Bearer sbmcp_...`; the server verifies it by calling
   `POST /v1/mcp-tokens/verify` on eri-brain-api, and if verification fails the answer is 503, never a pass
   ([`../packages/brain_core/auth/README.md`](../packages/brain_core/auth/README.md)).
2. The token is shown once and only its hash is stored; it expires after 90 days unless you chose
   otherwise and carries the owner's scope (`all` only for an administrator). An MCP token never makes
   the caller an administrator ([`operate/hardening.md`](operate/hardening.md)).
3. OAuth mode: the e-mail must be a verified claim (`OIDC_REQUIRE_VERIFIED_EMAIL=strict` by default) and
   an unmapped identity gets 401 (same guide).

**Publishing.** Put a TLS reverse proxy of your choice in front of the two OAuth ports (8777 and 8778).
Any reverse proxy works, a tunnel included, as long as it forwards to those two upstreams, terminates TLS
and cleans incoming `X-Forwarded-*` headers. `BRAIN_MCP_PUBLIC_URL` and `CODING_MCP_PUBLIC_URL` (the older single `PUBLIC_BASE_URL` is still read as a fallback) must be the URLs as
seen from outside, because it is announced in the OAuth metadata; if it does not match, "login starts and
never comes back" (compose comment). The hardening guide publishes only those two ports, and only if you
use such connectors; "never publish 8769, 8050, 8767, 8768 or 8791 directly". The repository documents a
Caddy example and does not recommend one provider.
**Trade-off.** One process holds both servers, so a Brain listener published to the internet shares a process with the
coding listener unless you run the image twice; the old four-container layout is gone.
**See** [`operate/hardening.md`](operate/hardening.md), [`guide/modules/oidc.md`](guide/modules/oidc.md),
[`deploy/reverse-proxy.md`](deploy/reverse-proxy.md).

---

## Storage and search

### Q14. Why PostgreSQL with pgvector, and is it really the only database?

**Why.** The compose file calls PostgreSQL "the only stateful component that really
matters": memories, documents, people, tokens, scopes and connector credentials
live there, in a named volume, with no published port
([`../docker-compose.yml`](../docker-compose.yml); [`dev/architecture.md`](dev/architecture.md)).
The credits page records the idea behind it: one database for vectors, full-text search, queues and
permissions "is the decision that kept this project small enough to run at home"
([`../CREDITS.md`](../CREDITS.md)).
**What "only" leaves out.** It is the only database server, not the only store. `brain-assist` keeps
chat history, agents, artifacts, schedules, approvals and similar state in SQLite and JSON files under
its `/data` volume, and the health and chef tool servers have their own small stores; the backup guide
lists them and a snapshot script that copies them
([`deploy/backup-restore.md`](deploy/backup-restore.md)). Kuzu is a separate graph store (Q16).
**Trade-off.** The major version is a hard constraint (a different PostgreSQL major does not read the
data directory; a dump and restore is needed), and the embedding width is fixed at install. There is no
SQLite-only or otherwise lighter mode for the memory layer: the smallest install is still the PostgreSQL
container plus the memory services (Q44, [`install/memory-profile.md`](install/memory-profile.md)).
**Not recorded:** a comparison with a dedicated vector database, and any evaluation of a single-file mode.
**See** [`operate/upgrade.md`](operate/upgrade.md), [`deploy/backup-restore.md`](deploy/backup-restore.md).

### Q15. Why depend on the mem0 library, and what is still mem0?

**Why.** The credits page says the memory layer "started as a thin service around the `mem0ai` library, and
it still shows in the names" (`eri-brain-api`, `eri-brain-ingest`, `eri-brain-mcp`, `eri-brain-dashboard`), and that the idea
of memory as facts distilled from conversations and updated instead of appended comes from there
([`../CREDITS.md`](../CREDITS.md)). That is the recorded origin; no document argues for keeping it.
**What is used today (read from the code).** `eri-brain-api/brain_api/store.py` builds a `mem0.Memory` configured
with the pgvector store and OpenAI-compatible LLM and embedder clients; about ten modules call
`memory.add`, `search`, `get_all` and `update` (memory, journal, capture, graph, review and retention
jobs). The library's table `mem0_memories` holds the memories, and other code reads and writes it directly
(for example agent notes). The version is pinned in `eri-brain-api/requirements.lock` (2.2.1).
**What is not mem0.** Document RAG and hybrid search (`eri-rag-api`), people, tokens and scopes, the
journal analysis, single-valued facts and supersession (`packages/brain_core/facts`), the knowledge graph
and the whole assistant. The docs do not map "mem0 parts versus ours" in one place; this answer is read from
the imports.
**Trade-off.** The code carries guards for the library's behaviour: it repairs almost-valid JSON from
local models and makes a swallowed extraction failure visible again (comments in `store.py`), and a
retention job avoids `memory.update` because it "rebuilds the payload from `data` alone" and would drop
metadata. A version bump can change storage details (a comment notes that mem0ai 2.x exposes a change log
that others do not). Replacing the library would touch many call sites.
**Evaluation (2026-12-06).** The author had not evaluated this before; the evaluation below is a recommendation that the author still has to confirm, not a decision. The memory service uses the Apache-2.0 mem0 library at roughly 37 call sites, but the product's memory semantics (per-person scoping, fact supersession, provenance, retention, review, the knowledge graph) are this project's own code, about 4,600 lines, stored in a Postgres table the project controls. Recommended path: a phased, strangler-style approach (wrap the library behind a small internal interface, pin its defaults, disable its telemetry, so it could be swapped later with no data migration), stopping after phase 2 unless there is a concrete reason to continue. A full replacement (estimated at two to three weeks) would only be justified by a breaking release, a privacy problem, or measured quality loss. **Limits of the check:** the mem0 2.2.1 source and its detailed changelog were not read; the telemetry default and the behaviour of `search` without the optional extras were not verified; line and day figures are estimates.
**See** [`../CREDITS.md`](../CREDITS.md), [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

### Q16. Why a Kuzu graph next to PostgreSQL?

**Why.** The semantic graph of eri-brain-api lives in a `kuzu` volume that "can be
regenerated, but the rebuild is expensive; losing it gives no error, the service
restarts healthy on an empty graph" (compose comments). SPEC 808 calls Kuzu "our
storage engine", not a viewer.
**Trade-off.** It is covered by no database dump, so it must be archived separately,
and a lost graph is silent.
**Not recorded:** why Kuzu was chosen over storing the graph in PostgreSQL.
**See** [SPEC 808](brain-assist/spec/0808-graph-v2-3d-and-reference-exclusion.md).

### Q17. Why hybrid search (vector, full text, RRF, rerank)?

**Why.** "Pure vector search is bad at exact tokens. An invoice number, a surname,
a serial: full-text finds those, the vectors find the paraphrases, RRF merges the
two rankings, and the cross-encoder decides the final order"
([`guide/features.md`](guide/features.md)).
**Trade-off.** The reranker is optional (about 5 GB image, amd64 only, plus about 2 GB of
weights; off in the minimal profile). Without it search keeps working, with a visibly
worse final order (compose comment). The embedding model is chosen once (1024
dimensions, bge-m3 as the reference); changing it means re-embedding everything, and a
mismatch returns "confident nonsense instead of failing loudly"
([`guide/connectors-and-models.md`](guide/connectors-and-models.md)).
**See** [`install/embeddings.md`](install/embeddings.md).

---

## Models

### Q18. Why any OpenAI-compatible endpoint, and is LiteLLM required?

**Why.** The code only needs `/v1/chat/completions` and `/v1/embeddings` (plus the
audio endpoints for voice), so it runs against OpenAI, Ollama, llama.cpp, vLLM,
LiteLLM, OpenRouter or a gateway ([`guide/connectors-and-models.md`](guide/connectors-and-models.md)).
**LiteLLM is not shipped**: `LLM_BASE_URL` points at whatever you provide, and the
example value names a `litellm` service that is yours ([`ARCHITECTURE.md`](ARCHITECTURE.md) section 1).
**Trade-off.** You operate the endpoint; the assistant keeps a small model registry so
each agent can use a different one. "OpenAI-compatible" is a lowest common denominator: features that
are provider-specific (for example prompt caching and reasoning controls) depend on what your gateway
passes through.
**Not recorded:** why a single-proxy design (LiteLLM) was preferred internally over
direct provider clients.
**See** [`self-hosting.md`](self-hosting.md), [`operate/model-names.md`](operate/model-names.md).

### Q19. Why local-first, and why llama-swap in the bundled models profile?

**Why.** Cloud models are opt-in, per person, with a click before anything leaves the
server; background jobs refuse a non-local model while `private_data_models=local_only`
(the default) ([`privacy-and-security.md`](privacy-and-security.md)). For people with no
endpoint, `--with-models` bundles llama.cpp plus llama-swap, which "loads/unloads models
on demand, groups, aliases, /health"; only MIT/Apache-2.0 pieces are bundled and weights
are never baked into an image ([SPEC 819](brain-assist/spec/0819-bundled-models-profile.md)).
**Trade-off.** Smaller tiers "follow instructions and use tools less reliably"
([`install/models.md`](install/models.md)); on a Mac the GPU is not usable from Docker.
**Not recorded:** an evaluation of alternatives to llama-swap.
**See** [`install/models.md`](install/models.md).

### Q20. How good are local models compared with cloud models, and what is BYOK?

**Why.** The repository's position is that the person chooses, per conversation, and that nothing
cloud-side is wired in: "no key, no model and no price ships with the install". Cloud providers
(Anthropic, Google, OpenAI, OpenRouter) are added with the person's **own API key**; subscription or OAuth
credentials are refused by design; a key belongs to the person or, in a work space, to that space and is
never used for the other ([SPEC 73](brain-assist/spec/0073-cloud-models-with-your-own-api-key-per-person-and-per-work.md)).
The operator can switch it off (`MODEL_BYOK=off`).
**Trade-off.** The honest answer on quality is that the repository does not publish a local-versus-cloud
comparison. What it does record: the smaller bundled tiers are less reliable with tools, finance and
health tools are refused on a non-local model unless the install allows it, and a cloud model sees the
turn's text, retrieved memories, documents and tool results
([`privacy-and-security.md`](privacy-and-security.md)). An evaluation harness exists
([`dev/eval.md`](dev/eval.md)); the roadmap lists a first real baseline as not yet done
([`ROADMAP.md`](ROADMAP.md)). So "local is good enough" is a claim you should test with your own data.
**Not recorded:** a measured quality gap between the bundled tiers and cloud models.
**See** [`install/models.md`](install/models.md), [`dev/eval-ab.md`](dev/eval-ab.md).

---

## Harness

### Q21. Why one assistant harness (`brain-assist`) and not an external agent framework?

**Why.** Decided and recorded: "ERI (`brain-assist`) is the harness", with an external
agent kept only as an optional integration
([SPEC 0](brain-assist/spec/0000-decisioni-gia-prese-non-riaprire-senza-motivo.md),
[SPEC 3](brain-assist/spec/0003-fasi-e-criteri-di-accettazione-misurati-non-dichiarati.md) P9).
Concrete consequence: the apps talk only to brain-assist ("one host, one token"), which
applies the token's scope before forwarding ([SPEC 1](brain-assist/spec/0001-server-brain-assist.md)).
Writes never run unattended: a built-in write returns a draft and a confirmation, an
external write creates a phone approval ([`dev/architecture.md`](dev/architecture.md)).
**Trade-off.** The assistant runtime is the part that "moves fast"
([`../README.md`](../README.md)); brain-assist runs one uvicorn worker because sessions
live in memory. Owning the harness means owning its bugs: orchestration, tool packs, approvals and
sessions are code this project maintains, and a framework's community would have shared that cost.
**Evaluation (2026-12-06).** The author had not evaluated this before; the evaluation below is a recommendation that the author still has to confirm, not a decision. The assistant runs on its own agent loop built on plain HTTP calls to an OpenAI-compatible endpoint, with no agent framework dependency. It was compared with LangChain, LangGraph, OpenAI Agents SDK, PydanticAI, smolagents, LlamaIndex, Agno, Mastra, Claude Agent SDK and DSPy. None provides what matters most here: phone-side approvals with signed single-use tokens, low-latency voice, per-person scoping across every tool, and a uniform prompt-injection boundary. Most also release several times a week and many are still pre-1.0. Recommendation: keep the harness and borrow ideas (checkpointing, OpenTelemetry tracing, validated structured outputs) without adopting a whole framework. **Limits of the check:** framework capabilities come from general knowledge, not from reading their official documentation (only registry metadata was consulted); migration costs are estimates. The full migration analysis from the earlier assistant is not in this repository (SPEC 3 says it lives in private notes). The harness does reuse an external engine where that was cheaper: the `eri` CLI is Pi "re-bodied", not a fork ([ADR 0006](adr/0006-eri-pi-shared-layer-and-cli.md)).
**See** [`guide/assistant.md`](guide/assistant.md).

### Q22. What happened to Hermes?

**Answer.** Hermes was the assistant that ran before `brain-assist`. SPEC 3 (phase P9) records the
move: `brain-assist` became "the only harness", exposes webhook routes compatible with Hermes' (so
existing scripts kept working) and Hermes was then retired; it "is no longer a component of the stack"
but an optional integration for people who already run it
([SPEC 3](brain-assist/spec/0003-fasi-e-criteri-di-accettazione-misurati-non-dichiarati.md)).
`integrations/hermes/` is a memory-provider add-on: nothing in ERI depends on it, Compose does not start
it, and its tests stay in CI ([`../integrations/hermes/README.md`](../integrations/hermes/README.md)).
**Trade-off.** A retired component still costs maintenance (its tests, legacy variable names such as
`HERMES_PUSH_URL`). Part of the reasoning sits in the older Italian SPEC sections (0000 to 0016).
**Not recorded in this repository:** the full inventory and the reasons for leaving, which SPEC 3 points to
a document outside the repo.
**See** [SPEC 0](brain-assist/spec/0000-decisioni-gia-prese-non-riaprire-senza-motivo.md),
[`guide/authentication.md`](guide/authentication.md).

---

## Integrations

### Q23. Why first-class connectors for Nextcloud, Immich, SiYuan, Monica and Vikunja, and not only open standards?

**Why.** Both exist, and the repository is open about where each stands. The rule recorded for the
future is: "speak a standard (WebDAV, CardDAV, CalDAV, IMAP/SMTP, S3), say what it was tried with, and
prove it in CI against a light server" ([SPEC 784](brain-assist/spec/0784-standard-providers-without-nextcloud.md)).
Its table is a candid map: mail, calendar and tasks are already standard (IMAP/SMTP, CalDAV), Photos
(Immich), scans (Paperless) and home automation have one provider each, the file index and attachments
are tied to Nextcloud, contacts are tied to Monica. Tasks were decided in
[ADR 0001](adr/0001-eri-task-backbone.md): a pluggable `TaskBackend` with CalDAV VTODO as the primary
adapter and Vikunja as an optional one, after comparing Vikunja, CalDAV and a custom store. Each
connector is one file in `packages/brain_core/connectors/`, with no registry to edit
([`dev/connectors.md`](dev/connectors.md)).
**Trade-off.** The critics are partly right. Someone without Nextcloud loses the file index and
"save to my cloud" today; SPEC 784 says so ("tied") and plans the fix, with some blocks implemented and
others not. A provider for a specific product is faster to ship and tests against the real thing;
a standard needs a second implementation to prove it is not just that product in disguise. The
specialised agents (Finance, Health, Chef) sit on third-party tools and are experimental.
**Not recorded:** why these particular products were chosen as the first providers.
**See** [`guide/modules/nextcloud-caldav.md`](guide/modules/nextcloud-caldav.md), [`guide/modules/immich.md`](guide/modules/immich.md),
[`ARCHITECTURE.md`](ARCHITECTURE.md) section 4.

---

## Messaging

### Q24. Why is WhatsApp a separate Go sidecar built on whatsmeow, and what about the terms of service?

**Why.** Separate: "a brain-assist deploy does not touch the WhatsApp session, a
bridge crash does not touch the Assist" (compose comment on `wa-bridge`). Library:
a comparison table in [`brain-assist/whatsapp-pairing.md`](brain-assist/whatsapp-pairing.md)
section 1 picks whatsmeow over Baileys and neonize for session stability (it is the
reference library of a widely used Matrix bridge), accepts "a Go service in a Python
repo", and keeps the bridge free of ERI logic (roles, prompts and tools stay in brain-assist).
**Trade-off.** The protocol is unofficial, so the number can be banned ("a ban is possible if the number
sends messages", same document). This is a risk to your WhatsApp account, and the project cannot remove
it; whether it breaks WhatsApp's terms is not analysed in the repository, so do not read this page as
legal reassurance. The incoming queue is in memory (500 messages); an associated device with no primary
online is unlinked after about 14 days ([`guide/modules/whatsapp.md`](guide/modules/whatsapp.md)).
The `wa-bridge` image is GPL-3.0 as a whole because of `libsignal`
([`legal/licensing-notes.md`](legal/licensing-notes.md)). The channel is optional (profile `whatsapp`).
**See** [SPEC 8](brain-assist/spec/0008-p9-canali-api-openai-identita-e-ruoli-whatsapp.md).

### Q25. Why Matrix and Synapse for ERI Message?

**Author's note.** The idea was to reuse an existing, solid, working system instead of reinventing messaging.
**Why (repository facts).** No decision record with reasons. The SPEC calls the design "ERI Messaggi (ADR, Matrix
Synapse + mautrix-whatsapp/-gmessages)", but no such ADR is in `docs/adr/`. What the repository shows:
ERI Message talks to its **own** homeserver with bridges for WhatsApp, SMS/RCS and Instagram, in a separate
Compose project; the overlay in this repository only adds `matrix-login-proxy`, a read-only helper, so a
bridge database never joins a shared network ([`../docker-compose.matrix.yml`](../docker-compose.matrix.yml)).
`brain-assist` reads Matrix with its own account, never the owner's
([SPEC 190](brain-assist/spec/0190-brain-assist-reads-matrix-with-its-own-account-a-monica.md)), and the web tab
speaks to the homeserver directly with a small `fetch` client, because the official SDK is large and the
dashboard has no build step ([SPEC 833](brain-assist/spec/0833-web-messages-matrix.md)).
**Trade-off.** It is a heavy dependency for a messaging feature: a homeserver, bridges, and bridge-specific
logins that break (SMS/RCS needs a Google session that must be relinked). The bridged rooms are
**unencrypted** inside the homeserver ("both bridges run with `encryption.allow: false`"), so end-to-end
encryption is traded for the assistant being able to read them; encrypted rooms are shown as locked in the
web tab. The bridges inherit the same unofficial-protocol risk as Q24.
**See** [`operate/web-messages.md`](operate/web-messages.md), [SPEC 532](brain-assist/spec/0532-messaggi-matrix-client-in-core-messaggi.md).

---

## Clients

### Q26. Why Kotlin Multiplatform and Compose Multiplatform, and not Flutter or React Native?

**Why.** The platform decision is "Kotlin Multiplatform: `core:*` modules plus the apps",
with several apps on one core, so iOS could come "reusing the `core:*`"
([SPEC 0](brain-assist/spec/0000-decisioni-gia-prese-non-riaprire-senza-motivo.md),
[SPEC 2](brain-assist/spec/0002-app-android-kmp.md)). SPEC 201 measures it: the shared model,
network and assist modules compile and pass their tests on the iOS simulator, and the same shared
screens run in the iOS apps. All Android apps are signed with one key so they update in place and can
share a profile.
**Trade-off.** Compose Multiplatform on iOS is newer and has needed platform-specific fixes (SPEC 207
records a crash found on an iPhone). Without a store listing the apps install through Obtainium from
GitHub Releases ([`../apps/README.md`](../apps/README.md)). The iOS side is newer: CI proves that it
compiles and the shared tests pass, and real-device checks needed a Mac
([`ARCHITECTURE.md`](ARCHITECTURE.md) section 6). Flutter or React Native would have given a single
cross-platform UI toolkit with a bigger community; the cost here is a Kotlin-first stack that has fewer
contributors.
**Author's note.** The idea was to share most of the code between Android and iOS; the author does not remember a formal comparison with Flutter or React Native.
**Evaluation (2026-12-06).** The comparison below was done after the choice; it is not the original reason. Kotlin Multiplatform with Compose Multiplatform, Flutter and React Native were compared on 13 weighted criteria. The three came out within about 0.2 points out of 5, which we treat as a tie rather than a ranking; the scores are our own judgements, not measurements. The verdict is to stay on Kotlin Multiplatform because of the cost of leaving: the Android code already exists (about 277k lines of Kotlin, of which about 131k are shared), and the parts that matter most (Android Auto, the assistant role, an on-device Gemma model, offline voice, push) are native Android code under any framework. On iOS the plan is a thin layer: about 94% of the code that runs is shared, with roughly 1.3k lines of Swift for widgets, shortcuts and notifications. **Limits:** Compose for iOS has been stable only since May 2025, its native text input is still experimental, and we did not verify its accessibility on iOS, app size or performance; the iOS side is little verified on real devices. A framework with a larger contributor pool, such as React Native, could be better for a project starting from zero.
**See** [SPEC 201](brain-assist/spec/0201-ios-foundation-the-three-shared-modules-build-and-test-on.md).

### Q27. Why a native Swift wrapper on iOS?

**Why.** The shared Kotlin core and Compose UI are hosted by "a SwiftUI shell"
([SPEC 207](brain-assist/spec/0207-ios-the-first-app-on-the-simulator.md); SPEC 236: "the iOS app
is a thin wrapper"). Some things cannot be shared: iOS cannot take the side key the Android
Assist uses, so the equivalents are App Intents, Shortcuts and the Action button
([`design/2026-11-16-ios-brain-app.md`](design/2026-11-16-ios-brain-app.md)).
**Trade-off.** Per-app Swift hosts and a generated Xcode project
(`apps/brain-ios/generate-xcodeproj.rb`), and a Mac for every iOS check
([`dev/ios-mac-verification.md`](dev/ios-mac-verification.md)). The design note also records platform
limits that are not ERI's choice: no sharing of a profile between apps on a free developer account, and
push through Apple needs the paid account.
**See** [`dev/ios-build-ci.md`](dev/ios-build-ci.md).

### Q28. Why Tauri for the desktop apps, and not Electron?

**Author's note.** Tauri gives a smaller installer than Electron, and the windows that show server pages get no access to the native layer. An earlier version of this note said the web UI is packaged in the app to reduce the surface to maintain; that was inaccurate (see the evaluation below).
**Why (repository facts).** No comparison is recorded; Electron is not discussed in the docs. What is recorded is the
shape of the choice: the desktop apps are "native shells around a web client that your ERI server already
serves" (Tauri v2, Rust), built from one codebase with a table of products
([`../apps/eri-desktop/README.md`](../apps/eri-desktop/README.md),
[SPEC 289](brain-assist/spec/0289-eri-chat-and-eri-brain-desktop-apps.md)). The server windows have no Tauri
capability, so a page from the server cannot call native commands
([SPEC 202](brain-assist/spec/0202-standalone-chat-page-and-the-desktop-shell.md)). The same Rust code hosts native
features such as the device channel (Q34).
**Trade-off.** The app is only as good as the system web view: the README says some login and microphone
behaviour depends on WKWebView or WebView2 and was "not verified". Developers need a Rust toolchain. The
desktop apps are a GitHub pre-release ([`ROADMAP.md`](ROADMAP.md)).
**Evaluation (2026-12-06).** The desktop apps are Tauri shells (about 10.2k lines of Rust, plus about 965 lines of Swift for macOS parts) around the web client your own server serves; they load the server's pages and do not bundle that web UI (`ui/` holds only the setup, approval, offline and local-chat pages), so a server update is an app update, and the Rust and Swift code is real surface to maintain. Tauri uses the system web view instead of shipping a browser engine, which makes installers much smaller than Electron's (blog benchmarks report roughly 8 to 60 MB against 240 to 320 MB); the memory advantage is less certain, and we did not measure either on ERI. Its permission model denies by default, and the windows that show server pages are given no access to the native layer at all. Trade-offs: web views differ between macOS, Windows and Linux (we ship macOS and Windows only), contributors need Rust, and Electron has a larger ecosystem and a single Chromium everywhere. Passkeys do not work in the embedded view, so sign-in uses the system browser; we did not test whether Electron has the same limit.
**See** [`../apps/eri-desktop/README.md`](../apps/eri-desktop/README.md).

### Q29. Why is the web dashboard plain JavaScript modules, with no framework and no build step?

**Why.** It is "a deliberate project choice": "you can edit a file, reload the browser and see the change,
with no toolchain, no `node_modules`, no lockfile to keep current for a self-hosted deployment that may
sit untouched for a year" ([`i18n.md`](i18n.md) section 2); ARCHITECTURE adds "no build step, no bundler,
no CDN" and the third-party libraries are vendored ([`ARCHITECTURE.md`](ARCHITECTURE.md),
[`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)).
**Trade-off.** No component framework means conventions and linters (`ui-lint`, `i18n-lint`) do the job a
framework would, and large screens are hand-written DOM code. A contributor used to React or Vue has to
learn the house style. The web Matrix client is written by hand for the same reason (Q25).
**See** [`dev/dashboard.md`](dev/dashboard.md).

### Q30. Why are settings "web first"?

**Why.** It is an owner rule recorded in the SPEC: every setting that is the person's choice lives on the
server and is edited on the web; the apps read the same API and, when they offer the setting, write it
there too, so "an edit in an app is never only local". Device-bound settings (permissions, which
calendars the phone uploads, per-phone switches) stay on the device
([SPEC 182](brain-assist/spec/0182-settings-are-edited-on-the-web-first-the-apps-in-parity.md)).
**Trade-off.** An app that wants a setting waits for the server field and the web page first, so apps
can lag the web. Offline use relies on a local copy and a sync that pushes changes later; the SPEC
describes the one-time migration of values that existed only on phones.
**Not recorded:** why the owner prefers the web as the primary editor; the SPEC states the rule.
**See** [`design/2026-11-18-settings-information-architecture.md`](design/2026-11-18-settings-information-architecture.md).

---

## ERI Code and host operations

### Q31. Why does ERI Code need a runner, a Docker proxy, an egress proxy and an optional host broker?

**Why.** Each holds exactly one power ([SPEC 25](brain-assist/spec/0025-eri-code-headless-mvp-p1.md)):
- **brain-assist** never runs code and never holds Docker: "keeping the root-equivalent socket
  out of it limits what a prompt injection can reach".
- **code-runner** manages workspaces, sandbox lifecycle and policy; inbound only from brain-assist.
- **code-docker-proxy** is the only holder of the Docker socket and allows a short list of calls.
  A generic socket proxy was rejected because it "cannot read a create body, i.e. it would still
  allow `Privileged`"; Docker-in-Docker is "`--privileged` anyway".
- **code-egress** is the sandboxes' only peer and holds the real model key; the sandbox gets a
  per-session token.
- **code-sandbox** is one container per prompt.
**Trade-off.** Five pieces to run, and ERI Code is marked experimental; the overlay refuses to
start without its required secrets ([`../docker-compose.code.yml`](../docker-compose.code.yml)).
**See** [SPEC 25](brain-assist/spec/0025-eri-code-headless-mvp-p1.md), [ADR 0004](adr/0004-eri-code-read-only-auto-approval.md).

### Q32. Why is the phone approval the security boundary?

**Why.** [ADR 0005](adr/0005-eri-code-full-access-gated.md): the owner wanted an agent "as capable
as" a fully open one and "strictly safer": "a prompt-injected agent should get capability, not
autonomy". Pattern checks over a shell the agent controls are "not a boundary", so credentials stay
out of the sandbox (the GitHub push is done by the runner after the tap, the model and MCP keys by the
egress proxy) and the phone "is the sandbox".
**Trade-off.** Accepted residual risks are listed in the ADR: an approved `curl` can exfiltrate,
the session token can reach MCP servers directly, and the rule matches command families, not intent.
A person who taps "yes" without reading defeats it.
**See** [ADR 0005](adr/0005-eri-code-full-access-gated.md).

### Q33. What does enabling host operations (`code-hostd`) mean for security?

**Why it exists.** To let an agent work on the server like a root SSH session ("restart this
container", "why is X offline") only in a chosen project, only on request, with every mutating step
approved. The alternatives (bind of `/`, shared propagation, SSH key in the runner) are compared and
rejected in [SPEC 27](brain-assist/spec/0027-eri-code-host-access-the-server-as-a-workspace.md) 27.7.
**What it means.** `code-hostd` runs `pid: host`, privileged, no network, over a unix socket; it
re-verifies a signed approval id and logs every request. Writes and commands run as root after a
phone approval; reads refuse a denylist of secrets without one. It protects against a
prompt-injected model and against someone who is not the owner; it does **not** protect against
the owner, someone holding the owner's unlocked phone, or a compromised host. "Treat enabling it as
giving root to whoever can approve." Off by default (profile `code-host`)
([`../SECURITY.md`](../SECURITY.md), threat model).
**Trade-off.** Full root through an approved command is "intentional: it is the feature". People who
consider any root-capable AI feature unacceptable should leave the profile off, which is the default.
**See** [`../SECURITY.md`](../SECURITY.md), [`design/eri-code-full-access-gated.md`](design/eri-code-full-access-gated.md).

### Q34. How is computer control on the desktop restricted?

**Why it exists.** The desktop app can become a "device of its owner" over its own WebSocket, so the model can
call `computer.*` tools that run in the app ([SPEC 673](brain-assist/spec/0673-desktop-computer-use-device-channel.md)).
**What the SPEC puts in the way.** Three independent switches, all off by default (a server variable, a local
config setting that no server API, tool or page can set, and the agent that uses it); a tool is offered only
for a live, unlocked device of the person's own web chat turn, never to API clients, voice, WhatsApp or
sub-turns. The policy is pure, tested Rust with levels L0 (off) to L3 (auto with log), hard refusals that hold
at every level (blocked paths, apps on a privacy denylist, secure fields, a never-list such as `sudo`,
recursive `rm`), things that are never automatic or remembered (screen, mouse and keyboard, scripts,
clipboard read, anything that sends data out), a rate cap, an approval window with a timeout, a STOP switch
and a local action log ([SPEC 674](brain-assist/spec/0674-desktop-computer-use-policy-core.md),
[SPEC 680](brain-assist/spec/0680-desktop-computer-use-approvals-stop-wiring.md)).
**Trade-off.** It is delivered in phases and the SPEC states what exists: when 673 was written only one
metadata tool shipped. A deny-list of commands is a heuristic, not a proof, and the final protection is the
person reading the approval. The apps are a pre-release.
**Why it is in this product.** ERI is no longer only a memory: it is a complete platform (chat, assistant, tools, apps) and the interface of a person's everyday personal agent. On the desktop, letting the assistant control the computer, with approvals and a STOP switch, is something other agent harnesses also offer today. It is an opt-in feature of the desktop apps (SPEC 761-766 and 673-680).
**See** [`../SECURITY.md`](../SECURITY.md), [`ROADMAP.md`](ROADMAP.md).

---

## Products

### Q35. Why are the Team edition and "spaces" separate ideas, and why is the Team edition a separate product?

**Why.** Two records, in order. [ADR 0002](adr/0002-spaces-and-native-ticketing.md) (2026-10-14) compared a
separate work deployment, work as a shared account, and **spaces in one harness**, and chose spaces
(work scopes are never merged implicitly; the personal space is exactly the old behaviour). It also chose a
native ticket store with external trackers as sync plugins, partly because copyleft trackers sat badly with
the licence of the time and every tracker brings its own user directory.
[ADR 0008](adr/0008-the-project-is-the-unit.md) then made the project, not the space, the unit and turned
"work mode" into a lens, keeping the isolation rules. The roadmap records a later decision (2026-12-03): the
Brain stays a standalone product, a Team edition comes "later as a separate product, not a toggle", and the
work/personal fence in the apps is being removed ([`ROADMAP.md`](ROADMAP.md)).
**Trade-off.** The history is visible in the repository: the first design put work inside the personal
Brain and a later decision splits them, so some SPEC sections and ADR 0002 describe a model that is being
walked back.
**Author's note.** Separate is cleaner. Brain stays for daily life and small hobby projects. Team is a dedicated product for teams with security and corporate requirements: internal messaging, video calls, tools for startups and companies, and fuller, more structured user management, access and roles. No ADR records this; the roadmap states the decision without one.
**See** [`guide/spaces-and-projects.md`](guide/spaces-and-projects.md), [`design/spaces-and-work.md`](design/spaces-and-work.md).

---

## Privacy

### Q36. How is privacy enforced, in the product and in the repository?

**In the product.** Isolation is the default: a new user sees only themselves, and visibility grows
only through explicit grants (`member` of a shared scope, `reader` of another account), one row each,
not transitive. Agents act with the caller's own credentials, never a service account; connector
credentials are encrypted at rest
([`privacy-and-security.md`](privacy-and-security.md), [`../packages/brain_core/scopes/README.md`](../packages/brain_core/scopes/README.md),
[SPEC 31](brain-assist/spec/0031-multi-user-scope-rules.md)). Telemetry is answered in Q38.
**In the repository.** A project grown on a real home server needs a guard against a coding agent
reaching for real data as an "example". `privacy-guard` runs in git hooks, in the coding agents' own
hooks, in the ERI Code runner and in CI; CI uses gitleaks (mandatory there) plus generic rules, while
the personal blocklist, stored as salted hashes, stays on the owner's machine
([`dev/privacy-guard.md`](dev/privacy-guard.md), [`how-this-is-built.md`](how-this-is-built.md)).
**Trade-off.** The CI run has no personal blocklist, so it is the weaker of the layers; a repository
with its own `core.hooksPath` is not covered by the global hooks.
**See** [`../AGENTS.md`](../AGENTS.md).

### Q37. Why are per-person scopes not transitive and not shared by default?

**Why.** The default is isolation; sharing is a single explicit grant per row, so a household or team
scope cannot grow by accident ([`privacy-and-security.md`](privacy-and-security.md)). Data visibility is
a different question from identity: identity says who the caller is, scopes say what they may see
([`dev/architecture.md`](dev/architecture.md)).
**Trade-off.** More explicit setup; the LAN dashboard port is narrowed to the primary person's own
scopes (SPEC 321).
**Not recorded:** the history of why the earlier implicit single-user rule was replaced, beyond the
resolver README saying it replaces rules "scattered" across files.
**See** [`../packages/brain_core/scopes/README.md`](../packages/brain_core/scopes/README.md).

### Q38. Is there telemetry?

**Answer.** The privacy page states that "there is no analytics, crash reporter or telemetry from ERI to its
author" ([`privacy-and-security.md`](privacy-and-security.md)).
**What that does not mean.** ERI does call other services when you use some features, and the same page
lists them: map and place lookups (Nominatim, Overpass, Photon), route planning, a GIF provider, web search
through SearXNG and the sites it reads, push services (Apple Push, ntfy or UnifiedPush), GitHub and Hugging
Face for updates and downloads, any cloud model you add, and third-party MCP servers you connect. Each row
says what leaves, whether it is on by default and how to turn it off; several can be self-hosted or left
unset.
**Trade-off.** "No telemetry" is a statement you can check in the code but not a sandbox: several of those
outbound calls are on by default, so an operator who wants zero egress has to switch them off.
**See** [`privacy-and-security.md`](privacy-and-security.md), [`legal/PRIVACY.md`](legal/PRIVACY.md).

---

## Project

### Q39. Why is the repository in English, and what is still Italian?

**Why.** The rule is recorded in the contributor guide: "Docs, specs and commit messages are English only;
the interface is translated" ([`../CONTRIBUTING.md`](../CONTRIBUTING.md)). A guard enforces it:
`scripts/docs-language-check.py` fails a Markdown file that is mostly Italian, a catalogue value in the wrong
language and operator-facing config comments, with a baseline that may only shrink
([`../scripts/docs-language-check.py`](../scripts/docs-language-check.py)). Text the model reads (prompts,
tool descriptions) is English; replies and interface default to Italian and are translated through
catalogues ([SPEC 182](brain-assist/spec/0182-settings-are-edited-on-the-web-first-the-apps-in-parity.md), [`i18n.md`](i18n.md)).
**Trade-off.** The history is visible: SPEC sections 0000 to 0016 are kept in Italian with a banner, some
code comments and the assistant's own manuals are Italian, and the product's default language follows
its first user. A non-Italian reader of the oldest decisions has to translate them.
**Not recorded:** why English became the repository language on 2026-11-30 beyond the rule itself.
**See** [`translating.md`](translating.md), [`../CONTRIBUTING.md`](../CONTRIBUTING.md).

### Q40. What is the licence, and how do contributions work?

**Fact sheet.** ERI is licensed **MPL-2.0** since 2026-12-13 (AGPL-3.0-only from 2026-11-16, MIT before; the earlier MIT text
is kept for earlier recipients, `LICENSES/MIT-pre-agpl.txt`). Nothing is signed: a contribution is offered
under MPL-2.0 (inbound = outbound), with no DCO and no CLA. Two images (`wa-bridge`,
`vdirsyncer`) are GPL-3.0 as a whole. The licensing notes are not legal advice and no lawyer has reviewed
them.
**Read** [`../LICENSE`](../LICENSE), [`legal/licensing-notes.md`](legal/licensing-notes.md),
[`LICENSING.md`](LICENSING.md), [`../CONTRIBUTING.md`](../CONTRIBUTING.md),
[ADR 0011](adr/0011-mpl-2-no-dco-no-cla.md).

### Q41. How is the code kept trustworthy when AI agents write much of it?

**Why this matters.** The project says plainly that it is built by one person with AI agents.
Contract first (a SPEC section updated in the same pull request), then automated gates the owner does
not have to remember: tests, lint, privacy guard, gitleaks, commit hygiene check (no AI session links, no vendor
co-author trailers), licence and pin checks, a runner guard, migration gates and an install smoke test.
AI help is declared only as `Assisted-by: AI`
([`how-this-is-built.md`](how-this-is-built.md), [`dev/ci-policy.md`](dev/ci-policy.md)).
**Trade-off.** "It is not a promise of correctness": the install path has had far fewer outside users
than the code behind it. Tests written by the same agent that wrote the code can share its blind spots,
which is why behaviour is also measured with a replayable evaluation ([`dev/eval.md`](dev/eval.md)); the
repository does not claim that closes the gap. The single maintainer is also the single reviewer.
**See** [`dev/testing-and-ci.md`](dev/testing-and-ci.md).

### Q42. Why self-hosted CI runners, and why were they to be dropped when the repository goes public?

**Why.** The heavy CI queues on a single machine ([`dev/ci-policy.md`](dev/ci-policy.md)); each `runs-on`
reads the `CI_RUNNER` variable and falls back to a GitHub-hosted runner. For a public repository the
runbook says the self-hosted runners "must go: on a public repository they are an invitation to run
strangers' code on the home server"; deleting `CI_RUNNER` and `CI_RUNNER_TESTS` moves every job to `ubuntu-24.04`, and
standard hosted minutes are free on a public repository
([`dev/going-public.md`](dev/going-public.md), "What changes with a public repository"). Until then
`runner-guard-check.py` forbids `pull_request_target` and a literal `self-hosted` label, and makes fork PRs
fall back to a hosted runner.
**Status.** The repository is public (MPL-2.0); the runbook describes how the switch is made.
**Not recorded:** the owner's motive for making the repository public; the docs only describe how.
**See** [`dev/going-public.md`](dev/going-public.md), [`dev/go-public-checklist.md`](dev/go-public-checklist.md).

---

## Limits and running it small

### Q43. What is not supported, and what are the known limits?

**Stable:** memories, documents and search, journal, tasks, chat and the assistant, the dashboard and
the Android apps. **Experimental** (APIs and stored data can change without a migration path): the
Finance, Health and Chef agents, ERI Code, the phone's offline mode
([`guide/features.md`](guide/features.md)). Others recorded in the repository:
- brain-assist runs one worker (sessions in memory); WhatsApp conversation context resets on a deploy.
- iOS apps are in internal TestFlight testing, not on the App Store; the desktop apps are a pre-release
  ([`ROADMAP.md`](ROADMAP.md)).
- `GET /v1/app/offline-pack` is built (server side, [SPEC 898](brain-assist/spec/0898-offline-pack.md)); no app downloads it yet; "Standard providers" without Nextcloud is
  partly design only ([SPEC 784](brain-assist/spec/0784-standard-providers-without-nextcloud.md)).
- The reranker image is amd64 only; Docker cannot use an Apple GPU, so on a Mac the model runs outside
  Docker ([`install/macos.md`](install/macos.md)).
- Some comments and old SPEC sections are in Italian (Q39).
- One maintainer, "no support SLA" ([`../README.md`](../README.md), [`../SECURITY.md`](../SECURITY.md)).
**See** [`ROADMAP.md`](ROADMAP.md), [`guide/help-wanted.md`](guide/help-wanted.md).

### Q44. How do I run it with fewer services?

**Answer.** The default install is the essential profile: `postgres`, `eri-brain-api`, `eri-rag-api`, `eri-mcp`,
`brain-assist`, `eri-brain-dashboard`, `eri-brain-ingest`: 7 containers in the split topology that existing installs keep, 4 with the core topology (the default for a new install) (`postgres`, `eri-core`, `brain-assist`, `eri-brain-ingest`); `full` is 11 split or 8 core. Without the assistant, `./install.sh --profile memory` runs
two containers on a new install (PostgreSQL and `eri-core`, the API, search, dashboard and MCP as roles of one image; three with the ingest container, `--with-documents`; five or six with `--topology split`): the memory layer and the MCP endpoint for the AI
tools you already use ([`install/memory-profile.md`](install/memory-profile.md)). It needs only Docker and an OpenAI-compatible endpoint;
no GPU and no local model. Six variables are mandatory, and compose refuses to start without them
(`POSTGRES_PASSWORD`, `BRAIN_ADMIN_TOKEN`, `BRAIN_REST_TOKEN`, `LLM_BASE_URL`, `LLM_MODEL`, `EMBED_MODEL`).
Start from [`../.env.essential`](../.env.essential) and `./install.sh`. Add pieces with profiles
(`--with-search`, `--with-calendar`, `--with-rerank`, `--with-models`) or take `--profile full`
([`install/quickstart.md`](install/quickstart.md)).
**Trade-off.** The core has no web search, calendar or tasks store; the reranker is off, so the final
order of results is worse. There is no database-free mode (Q14); the memory profile is two containers (PostgreSQL and `eri-core`).
Two core services can be left out on purpose: `brain-assist` (the memory profile, `ERI_MODULES=memory`) and
`eri-brain-ingest` (no connectors and no folder of notes, so no new documents; the memory profile starts without it
until `--with-documents`). `eri-mcp` and the dashboard are wired to `eri-brain-api` with health dependencies and are not
optional in the per-service topology. The API, RAG, dashboard and MCP also run as roles of one image (`eri-core`, `ERI_ROLES`; measured, with its costs, in
[`operate/modular-core.md`](operate/modular-core.md#the-core-image-eri_roles)); merging `eri-rag-api` into the API *process* is not done.
**See** [`self-hosting.md`](self-hosting.md), [`install/models.md`](install/models.md).

### Q45. Where do I look next?

[`ARCHITECTURE.md`](ARCHITECTURE.md) for the map and the hot files,
[`dev/getting-started.md`](dev/getting-started.md) to build and test,
[`brain-assist/SPEC.md`](brain-assist/SPEC.md) for the contract, and
[`adr/`](adr/) for the decisions that are expensive to reverse.

---

## Add-ons, auth, channels

### Q46. What is an add-on, and how does Finance work as one?

**Answer.** An add-on is a service that brings a capability (and optionally dashboard pages) and describes itself at
`GET /.well-known/eri-addon.json` (SPEC §950.4). It is registered with `ERI_ADDONS`, `ERI_ADDON_<ID>_URL` and
`ERI_ADDON_<ID>_TOKEN`, or `./install.sh --add`; `eri-brain-api` (`GET /v1/capabilities`) and brain-assist read the
manifest and the dashboard shows or hides tabs from it. Finance, Health and Chef are the packaged ones
(`finance-agent`, `health-agent`, `chef-agent`, experimental). They are OpenAPI tool servers: brain-assist calls them
with a signed identity (`X-Brain-Identity`) and, for trusted servers, the person's own connector credentials. What is
external is what they wrap: Wealthfolio, Open Wearables, Mealie, and in Finance's native mode the bank-data providers
(Enable Banking, Powens). brain-assist also has a built-in finance module that forwards the screens' reads to
`finance-agent`; the core keeps a legacy feed behind `ERI_LEGACY_FEEDS`. Tool registration is still `register.py`.
**See** [Architecture, section 6](ARCHITECTURE.md#6-modules-and-add-ons), [modular-core.md](operate/modular-core.md),
[`dev/tool-servers.md`](dev/tool-servers.md).

### Q47. Which keys and tokens exist, and who holds them?

**Answer.** Per-person `sbmcp_` tokens (shown once, hash stored) for MCP clients and for devices (pairing QR with a
one-time code, or sign-in with an identity provider; up to 365 days); OIDC for the dashboard and for the MCP OAuth
front; an admin token; a service token between containers; an internal token for calls into brain-assist; proxy
secrets for the dashboard; per-add-on tokens; and the connector key file. Instance settings resolve as environment,
then saved value, then default, and the dashboard shows an environment-pinned value as locked.
**See** the table in [Architecture, section 4](ARCHITECTURE.md#4-keys-tokens-and-sign-in-in-one-place).

### Q48. How do the apps relate to each other, and what is "ERI Work"?

**Answer.** ERI Brain is the hub app: it holds the server profile and can share it with the other apps ("Use the ERI
Brain profile", confirmed each time, same signing key only). Every app also pairs and runs on its own. "ERI Work" is not
a product: it is the projects view of the assistant (module `work`). The Team edition (Q35) is a separate product.
**See** [`guide/modules/android-apps.md`](guide/modules/android-apps.md), [README, apps](../README.md#apps-and-clients).

### Q49. Which image tags and install channels exist?

**Answer.** Images are `ghcr.io/enricof64/eri/<service>`; the tags are `sha-<commit>` (immutable), `pr-<n>`, `dev` (the
newest `main`, for developers), `X.Y.Z`, `X.Y`, `X` and `latest` (the newest **stable** release: only a plain `vX.Y.Z`
tag moves it) and `multiarch` (arm64) ([`install/images.md`](install/images.md), `images.yml`). The installer has two
channels ([`install/quickstart.md`](install/quickstart.md#install-without-git)): **stable** (`get.sh`, release
`install-vX.Y.Z`, the repository's latest release, images pinned to one tested set) and **dev** (`get.sh --channel dev`,
the rolling pre-release `install-dev` that follows the newest `main`). The Android apps have stable and dev channels
(pre-releases) per app ([`guide/obtainium.md`](guide/obtainium.md)). Until the first stable `v*` tag exists, `latest`
stays frozen. The repository is public and licensed MPL-2.0 (Q40).
