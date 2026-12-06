## 253. The `eri` CLI mirrors its sessions read-only into ERI Chat/Code (2026-11-16, branch `feat/eri-cli-sync-phase1`)

Phase 1 of feature A of `docs/design/2026-11-16-eri-cli-sync-remote-and-integration.md` (the design also covers
remote control and the QuERI integration plan, none of which is built here). The person sees the terminal sessions of
`eri` in the dashboard's ERI Code list, read-only. Nothing in a session can be driven from there.

### 253.1 Server (`brain-assist/assist/code/cli_sync.py`)

Off unless `CODE_CLI_SYNC=1`; personal space only (a work-space principal gets 409 `cli_sync.personal_only`; work spaces are a later phase).
A SEPARATE sqlite store (`CODE_CLI_STORE`, default `code_cli_sessions.sqlite` next to `CODE_STORE`), never rows of
`code_sessions`: every `/v1/code/sessions/{sid}/*` route assumes a runner behind the row. Ids of mirrored sessions are
`cli-<24 hex>` (a hash of owner, machine and the CLI's own session id); `service.owned()` answers **409 `code.read_only`** for any
`cli-` id, so no existing Code route can reach one.

| | |
|---|---|
| `GET /v1/code/cli/sync/config` | `{enabled, max_event_bytes, max_batch, max_session_bytes, retention_days}`; `{enabled:false}` when off |
| `GET /v1/code/cli/ingest/{sid}` | the CLI's resume point `{last_seq}` (`-1` for a session not yet seen) |
| `POST /v1/code/cli/ingest/{sid}` | `{session: {machine_name, title, cwd, project, model, eri_version, started, ended}, events: [≤100 {id, seq, ts, kind, body}]}` → `{accepted, duplicate, rejected: [{id, why}], last_seq}`. Idempotent by `(session, event id)`. |
| `DELETE /v1/code/cli/ingest` | purge everything THIS machine uploaded → `{deleted}` |
| `GET /v1/code/cli/sessions` · `/{id}` · `/{id}/events?after=&limit=` · `DELETE /{id}` | the owner's own rows, from any of the owner's ERI Code clients |
| `GET /v1/code/sessions?include=cli` (also with `all_spaces=true`: the personal space's rows) | the existing list plus rows `{origin: "cli", read_only: true, status: "mirrored", machine, path, project, …}`. **Without `include=cli` the list is unchanged**, so apps in the field never see a row they cannot render. |

Rules: **owner and machine come from the token** (its name: `eri-cli-<owner>-<host>`, `app-<owner>-eri-cli-<host>` from the identity provider, or `app-<owner>[-…]` from a «Collega l'app» pairing), never from the body; any of the owner's own ERI Code clients may upload and read (`require_code`); a second person gets 404 on everything. `purge` removes what was uploaded with the calling token's name (after a re-login under another name the old sessions stay: delete them from the dashboard).
Caps: 64 KB per event (`rejected: too_big`), 20 MB per session and 500 MB per person (413 `cli_sync.quota`), 100 events per batch, 20 POSTs
per minute per token (429; the resume `GET` does not count). Session ids follow Pi's rule (`[A-Za-z0-9._-]`, alphanumeric ends, ≤ 80). The server runs the high-confidence secret patterns again (`sbmcp_`, `ecs1.`, `ghp_`, `sk-`, `AKIA`,
PEM, JWT…): an event that still matches is **rejected, never stored**; metadata that matches refuses the batch (422). Retention
`CODE_CLI_RETENTION_DAYS` (default 90), swept on every write. Tests: `brain-assist/tests/test_cli_sync.py`.

### 253.2 The CLI (`eri-pi/core/src/sync/`, installed ONLY by the CLI)

`createEriExtension({sync})` installs it; the default export and the runner's `pi -e` never do. Captured from Pi's session ENTRIES
after each turn (`events.ts`: the event sequence is a pure function of the entries, so the server's `last_seq` is the cursor: idempotent,
resumable after offline, no second plaintext queue). Only sessions on the `eri` provider (**from the first turn on another provider the session stops being mirrored, for good**); only the TUI (print/json/rpc and `ERI_TOKEN`
from the environment only with `eri sync enable --ci`); a session that existed before sync saw it is **not backfilled** (counted at `session_start`, which Pi also reports as `startup` for `-c`/`-r`); the consent notice is shown in the terminal, once, just before the first upload (never while the server has the mirror off); flushes are debounced (10 s at a turn's end, always at the end of the run and at shutdown), batches ≤ 100 events and ≈ 1 MB, events are redacted once and cached; thinking blocks
are never mirrored; 24 KB per text, 56 KB per event.

**Redaction, on the machine, before an event is built (`redact.ts`):** (1) a value set: environment values whose names look secret (not `PWD`, `XDG_SESSION_*` and the like),
the device token and `ERI_TOKEN`, the values of `.env*` files in the working-directory chain (secret-named keys, or values that look like credentials: ordinary words stay readable), matched raw, base64, URL- and JSON-encoded;
(2) patterns (eri tokens, GitHub, `sk-`, AWS, Slack, PEM, JWT, `Bearer`, URL userinfo, `password=`-style pairs); (3) the whole result of reading
a `.env*`, key, credentials, agent-dir or git-ignored file (a documented `.gitignore` SUBSET, negations ignored; `.eri/exclude` adds patterns), or of
dumping the environment, is replaced by `[withheld: …]`. The home directory is sent as `~`. Heuristic, not a guarantee: the first-run notice says so. Residual: the value set is built once per session, so a secret the agent writes into a new `.env` mid-session is caught by patterns and by the path rule, not by value. The flush that shows the notice uploads nothing; the next one does.
**Canary test** (`eri-pi/core/test/sync.test.ts`): planted secrets in env, `.env`, a PEM, an ignored file, tool arguments, results, the title
and the token appear **zero times** in every recorded request (URL, headers except the credential itself, body).

Opt-out: `.eri/no-sync` in a folder or above it (up to the git root), `exclude` folders in `sync.json`, `eri sync pause|resume|disable|enable`
(`--here` for the folder). `eri sync status`, `eri sync purge` (deletes this machine's sessions on the server, forgets local cursors, and
never re-uploads older events). `eri doctor` (the `/doctor` checks in a shell, exit 1 on a problem, plus the mirror). `ERI_NO_SYNC=1` turns it off.
Footer status `sync ●/○/◌/✗`. The server's answers are untrusted: no redirects, 8 s timeouts, a non-numeric cursor or any error is survived without breaking the session.

### 253.3 Dashboard

The Code list asks `include=cli`; a terminal session is a card with a «Terminal» chip, opening a read-only transcript (`js/chat/code-cli.js`;
text only, every string escaped) with «Delete from the server». nginx allowlists `code/cli/sessions[/<id>[/events]]`. **Not in the apps yet**: they
need to pass `include=cli`, render a read-only row and hide the composer (follow-up).

### 253.4 Not done, on purpose

Remote control, anything that executes commands remotely, work spaces, the summaries into the coding journal, the usage tap for paid models in the
relay (finding of the design: `local_llm.py` does not record paid spend), the advisor in the CLI. **Owner action:** if a reverse proxy in front of brain-assist allowlists paths (as it may for `/v1/code/llm/`), `/v1/code/cli/` must be added to it; nothing in this repository does. Not verified: a real server and a real terminal session.


### 253.5 Amendment: the mirror is OPT-IN

Decision: nothing of a terminal session is uploaded until the person runs **`eri sync enable`** on that machine (the first version mirrored by default once the server
enabled it, with a notice and an opt-out). `sync.json` has `optedIn` (false on a fresh machine); `enable` sets it (and clears `paused`/`disabled`), `disable` clears it;
`pause`/`resume` keep their meaning; `--here` markers and `exclude` folders still narrow an enabled mirror. `eri sync status` and `eri doctor` say "off: nothing is sent until
you run `eri sync enable`". The consent notice still appears at the first upload and says what is copied and how to stop. The server flag `CODE_CLI_SYNC` stays off in code
defaults (the operator turns it on): both must be on. **Migration:** a machine that was already mirroring under the old default stops until `eri sync enable` is run once.
Tests: `eri-pi/core/test/sync.test.ts` (a fresh machine and a never-enabled one send nothing), `eri-pi/cli/test/sync-cmd.test.ts`.
