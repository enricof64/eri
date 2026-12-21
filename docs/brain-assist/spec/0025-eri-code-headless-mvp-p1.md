## 25. ERI Code — headless MVP (P1) (2026-10-08, branch `feat/code-runner-p1`)

A Claude-Code-like coding agent inside ERI, local models by default, driven from ERI Chat
(UI in P2). Design and spike: `CODE-design.md`, `CODE-P0-results.md` (outside the repo).
Engine: **Pi `--mode rpc`** behind an engine-neutral adapter (`code_runner/engine.py`).

### 25.1 Components
```
client ──REST/SSE──► brain-assist /v1/code/*   auth (owner only), history, approvals, notify, model registry
                          │ HTTP, bearer CODE_RUNNER_TOKEN
                          ▼
                     code-runner (image `code-runner`)       Docker only through the proxy
                          │ docker CLI, DOCKER_HOST=unix:///run/docker-proxy/docker.sock
                          ▼
                     code-docker-proxy (image `code-docker-proxy`)   the ONLY holder of /var/run/docker.sock
                          │ allowlisted Docker API calls, validated create bodies, label-scoped
                          ▼
     sandbox per running prompt (image `code-sandbox`) ──► code-egress (same image as the runner,
     pi --mode rpc, uid = share uid, network = internal     `python -m code_runner.egress`, NO Docker)
     /work = the session workspace only                        └──► LiteLLM (real key held here)
```
- **brain-assist** never runs code and never holds Docker. It talks to the model and to the
  internet: keeping the root-equivalent socket out of it limits what a prompt injection can reach.
- **code-runner** (FastAPI): workspaces, sandbox lifecycle, the engine pipe, policy + loop guard,
  budgets, GPU slot, diff, oracle (check command), finish (commit / discard / push + draft PR).
  No LLM logic in its process; inbound only from brain-assist (token).
- **code-egress**: the only peer of the sandboxes. Validates a per-session HMAC token
  (`ecs1.<claims>.<sig>`, key `CODE_EGRESS_KEY` shared with the runner, claims = session id,
  allowed model ids, expiry), allows only `POST /v1/chat/completions` (model ∈ claims) and
  `GET /v1/models`, swaps in the real LiteLLM key, tags `user=eri-code:<sid>` and
  `metadata.source=eri-code` (LiteLLM logs separate Code from chat), streams back.
- **Docker access: a restrictive API proxy, never the raw socket** (2026-10-08). The host socket is
  root-equivalent: whoever can `POST /containers/create` with `Privileged` or `-v /:/host` owns the
  host. So code-runner gets **no socket**; `code-docker-proxy` (own folder and image, Python standard
  library only, ~400 lines) is the only container that mounts `/var/run/docker.sock`, and exposes a
  unix socket in a volume shared with the runner only (`network_mode: none`: the proxy has no
  network at all). A compromised runner can then do what it does today and nothing else:
  - **Endpoints** (inventoried from `sandbox.py` and observed through a real CLI): `_ping`,
    `version`, `containers/create`, `containers/{id}/start|attach|wait|kill|resize|json|logs`,
    `DELETE containers/{id}`, `containers/json` (the label filter is forced in),
    `networks/{sandbox network}`, `images/{allowed}/json`. Everything else — exec, build, pull/push,
    tag/load, volumes, networks create/connect, swarm, system/info/events, archive/cp, commit,
    update/rename — is 403. No percent-encoding in paths, no dot segments, no duplicate query keys,
    no `Content-Length`+`Transfer-Encoding` (no smuggling); one request per connection.
  - **Create bodies are validated against an allowlist of fields** (an unknown non-empty field is
    denied, so a future Docker option cannot slip through): image ∈ `DOCKER_PROXY_IMAGES`
    (repository + `:`/`@` prefix or exact), numeric non-root `User`, label `eri.code.session`
    present, no `Privileged`/`CapAdd`/devices/`Mounts`/`VolumesFrom`/ports/sysctls/`GroupAdd`,
    `CapDrop` ⊇ `ALL`, `SecurityOpt` = `no-new-privileges` only (no `apparmor`/`seccomp`/`label`/
    `systempaths` relaxing; `MaskedPaths`/`ReadonlyPaths` may not be set), no `host`/`container:`
    namespaces, `NetworkMode` ∈ `DOCKER_PROXY_NETWORKS` ∪ {`none`}, `ReadonlyRootfs`, `Memory`
    (= `MemorySwap`), `PidsLimit`, `NanoCpus` present and ≤ the configured maxima, no restart
    policy. **Bind mounts**: `src:dst[:ro|rw]`, source strictly below a `DOCKER_PROXY_BIND_ROOTS`
    entry (projects root + runner state; mounted **read-only at the same path** in the proxy so it
    can check them), canonical (`realpath(src) == src`: no symlink, `..`, `//`, trailing `/`), an
    existing directory, never `/`, `/boot`, `/etc`, `/run`, `/var/lib/docker`, plus the platform
    profile's paths (`unraid`: `/mnt/user`; see docs/install/README.md), and never a `*.sock`
    (case-insensitive); a path with a `.git` component only read-only, except a worktree admin dir
    `<repo>/.git/worktrees/<name>` (§25.2).
  - **Existing containers**: start/attach/wait/kill/logs/inspect/remove only when the container
    carries the label; the call is then forwarded to the container's full ID from that inspect, so
    a name cannot be swapped between the check and the action.
  Why not tecnativa/docker-socket-proxy: it filters by URL section only (`CONTAINERS=1 POST=1`) and
  cannot read a create body, i.e. it would still allow `Privileged`. Why not a dind: it is
  `--privileged` anyway and sandboxes inside it could not join the outer internal network that is
  the egress boundary (§25.9). The runner still builds every `docker run` from a fixed template
  (defence in depth) and its `/health` is `degraded` unless `DOCKER_HOST` points away from the raw
  socket (`CODE_DOCKER_DIRECT=1` = dev-only opt-out). Verified on dev (2026-10-08): the §25.11 E2E
  passes through the proxy unchanged (no call denied); `--privileged`, `-v /:/host`, a rw
  `.git`, `docker exec` into another container, `docker pull`, `/info`, `/volumes` → 403.

### 25.2 Workspaces (projects root)
One configured root (`CODE_ROOT`, e.g. `/srv/projects`, **never a FUSE user share** (`unraid`
profile: `/mnt/user`): refused at startup and per request). Every client path is relative to it,
resolved with `realpath` on the runner (`..`, absolute paths, symlinks leaving the root, hidden
folders, depth > 3 → 422).
| `mode` | Input | What the runner does | Sandbox mounts |
|---|---|---|---|
| `worktree` (default) | `path` = a git repo in the root, `base?` (default HEAD) | `git worktree add -b eri/code/<slug>-<id> <root>/wt-code-<repo>-<id> <base>` | the worktree rw at `/work`; the repo's `.git` **ro** + the worktree admin dir (`.git/worktrees/<name>`, index/HEAD) rw, both at their own absolute paths (git's gitdir pointers) |
| `new` | `slug` (`[a-z0-9][a-z0-9._-]{0,62}`, not existing, not `wt-code-*`, no `.git` suffix) | `mkdir <root>/<slug>`, `git init -b main`, empty initial commit | that folder rw |
| `direct` | `path` = an existing **non-git** folder | only after a **phone approval at session start**: snapshot into a SHADOW git dir in the runner state (outside the folder, invisible to the sandbox; size cap `CODE_DIRECT_MAX_MB`) | that folder rw |
- Never the whole share. Ownership: on the reference Unraid installation, created files are
  chowned to `CODE_FILE_UID:GID` (`99:100` = nobody:users, usable from SMB); the sandbox runs as
  that uid; git on an existing repo runs as the owner of its `.git`; read-only git commands use
  `GIT_OPTIONAL_LOCKS=0`.
- Finish: `keep` = commit everything on the session branch (author `CODE_GIT_NAME/EMAIL`) and
  remove the worktree (branch stays; `keep_worktree: true` keeps it); `new` keeps the folder;
  `direct` leaves the edits in place. `discard` = worktree removed + branch deleted / created
  folder removed / direct folder restored from the snapshot (modified and deleted files back,
  new non-ignored files removed). `pr` (worktree) = commit + push of the session branch + PR
  (GitHub: draft; Forgejo: `WIP:` title) on a remote matching one of the owner's forge
  connections (§25.13); `publish` (`new`) = create a private repo on GitHub/Forgejo, push
  `main`, set `origin`. Both only after a phone approval in brain-assist. Fallback with no
  connection: the runner's own `CODE_GITHUB_TOKEN_FILE` (GitHub origin only).
- Picker: `GET /v1/code/projects?details=` → top-level folders, `git`, `kind`
  (repo|folder|worktree), `branch`, `dirty`; runner worktrees hidden by default.

