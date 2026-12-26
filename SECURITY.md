# Security Policy

## Supported versions

Releases are tagged `vMAJOR.MINOR.PATCH` (see the GitHub Releases page). Only
the latest release and `main` are supported: security fixes land on `main`
first and ship in the next release. Older tags do not get backports.

## Reporting a vulnerability

**Do not open a public issue for a security problem.**

Report it privately with GitHub's "Report a vulnerability" form (Security tab,
then Advisories):
https://github.com/enricof64/eri/security/advisories/new

Please include:

- the affected service or path (for example `eri-brain-api`, `brain-assist`, a
  connector or a tool server) and the commit you tested;
- the steps to reproduce, or a test that fails;
- what an attacker gains: whose data, which credential, which write;
- whether the issue needs a non-default setting such as
  `BRAIN_TRUST_IDENTITY_HEADER=1`.

Do not include real personal data, live tokens or real hostnames in the report.
Use fictional data (`alice`, `bob`, `*.example`).

## What to expect

The project is maintained by one person. Reports are handled on a best-effort
basis; no response or fix time is promised. You will get a reply through the
advisory thread, and you are welcome to ask for a status update there.

## Scope

Reports are most useful when they touch:

- **Identity.** A request acting for a user other than the caller. Identity
  must come from authentication, never from a parameter or prompt. The OIDC
  header is read only when `BRAIN_TRUST_IDENTITY_HEADER=1`; it defaults to `0`.
- **Scopes and isolation.** One person reading or writing another person's
  data without an explicit share.
- **Connector credentials.** Credentials are encrypted at rest and reach a tool
  server only through the signed broker (`X-Brain-Connectors`).
- **Outbound requests (SSRF).** Fetching a URL that came from a user, a
  connector or a document, without the guards in `netguard.py`.
