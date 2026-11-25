# The `eri` CLI: its sessions in ERI Chat/Code, remote control, and a real ERI Brain CLI

Status: design (2026-11-16). Builds on ADR 0006, SPEC §93 (the CLI), §94 (sign-in), §25-§28 (ERI Code),
§193 (advisor), §197/§200 (model tags, shared keys and budgets). Phase 1 of feature A (a read-only mirror, with a deliberately
simpler upload than §3.3 first sketched) ships in the follow-up PR with its own SPEC section; feature B and the rest of the
integration plan are not built.

## Sintesi in italiano

Tre richieste, tre risposte.

1. **Le chat della CLI dentro ERI Chat.** Oggi la CLI è solo locale (`~/.eri/agent`), il server vede soltanto le
   chiamate al modello. Proposta: la CLI, se è collegata a un server e il server lo abilita, **specchia in sola
   lettura** le sessioni (messaggi, strumenti, risultati, modello, cartella, nome macchina) con una coda locale
   idempotente, dopo una **redazione dei segreti fatta sul client** (valori d'ambiente, token, chiavi, `.env`,
   file ignorati da git). Il server le conserva in un archivio proprio (`origin=cli`), per persona, con
   retention e cancellazione. Fase 1: sola lettura, visibili nella dashboard web; le app mobili ricevono l'API e
   un filtro opt-in (`?include=cli`), così non si rompe niente.
2. **Controllo remoto (come il Remote Control di Claude Code).** La CLI si registra come *macchina* con un
   WebSocket **in uscita** verso brain-assist; opt-in esplicito sulla macchina (`eri remote enable`), indicatore
   sempre visibile, token legato alla macchina e revocabile, interruttore di spegnimento su macchina e app.
   Ogni turno nato da remoto gira **sempre in modalità Ask** (mai Auto/Bypass), le approvazioni passano dalle
   carte di approvazione del telefono. Nella v1 **non** c'è «la chat ERI esegue comandi su una macchina»:
   confused deputy + prompt injection. Non implementato in questo lavoro.
3. **QuERI.** Giudizio: è una Pi ridipinta con una buona policy di approvazione, ma **non ha l'advisor** (né la
   consulta nei suoi modelli), non ha la memoria del Second Brain, i ticket, le skill, il budget dei modelli a
   pagamento. Il relay `/v1/code/llm/v1` oggi **non registra la spesa dei modelli a pagamento** (controlla solo
   il budget): è una lacuna da chiudere prima di spingere i modelli API nella CLI. Piano per priorità in §5.

Decisioni per il proprietario in §7.

---

## 1. Current state (read from the code, 2026-11-16)

What the CLI is: Pi 1.3.0 (MIT, pinned, never forked) called through its own `main()` with the extension
`eri-pi/core` loaded in-process (`createEriExtension`): the `eri` provider, QuERI header/sweep/activity line
(TUI only), the runner's approval policy and four permission modes, `/whoami`, `/doctor`, `/access`, themes, a
working prompt shared with the runner. It runs locally with Pi's own session files in `~/.eri/agent`. It talks
to the server only for sign-in (`/v1/app/pair`, `/v1/auth/*`), `GET /v1/me`, `GET /v1/code/llm/v1/models` and
the model relay `POST /v1/code/llm/v1/chat/completions` (`brain-assist/assist/code/local_llm.py`).

### 1.1 Facts that shape the plan

- **The server already sees every prompt and answer** of an `eri`-provider turn, in transit: the relay passes
  them to code-egress. What mirroring adds is storage at rest and visibility in other clients, not a new
  party. This is why end-to-end encryption would buy nothing here (see §3.7 and §4.7).
- **The relay lists only `executor` models** (`_models()`: `"executor" in m.code_roles`; roles are
  `executor|planner`, `model_registry.CODE_ROLES`). There is no advisor role, so even a CLI that loaded
  `pi-advisor` could not call an advisor model: it would get 404 `code.model`.
- **The relay checks the budget of a paid model but records nothing**: `local_llm.py` calls
  `paid_models.ensure_budget` and never `record_paid`, and the provider declares `cost: 0`. A paid (API)
  model used from the CLI is therefore not counted against the §200 monthly budget. This is a finding in its
  own right; it must be closed (usage tap on the streamed response, S/M) before API models are advertised in
  the CLI.
- **Pi 1.3 has native MCP** (`mcp_servers_change` event; the policy already names `eri-brain`, `eri-coding`,
  `agentmemory`, `context7`, `codegraph`), but the CLI configures no server and the runner passes `--no-mcp`.
  Whether the brain MCP (:8767) and the coding MCP (:8768) accept a CLI device token (`eri-cli-<person>-*`)
  has **not been verified** and must be checked before «point Pi at the MCP» is promised.
- **ERI Code session store**: `code_sessions` (sqlite, `assist/code/service.py`) assumes a runner behind
  every row: `events`, `message`, `resume`, `abort`, `diff`, `finish`… proxy to code-runner, and a watcher
  scans the active statuses. CLI sessions must not be put in that table naively (see §3.4).