### 25.3 Sandbox
`docker run --rm -i --user <uid>:<gid> --memory M --memory-swap M --cpus C --pids-limit P
--cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp --tmpfs $HOME
--network <CODE_SANDBOX_NETWORK> --label eri.code.session=<id>` + the mounts above + the
per-session Pi agent dir. **One container per running prompt**: between prompts nothing idles;
a follow-up starts a new container and resumes the Pi session by id. Env carries no secret; the
only credential is the egress session token in the agent dir. Image: Python 3.11 + pytest/ruff +
this repo's service dependencies (offline test runs), Node 22, git, rg, fd, curl, Pi pinned
(`PI_VERSION`, 0.85.1 = the P0 version; upgrade = rebuild + P0 eval rerun), `PI_OFFLINE=1`.
Pi flags: `--tools read,bash,edit,write,grep,find,ls` (no web/worker tools), no skills/prompt
templates, context files ON (repo `AGENTS.md`), `-e /opt/eri/eri-pi/src/runner/gate.ts` (§93.9), `--no-mcp`.
The **full-access regime** (`CODE_FULL_ACCESS`, §83) replaces this section where it
differs: non-internal network, open default toolset, MCP servers, git credentials.

### 25.4 Model registry (shared with ERI Chat)
`assist/model_registry.py`, file `MODEL_REGISTRY_FILE` (JSON; example
`brain-assist/model-registry.example.json`; `python -m assist.model_registry check <file>`).
Without a file: the local models (`CODE_MODEL`, default the install's raw model (`LLM_MODEL_FAST`, `LLM_MODEL`, else `local-nothink`), and `ASSIST_MODEL_DEEP`).
- **Provider** `{id, kind: litellm|openai|anthropic|openrouter|openai_compatible, base_url?,
  enabled, paid, api_key_enc | api_key_env, note}`. Plaintext `api_key` is rejected;
  `api_key_enc` = Fernet with the MCP secret key (`MCP_SECRET_KEY_FILE`, §19), produced by
  `python -m assist.model_registry encrypt` (stdin). Direct providers are **disabled by
  default**; an enabled one without a usable key (env missing, key rotated) is treated as disabled.
- **Model** `{id, provider, upstream?, label, uses: [chat, code], code_roles: [executor, planner],
  context_window, max_tokens, paid, cost {input_per_mtok, output_per_mtok, currency}, enabled,
  note}`. A paid model needs a cost or a note. `defaults.code_executor` / `code_planner`.
- **Visibility**: paid models only for `MODEL_PAID_USERS` (default `CODE_OWNERS`, then
  `OPS_OWNERS`), with the cost note in every listing. `available: false` + `reason` when the
  provider is not wired for that use.
- **Wired today**: provider `litellm` only, for both chat and Code. So an API model is added
  **as a LiteLLM model** (key in LiteLLM) + a registry entry `{provider: litellm, paid: true,
  cost}` and it works in Code immediately (the egress proxy already only talks to LiteLLM).
  Since P3 the owner does this from the dashboard (§25.15): no file to edit.
  Direct providers: schema + validation now; wiring = the egress proxy routes model ids of a
  direct provider to its `base_url` with the decrypted key (Code), the orchestrator's `llm`
  client does the same (Chat).
- **Per-session choice (Code)**: `model` (executor) and optional `planner_model` (one planning
  prompt with tools but no writes, then `set_model` executor + «carry out the plan»). Both are
  resolved by the registry (role, visibility, availability) before the runner sees them; the
  egress token allows exactly those ids.
- **How ERI Chat will use it** (not changed in P1): `GET /v1/models/registry?use=chat` replaces
  the static `models_allowed` list for the selector; the chat `model` field is validated with the
  same rules (owner-only paid models, cost note shown before the first paid turn of a chat, usage
  tagged per model in LiteLLM). The «Ragiona» toggle maps to `defaults.chat_reasoning`.

### 25.4.1 Chat picker: named models (2026-10-27)

- `GET /v1/models/registry?use=chat` adds `default_model`: the model that answers when no
  `model` is sent (`ASSIST_MODEL`), named — `{id, label, default: true, paid: false,
  available: true, vision, supports_thinking, reasoning_levels, default_reasoning_level,
  thinking_toggle}`. `label` = `ASSIST_MODEL_LABEL`, else the registry label, else the id;
  thinking caps = the «Automatico» ones (§37.3.1). `auto` stays (older apps). The app lists
  it first and sends no `model` for it; there is no «Automatico» entry any more.
- `results` never lists the default model, `ASSIST_MODEL_DEEP`, the alias-form level models
  (`ASSIST_REASONING_LEVELS`) or any thinking variant: they are chosen by the Think toggle and
  the level chip (this removes the stale «deep» row next to the default).
- Extra local chat models: `ASSIST_CHAT_MODELS` = JSON list `[{id, label, vision?,
  thinking?: {preset: ...}, context_window?, max_tokens?}]`, LiteLLM chat models, merged into
  the registry (a file's own entries win). Every chat row carries `vision` and
  `thinking_toggle`. API models are listed as before (§73).

### 25.5 Events (step timeline, §23)
Runner event log per session (`events.jsonl`, `seq`), replayed from any seq:
`created`, `user_message {text, delivery}`, `status {status: queued(position)|running|
waiting_approval|idle}`, `text_delta`, `step` (§23: `tool` with `args` summary — command, path or
pattern, **never file contents** — running→ok|error with `ms`; `text` = interim text before a
tool; `loop_detected {tool, count}`), `terminal {tool_call_id, text (tail 2000), final?}`,
`file_changed {path, added, removed, status}` (after edit/write), `approval_pending
{request_id, reason, tool, args}`, `approval_resolved`, `usage {llm_calls, input, output,
cache_read}`, `check {ok, rc, output}`, `done {status: ok|aborted|timeout|stall|loop|budget|
error|interrupted, text, files, usage}`, `finished {action, branch, commit?, pr_url?}`.
Pi mapping: `tool_execution_*` → tool steps/terminal, `message_update text_delta` → text,
`message_end` (assistant) → usage + LLM call count, `agent_settled` → end of prompt
(`agent_end` also precedes automatic retries), `extension_ui_request input "eri.policy"` → policy query.

**Context ring + compaction.** `context_usage {used, window, percent, threshold, estimated,
compactions, last_compaction?}`: the share of the model's context window in use, shown by the
clients as a ring (green < 50 % ≤ amber < 80 % ≤ red; tap → «Usati 84k di 200k token · 42 % · Pi
condensa automaticamente vicino al limite» + «Compatta ora»). `used` = Pi's own context figure
(`get_session_stats.contextUsage.tokens` = the last assistant `message_end` usage `totalTokens`,
verified on Pi 0.85.1, so no extra RPC round trip); `window` = the model's `context_window` the runner
writes into Pi's `models.json`; `threshold` = window − 16384 (Pi's `reserveTokens`: past it Pi
auto-compacts). Pi `compaction_start {reason: manual|threshold|overflow}` / `compaction_end {result:
{tokensBefore, estimatedTokensAfter}|null, errorMessage?}` → `step {kind: compaction, reason, status:
running|ok|error, before, after, error_code?}` (the transcript divider; older clients ignore the kind)
and, on success, `context_usage` with `used = estimatedTokensAfter`, `estimated: true` until the next
answer. The last value is persisted on the session (`context_usage` in `GET …/sessions/{id}`).
`POST …/compact` («Compatta ora»): only between runs (Pi's `compact` aborts a running turn): 409
`session.busy` while working, `compact.empty` before the first run; it starts the sandbox, sends Pi
`{"type":"compact"}`, streams the events above (`status running → idle`, no `done`); failures:
`compact.already|compact.empty|compact.aborted|compact.timeout|compact.failed`.

### 25.6 Policy and approvals
Before **every** tool call Pi's hook (`eri-pi/core/src/runner/gate.ts`, §93.9) asks the runner
(`ctx.ui.input("eri.policy", {tool, args})`; write/edit send only the path; no answer = blocked,
fail-closed). The runner decides (`code_runner/policy.py`, patterns replaceable with
`CODE_POLICY_FILE`):
| Decision | Default rules |
|---|---|
| deny | docker/podman/nsenter/mount, sudo/su, ssh/scp/rsync, docker.sock, write/edit outside `/work` (+`/tmp`) or into `.git/` |
| ask (phone) | git remote ops (push/fetch/pull/clone/remote/submodule), git commit/reset --hard/clean -f/rebase, package installs (pip/npm/…), network tools (curl/wget/nc/…), `gh`, `rm` outside the workspace or of the workspace itself |
| allow | everything else (read/grep/edit inside `/work`, pytest, ruff, git status/diff/log …) |
The **full-access regime** (`CODE_FULL_ACCESS`, §83) runs a different matrix in the same
runner: credential reads are deny; git remote ops, `gh`, destructive git, package installs,
MCP **write** tools, `pi-worker*` and mesh messaging are ask; web read tools, MCP **read**
tools and provably read-only bash (ADR 0004) are allow; an unknown tool is ask.
**ask** → event `approval_pending` → brain-assist `approvals.create_custom(kind="code")` (§15:
push with Approva/Nega, biometric unlock, nonce, TTL, 3 pending / 6 per 10 min) → approve =
`EXECUTORS["code"]` answers the runner, deny = `DENY_HANDLERS["code"]` (new hook in
approvals.py) answers at once; no phone / rate limit → denied immediately; no answer in
`CODE_APPROVAL_TIMEOUT_S` (150 s) → denied. Also decidable with
`POST /v1/code/sessions/{id}/approvals/{request_id} {decision, nonce}` (same token/nonce rules).
Pending requests are withdrawn when the run ends. Approving does **not** open the network: an
approved `curl`/`pip install` still fails (egress = LLM only; mirrors during approved installs:
later). The hook is defence in depth; the boundaries are: no credentials, internal network,
only the workspace mounted, push/PR only by the runner.
Session-level approvals: `direct` mode start, `pr` finish.

### 25.7 Loop guard and budgets
Key = (tool, normalized args, **workspace fingerprint**: `git status` + `git diff HEAD` + size/
mtime of untracked files, read-only). A repetition counts only on an unchanged tree (P0: pytest
reruns after edits are legitimate). 3rd identical call → blocked with a note to the model;
4th → blocked + `terminate` → `done {status: loop}`. Budgets per prompt: wall `CODE_WALL_S`
(1200; time waiting for an approval excluded), stall `CODE_STALL_S` (600 without events),
`CODE_MAX_LLM_CALLS` (60) → `abort`, container killed.

### 25.8 GPU policy
- One model serves chat and Code: Code uses the resident everyday driver aliases
  (`eri-nothink`/`eri-high`), never a model of an exclusive llama-swap group.
- **One Code prompt generating at a time**: runner FIFO slot; others get `status queued
  {position}`.
- **Interactive first**: before each completion the egress proxy asks
  `GET /v1/code/internal/priority` (brain-assist, own token `CODE_PRIORITY_TOKEN`, answers only
  `{interactive: n}` = chat/voice turns holding a session lock) and waits while n > 0, up to
  `CODE_PRIORITY_MAX_WAIT_S` (30 s). A generation in flight is never interrupted. llama-swap
  has no request priorities, so this is the whole mechanism; measure with the `eri-code` tag.

### 25.9 Egress (verified)
`CODE_SANDBOX_NETWORK` is a Docker **internal** network (no gateway): the runner refuses to
start a sandbox if it is not. Its only other member is `code-egress`. Measured on the dev
setup: from a sandbox `curl https://example.com` → «Could not resolve host», `curl
http://1.1.1.1` → «Couldn't connect», `http://litellm:4000` unreachable; `code-egress` →
`/v1/models` 401 without token, 200 with the session token. `POST /selftest/egress` on the
runner runs this check in a throwaway sandbox (`{ok, network_internal, results}`).
The full-access regime (§83) inverts the expectation: the network is not internal, the
public URL must be **reachable**, and the runner refuses to start in the default regime on a
non-internal network (and vice versa) — misconfiguration fails closed, in both directions.

### 25.10 brain-assist API (owner only: `CODE_OWNERS`, never an unrestricted token)
Since 2026-10-11 (multi-user audit, finding 18) the owner check is not enough:
the CLIENT must be one of the owner's ERI Code clients, `CODE_TOKEN_NAMES`
(comma-separated fnmatch patterns over the token name or web identity). Empty =
for every owner `o`: `app-o`, `app-o-*` (dashboard «Collega app» tokens),
`eri-chat-o`, `eri-chat-o-*`, `web:o` (dashboard chat behind the OIDC proxy).
Any other token scoped to the owner (an MCP server's, a cron's, a proxy's: e.g.
`tarot-mcp`, `hermes-cron`, `claude-apps`, `litellm-eri`) gets 403
`code.client_forbidden`.
| Method | Path | |
|---|---|---|
| GET | `/v1/code/projects?details=` | picker |
| GET | `/v1/code/models` · `/v1/models/registry?use=chat\|code` | registry (§25.4) |
| POST | `/v1/code/sessions` | `{mode, path\|slug, base?, task, model?, planner_model?, check?, title?}` → session (`direct`: `{status: pending_approval, approval_id}`) |
| GET | `/v1/code/sessions[?status=]` · `/v1/code/sessions/{id}` | list · state (local + runner: branch, usage, last_text, pending_approvals…) |
| GET | `/v1/code/sessions/{id}/events?after=<seq>&view=1` | SSE relay of §25.5 (`wait=0` = JSON snapshot); attaching suppresses the end notification; `view=1` = on screen in the foreground, approvals shown there instead of a push (§26.3) |
| POST | `…/message {text, delivery: prompt\|steer\|follow_up}` · `…/resume` · `…/abort` | |
| POST | `…/compact` | «Compatta ora»: the agent condenses its context now (§25.5); `{started}`, 409 while working |
| GET | `…/diff` | `{base, files[{path, added, removed, status}], diff, truncated}` |
| POST | `…/check` | runs the session's check command (also a `check` event); 422 `code.check_none`, 409 while running |
| POST | `…/mode {session_mode \| permission_mode, …}` | workflow (stricter only, §25.16) or permission mode (any time, §25.17) |
| POST | `…/approvals/{request_id} {decision, nonce}` | §25.6; `request_id` may also be `start` (direct mode) `pr` (draft PR) or `publish` (new repo): the session's `approvals` map lists them |
| POST | `…/finish {action: keep\|discard\|pr\|publish, message?, keep_worktree?, connection_id?, remote?, repo_name?, repo_owner?, private?}` | `pr` / `publish` → phone approval first (`{status: approval_pending, target}`) |
| GET/POST/DELETE | `/v1/code/connections` · `…/{id}/test` · `/v1/code/capabilities` | forge connections (§25.13) |
| DELETE | `…/{id}` | |
Sessions live in the history as conversations with **category `code`** (channel `code`): task
and follow-ups = user messages, each `done` = assistant message with `steps` (§23) and
`code {status, usage, files}`. Background-safe: a watcher per running session follows the
runner from the last seq (survives client disconnects and brain-assist restarts) and sends
`notify()` (category `job`, deep link `brain://code/<id>`) when the run ends with no client
attached. Runner restart: running sessions become `done {status: interrupted}`, resumable.
The client SSE stream forwards the runner's keep-alive (`: ping` every 15 s), so a proxy never
closes a quiet stream; clients resume with `?after=<last seq>` and ignore seqs already applied.

**Clients (P2).** ERI Chat «Code» (`app-chat/.../code/`, `ui/CodeScreens.kt`) and the web chat
(`mem0-dashboard/js/chat/code*.js`, nginx exposes only `/v1/code/{projects,models,capabilities,sessions…}`):
session list, new session (project picker, worktree/new/direct, executor + optional planner, task,
check command), live timeline (§23) + terminal pane + follow-up/stop/resume, inline approvals,
diff (per-file collapse), «Run the check», Keep / Discard / Push + draft PR (driven by
`GET /v1/code/capabilities`; 404 = no forge). Approvals: the web shows «waiting for approval
on the phone», or (since 2026-12-19, §26.3) Approve / Deny when its login can approve; the chat app approves inline (BiometricPrompt) when its token is an approver,
otherwise opens ERI Brain (`brain://approvals/<id>`). `brain://code/<id>` opens the session
(ERI Brain hands it to the chat app); a 403 `code.forbidden` hides the section.

### 25.11 Configuration
code-runner: `DOCKER_HOST` (the proxy socket), `CODE_ROOT`/`CODE_HOST_ROOT`, `CODE_STATE_DIR`/`CODE_HOST_STATE_DIR` (runner vs
host paths; mount them at the same path), `CODE_FILE_UID/GID`, `CODE_SANDBOX_IMAGE`,
`CODE_SANDBOX_NETWORK`, `CODE_EGRESS_URL`, `CODE_SANDBOX_MEM/CPUS/PIDS`, `CODE_WALL_S`,
`CODE_STALL_S`, `CODE_MAX_LLM_CALLS`, `CODE_APPROVAL_TIMEOUT_S`, `CODE_RUNNER_TOKEN_FILE`,
`CODE_EGRESS_KEY_FILE`, `CODE_GITHUB_TOKEN_FILE`, `CODE_GIT_NAME/EMAIL`, `CODE_POLICY_FILE`,
`CODE_DIRECT_MAX_MB`, `CODE_CHECK_TIMEOUT_S`, `CODE_REPLY_LANGUAGE` (default `ASSISTANT_LANGUAGE`, else `Italian`; `off` = none: appended to Pi's system prompt as «Reply in the user's language (default: X); keep code, identifiers and commit messages in English.»). code-egress: `CODE_EGRESS_KEY_FILE`,
`CODE_LLM_UPSTREAM`, `CODE_LLM_KEY_FILE`, `CODE_PRIORITY_URL`, `CODE_PRIORITY_TOKEN_FILE`,
`CODE_PRIORITY_MAX_WAIT_S`, `CODE_LLAMA_SWAP_URL` (§90). code-docker-proxy: `DOCKER_PROXY_LISTEN` (`unix:///run/docker-proxy/docker.sock`
or `tcp://…`), `DOCKER_PROXY_UPSTREAM`, `DOCKER_PROXY_IMAGES`, `DOCKER_PROXY_NETWORKS`,
`DOCKER_PROXY_BIND_ROOTS` (host paths, = `CODE_HOST_ROOT`,`CODE_HOST_STATE_DIR`),
`DOCKER_PROXY_LABEL`, `DOCKER_PROXY_MAX_MEMORY/CPUS/PIDS` (≥ the runner's `CODE_SANDBOX_*`),
`DOCKER_PROXY_SOCKET_MODE/GID`, `DOCKER_PROXY_LOG_ALLOWED`; it refuses to start on an empty or
unsafe allowlist. brain-assist: `CODE_RUNNER_URL`, `CODE_RUNNER_TOKEN_FILE`,
`CODE_OWNERS`, `CODE_TOKEN_NAMES`, `CODE_STORE`, `CODE_PRIORITY_TOKEN_FILE`, `CODE_MODEL`, `MODEL_REGISTRY_FILE`,
`MODEL_PAID_USERS`, `MODEL_BYOK` (§73), `CODE_FORGE_HOSTS`, `CODE_FORGE_DEFAULT_URL`, `CODE_FORGE_DEFAULT_PUBLIC_URL`,
`CODE_GITHUB_API`, `CODE_GITHUB_WEB` (§25.13; tokens need `MCP_SECRET_KEY(_FILE)`). Manual end-to-end test (dev instances + throwaway clone, uses the GPU):
`code-runner/scripts/e2e_session.py` (docstring = setup).

### 25.12 Not in P1 (P2/P3 status in §25.10, §25.14, §25.15)
ERI Chat «Code» tab (Android + web: plan, steps, terminal pane, file list, per-hunk review) and
WS `attach {code_session_id}`; ask_user cards from the agent; memory before/after a session;
package mirrors during approved installs (Auto mode: opt-in registry egress, §25.16); sandbox
profiles (node, kotlin); OpenCode adapter; oracle-driven `eri-high` escalation; idle GC of
worktrees.

### 25.13 Forge connections: GitHub and Forgejo (2026-10-08, branch `feat/code-forge-connections`)
Where ERI Code may push. The owner pastes a token in the dashboard (Impostazioni → I miei
collegamenti → «ERI Code: GitHub e Forgejo»); everything else stays behind the phone approval.
- **Store** (`assist/code/forges.py`, table `code_connections` in `CODE_STORE`): provider
  `github` | `forgejo`, label, Forgejo `base_url` (what the SERVER calls, e.g. `http://forgejo:3000`)
  and `public_url` (links + remote matching, never fetched), token **Fernet-encrypted** with the MCP
  key (§19), `token_hint` (≤ 12 chars), login, last check. The API never returns the token.
- **Rules**: owner only (`CODE_OWNERS`); add/remove only from the dashboard identity
  (`web:<user>`, like `/v1/ops-devices`): a bearer token gets `403 code.web_only`. Test and
  list are allowed with the owner's token. SSRF guard on `base_url`: no credentials/query,
  `https` to public addresses only, unless the host is in `CODE_FORGE_HOSTS` (then http and
  private are fine); redirects are never followed. A connection is saved only if its test passes.
- **Test**: GitHub `GET {CODE_GITHUB_API}/user` (login, `kind` fine_grained|classic, scopes from
  `X-OAuth-Scopes` when classic, expiry from `github-authentication-token-expiration`); Forgejo
  `GET {base}/api/v1/user` (login).
- **Tokens to create**: GitHub fine-grained, selected repositories, Contents RW + Pull requests
  RW (+ Administration RW and «All repositories» only to create repos). Forgejo
  `write:repository` (+ `write:user` / `write:organization` only to create repos).
- **Targets**: the runner reports each session's remotes (`remotes [{name, url}]`, credentials
  stripped; also in `GET /v1/code/projects?details=true`); brain-assist matches their host to
  the connections (`push_targets [{connection_id, provider, remote, owner, repo, url}]` in the
  session and project rows). `pr` picks `connection_id` / `remote`, default `origin`, else the
  first match; with no connection at all, the runner's legacy token.
- **Approval**: kind `code`, action `pr` | `publish`; the payload holds the connection id and
  `owner/repo`, never the token. On approve brain-assist decrypts and sends code-runner
  `finish {…, forge: {provider, api_url, git_url, public_url, token, username, owner, repo,
  private}}` for that one call.
- **code-runner** (`code_runner/forges.py`): `git push <git_url>/<owner>/<repo>.git` with
  `http.<git_url>/.extraheader = Authorization: Basic …` in `GIT_CONFIG_*` env of that one
  process (never argv, remote URL, `.git/config` or a credential store); errors redacted.
  PR: GitHub `POST /repos/{o}/{r}/pulls {draft: true}`; Forgejo has no draft flag in
  `CreatePullRequestOption` → title prefixed `WIP: `. Repo creation: `/user/repos` or
  `/orgs/{org}/repos`, `private: true`, no auto-init; then `origin` = public URL. The sandbox
  egress is unchanged: only the runner talks to the forges.
- **Capabilities** for ERI Chat's Code UI: `GET /v1/code/capabilities` →
  `{providers: {github|forgejo: {connected, usable, push, pr, create_repo, pr_kind: draft|wip,
  connections[{id, label, login, web_url}]}}, can_manage, finish_actions: {worktree: [keep,
  discard, pr], new: [keep, discard, publish], direct: [keep, discard]}}`.

### 25.14 ERI Code P3: memory, hardening, notifications (2026-10-08, branch `feat/code-p3`)
**Project memory, before** (`assist/code/memory.py`). brain-assist — never the sandbox: no new
egress, no credential inside it — builds a short context block for the first prompt of a session:
the last summaries of ERI Code sessions on the same project (local store), ERI Brain
coding journal for the project (`GET mem0-api /v1/sessions/?project=<slug>`, other clients such
as Claude Code; `NON_CODING_SOURCE_UIS` excluded), the project doc
(`/v1/knowledge/project-doc/<slug>`, SiYuan attributes stripped), the code graph
(`query_graph(repo, task)` on the eri-coding MCP, `CODE_MEMORY_MCP_URL` +
`CODE_MEMORY_MCP_TOKEN_FILE`, optional) and agentmemory lessons for the task
(`CODE_AGENTMEMORY_URL` `/agentmemory/smart-search`, optional). Every source is best effort
(`CODE_MEMORY_TIMEOUT_S`, default 4 s); the block is capped (`CODE_MEMORY_CHARS` 5000, runner
`CODE_CONTEXT_CHARS` 6000). The runner stores it in the session dir (`context.md`, never in the
event stream nor in `user_message`) and prepends it to the FIRST prompt only, framed as
background («the files in /work are the truth»). Event `context {sessions, graph, lessons, doc,
chars}`; session field `memory`. `CODE_MEMORY=0` = off. Project slug = folder name, lowercased.

**Project memory, after.** When a session is closed (keep / discard / pr / publish) a
deterministic summary (task, outcome, agent's last answer, files from the runner's `finished.files`,
branch@commit, PR/repo link, LLM calls and tokens, cost if paid — no LLM call) is stored on the
session (`summary`), added to the history conversation and posted to the coding journal
(`POST mem0-api /v1/sessions/ {project, summary, files_changed, tags: [eri-code], user_id,
source_ui: eri-code, session_id}`), as the Claude Code SessionEnd hook does
(`CODE_MEMORY_JOURNAL=0` = off). The next session on the project gets it back in its context.

**Hardening (code-runner).**
- *Restart*: a runner restart turns running sessions into `done {status: interrupted,
  error_code: runner.restart}` + `status idle`, `resumable: true` (the Pi session survives in the
  agent dir: `POST …/resume` continues it). Leftover sandboxes are killed at startup and then
  **reconciled every `CODE_RECONCILE_S` (300 s)**: a labelled container that no live run, check
  or selftest owns is killed (listed through code-docker-proxy, which only shows labelled
  containers; a Docker error never counts as "no containers"). A session whose folder vanished
  shows `error.code = workspace.missing`. brain-assist's watchers resume from the last seq after
  its own restart (P1) and deliver the `interrupted` notification.
- *Queue*: `status queued {position, length}`, no duplicate events; session field `queue`.
  **Fairness**: follow-ups queued while a session waited (approval, queue) run in the same
  container only if nobody waits for the slot; otherwise the run ends with `done {more: true}`
  and the follow-ups queue again behind the others (brain-assist keeps watching on `more`).
- *Budget display*: `usage` events carry `prompt_llm_calls`, `prompt_elapsed_s` (approval waits
  excluded) and `budget {wall_s, max_llm_calls}`; session field `budget`; `done` carries
  `usage_by_model` and `elapsed_s`.
- *Errors*: `done.error_code` and session `error {code, message}`: `engine.exit`,
  `sandbox.network`, `sandbox.start`, `disk.low`, `workspace.missing`, `runner.restart`,
  `budget.calls`, `budget.wall`, `stall`, `loop`, `model.error` (the provider answered with an
  error and no text). HTTP: `code.disk_low` 507, `code.budget_exceeded` 402 (+ the P1/P2 codes).
- *Disk guard*: no session is created and no run starts while the projects share has less than
  `CODE_MIN_FREE_GB` (10) or `CODE_MIN_FREE_PCT` (3 %) free (`/health` shows `disk`).
- *Stale worktrees* (`CODE_WORKTREE_GC_DAYS`, default 14, 0 = off; every `CODE_GC_INTERVAL_S`):
  idle worktree sessions untouched for N days. Uncommitted changes → never touched
  (`skip_dirty`); commits no remote has → worktree removed, **branch kept** (`park`; the next
  message restores the worktree from the branch: event `workspace {state: parked|restored}`);
  nothing unpushed → worktree + branch removed, session discarded (`delete`). A parked branch
  with unpushed commits is deleted only with a **phone approval** (`needs_approval`):
  `GET /v1/code/maintenance` (disk, gc state, stale rows), `POST /v1/code/maintenance/gc
  {delete_branches: [ids]}` → the safe part at once + an approval of kind `code` (action `gc`)
  for the branch deletions. Runner: `GET /maintenance`, `POST /maintenance/gc {days?,
  delete_branches?, dry_run?}`, `POST /maintenance/reconcile`.

**Notifications.** End of a run (when no client is attached): title by outcome (done / stopped
(reason) / interrupted by a restart), body = session title, the answer or the error, files,
check result, duration, LLM calls, cost when paid, and «open the session to resume» on failures;
`deep_link brain://code/<id>`. Approval pushes of a Code tool carry `approval.open_link =
brain://code/<id>` (new optional field of `approvals.create_custom`). Android: a `brain://code/…`
notification has «Apri» (hands off to the chat app); an approval request with `open_link` has
«Apri» next to «Nega» / «Approva» («Approva» still goes through the biometric
ApprovalActivity; only approver phones receive approval pushes, as before).

**Clients.** ERI Chat (Android) and the web chat show queue position, the budget bar, cost and
the «a pagamento» badge, the context chip, the parked note, the summary, localized error codes
with «Riprendi» when `resumable`; the web chat has a «Manutenzione» panel (disk, stale
worktrees, «Pulisci ora»).

### 25.15 Paid API models through LiteLLM (2026-10-08, branch `feat/code-p3`)
`assist/paid_models.py`. Local models stay the default everywhere (`defaults.*` may not name a
paid model: refused by the registry); a paid model is used only when picked explicitly (chat
model selector, Code executor/planner picker) by a user of `MODEL_PAID_USERS` (default
`CODE_OWNERS`).
- **Routing: LiteLLM, not a direct provider path.** Every client already talks to LiteLLM —
  the chat orchestrator, and Code through code-egress, whose only upstream must stay one LLM
  proxy (no provider key in the egress container). LiteLLM translates to each provider's API,
  records spend and enforces a per-deployment budget. So brain-assist registers each model with
  `POST {LITELLM_ADMIN_URL}/model/new` (`model_name = <kind>/<upstream>`, `litellm_params
  {model, api_key, max_budget = provider monthly budget, budget_duration: 30d,
  input/output_cost_per_token}`, `model_info {id, eri_paid}`) and removes it with
  `/model/delete`. Needs an admin key (`LITELLM_ADMIN_KEY(_FILE)`, not the chat's
  `LITELLM_KEY`) and LiteLLM with a database and `STORE_MODEL_IN_DB=True`; a refusal stores
  nothing (502 `models.litellm`).
- **Keys**: added from the dashboard identity only (`web:<user>`; bearer → 403
  `models.web_only`), tested first against the provider (Anthropic `GET /v1/models`, OpenAI
  `GET /v1/models`, OpenRouter `GET /api/v1/key`; 422 `models.key_invalid`), stored
  Fernet-encrypted with the MCP key, `key_hint` = last 4 characters, never returned.
- **Store** (`PAID_MODELS_STORE`): `paid_providers {kind, label, monthly_budget, currency}`,
  `paid_models {id, upstream, uses, code_roles, cost per Mtok, enabled, synced}`,
  `paid_usage {user, model, source chat|code, ref (conversation / session id), tokens, amount}`.
  `model_registry.load()` merges the models as `paid` LiteLLM models (provider `paid-<id>`,
  `cost_note` with the price); a model not registered in LiteLLM is listed `available: false`.
- **Spend**: estimated from the registry price (cache discounts ignored: an upper bound). Chat:
  every paid turn records its tokens and answers with `timings.paid {model, input, output, cost,
  currency}` (kept in the history). Code: on each `done` brain-assist records the delta of the
  runner's `usage_by_model` (input + cache_read, output); session fields `paid`, `cost`.
  Before a paid chat turn / Code session / Code message the provider's month spend is checked
  against its `monthly_budget`: 402 `models.budget_exceeded` (chat) / `code.budget_exceeded`.
- **API** (`/v1/models/paid`, paid users): `GET` (providers with `spent_month`, models, kinds,
  `can_manage`, `litellm {manageable, problem}`), web only: `POST /providers`, `DELETE
  /providers/{id}`, `GET /providers/{id}/catalog` (OpenRouter includes prices), `POST /models`
  (cost required: 422 `models.cost_required`), `PATCH /models/{id}` (enabled, label, cost —
  a new price re-registers the deployment), `DELETE /models/{id}`; `GET /usage?ref=&days=`.
  `GET /v1/models/registry?use=chat|code` lists them for the paid users.
- **Clients**: the chat composer has a model selector («Automatico» + registry chat models;
  paid ones badged «a pagamento» with the price, and a confirmation with the cost note before
  the first paid turn of each conversation; an explicit model overrides «Ragiona»); the Code
  pickers show the badge and price; the dashboard has the «Modelli API a pagamento» card next to
  the forge card.
- **Since §73** the store is per person and per work space (bring your own key); new model ids
  are `<provider id>/<upstream>`.


### 25.16 Session modes: Classic, Plan, Task, Auto (2026-10-09, branch `feat/code-modes`)
> Superseded by §25.22 (four modes): Task is an option of Plan, Auto is Semi-auto; the pipeline below is unchanged.

Claude-Code-style modes, chosen in «New session» (`session_mode`, default `classic`); the planning modes use
**OpenSpec** (`@fission-ai/openspec`, MIT, pinned 1.14.1 in `code-sandbox`; workflow propose → apply → verify →
archive). Logic: `code-runner/code_runner/modes.py` (pure), `openspec.py`, `sessions.py`; prompts in
`code_runner/prompts/` (a compact translation of OpenSpec's Pi prompts `opsx-{propose,apply,verify,archive}`).
| Mode | What happens | Approvals |
|---|---|---|
| `classic` (Classico) | today's behaviour (§25.6) | `ask` → phone |
| `plan` (Piano) | read-only exploration → OpenSpec change (proposal, delta specs, design, tasks) → **owner review** (Approva / Chiedi modifiche with feedback → revise / Rifiuta) → task by task → verify → archive | while planning nothing can be changed; then as classic |
| `task` (Compiti) | light proposal + tasks.md, shown at once, executed in sequence **without** an approval stop; checkpoint commit after each task; the first failure stops and asks | as classic |
| `auto` («usa con cautela») | classic, but `ask` rules whose scope is the workspace are approved by the runner | phone only for `external` scope: push/fetch/clone, PR/forge CLI, package **publish**, deletes outside the workspace; deny list unchanged; `direct` start and finish `pr`/`publish` unchanged |
- **Strictness** (the workflow; the approvals switch both ways since §25.17): auto (0) < classic = task (1) < plan (2). `POST …/mode {session_mode, openspec_init?}` only to a
  strictly stricter mode (409 `code.mode_not_stricter`); immediate for the policy; to plan/task only when idle
  (409 `code.mode_busy`). Event `mode {from, to}`.
- **OpenSpec in the project**: `openspec/` is created (`openspec init --tools none`) ONLY with the owner's consent
  (`openspec_init: true`, a checkbox in the client; required when `GET /v1/code/projects?details=true` says
  `openspec: false`, and for `new` projects; 422 `code.openspec_consent` otherwise); never in classic/auto. Plan/Task
  need a git workspace (`worktree`/`new`; `direct` → 422 `code.mode_workspace`). The runner — not the agent — runs
  `init`, `new change <name>` (name from the title, unique), `validate --strict --json` and `archive -y --json`, in a
  throwaway sandbox with `--network none` on the workspace (container `eri-code-openspec-<sid>`, same proxy rules
  as the check). The agent only reads `openspec instructions/status/list/show/validate`. Archive success is read
  from the folder (`changes/archive/<date>-<name>`), not only from stdout. If the project already has
  `openspec/specs`, **every mode** gets their index (capability + requirement titles) in the first prompt.
- **Plan state machine** (`plan.state`): `exploring → proposed → (revising → proposed)* → approved → applying ⇄
  blocked → verifying → archived | failed (→ applying → verifying)`, plus `rejected`; `archived`/`rejected` + a new
  message = a new cycle (new change). Invalid transitions raise (409 `code.plan_state`). Task mode goes
  `exploring → applying` directly.
- **Read-only before approval (MUST)**: while `exploring`/`revising` (phase `plan`) and during the agent review
  (phase `verify`) the policy allows `read/grep/find/ls`, `write/edit` only under `/work/openspec/changes/<change>/`
  (nothing in `verify`), and `bash` only when EVERY part of the command is a known read-only program (ls, cat,
  rg/grep, find/fd without exec/delete, git status/diff/log/show/…, `openspec list|show|status|instructions|validate`…)
  with no redirection to a file, no `$(…)`/backticks, no writing flags. Everything else (edits, installs, network,
  tests) is **denied** (not asked) with «Plan mode: read-only until the owner approves the plan».
- **Apply**: the runner feeds the unchecked tasks of `tasks.md` one prompt each (same container), tells the agent to
  tick `- [x]`, ticks it itself when the agent forgot, and stops at the first failure (run outcome ≠ ok, or an
  answer starting `BLOCKED:`) → `blocked` with `plan.error {code: plan.task_blocked|plan.task_failed, task,
  message}`; a message (guidance) or «Riprendi» retries that task. Task mode commits after each task
  (`ERI Code task <id>: …`, event `checkpoint {task, commit}`) and after the archive. At most
  `CODE_PLAN_MAX_TASKS` (60) per run.
- **Verify**: the session's check command (if any) + `openspec validate <change> --strict` + (Plan mode,
  `CODE_PLAN_AGENT_VERIFY=1`) an agent review, read-only, whose first line must be `VERDICT: PASS|CRITICAL`
  (OpenSpec's verify: completeness, correctness, coherence). All fine → `archive` → `archived` (`archived_as`,
  specs merged into `openspec/specs`). Otherwise `failed` with `plan.error.message` and `plan.verify {check,
  validate, review}`; a message = a fix prompt, then verify again.
- **Auto caps** (per session, hard): `CODE_AUTO_MAX_WALL_S` (10800 since §97, was 3600; agent time, approval waits excluded),
  `CODE_AUTO_MAX_LLM_CALLS` (500, was 200; «+1 h» extends them, §97.3), `CODE_AUTO_MAX_FAILURES` (6 failed tool calls in a row) → abort, `done {status:
  cap, error_code: auto.cap_wall|auto.cap_calls|auto.cap_failures}`; brain-assist always pushes a cap stop (even
  with a client attached). Auto-approved actions: `approval_resolved {auto: true}` + a step `auto_approved`
  (audit in the timeline). Session field `auto {caps, used}`. Creating an Auto session needs
  `auto_confirmed: true` (the client's confirm step; 422 `code.auto_confirm`). Custom policy rules
  (`CODE_POLICY_FILE`) take `"scope": "workspace"|"external"`; without a scope they are `external`.
- **Package registries in Auto (decision)**: the sandbox egress stays LLM-only by default. Opt-in, two switches:
  `CODE_REGISTRY_EGRESS=1` on code-egress and `CODE_AUTO_REGISTRY_EGRESS=1` on the runner. Then Auto sessions only
  get a token claim `reg` and pip/npm config files in the agent dir (`PIP_CONFIG_FILE`, `NPM_CONFIG_USERCONFIG`,
  never env secrets) pointing at code-egress `/registry/pypi/simple|files/…` and `/registry/npm/…`, which proxy
  **GET/HEAD only** to `CODE_REGISTRY_PYPI` / `CODE_REGISTRY_PYPI_FILES` / `CODE_REGISTRY_NPM` (pypi.org,
  files.pythonhosted.org, registry.npmjs.org), rewrite file/tarball URLs back to the proxy, refuse npm's `-/` API
  (login, search, audit) and every upload/publish method. Installs land in the workspace or `/tmp` (read-only root
  fs). Classic/Plan/Task sessions never get the claim.
- **API** (owner only): `POST /v1/code/sessions {…, session_mode, openspec_init, auto_confirmed}`;
  `GET /v1/code/sessions/{id}/plan` → `{plan, session_mode, docs {change, path, proposal, design, tasks, specs
  [{path, text}], skip_specs}}`; `POST …/plan/review {action: approve|revise|reject, feedback}` (only `proposed`,
  Plan mode; revise needs feedback); `POST …/mode`. Session fields `session_mode`, `plan {state, change, revision,
  current, error, verify, validation, archived_as, light, init, done, total, tasks[{id, text, done, section}]}`,
  `auto`; list rows `session_mode`, `plan_state`. Runner errors are mapped to `code.<runner code>`
  (`code.plan_state`, `code.mode_busy`, …). A message in Plan/Task mode = the next pipeline step (proposed →
  revise feedback; blocked → guidance; failed → fix; archived/rejected → new plan).
- **Events** (§25.5 +): `plan {plan}` on every change, `step {kind: task, id: task-<id>, name, text, status}`,
  `step {kind: auto_approved, name, args, text}`, `checkpoint`, `mode`, `plan_review {action, feedback}`; `done`
  carries `plan` (without tasks) and `auto`. History: a plan ready for review is an assistant message; reviews are
  user messages; notifications by plan state («piano pronto da rivedere», «si è fermato al compito 1.2»,
  «verifica del piano fallita», «ha completato il piano»).
- **Clients**: mode picker in New session (Auto with warning + confirm, OpenSpec consent checkbox), mode badge +
  «Cambia modalità» (stricter only) in the header, a «Piano» tab (state, progress, ✓ per task, proposal/design/
  tasks/specs, verify results, Approva / Chiedi modifiche / Rifiuta), task and auto-approved rows in the timeline.
- **Configuration** (runner): `CODE_AUTO_MAX_WALL_S`, `CODE_AUTO_MAX_LLM_CALLS`, `CODE_AUTO_MAX_FAILURES`,
  `CODE_AUTO_REGISTRY_EGRESS`, `CODE_PLAN_AGENT_VERIFY`, `CODE_OPENSPEC_TIMEOUT_S` (120), `CODE_PLAN_MAX_TASKS`;
  (egress) `CODE_REGISTRY_EGRESS`, `CODE_REGISTRY_PYPI`, `CODE_REGISTRY_PYPI_FILES`, `CODE_REGISTRY_NPM`. The
  docker proxy needs no change (the OpenSpec container is a check-like `--network none` sandbox).

### 25.17 Permission modes: Chiedi, Auto, Plan, Bypass, switchable mid-session (2026-10-15, branch `feat/code-approval-modes`)
> Superseded by §25.22: the permission axis is merged into one mode (Ask → Classic, Auto → Semi-auto, Plan → Plan, Bypass → Full-auto); one capability set, a per-mode ask list.


The owner asked for Claude Code's Shift+Tab: switch who approves the agent's actions from the chat, while the
session is open (also while the agent works), on the web and on Android. `session_mode` (§25.16) stays the
*workflow* (classic · OpenSpec plan · task) and could only become stricter. The new **`permission_mode`** is the
*approvals* axis, switchable both ways. Logic: `code_runner/modes.py` (`PERMISSION_MODES`, `perm_of`),
`sessions.py` (`set_permission`, `_decide`, `_host`), `policy.py` (scopes), `readonly.py` (§27.8).

| Mode | Sandbox tools | Host tools (`server` project, §27) |
|---|---|---|
| `ask` (Chiedi, default) | policy `allow` → runs; `ask` → phone, **except a provably read-only command** (`readonly.classify`: `git remote -v`, `grep -rn curl .`) → runs, logged «auto (sola lettura)» | `host_ls`/`host_read` instant; a denylisted path asks; `host_exec` read-only → runs (logged); anything else asks; `host_write` asks |
| `auto` (Auto) | + `ask` rules of scope `workspace` approved by the runner (package installs, `git commit`, network tools that have no network anyway); scope `destructive` (`git reset --hard`, `clean -f`, `checkout --`, `rebase`, `filter-branch`) and `external` (push/fetch/clone, forge CLI, publish, `rm` outside the workspace) → phone | **unchanged from `ask`**: every host write and every command that is not read-only asks. The clients say so in the chip menu and in the confirmation |
| `plan` (Plan) | read-only: `read/grep/find/ls`, graph tools, `bash` only when read-only; edits and other commands are **denied** (not asked) with «Plan mode: read-only…» (an OpenSpec planning phase may still write its own change folder) | reads as in `ask`; `host_exec` read-only runs; other execs and `host_write` are refused |
| `bypass` (Bypass) | every `ask` approved by the runner | **never**: refused (`409 code.permission_bypass`) when the session has the host tools |

- **Always, in every mode**: the deny list (`docker`, `sudo`, `ssh`, writes outside `/work`…), the loop guard, the
  Auto caps (they apply to `auto` and `bypass`), the session-level approvals (direct start, draft PR, publish),
  the work-space rules (§55: approvals go to the driver; the agents' ticket policy of §66 is a separate gate).
- **Bypass** exists only when the operator sets `CODE_PERMISSION_BYPASS=1` on the runner, and even then never with
  host tools (root on the server: one prompt injection = a root command nobody saw), never on a `direct` folder
  (edited in place, no branch to throw away, the snapshot is size-capped), never in a work space (shared
  repositories, another person may drive). Each session lists what it offers: `permission_modes`.
- **Switching** (`POST /v1/code/sessions/{id}/mode {permission_mode, confirmed?}`, runner `POST
  /sessions/{id}/permission`): any time the session is not closed (running, waiting, idle); effective from the
  **next tool call** (a pending approval stays pending). Looser Auto/Bypass need `confirmed: true` (the clients'
  confirmation; `422 code.permission_confirm`). The person who switches becomes the driver (§55). Only the person
  can switch: the agent has no tool for it. Errors: `code.permission_invalid`, `code.permission_confirm`,
  `code.permission_bypass`, `code.mode_field` (send `session_mode` **or** `permission_mode`).
- **Timeline**: runner events `permission_mode {from, to}` and `step {kind: permission_mode, mode, text}`;
  brain-assist adds a user message «Modalità: Auto» (`permission_switched`) to the conversation. The agent learns
  the mode from a one-line note in front of its next prompt (always in Plan, once after any switch).
- **Creation**: `POST /v1/code/sessions {…, permission_mode?}` (`auto`/`bypass` need `auto_confirmed`). The older
  `session_mode: auto` is read as `classic` + permission `auto`; switching the permission of such a session turns
  its `session_mode` into `classic` (event `mode {from: auto, to: classic}`).
- **Session fields**: `permission_mode`, `permission_modes`, `host_tools`.
- **Clients**: a chip at the left of the code composer («Chiedi ▾», amber for Auto/Bypass, lilac for Plan) opens
  a menu of the offered modes with one line each; Auto/Bypass ask for confirmation; on a session with host tools
  the Auto line and the confirmation add «Sul server ogni scrittura e ogni comando che non sia di sola lettura
  chiede sempre la tua approvazione». Timeline rows: «Modalità: Plan», «auto (sola lettura): <command>».

### 25.18 Uploaded files: photos and plans from the phone (2026-10-18, branch `feat/eri-code-chat-ux`)

The owner sends ERI Code a bug screenshot or a plan file, like on Pi Web. The file travels phone →
brain-assist → code-runner and lands in the session's workspace at **`.uploads/`**, where the agent reads
it with its normal read tool (Pi's `read` sends images to the model natively).

- **Storage** (`code_runner/sessions.py`, `workspace.py`): `store_file(sid, name, data)` writes raw bytes
  to `.uploads/<name>` in the session's workspace. The name is sanitized (`[A-Za-z0-9]` first, then
  `[A-Za-z0-9 ._\-]`, ≤ 191 chars — traversal collapses to its basename and lands inside `.uploads`).
  Caps: 25 MB per file, 100 MB per session, 10 attachments per message. The same name **overwrites**
  ("the updated plan").
- **Git** (`workspace.exclude_uploads`): `.uploads/` is appended idempotently to the repository's
  `info/exclude` — the *common* git dir (a linked worktree's own `info/exclude` is not honoured by git).
  No `.gitignore` change: the agent never sees it, the tree stays clean, the files are never part of a
  diff, and the exclusion survives across turns.
- **Message flow**: `POST /sessions/{sid}/message` accepts `attachments: [names]` (≤ 10). Each name must
  already be in `.uploads` (`404 code.file_missing` otherwise). The `user_message` event keeps the
  original text and carries `attachments: [{name, image, size}]`; the engine-facing prompt gets a short
  note listing `.uploads/<name>` ("Read them with your read tool — images reach the model"). The first
  message's title and task stay the raw text.
- **Runner API**: `POST /sessions/{sid}/files` (raw bytes, name in `X-File-Name`) and
  `GET /sessions/{sid}/files/{name}` (the bytes back, with the guessed content type, so the phone can
  show the images in the chat). A closed session refuses uploads (`409`).
- **brain-assist** (`assist/code/routes.py`, `service.py`): the two endpoints are proxied
  (`runner_bytes` for the raw body, `runner_file` for the download) behind the owner check, and the
  session must not be closed or waiting for approval. A message with `attachments` passes the names to
  the runner — the body only gains an `attachments` key when it is non-empty, so a message without
  files is byte-identical to before (the §55 golden holds). The attachment metadata (name, mime, kind
  image/file) is stored on the history message through the store's `attachments` table (as voice
  attachments), so a reopened conversation still shows what was sent.
- **App** (`app-chat`): the composer gets an attach button (document picker) and a row of pending chips
  (a thumbnail for images, decoded natively with `BitmapFactory`, no new dependency). Send uploads the
  pending files first, then sends the message with their names; a files-only message is sent as
  "(allegati)". User bubbles render the sent attachments: images via `GET …/files/{name}`, files as a
  chip. Cap of 10 pending files, matching the server.

### 25.19 Compact session header and anchored scroll (2026-10-18, branch `feat/eri-code-chat-ux`)

The session screen had three header lines (large top bar + chip row + a `SessionInfo` block) before any
content, and the activity pane scrolled back to the top on recomposition. Per the approved mockup:

- **One compact bar** (`PageTopBar`, `large = false`): back, the session title, the context ring (its
  colour shows the context usage, so the `ContextChip` in `SessionInfo` is gone) and the trash. The chip
  row keeps only the state that matters while working — status, reconnecting, paid, private, and
  `model · branch` in monospace, horizontally scrollable. The cost/auto/budget/parked lines stay in
  `SessionInfo`.
- **Anchored scroll**: the pane polls its layout (~120 ms) and remembers whether the user is at the
  bottom (`pinned`, saveable across recomposition). New items scroll into view **only while pinned**;
  the moment the user scrolls up, the pane stops following and stays where they left it — no more
  jump to the top, no more drag back down after the stream resumes.

### 25.20 Stop is not an error (2026-10-25, branch `fix/code-runner-33-31-34`)

Pressing **Stop** (`POST /sessions/{id}/abort`) aborts the engine's streaming request. Pi then
reports a provider error («Request aborted»), which used to become `error_code: model.error`: the
app showed a red «the model returned an error» card, and in Auto the aborted bash command counted
as a failed tool call («errori 4/6»).

- While a stop is in progress (the user's, or the runner's own abort for a budget), a model error
  is not recorded: a timeout keeps `budget.wall`, a stall `stall`.
- A user stop ends with `done {status: "aborted", stopped_by: "user"}` and **no** `error` /
  `error_code`, preceded by an event `stopped {by: "user"}`; the session stays resumable.
- A tool call that fails because of the stop is a step with `status: error`, `interrupted: true`,
  `error: "interrupted"`, and does not count in the Auto failures cap.
- The live activity does not switch to `model_error` during a stop.
- Real provider errors (5xx, timeouts without a stop) are unchanged: `model.error` with the reason.
- App: the outcome line says «Fermata da te · Riprendi o scrivi un nuovo messaggio» in a neutral
  colour, with no error card.

### 25.21 Images in ERI Code: models that see (2026-10-25, branch `fix/code-runner-33-31-34`)

Pi was told that every model is text-only (`"input": ["text"]` hard-coded), so a screenshot was
refused («the model does not accept images») and the agent tried to install an OCR in the sandbox.
The `vision` flag tells Pi which models can ingest images:

- **Registry field**: `Model.vision` (bool, default false). Set `"vision": true` in a registry file model entry, or list the model ID / upstream name in env `MODEL_VISION_IDS` (comma list, case-insensitive).
- **models.json**: Pi's config sets `"input": ["text", "image"]` when a model has `vision: true`, else `["text"]` only. The settings.json dict adds `"images": {"autoResize": true}` — Pi resizes images to at most 2000×2000 px before sending.
- **System prompt**: all models get a stable `VISION_NOTE` appended (same bytes every run, so the prompt cache holds): "Images: when the user shares a screenshot or a photo (files under .uploads/), open it with your read tool and look at it; the image reaches you when this model sees images. Never install OCR packages …or other tools to read an image: if you cannot see it, say so and ask the user to switch to a model that sees images or to paste the text." The note is independent of model capability.
- **Attachment note**: `Manager._attachment_note()` gets a `vision` parameter. When `vision: false` AND attachments include images, the note says: "[Files uploaded with this message, in the workspace: {names}. The current model cannot see images: do not try OCR or install packages to read them; tell the user to switch to a model that sees images, or ask them to paste the text.]" Otherwise the usual: "Read them with your read tool — images reach the model."
- **Egress limits**: code-egress now checks images in request bodies (before sending to LiteLLM):
  - `CODE_EGRESS_MAX_BODY_MB` (default 32 MB): total request size.
  - `CODE_EGRESS_MAX_IMAGE_MB` (default 8 MB): max per-image size (base64 decoded).
  - `CODE_EGRESS_MAX_IMAGES` (default 20): max number of image URLs in `messages[*].content[*].image_url` (list parts only).
  - On violation: HTTP 413 `egress.image_too_big` with a reason string ("image too large (X MB > Y MB): resize it before sending" or "too many images in one request (N > M)").
- **Fallback not yet implemented**: a non-vision session that receives an image cannot yet fall back to describing it with another model. The note tells the user to switch models or paste the text.

### 25.22 Four modes: Classic, Plan, Semi-auto, Full-auto — one capability set, a per-mode ask list (2026-10-26, branch `fix/code-fewer-asks`, ticket #42)

The owner: «in Auto there should be no limits, and approvals none or very few», then (26/10) «I want to be able to do
everything in ERI Code, like with Pi, in an intelligent way»: Classic, Semi-auto and Full-auto have **exactly the same
capabilities**; the only difference is which actions wait for a tap. The two axes of §25.16 (`session_mode`) and §25.17
(`permission_mode`) become one choice, `code_mode`, switchable mid-session. Logic: code-runner `modes.py` (`CODE_MODES`,
`migrate`, `code_mode_of`, `perm_of`), `asklist.py` (new: the categories and the ask lists), `fullauto.py` (new: the
category of a server command), `autorules.py`, `workspace.py` (`snapshot`, `push_to`), `hostops.py` (`.bak` of config
files), `hostd.py`, `sessions.py` (`set_mode`, `set_legacy_mode`, `_initial_mode`, `_decide`, `_category`, `_execute`,
`_risky`, `_host`, `_forge`, `_runner_push`, `_auto_cap`), `config.py`, `api.py`; brain-assist `code/routes.py`,
`code/service.py`, `code/texts.py`, `tickets/eri_work.py`; dashboard `js/chat/code.js`, `code-ui.js`; Android `core:model`,
`core:network`, `app-chat`.

**One capability set** (every mode but Plan's read-only phase): the server tools are on from the start in every personal
session of a person who may use them (§27.9's on-request rules; never from the start in a work space, §55 —
there only on request, §143) — no «turn server access on»
step; network, installs, MCP tools, child agents; push of any branch, PR and merge (performed by the runner with its
credential, §83.3).

**The ask lists** (`asklist.verdict(mode, category)`): every action that is not plainly free (reads, local work, provably
read-only commands, `git fetch`/`pull`) gets a category:

| Category | Classic | Semi-auto | Full-auto |
|---|---|---|---|
| `local` (workspace-scoped rule, default regime) | – | – | – |
| `sandbox_risky` (installs, network, inline code, forge CLI, publish, unknown tool, sandbox reads of /proc · /run) · `child_agent` · `mcp_write` · `delete_outside` (rm outside /work) · `git_rewrite` (reset --hard, clean -f, rebase…) | ask | – | – |
| `push_branch` (any branch but the default) · `merge_other` · `host_write` · `host_exec` · `exfil_known` (after a private read, to a forge, a registry, a remote of the repo or `CODE_KNOWN_HOSTS`) | ask | – | – |
| `push_default` (main/master/the default; a push the runner cannot parse) · `force_push` · `merge_default` · `host_destructive` · `host_unchecked` · `host_boot` · `host_protected_read` | ask | ask | – |
| `exfil_unknown` (after a private read, to any other host, or a request whose destination cannot be read: inline code) | ask | ask | ask |
| `dependency` (stop / restart / recreate / delete one of `CODE_PROTECTED_CONTAINERS`: code-runner, code-hostd, code-egress, code-docker-proxy, brain-assist, llama-swap, litellm by default — add ERI's database there) | ask | ask | **refused**: «propose it instead» |

Plan: read-only until the plan is approved (§25.16), then its tasks run with Classic's list; without a git workspace /
OpenSpec (and no consent to create it) the read-only flavour. Option `plan_tasks` «run the tasks one by one» = the old
Task mode. Server-command categories (`fullauto.host_exec_class`): `host_destructive` = `rm`/`rmdir`/`unlink`/`shred`/
`truncate`, `find -delete/-exec`, `dd`/`mkfs`/partitioning, `reboot`/`shutdown`/`systemctl reboot`, `git clean|reset
--hard|push…` on the server, `docker`/`podman`/`docker-compose` `rm`/`rmi`/`down`/`prune`, a redirection to a device;
`host_unchecked` = what the check cannot see through (substitutions, `$VAR`, here-documents, `eval`/`xargs`, inline
interpreter code, a shell reading a pipe); `host_boot` = anything under `/boot`; `host_protected_read` = the secrets
denylist. A guard against mistakes and obvious injections, not a sandbox. code-hostd checks every approval id the mode
gives by itself (`semiauto:…`, `fullauto:…`) against the same list (defence in depth).

**Automatic safety, in every mode** (instead of approvals):
- before a history rewrite in the workspace (`git_rewrite`): a snapshot of the whole working tree (tracked, changed and
  untracked, not ignored) as a commit under `refs/eri/snapshots/<time>-<sha>` (private index, nothing touched); if it
  fails, an automatic approval falls back to the phone;
- a force push first fetches the remote branch into `refs/eri/backups/<branch>/<time>`, pushes it as the tag
  `eri-backup/<branch>/<time>`, then pushes with a lease on exactly that commit; the agent is told where the backup is;
- `host_write`: `.bak-<date>` and the same inode for compose files and every config file (`hostops.CONFIG_RX`: yaml,
  json, toml, ini, conf, env, xml, service…, Caddyfile, Dockerfile);
- the audit: every action approved by the mode is an `auto_approved` step (with the snapshot ref), every risky action
  that ran is logged and listed in `done.risky [{at, category, tool, what, how: auto|approved|rule, safety}]` — the
  end-of-run summary (brain-assist adds it to the conversation); a destructive server command that ran without a tap
  emits `risky_action {category, tool, what, why}` and brain-assist pushes it at once; every merge is in `merges.log`.
- the fixed protections stay in every mode: the sandbox deny list (`docker`, `sudo`, `ssh`…), no credential in the
  sandbox, push only through the runner, the privacy guard on every pushed commit and PR text, no `docker … prune` /
  mount from the server tools.

**Full-auto availability**: the operator's opt-in `CODE_PERMISSION_BYPASS=1` (the old Bypass gate), never on a `direct`
folder (409 `code.mode_full_auto`); available in work spaces too since §134; server tools allowed. **Entering it needs one phone
approval** for the session: brain-assist runs a `dry_run`, asks the phone (approval `code`/`full_auto`), answers
`{status: approval_pending, approval_id}`, and on «Approva» switches the runner with `approval_id` (403
`mode.full_auto_approval` without one; recorded in `meta.full_auto`). Creating a session in Full-auto creates it in
Semi-auto and asks the same approval (`full_auto: {status, approval_id | reason}`).

**Switching** (`POST /v1/code/sessions/{id}/mode {code_mode, plan_tasks?, openspec_init?, confirmed?}`; runner `POST
/sessions/{id}/mode {code_mode, plan_tasks?, openspec_init?, confirmed?, approval_id?, dry_run?, by?}`): any direction,
any time the session is not closed, effective from the next tool call; entering or leaving the OpenSpec pipeline needs an
idle session (409 `code.mode_busy`); Semi-auto from Classic/Plan needs `confirmed` (422 `code.mode_confirm`); leaving
Full-auto is free. Events `mode {from, to, code_mode, session_mode}` and the timeline step `permission_mode {mode, text}`;
the agent learns the mode from a note in front of its next prompt.

**Limits**: `CODE_AUTO_MAX_WALL_S` / `CODE_AUTO_MAX_LLM_CALLS` default **0 = no cap** (an operator may set one: `done
{status: cap}`; «+1 h» never turns «no cap» into a cap); per prompt `CODE_WALL_S` 86400 (a 24 h safety net) and
`CODE_MAX_LLM_CALLS` 100000. `CODE_AUTO_MAX_FAILURES` (6 failed tool calls in a row) **pauses**: `done {status: paused,
error_code: auto.paused_failures, error}`, the session is idle, the counter restarts with the next message; clients show
«In pausa dopo 6 errori di fila» + «Riprendi»; brain-assist always pushes it.

**Migration and compatibility**: session files and rows saved before #42 are read with `migrate(session_mode,
permission_mode)`: plan/task → Plan (workflow kept), bypass → Full-auto, auto (either axis) → Semi-auto, permission plan
→ Plan (read-only flavour), else Classic. The APIs still accept the old values (runner `POST /sessions {session_mode,
permission_mode}`, `/mode {session_mode}`, `/permission {permission_mode}`; brain-assist the same bodies, `bypass` → the
Full-auto approval flow); session JSON keeps `session_mode` (now the workflow `classic|plan|task`) and `permission_mode` /
`permission_modes` (old names) next to `code_mode`, `code_modes`, `plan_tasks`.

**Configuration** (runner): `CODE_KNOWN_HOSTS` (comma list, suffix match), `CODE_PROTECTED_CONTAINERS`,
`CODE_PERMISSION_BYPASS`, `CODE_AUTO_MAX_WALL_S` (0), `CODE_AUTO_MAX_LLM_CALLS` (0), `CODE_AUTO_MAX_FAILURES` (6),
`CODE_WALL_S` (86400), `CODE_MAX_LLM_CALLS` (100000); code-hostd reads `CODE_PROTECTED_CONTAINERS` too.

A protected name matches a container name (substring, so the Compose default `<project>-<service>-1` of a clean
install without `container_name` is covered) **or** its compose service: code-hostd resolves the other references of
a docker command (an id, a custom name) with `docker inspect` and compares the label `com.docker.compose.service`.

The agent's own commits and PRs (PR #19: `git commit -m …` and `open_pr` performed by the runner) follow the same
lists: a commit is local work (free in every mode but Plan), `open_pr` pushes the session branch (`push_branch`: Classic
asks, Semi-/Full-auto do not).

**Not in this PR (follow-ups)**: `git` run directly in the sandbox with a writable git dir and short-lived,
repo-scoped credentials through a runner credential helper (today the runner performs commit/push/PR/merge with its own
credential: the capability is there without a credential in the sandbox); a backup of a Docker volume / folder before
a destructive server command (today: the audit + the immediate notification).

**Tests**: code-runner `test_code_modes_matrix.py` (the table mode × rule → decision in the sandbox, the exfiltration
guard by destination, the snapshot before `reset --hard`, the force-push backup on a real bare remote, merge by mode, the
server tools by mode incl. the refused dependency, code-hostd's re-check, no caps, the pause, the migration of old session
files, switching with the confirmation and the approval), `test_policy.py` / `golden.jsonl` (fetch after a private read,
also in the CLI port); brain-assist `test_code_modes.py`; dashboard `code-modes.test.mjs`; Android `CodeModesTest`.