- **Write approvals.** A write that runs without its approval or confirmation.
- **Secrets.** Tokens or secrets in code, logs or URLs.
- **REST authentication.** A route of `eri-brain-api` or `eri-rag-api` answering without a valid token. The
  middleware defaults to `enforce`; only `/health` and a few documented paths are public
  ([how it is enforced](docs/dev/security.md#how-rest-auth-is-enforced)).
- **Host operations (ERI Code on the server).** See the threat model below.

### Tracker sync (public repos)

When a work project syncs with a tracker (`TICKETS_SYNC_ENABLED=1`), every issue and comment of that repository
flows into the ticket database. On a public repository **anyone** can write there, so that text is data from a
stranger, never an instruction:

- **It is data.** Ticket text from the tracker carries `trust=external`. ERI and the agents wrap it as quoted
  data, and nothing in it is ever executed, followed or run on its own authority.
- **Quarantine by default.** Text from anyone who is not an OWNER, MEMBER or COLLABORATOR of the repository (and
  not mapped to a member in the space's sync identities) is stored with a quarantine flag and **hidden from every
  agent-facing route**: the chat tools, the coding MCP, ERI work, the agents' board and the notifications. An
  agent that asks for it by id gets a stub saying it is quarantined. The owner reviews them in the dashboard
  (Tickets, Quarantined) and approves or dismisses each one. Only a person signed in to the dashboard can: an
  agent, an app or MCP token, a space-bound token or an administrator token cannot approve, and the approval
  routes do not exist on brain-assist's internal door; approving clears the flag (the text stays external
  data), dismissing hides it for good, nothing is deleted. The digest only shows a count. If an approved issue's
  author later edits it, it goes back to quarantine.
- **Never auto-run.** A quarantined ticket cannot be started by ERI work or claimed by an agent, and approving
  one does not start anything.
- **Nothing goes back to a stranger.** For a ticket that came from someone else, the sync never edits the issue
  or its comments on the forge, and a comment written locally waits for a person to publish it. Set the
  tracker's `direction` to `inbound_only` on a public repository: it stops all outbound writes.
- **The switch.** `TICKETS_SYNC_EXTERNAL` (`quarantine` by default, `accept`, `drop`); see
  [the configuration reference](docs/operate/configuration.md).

#### Issue triage (public replies by the assistant)

On a public tracker the assistant can analyse a stranger's issue, try to reproduce it in a sandbox and answer the reporter
(`TICKETS_TRIAGE`, [ADR 0016](docs/adr/0016-issue-triage-automatic-public-replies.md)). The reply path is built so that a
manipulated model cannot publish private material:

- **The model never writes the public text.** Its output is a structured result (a verdict from a closed list, question ids from
  a closed list, one summary sentence). The comment is rendered in code from a fixed template (English, Italian or French) and
  signed as an AI assistant of the maintainer. The summary is the only free text: at most 300 characters, one line of plain
  words, and the filter **fails closed**. No link or image, HTML, `@mention`, issue reference or code; no URL except
  `github.com/<owner>/<repo>/...` of the tracked repository and the hosts in `TICKETS_TRIAGE_DOCS_HOSTS`; nothing that looks
  like a key, token, e-mail address, IP address or absolute path; no run of six words copied from a file the sandbox read
  (unless the reporter wrote it). When anything is off there is no public reply, only an internal note.
- **Checked again at send time.** The outbox row carries a template id and parameters, not text. Before it is sent the engine
  rebuilds the body, compares it with the stored comment, runs the filter again, re-reads the mode and refuses an issue that
  is closed or locked. Any difference fails the row for good.
- **Internal and public are different comments.** The analysis is written by a dedicated route and never enters the sync outbox
  (the outbox refuses events marked `triage:`). It cannot be published from the held list by mistake.
- **A narrow token.** The reply is posted with a GitHub App installation token minted for the single repository with
  `issues: write` only; it is not the sync token, and a connection that is not the App cannot send triage replies at all.
  The sandbox gets no token.
- **The quarantine stays closed.** Triage works from the issue payload the sync just read from the forge, never from the ticket
  routes, so no agent gains access to quarantined text.
- **A cheap gate first.** An issue or comment that looks aimed at the assistant (the same heuristics as the abuse mailbox, plus
  a forged data delimiter) gets no sandbox run and no public reply: an internal note and a count for the owner.
- **Reproduction is off, and needs its own isolated profile.** `TICKETS_TRIAGE_REPRO` defaults to `off`, and a `reproduced`
  verdict is impossible unless the installed runner declares the dedicated `isolated` profile. The ordinary ERI Code sandbox
  must never execute a stranger's issue text. That profile does not exist yet; it must have: its own internal network per
  run (or inter-container traffic off) with the host's input rules in place; no gateway tunnels (packages only through
  read-only reverse routes with fixed upstreams, or an offline cache with no network for the run step); no MCP token at
  all and no gateway token; one local model with a hard per-run call and token budget enforced at the egress; the repository
  mounted read-only from a fresh clone at a pinned commit made by the runner, writes only in a throwaway tmpfs; no host-side
  git or file reads of that tree afterwards (results only over the RPC pipe or a size-capped artefact directory read without
  following links; the tree is deleted, never committed or pushed); an ephemeral `--rm` container with a new agent directory
  per run, no session resume and no shared toolchain cache; caps (about 2 CPUs, 2-4 GB, 256 processes, 15-30 minutes, output
  size, one run at a time); no host tools, no forge push, no board or secrets tools, mode fixed by the runner; the output
  treated as untrusted and wrapped, with only the sanitised template fields ever posted; one kill switch, one audit record
  per run, an alert on any denied connection; the image pinned by digest. Only the repository's own test and build commands
  are allowed (`pytest`, `cargo test`, `npm test`, `make` targets that exist, plain invocations without shell syntax). With
  reproduction off, triage only classifies: the injection check and `precheck` replies that say nothing was run.
- **Model output is data.** The internal note and the reply copy are stored with `trust=external`, so they stay wrapped for
  every reader even after the owner approves the ticket.
- **Only the named triggers.** A new external ticket, an edit of its title or body, a new external comment. Not a label or an
  assignee change, not a bot-authored issue.
- **Limits that survive a restart.** At most 3 replies per issue (never two for the same verdict), a cooldown, 20 per hour and 100
  per day overall, counted from the ticket events in the transaction that queues the reply. No reply to bots or to ourselves,
  none on a locked or closed issue, none once a maintainer has answered in the thread, none for an unchanged thread, and the
  first import of a tracker never triages.
- **A fix is a plan.** After a reproduction the assistant may prepare a read-only plan attached to the internal ticket. Opening a pull
  request or pushing stays behind the owner's phone approval.
- **Switch.** `TICKETS_TRIAGE=off|draft|auto`, default `draft` (replies wait in the held outbox); a tracker's `meta.triage`
  overrides it. Not replying to users the owner has blocked needs an API scope the App does not hold: block them on
  the repository (the forge then hides their issues) or lock the issue.

### Threat model: host operations (`code-runner/code_runner/hostops.py`)

- **What it is.** The `host_ls`, `host_read`, `host_write` and `host_exec` tools of ERI Code. They let a code
  session list and read files on the server and, after approval, write files and run a command **as root** in
  the host's namespaces (through `code-hostd`, a small privileged broker with `pid: host`, no network, reached
  over a unix socket). Full root through an approved write or command is intentional: it is the feature, for
  the person who runs the server.
- **Off by default.** `code-hostd` lives in the `code-host` Compose profile of `docker-compose.code.yml`,
  which is not started unless you enable that profile (and ERI Code itself is an optional overlay). Without
  the broker socket the runner has no host access. When it is on, `CODE_HOST_OWNERS` names who may use it
  (empty: any person with ERI Code access), `CODE_HOST_PROJECTS` limits which projects get the tools from
  the start (default `server`; any other session needs the owner to turn them on, and a work space only for
  the server's owner), and `CODE_HOST_ON_REQUEST=0` / `CODE_HOST_DEFAULT_ON=0` turn the on-request and
  default-on paths off.
- **Approval.** `host_write` and `host_exec` each need a phone approval (single use, biometric tap, the card
  shows the whole command or the diff). Reads are instant but refuse a denylist of secrets, `/proc`, `/sys`
  and `/dev` without approval; paths are resolved inside the host root without following swapped symlinks.
  A "yes" typed in chat never approves.
- **Who it protects against.** A prompt-injected model (text in an issue, README, mail or web page steering
  a session), a session on an ordinary repository, and a person who is not the server's owner. It does
  **not** protect against the owner (who can approve anything), against someone holding the owner's unlocked
  phone, or against a compromised `code-hostd` host. Treat enabling it as giving root to whoever can approve.

The full rules are in [`docs/dev/security.md`](docs/dev/security.md). Deployment
notes (reverse proxy, OIDC, backups) are in [`docs/deploy/`](docs/deploy/).