### 1.2 GAP TABLE

Legend: CLI = today's `eri`; Code = ERI Code (app/web, runner); Brain = ERI Brain/Chat (brain-assist).
«Without forking Pi» = how it would be provided. Effort S ≤ 1 day, M 2-4 days, L > 4 days.

| Capability | CLI | Code | Brain | How to provide in the CLI without forking Pi | Eff. |
|---|---|---|---|---|---|
| **Advisor** (second opinion, `advisor` tool, §193; auto-advisor design) | **No** (the policy allows the tool name; nothing loads it) | Yes: vendored `pi-advisor`, per session, budget | «Secondo parere» | Load the vendored `pi-advisor` as a second extension from the bundle; add an `advisor` role to the registry and let the relay list/route it; record its usage as paid spend (needs the usage tap); `/advisor` command to pick the model | M |
| Advisor budget / second opinion cost | No (no cost shown, `cost: 0`) | Counted (`usage_by_model`, `record_paid`) | Counted | Usage tap in the relay (`record_paid` per person), `GET /v1/code/llm/v1/usage` for a status-line figure | M |
| Approval matrix | **Yes** (same rules, golden vectors) | Yes | n/a | exists | - |
| Phone approval of a CLI action | No (local prompt only; a CLI token never approves) | Yes (approval cards, push, `can_approve`) | Yes | Only with feature B (§4): a CLI approval request published to the app | L |
| Permission modes | Yes (Ask/Auto/Plan/Bypass) | Yes + full-auto/semi-auto code modes | n/a | exists; code modes are runner state | - |
| Model picker | Pi's `/model` over the server's list; no tags, no paid flag shown | §194 picker, §197 coloured tags, API models with §200 budgets | Yes | `provider.ts` reads `paid`/`vision` already returned by the list; show tags and a «paid» badge in `/model` labels; budget left in the status line | S |
| API (paid) models | Listed if the person has them; **spend not recorded** | Recorded | Recorded | usage tap (above) | M |
| Skills (ERI skills, §42) | No (Pi's own skills dirs only) | Yes (`eri-skills`, always-on text) | Yes | `GET` the person's skills from brain-assist at start, write them to a managed dir Pi reads as skills (Pi has `resources_discover` for skill paths) | M |
| Memory: Second Brain recall/search/remember | **No** | Yes (§25.14 context block before the first prompt, summary after) | Native | (1) Pi MCP with the brain MCP, if the device token is accepted; (2) otherwise the brain-assist tools exposed as an MCP the CLI token may call; (3) the runner's context block reproduced as an `eri ask`-style call at session start | M |
| Coding sessions recall/search | No | Yes | Yes (`eri-coding` MCP) | same as memory; plus Feature A (CLI sessions become searchable) | M |
| Tasks / notes / agenda tools | No | via MCP in chat; not in Code | Yes | `eri task`/`eri note`/`eri agenda` subcommands over brain-assist; as agent tools only after the MCP question is settled | M |
| Tickets / work context (§54-§55) | No | Yes (`space_id`, `ticket_id`, `work_context`) | Yes | `eri-coding` MCP tools `work_context`, `get_ticket`, `claim_ticket`; the policy already classifies MCP verbs | M |
| Spaces (personal/work) | One token = one person; the token's space rules apply server side | Yes | Yes | `eri login --space` / profile switching (§5) | M |
| Agents (consult specialist agents, §agent-evolution) | No | n/a | Yes | A tool that calls brain-assist's `consult` with the CLI token; only reads | M |
| MCP tool sources per person/space | None configured | None (`--no-mcp`); host/graph tools instead | Per person/space catalog | Server hands out the person's MCP catalog at login; written to Pi's MCP config (0600); policy already knows the names | M |
| Codegraph | No | Yes (`graph_*` tools over the runner) | via `eri-coding` | `graph_*` need the runner; for the CLI the local `codegraph` MCP (stdio) is the realistic route | M |
| Project folders / catalog | cwd only | Yes (project catalog, clone, forks) | n/a | Not wanted: the terminal's cwd is the project; send `project` (repo slug, branch) with Feature A events | S |
| Sampling profiles (§199) | No | n/a (server side) | Yes | Server-side: the relay already fronts LiteLLM; a profile id header from `eri.json` | S |
| Undo log / idempotency of tool actions | Pi's own session tree (`/tree`, fork) | Runner journal, `git` branch per session | n/a | Pi's tree is enough locally; Feature A's entry ids give idempotent uploads | - |
| Theme / branding | Yes | n/a | n/a | exists | - |
| Slash commands | `/access /whoami /doctor` + Pi's | Chips/buttons | n/a | add `/advisor /ask /sync /brain`; each a thin command over the server | S each |
| Update channel | Yes (`eri update`, server-signed sha256) | Image rebuild | n/a | exists | - |
| Offline behaviour | Fine locally; only the `eri` provider needs the server | n/a | partial | Feature A's queue must also survive offline | - |
| `AGENTS.md` | Pi reads it | Runner injects project notes | n/a | exists (Pi); the prompt note is shared (`working.ts`) | - |
| Activity line | Yes (shared reducer) | Yes | n/a | exists | - |
| Cost display | **No** | Yes (session cost) | Yes (§197) | `GET …/usage` + status-line segment | S/M |
| Sessions visible elsewhere | **No** | Yes | n/a | Feature A | M/L |
| Remote driving | **No** | Yes (server side) | n/a | Feature B | L |

Top gaps, in order: **(1)** spend not recorded for paid models in the relay (a correctness hole);
**(2)** no advisor; **(3)** no Second Brain (memory, sessions, tickets, tasks); **(4)** no visibility of its
sessions elsewhere; **(5)** no cost/budget display; **(6)** no remote driving.

---

## 2. Principles

1. **Pi stays unforked.** Anything Pi cannot do is an upstream PR first, then at most a pinned patch (ADR 0006).
   Everything in this design uses extension hooks, subcommands of the `eri` wrapper, MCP, and server routes.
2. **Outbound only.** The machine never listens. Every connection to the server is outbound HTTPS/WebSocket.
3. **The server decides who someone is**, from the token. A client field is never an identity, an owner, a
   space or a machine id that grants anything.
4. **Secrets never leave the machine in a transcript.** Redaction happens on the client before anything is
   queued or sent. The server also redacts defensively, but the guarantee is the client's.
5. **Opt-out is easy, opt-in is explicit where it grants control.** Mirroring read-only is automatic when
   enabled by the server and signed in; remote control is never automatic.
6. **Same layer for all clients**: parts that serve the runner and the CLI live in `eri-pi/core`; the CLI-only
   parts (sync, remote) are installed only by the CLI, never by the default export, so `pi -e` in the runner
   cannot mirror or listen.

## 3. Feature A: CLI sessions appear in ERI Chat/Code

### 3.1 What is mirrored, and when

Only sessions of the `eri` provider (the content already went through the person's own server). A session
with a Pi provider of the person's own (their Anthropic key, say) is **never** mirrored: that content never
reached the server, and mirroring would newly expose it. Not mirrored by default either: headless/print mode
and `ERI_TOKEN` from the environment (CI transcripts are the worst case); opt in with `eri sync enable --ci`.

Sync is **on by default when the server enables it** (`CODE_CLI_SYNC=1` on the server, announced by
`GET /v1/code/cli/sync/config`) and the person is logged in. The first run prints a notice and the per-project
opt-out. It does **not** backfill sessions that existed before the notice was shown.

Opt-out, from the most specific: a `.eri/no-sync` file (or the line `sync: off` in `.eri/config`) in a project
folder, excluding it and its subfolders; `eri sync pause [--here]`; `eri sync disable`; an `exclude` list of
globs in `~/.eri/agent/eri.json` (folders whose sessions are never mirrored). `eri sync purge` deletes
**server-side** every mirrored session of this machine and the local queue.

### 3.2 Event schema

Sessions are built from Pi's own session entries, not from live events: after each turn the CLI reads
`ctx.sessionManager.getEntries()` past a per-session cursor (the entry id), at `turn_end`/`agent_end`,
`session_shutdown`, and at start (catch-up after offline or a crash). Entry ids give idempotency; parent ids
give branches (`/tree`, forks); and there is no second plaintext queue of live events to leak.

```
session: {
  id            // Pi's session id (uuid); the server key is (person, machine, id)
  machine       // machine id (random uuid kept in eri.json) + display name (hostname, editable)
  cwd           // tildified, redacted
  project       // {repo: "<owner/name>" | basename, branch} when a .git is found
  model         // last model id
  title, started, ended|null
  eri_version, pi_version
}
event: {
  id            // Pi's entry id; unique per session = idempotency key
  parent        // parent entry id (branches)
  seq           // client counter, monotonic per session
  ts
  kind          // message | tool_call | tool_result | model | compaction | label | session
  role          // user | assistant | tool
  text | args | result   // already redacted, size-capped (truncated flag set)
  tool, ok      // for tool_call/tool_result
  approval      // {decision: allow|deny|ask-allowed|ask-denied, rule}  from the local policy
  usage         // {input, output, model}  (assistant messages)
  redactions    // count only, never the matched value
}
```

Entries of other kinds (Pi custom entries, thinking blocks) are dropped by default; thinking text is not
mirrored (size and secrets).

### 3.3 Upload channel

Outbound HTTPS only: `POST {server}/v1/code/cli/ingest/{session}` with a batch of up to 100 events,
`Authorization: Bearer <device token>`. The server answers `{accepted, duplicate, rejected, last_seq}`; the **server's `last_seq` is the
cursor** (`GET …/ingest/{session}` returns it), so the upload is idempotent by event id, resumable after an offline period or a crash, and
**there is no second queue on disk**: the Pi session file is the queue and holds nothing the session did not already hold. Flushes are
debounced (not on every tool round) plus one at the end of the agent run and at shutdown; batches are capped by count and by bytes (about
1 MB). A 401/403/404 pauses sync with a footer notice; an event the server rejects is counted and skipped, never the whole batch. A WebSocket
is not needed for a read-only mirror (seconds of latency are fine) and keeps the attack surface small; Feature B uses one. No redirects are
followed; timeouts are short and a failure never breaks the session. Retry with backoff is Phase 2 (today the next flush retries).

### 3.4 Server storage and how existing views list it

**Decision: a separate store, not rows in `code_sessions`.** Every `code_sessions` route assumes a runner
(`events`, `message`, `resume`, `abort`, `diff`, `finish`…), the active-status watcher scans it, and
`memory.py`/`project_move.py` read it. A CLI row there would invite a tap on «send» to be relayed to a
sandbox that does not exist. Instead two tables in their own sqlite file (`CODE_CLI_STORE`, default next to
the code store): `cli_sessions` and `cli_events`, `UNIQUE(session, event_id)`.

- `GET /v1/code/cli/sessions` and `GET /v1/code/cli/sessions/{id}` / `…/events`: read, owner-only.
- `GET /v1/code/sessions?include=cli` merges the CLI rows into the existing list with `origin: "cli"`,
  `read_only: true`, `machine`, `status: "mirrored"`. **Without the flag nothing changes**, so the apps in
  the field keep working. The dashboard opts in; the apps' follow-up is «pass the flag, render read-only,
  hide the composer».
- Every `/v1/code/sessions/{sid}/*` route is guarded: a CLI id that reaches it answers 409 `code.read_only`,
  never the runner (a test walks every route with a CLI id).
- Retention: `CODE_CLI_RETENTION_DAYS` (default 90), sweep on write; `DELETE …/sessions/{id}` and
  `DELETE …/machines/{machine}`; `eri sync purge` calls them.
- Caps: per event 64 KB (truncated, flagged), per session 20 MB, per person 500 MB, 20 requests/min per token.
- Search: later (Phase 2) the summaries go to the coding-session journal like `memory.py` does for Code
  sessions, so `recall_coding_sessions` finds CLI work. Not in Phase 1.

### 3.5 Redaction (client side, before queueing)

Three layers, applied to tool args, tool results, user and assistant text, titles and cwd:

1. **Value set.** Values of environment variables whose names look secret (`*TOKEN*`, `*SECRET*`, `*KEY*`,
   `*PASS*`, `*CREDENTIAL*`, `*AUTH*`), snapshotted at start **before** `ERI_TOKEN` is removed from the
   environment; the device token itself; values parsed from `.env*` files in the cwd chain. A value shorter
   than 6 characters is ignored (noise), longer ones are matched exactly and by their base64/URL-encoded forms.
2. **Patterns.** `sbmcp_`, `sbpair_`, `ecs1.`, `ghp_`/`gho_`/`github_pat_`, `sk-`/`sk-ant-`, `AKIA…`, `xox[abp]-`,
   PEM private-key blocks, JWTs, `Authorization:` / `Bearer ` headers, URL userinfo, `password=` style pairs.
3. **Path-based drop.** The whole result of a `read`/`cat`-like call whose path is a `.env*`, `*.pem`, `id_*`,
   `*.key`, `.netrc`, `.npmrc`, `.git-credentials`, the agent dir, a file matched by `.gitignore` (a documented
   subset: patterns without negation across directories; no extra dependency) or by `~/.eri/exclude` /
   `.eri/exclude` is replaced by `[withheld: <reason>]`. Same for `bash` commands that print such files.

Replacement is `[redacted:<kind>]`; only a count travels. **Test (canary)**: a fake server records every
request (URL, headers, body); the CLI runs a scripted session over a workspace seeded with canary secrets in
env, `.env`, a PEM, a gitignored file, a tool arg, an assistant reply and a title; the test asserts **zero
occurrences** of any canary (raw, base64, URL-encoded, and split across event boundaries) in the whole log.
The server runs the pattern layer again and rejects a batch that still matches a high-confidence pattern
(422, counted, never stored).

Residual: redaction is heuristic. A secret the model rephrases, or an unnamed low-entropy one, can pass. The
mitigation is not to claim otherwise: the first-run notice says so, per-project opt-out exists, and purge
is one command.

### 3.6 Privacy and isolation

Only the person's own server. Owner, space and machine come from the token (`eri-cli-<person>-<host>`), never
from the body. Reads are owner-only in the personal space; in a work space the default visibility of a
mirrored session is `private` (only its author), as work Code sessions are (§55), and the space's rules for
who may use ERI Code apply to the token first. Read-only first; «continue on the phone» is Feature B, never an
accident of mirroring.

### 3.7 E2E or not

Not. The server sees the same content in transit (relay) and stores it for the person's own views; E2E would
break server search and summaries without hiding anything from the party that already relays the model
traffic. Disk encryption of the store is the host's concern. Say this plainly in the first-run notice.

## 4. Feature B: remote control of a CLI from ERI Chat/Code (design only, not implemented)

Reference model: Claude Code Remote Control (https://code.claude.com/docs/en/remote-control, fetched
2026-11-16). Its public properties: the local session makes **outbound HTTPS only and opens no inbound
port**; it registers with the vendor's API and polls; messages are routed between the web/mobile client and
the local session; several short-lived credentials, each single-purpose; execution and filesystem stay local;
the transcript is stored on the vendor's servers while connected; started explicitly (`claude remote-control`,
`--remote-control`, `/remote-control`) unless the person turns on auto-connect; an indicator shows in the
prompt footer; reconnects after sleep; an enrolled-devices list where a credential can be revoked. We copy
the shape, not the trust: our relay is the person's own server and the permission model is stricter.

### 4.1 Design

- **Machine registration.** `eri remote enable` (explicit, per machine; a confirmation lists what remote
  control can do) creates a machine record with a **machine-bound token** (`eri-machine-<person>-<machineid>`,
  revocable in the dashboard's device list and by `eri remote disable`). The CLI keeps an **outbound
  WebSocket** to `wss://{server}/v1/code/cli/machines/{id}/ws` (NAT-friendly; ping/pong; reconnect with
  jitter; the server closes idle sockets). Without `enable` the CLI never opens it.
- **Visible indicator.** While enabled and connected the TUI footer shows `remote ●` (and `remote ○` when
  offline); `/remote` shows state, last controller, and the kill switch. `eri` refuses to enable it in
  headless/CI mode.
- **Per-session pairing.** A machine can offer a session; the app shows «Sessions on <machine>». To control
  one, the person starts «take control» in the app; the CLI shows `Remote controller: <app, device>` and
  requires a local `y` the first time for that session (default: no remote prompt is accepted without it);
  a revocable session grant carries a nonce bound to the (person, machine, session) triple.
- **App side.** List of machines (online/offline, last seen), live view of the session (the Feature A events,
  streamed), a composer that sends a prompt, and the **existing approval cards** (§26) for actions the local
  policy asks about, with `can_approve` as today. A CLI token never approves server requests unless the owner
  enables it per token (ADR 0006); here the direction is the opposite (the phone approves the CLI), and the
  grant is per session.
- **Permission modes: a remote-originated turn always runs in Ask**, whatever mode the local terminal has
  (Auto, Bypass included), and the policy's `noAuto` and deny-list rules are unchanged: remote never
  auto-approves anything. A question the matrix asks is answered **only** by an approval event signed by an
  authorised session grant; a missing answer is a refusal (fail closed), as the runner's gate does. Read-only
  is the default grant: it allows viewing and sending prompts that run Plan mode; editing needs the person
  to raise the grant for that session, on the phone, with a confirmation.
- **Kill switch.** On the machine: `eri remote disable`, `/remote off`, Ctrl-\ chord, or closing the CLI. In
  the app: «Disconnect machine» and «Revoke machine» (server closes the socket and invalidates the token
  within seconds; the CLI notices on the next frame or on reconnect failure 401 and stays disabled).
- **Audit log.** Server side, append-only `cli_remote_audit` (who, from which client, machine, session, kind of
  frame, decision, no content); shown in the dashboard and readable on the machine with `eri remote log`
  (the CLI keeps its own local record of controller events as well).
- **Rate limits.** Frames per second and per minute per session, prompts per hour per machine, message size
  (64 KB), one active controller per session (a second one takes over only with the person's confirmation
  on the machine).
- **Sleep/offline.** The server marks the machine offline after missed pings and tells the app so; queued
  prompts are **not** held for later (a prompt for an offline machine is refused with a clear message), so
  nothing runs unattended an hour later.

### 4.2 Threat model

| Threat | Mitigation | Residual risk |
|---|---|---|
| **Prompt injection** from a chat message, a web page, or a repo file leading to code execution on the laptop | Remote turns run in Ask; the matrix asks for every execution, edit outside the project, network use and destructive action; approvals need a signed, per-session grant from a *different* surface (the phone card shows the command text verbatim); no auto mode over remote; the deny list is never approved by a mode | A person approving a command they do not read. The card shows the exact command and rule; there is no «always allow» over remote |
| **Stolen machine token** | Token bound to the machine id and person, revocable, never in env (`ERI_TOKEN` rule) nor in transcripts (redaction value set); stored 0600; short socket lifetime and a server-side nonce per connection; a second connection with the same token kicks the first and alerts | Theft of the file by malware running as the user: then the attacker is the user locally; revoke from the app |
| **Relay compromise** (brain-assist host) | A key the machine generates itself cannot prove anything about the phone, so the trust root is **pinned out of band**: `eri remote enable` shows a short code (and QR) in the terminal; the person types/scans it in the app, which then registers *its* device public key bound to that code and the machine's key fingerprint, and the phone shows the fingerprint for the person to compare with the terminal. The CLI pins that phone key. Prompts, approvals and grants are signed by the phone's key (kept in its secure storage) with a per-session nonce and counter; the CLI accepts nothing else, whatever the relay forwards | A server that is hostile *during pairing* could substitute keys: the fingerprint comparison is the defence and depends on the person doing it. After pairing, a compromised server cannot forge prompts or approvals, but can read content, drop or delay frames and deny service. **If pinning is skipped (a v1 shortcut), a compromised server with remote enabled can send prompts and answer approvals: do not ship that variant** |
| **Malicious or compromised server** (the person logs in to a hostile server) | Same pinning as above; plus: `eri remote enable` shows the server host and requires typing it; the CLI never executes anything from a frame that is not a *phone-signed prompt* or a *phone-signed approval of a pending local question*; no frame carries a command to run; allowed frame types pinned, strict schemas, size limits | Without a pinned phone key the server could drive the machine, so pinning is mandatory; a person who logged in to a hostile server has already given it their model traffic |
| **Session hijack** (another client of the same person, or a leaked app token) | Per-session grant with a nonce, one controller at a time, local first-use confirmation, audit log, app tokens must have `app-<person>*` names (same rule as `require_code`), no cross-person access | A compromised phone of the person; mitigated by the grant being read-only by default and revocable |
| **Secrets in transcripts** (mirror and live view) | Client-side redaction (§3.5), path-based drop, server pattern check, retention and purge, per-folder opt-out | Heuristic redaction, see §3.5 |
| **Rogue machine registration** (an attacker registers a fake machine to receive a person's prompts) | Registration needs the CLI device token of that person **and** a local interactive confirmation printed on the machine; the app lists machines with first-seen time and a push «new machine registered»; revocation is one tap | A person who confirms without reading |
| **Confused deputy** (ERI Chat's assistant, with the person's authority, sends prompts or approvals to a machine because a document told it to) | The assistant has **no tool** for machines (out of v1); only an explicit tap in the app on the session sends a prompt; grants are bound to a human gesture; approvals never come from a tool | None in v1 by construction |

### 4.3 Explicitly out of v1: «a chat tool that runs commands on a machine»

Main ERI delegating work to a machine (a `run_on_machine` tool) is not in v1. The assistant reads untrusted
text (mail, web pages, documents) all day: giving it a path to a shell on a laptop turns every prompt
injection into remote code execution with the person's authority (confused deputy). A human tap on a session
is the boundary: it keeps the model out of the authorising seat. It can be revisited after Feature B has run
for a while, as a tool that only **proposes** a prompt for a person to send.

## 5. The «QuERI» review: a real CLI of ERI Brain

Today: a good header, a faithful approval policy and a clean provider, but nothing that is *the Brain*. Ranked
by value over effort; each item says why it fits and what it is not.

| # | Item | Why it fits | Not |
|---|---|---|---|
| 1 | **Close the spend hole**: usage tap in the relay recording paid usage, then `cost` in the model entry and a budget segment | A CLI that can burn a shared key without a trace is unsafe; prerequisite for API models and the advisor | A client-side counter (the server must be the authority) |
| 2 | **`eri doctor`** (subcommand, no TUI): server, token, models, sync state, redaction self-test, update available, MCP reachability | The `/doctor` slash exists; the same checks work in a shell and in CI | A second implementation: it reuses `doctor()` from core |
| 3 | **Status line with the ERI connection**: server host, person, model, `sync ●/○`, budget left | The activity line already exists; a footer segment is the cheap way to show «connected to ERI» | Anything that needs polling more often than once a minute |
| 4 | **Feature A** (sessions mirrored) | The owner's first request; read-only first | Backfill, E2E |
| 5 | **Advisor**: load the vendored `pi-advisor`, `advisor` role in the registry and relay, spend recorded, `/advisor`; the auto-advisor router later | Same behaviour as ERI Code (§193, auto-advisor design), one extension | Forking pi-advisor (it is vendored unchanged) |
| 6 | **Second Brain tools** via Pi's MCP (brain MCP :8767, coding MCP :8768) if the device token is accepted, else a brain-assist tool endpoint; recall at session start, `remember` explicit | The CLI's value is context; the policy already classifies those MCP tools (reads pass, writes ask) | Writing memory silently |
| 7 | **`eri ask` / `eri task` / `eri note` / `eri agenda`**: one-shot subcommands over brain-assist (`/v1/assist`, the tasks/notes routes) | Shell-friendly Brain without a TUI (pipes, scripts); same server logic | New server features |
| 8 | **Tickets / work context** (`work_context`, `get_ticket`, `claim_ticket` MCP tools) and a `--ticket` start flag that tags the Feature A session | The §54-§55 work model already exists | A ticket UI |
| 9 | **ERI skills and agents** (managed skills dir from the server; a read-only `consult` tool) | Parity with ERI Code skills; agents are read-only consultation | Letting the CLI create agents |
| 10 | **Profiles** (`eri profile add|use`): several servers/people/spaces in `eri.json`, one active, `--profile` flag | Owners with a personal and a work server; tokens stay in the credentials file per profile | Mixing two spaces in one session |
| 11 | **Shell completions** (`eri completion bash|zsh|fish`) | Only covers eri's own subcommands and flags | Pi's flags (generated from `--help` at build, pinned to Pi's version) |
| 12 | Model picker tags/paid badges, `/model` labels | The list already carries `paid`, `vision` | Prices computed on the client |

### 5.1 Status (2026-11-24)

| # | State | Where |
|---|---|---|
| 1 | **Done.** The usage tap was the relay's metering (§371, §373); the view is new: `GET /v1/code/llm/v1/budget`, `cost` (the server's USD price) in the model entry, the `● host · today · month/cap` status segment, `spend` in `/doctor` | §480.2 |
| 2 | **Done** (earlier, §253): `eri doctor` as a subcommand over `doctor()` of core; now also lists the API advisors, the configured advisor and the spend | §480.2 |
| 3 | **Partly.** Connection (`● host` / `○` / `✗`), spend and the `sync` segment are in the footer; the person's name is not (the host says which server, `/whoami` says who) | §480.2 |
| 4 | **Done** (§253), read-only | |
| 5 | **Done** except the auto-advisor router: vendored `pi-advisor` loaded with `-e`, advisor models listed by the relay with the `advisor` role, `advisor.json` seeded/repaired, paid consent, metered by the relay | §480.1 |
| 6 | **Done for work context** (not the MCP: a narrow window on brain-assist, SPEC §482). Optional and quiet when offline; recall at the start centred on the project/ticket; personal tools (memories, tasks, notes, agenda, `remember` with approval) behind `eri brain personal on`, default off, never in `-p`/CI. **`remember` is ready to use** (2026-11-25): `remember_project` (a fact about a project, filed under its slug, work tier, no personal switch) and the personal `remember`, both asking every time, both off until the server sets `CODE_CLI_BRAIN_WRITE=1` | §482, §498 |
| 8 | **Done** (2026-11-25). `--space ID` (or `ERI_SPACE`, or the profile's) gives the session a work space: `get_work_context`, `list_tickets`, `get_ticket` and, with `CODE_CLI_BRAIN_WRITE=1`, `claim_ticket`/`transition_ticket`/`comment_ticket` (each asks the person; the space's agent policy applies). The CLI keeps its own login and sends `X-Brain-Space`; **membership is checked by the server** and no space token is involved. `--ticket ID` now loads the ticket into the start recall | §497 (was §482.3) |
| 7 | **Done.** `eri ask`, `eri task add|list|done`, `eri note add|search`, `eri agenda`: the apps' routes, work space by default (`--space`), `--personal` after a one-time confirmation, `--json`, exit codes | §483 |
| 10 | **Done.** `eri profile add|use|list|rm`, `--profile`/`ERI_PROFILE`: server + login + space per profile, tokens per profile in the 0600 credentials file, sessions in a folder per profile, `profile: NAME` in the status line | §484 |
| 11 | **Done** (bash tested for real; zsh/fish structure only). `eri completion bash|zsh|fish`, eri's own commands and flags from one table that a test ties to the parser | §485 |
| 9 | **Not done.** Skills/agents | |
| 12 | **Done** for the tag (`· API`); a «vision» badge is not shown (the runner's entries say `input: [text]` and a test keeps them equal) | §480.3 |

**Direction (owner, 2026-11-24).** QuERI stays a *work* tool (code, projects, tickets, work documents) and is **linked** to the Brain when it has
network and a login, never required: offline it works as before, without noise or delay (one 1.5 s attempt, status `brain ○ offline`). By default
the Brain exposes work context; personal data (health, money, diary, private messages, personal memories) is off, behind an explicit per-profile
switch, never in headless or CI runs. `eri ask/task/note/agenda` (item 7) default to the work space and take `--personal` (one-time confirmation)
for the personal one. The recall at the start is short and centred on the current repo and ticket, not a summary of the person.

**Remote control (feature B, 2026-11-25).** Still design only. `2026-11-25-eri-cli-remote-control.md` turns §4 into phases (about 20 days): phase 0 is a
*read-only live state* (running / waiting for you / finished, plus one push «eri is waiting for you») on top of the viewer the apps already have (§495) and
needs no channel into the computer; machine registry, Plan-only prompts and Face ID approvals follow only if phase 0 shows the need.

### 5.2 «Really QuERI» (2026-11-24, SPEC §481)

Done: Pi's name is gone from what the person sees (an identity directory with `piConfig` `eri`/`.eri`, no fork; help, hints and
variables say `eri`); `eri about`, `eri --version --verbose` and `eri about --license` carry the credit and the MIT texts the package
ships; the web list and transcript of a mirrored session show QuERI with «ERI CLI · machine». Config folder: already `~/.eri/agent`
since §93, nothing to migrate (the project-local folder becomes `.eri/`).
Not done: the badge on Android/iOS (they do not list mirrored sessions yet); a few Pi strings that need an upstream change (§481.5).

Residual differences with ERI Code (not fixed, none is small): the activity line has no queue / loading-model / prefill / retry
states (no live egress feed for a local session); no planner or plan state, no `mode` fact, no internet indicator in the header;
approvals are a local yes / yes for the session / no, not the app's card; no diff, keep/discard or PR flow; the footer segments are text.

**What still separates `eri` from replacing Claude Code for daily work (honest, 2026-11-24).** The shell of it is right: a
real agent loop with approvals and four permission modes, the advisor, spend and caps from the server, sessions mirrored to the
phone. What is missing is what makes a coding CLI feel finished: (1) none of the Brain in the loop: no memory recall at session
start, no documents, tasks, tickets or MCP tools (items 6 to 9), and no `eri ask/task/note`; (2) nothing runs on a real terminal
yet in our tests: the TUI, the consent dialog, the status segment and Pi's trust prompt were exercised through a fake Pi API and
print mode, not by a person typing for an hour; (3) no remote control (feature B; the apps can see mirrored sessions since §495; phased plan in the 2026-11-25 design);
(4) a local session has no live egress feed (queue, model loading, retries show nothing), no planner/plan state, no diff or PR
flow; (5) skills, sub-agents and hooks are Pi's, not ERI's catalogue; (6) the release channel does not bump the CLI version by
itself (`eri update` offers a build only when `eri-pi/cli/package.json` moves; it has been 0.2.0 since v1.0) and a few Pi strings
cannot change without an upstream change. Use it next to Claude Code for a few real weeks, with the advisor and the spend line on,
before dropping the other.

Rules for all: every item is an extension hook, a subcommand of the wrapper, an MCP source or a server route.
If Pi lacks a hook we need (say, a footer-segment API), the order is an upstream PR to `earendil-works/pi`
first, then a small pinned patch recorded in `THIRD_PARTY_NOTICES.md`; never a fork.

## 6. Phases, effort, tests

| Phase | Content | Days |
|---|---|---|
| 0 | This document; usage tap in the relay (§5.1) | 3 |
| 1 | Feature A read-only: server store, routes, retention/deletion, nginx allowlist; CLI capture, redaction, cursor/queue, `eri sync status\|pause\|purge`; dashboard list and viewer; `eri doctor`, status indicator | 8 |
| 2 | Apps: `include=cli` list and a read-only viewer (Android/iOS shared code); summaries into the journal; advisor in the CLI | 6 |
| 3 | Brain tools (MCP) and `eri ask/task/note/agenda`, tickets, skills, profiles, completions | 8 |
| 4 | Feature B: machine registry, WS, grants, approval cards, audit, kill switches | 12 (re-estimated in the 2026-11-25 design: phases 0-4, about 20) |
| 5 | Hardening: external review of §4.2, soak, load | 4 |

**Tests.** Server: pytest with a fake principal per person; per-person isolation (a second person gets 404 on
every route); idempotent re-post of the same batch; cap and retention; every `/v1/code/sessions/{sid}/*`
route answers 409 for a CLI id; the sync-off server answers 404. CLI (node `--test` with a fake server beside
`fake-llm.ts`): capture from a scripted Pi session, resume after offline, `.eri/no-sync`, pause/purge, **canary
secrets zero-hit across the whole recorded request log** (raw, base64, URL-encoded, split), the
`ERI_TOKEN`-from-env snapshot, own-provider sessions never mirrored. **Hostile-server tests**: oversized
batches, redirects, a `last_seq` that goes backwards, a 200 with garbage, slow responses (bounded), a
«config» that tries to enable remote. **WebSocket auth tests** (Phase 4): no token, wrong person, revoked
machine, replayed grant nonce, second controller, frames from an app token of another person, oversize and
unknown frame types.

## 7. Decisions for the owner

1. **Sync default**: automatic when logged in and the server enables it (proposed), with the first-run notice
   and per-folder opt-out; or off until `eri sync enable`.
2. Mirror **only `eri`-provider sessions** (proposed) or also sessions on the person's own providers (not
   advised).
3. Retention (90 days proposed) and per-person cap (500 MB).
4. Work spaces: default visibility `private` for mirrored sessions (proposed), or `project`.
5. Close the paid-spend hole (usage tap) **before** advertising API models or the advisor in the CLI: yes?
6. Feature B: go ahead after Phase 2? Read-only default grant and Ask-only remote turns (proposed, not
   negotiable in my view).
7. The brain MCP and the CLI token: allow `eri-cli-*` tokens on the brain/coding MCP read tools (needs a
   check of their auth), or expose a narrower tool endpoint on brain-assist.
8. A mention in the first-run notice that redaction is heuristic: acceptable wording?
