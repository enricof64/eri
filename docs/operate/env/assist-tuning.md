[Index](README.md)

# brain-assist: workers, budgets and tuning

These variables tune the `brain-assist` container: its background workers, the time budgets of a chat turn, preview limits, the camera tool, the voice (STT) filter, the OpenUI cards and the evaluation scripts. They are read from the container environment, which in the stock `docker-compose.yml` means the `brain-assist` service block (only the OpenUI variables are passed through there; for the others add them to that block or to a compose override). Almost all of them are optional and have a safe default; change one only when you have measured a reason. Values that are malformed fall back to the default, they never stop the service.

Boolean switches accept `1`, `true`, `yes`, `on` (turn on) and `0`, `false`, `no` (turn off), case-insensitive, unless a row says otherwise. For model aliases see [model names](../model-names.md); for the voice stack see [voices](../voices.md); for general configuration see [configuration](../configuration.md).

## Background workers and sweepers

Each worker is started in the service lifespan. Setting its switch to `0` keeps the loop from starting at all; the test suite does this and drives the loops by hand. In production leave them on.

| Variable | Default | What it does |
|---|---|---|
| `APPROVALS_SWEEP` | `1` | The approvals sweeper (expires and closes pending approvals). Only `0`, `false` or `no` turn it off. |
| `NOTIFY_NO_FALLBACK_APPS` | `mail,tasks` | Comma-separated apps that own their notifications: when one of them has no usable push registration, its alert is NOT shown in ERI Brain instead (see `docs/dev/notifications-per-app.md`). An empty value turns the policy off. Add `chat` only when every phone has ERI Chat registered, since ERI Chat also carries the briefing, the news and approvals. Ignored under `NOTIFY_OWNERSHIP=legacy`. |
| `CALLS_WORKER` | `1` | The worker that processes recorded calls. Only `0`, `false` or `no` turn it off. |
| `CALLS_STORE` | `/data/calls.sqlite` | SQLite file with the call summaries. |
| `CALLS_RAW_STORE` | `calls-raw.sqlite` under the raw data folder | SQLite file with the raw call transcripts. Kept apart from the summaries because everything raw is left out of the file backups. |
| `CALLS_KEEP_AUDIO` | `0` | `1` keeps the call audio file until the retention job removes it (see `CALL_RECORDING_RETENTION_DAYS`); off, the audio is deleted as soon as its transcript exists. |
| `CALL_RECORDING_RETENTION_DAYS` | `7` | Days the audio and raw transcript of a summarised call stay before the nightly retention job deletes them (only with `RETENTION_MODE=live` on brain-assist and eri-brain-api); summary and CRM entries stay. `0` = forever. A person's own value in Settings wins. |
| `CHECKINS_WORKER` | `1` | The check-in sweeper that sends due check-ins. Only `0`, `false` or `no` turn it off. |
| `MEMORY_END_WORKER` | `1` | The worker that distils a finished conversation into the Brain. Off with `0`, `false` or `no`; it also stays off when the memory-end feature itself is disabled. |
| `CODE_SCHEDULES_WORKER` | `1` | The scheduler loop for scheduled ERI Code sessions. It only matters when `CODE_SCHEDULES=1` (that feature is off by default); set this to `0` to keep the feature enabled but not run the loop in this process. |
| `INSTANCE_SETTINGS_SYNC` | `1` | The loop that periodically refreshes the instance-wide settings from the Brain API. Off with `0`, `false` or `no`; settings are then only what the environment says. |
| `BRIEFING_SLEEP` | `1` | Whether the morning briefing includes a sleep line taken from the wearables data. `0`, `false` or `no` remove it. |

## Time budgets of a turn

These cap how long a chat turn waits for optional context. When a budget runs out the turn goes on without that context and logs a warning, so a slow dependency costs a little quality instead of a hung reply.

| Variable | Default | What it does |
|---|---|---|
| `PREFETCH_BUDGET_S` | `5` | Seconds the whole prefetch (tools, history, knowledge, notes, project folders) may hold a turn. Minimum 0.1. The Brain memory lane has its own, shorter, fixed 0.8 s. |
| `PERSONA_BUDGET_S` | `2` | Seconds a turn waits for one user's persona text. Lookups for several users run one after the other, each capped by this value. Minimum 0.1. |
| `PERSONA_NEGATIVE_TTL_S` | `45` | Seconds an empty persona (Brain API down, or none written yet) is remembered, so a failure does not stick for the hours a real persona is cached. `0` disables the negative cache. |
| `BG_WAIT_POLL_S` | `1.0` | Seconds between polls while a turn waits on a background task. Minimum 0.05. Related: `BG_WAIT_IN_TURN_S`, `BG_STATUS_WAIT_S` (read in the same module, not covered here). |
| `WORK_STATUS_TIMEOUT_S` | `90` | Seconds allowed for generating a project status when it is refreshed. Minimum 10. Related: `WORK_STATUS_MIN_REFRESH_S` (default 300). |
| `CREWS_CODE_TIMEOUT_S` | `1800` | Seconds a crew waits for an ERI Code session slot to finish. Clamped to 60-14400. Only used when crew code slots are on (`CREWS_CODE_SLOTS`). |
| `LEDGER_AUTO_RECORD` | `0` (off) | brain-assist sends the outcomes it observes to the agent ledger (a check's exit code, a session's CI conclusion and pull request end, a failed crew step) as structured signals, best effort and without waiting. Needs `AGENT_LEDGER_ENABLED` and `AGENT_LEDGER_AUTO_ENABLED` on eri-brain-api, otherwise the server refuses and nothing is stored. See [`agent-ledger.md`](../../dev/agent-ledger.md). |
| `LEDGER_CONTEXT` | `0` (off) | At the start of an ERI Code session and of a crew run attached to a project, brain-assist asks the agent ledger what was already tried on the files the task names and adds it to the first message as one capped, delimited block of unverified data (never a system prompt). `LEDGER_CONTEXT_CHARS` (default 1500) caps it, `LEDGER_CONTEXT_TIMEOUT_S` (default 4) bounds the query. Needs `AGENT_LEDGER_ENABLED` on eri-brain-api. See [`agent-ledger.md`](../../dev/agent-ledger.md). |
<<<<<<< HEAD
| `LEDGER_CLAIMS` | `0` (off) | A crew coding slot declares an advisory claim on its project in the agent ledger and, if another run already works there, gets that as an unverified note in its task; released when the slot ends. Needs `AGENT_LEDGER_CLAIMS_ENABLED` on eri-brain-api and `CREWS_CODE_SLOTS`. See [`agent-ledger.md`](../../dev/agent-ledger.md). |
=======
| `CODE_MEMORY_CHARS` | `5000` | Cap, in characters, of the background block ERI Code puts before a session's first prompt (earlier sessions, project notes, code graph, lessons). The agent-ledger block (`LEDGER_CONTEXT`) has its own cap and is added after this one. |
>>>>>>> origin/main
| `AGENTS_ACTIVITY` | off | Turns on `GET /v1/agents/activity`, the read-only list of who is doing what (agents, crew runs, consults, code sessions, mail agents). While off the route answers 404 and the web menu does not list the «Agents» section. |
| `CODE_CLI_STREAM_TICK_S` | `1.0` | Seconds between polls of a remote CLI session stream. Minimum 0.02. Lower means snappier output and more load. |
| `HEALTH_GEN_TIMEOUT_S` | `30` | Seconds the health endpoint's generation probe waits for a model; it must leave room for a cold model load. |
| `HEALTH_GEN_CACHE_S` | `300` | Seconds the generation probe result is cached. Keep it long: the probe is a real (tiny) completion and can wake or swap a local model. |
| `HEALTH_GEN_FAIL_CACHE_S` | `30` | Seconds a FAILED generation probe is cached before it is retried. Shorter than `HEALTH_GEN_CACHE_S` so a recovered model is noticed quickly. |
| `HEALTH_GEN_MODELS` | unset: the default chat model and the batch model | Comma-separated model aliases the generation probe tests. Paid (cloud) models are never probed. If your roles are different models of one swap group, list only one here so the probe cannot make the GPUs swap back and forth. |

## Autonomy and loop budgets

Autonomous agent runs and the per-turn tool guards. The autonomy caps can only be lowered: a value above the built-in cap is ignored.

| Variable | Default | What it does |
|---|---|---|
| `AGENT_AUTONOMY_MAX_STEPS` | `8` | Maximum steps of one autonomous agent run. A positive number below 8 lowers it; higher values are clamped to 8. |
| `AGENT_AUTONOMY_MAX_TOKENS` | `60000` | Maximum tokens of one autonomous run. Same rule: it can only go down. Related: `AGENT_AUTONOMY_MAX_RUNTIME_S` (built-in 600 s, also lower-only). |
| `AGENT_TRIGGERS_PER_DAY` | `60` | Per-person daily budget of runs started by agent triggers (events), counted separately from other jobs. Minimum 1. Related: `AGENT_TRIGGERS_PER_HOUR` (12). |
| `SEARCH_TURN_CAP` | `8` | Maximum Brain search calls (memories, documents, ask, knowledge, taken together) in one turn before the model is told to answer from what it has. |
| `TEXT_TOOL_CALLS` | `local` | Whether a tool call written as text in the model's answer may be executed. `local` = only models served by the local llama.cpp, `off` = never, `all` = any model, or a comma list of model-id globs (for example `qwen*, gemma-4*`). Paid cloud models never use it. |
| `CODE_MODE` | `off` | Code Mode pilot (SPEC §997): `on` offers `run_code`, one tool that chains many READ-ONLY tool calls in a Python program, as a pack (`code_mode`) the model loads only when it expects about 8 calls or more. Needs `TOOL_PACKS=on` and a configured code-runner. `off` = the pack does not exist and nothing the model sees changes. |
| `CODE_MODE_USERS` | unset: everybody | Comma-separated user ids that get `run_code` when `CODE_MODE=on` (the owner first, as for `TOOL_PACKS_USERS`). |
| `CODE_MODE_AGENTS` | unset: no agent | Comma-separated names or ids of SCOPED agents that also get `run_code`, over their own connectors only (for example the Finance agent's read-only operations). Needs `CODE_MODE=on` and `AGENT_TOOL_PACKS=on`. |
| `CODE_MODE_NUDGE_AFTER` | `6` | With `CODE_MODE=on`: after this many tool calls of one turn, once, the result carries a hint to load the `code_mode` pack. `0` = never. |
| `TOOL_PACKS_PLACEMENT` | `head` | Where the pinned tool-pack block goes in the user message: `head` or `tail`. `tail` is an experiment, changes the cached prompt prefix; leave it unless you are running the evaluation. |
| `CREW_BLIND_VERIFIER` | `off` | Verification ladder for a crew's review loop and for tickets moved to done. `off` = nothing changes. `shadow` = records a verdict next to the reviewer's in the run's meta (`blind_verifier`) and changes no outcome. `on` = a rejection sends the loop another round and a move to done is only ever proposed to a person (never closed by a model). Order: a deterministic check first (test or CI exit status measured by the platform, no model), else a verifier that sees the goal and the evidence but never the author's summary; an approval must cite evidence references or it is rejected, and it is refused while a machine check failed. Read at every call, so setting it back to `off` is the switch. |
| `CREW_BLIND_VERIFIER_MAX_TOKENS` | `12000` | Token cap for all verifier calls of one run (also added to the run's own budget meter). Three failed calls in a row open a breaker for the rest of the run. Related: `CREW_BLIND_VERIFIER_MODEL` (default: the batch model), `CREW_BLIND_VERIFIER_MAX_OUT` (300), `CREW_BLIND_VERIFIER_TIMEOUT_S` (30). |
| `CREW_STALL_DETECTION` | `off` | Stall detection in a crew's review loop. `on` = when the same objection (same significant words, however it is worded) comes back `CREW_STALL_AFTER` times (default 2, range 2 to 10) the run escalates ONCE (`CREW_STALL_ESCALATION`: `strategy` = the writer is told to change approach, `ask` = the person is asked through the human gate and their comment is passed on); if the same approach fails once more the run fails with `crews.stalled` and a report, instead of using up every round. No model call. `off` = nothing changes. |

## Previews, GIFs and project folders

| Variable | Default | What it does |
|---|---|---|
| `ARTIFACT_PREVIEW_SHEET_MAX_ROWS` | `500` | Rows shown per sheet when previewing a spreadsheet. Clamped to 10-20000. |
| `ARTIFACT_PREVIEW_SHEET_MAX_COLS` | `30` | Columns shown per sheet. Clamped to 2-200. |
| `ARTIFACT_PREVIEW_SHEET_CELL_CHARS` | `120` | Characters kept per cell. Clamped to 20-2000. |
| `GIF_MAX_CALLS_PER_HOUR` | `80` | Calls per sliding hour to the GIF provider. Identical searches are served from a short cache first. Keep it under your provider key's quota. Minimum 1. |
| `PROJECT_FOLDER_LOCAL_GREP_MATCHES` | `40` | Maximum matches returned by a text search in a locally mounted project folder. Related: `PROJECT_FOLDER_LOCAL_GREP_FILES`, `PROJECT_FOLDER_LOCAL_GREP_TIMEOUT_S`. |
| `PROJECT_FOLDER_LOCAL_HOST_PATHS` | empty | The path each local root has on the host, `name=/host/dir` (several spellings with `\|`, several roots with `;`), e.g. `projects=/srv/repos`. A path the person pastes from a terminal is then read as the root's path. Only a spelling: every path is still resolved and kept inside its root. |
| `PROJECT_FOLDER_LOCAL_SEARCH_DIRS` | `3000` | Folders a name search in the server folders (`server_files` find, the folder picker) may visit before it stops and reports a partial result. |
| `PROJECT_FILES_SPACE` | `0` | `1` turns on the Projects space of ERI Files (SPEC 1012): one Files folder per project, the `files` entry of `knowledge_folders`, the tool `project_link_folder`. Needs `PROJECT_FILES_URL` (else the filing Files URL) and `PROJECT_FILES_TOKEN` (the Files owner credential; the assistant acts as the person with it, on a few routes only). Off, none of it is offered. |
| `PROJECT_FILES_SPACE_EXCLUDE` | empty | Comma list of spaces (name, id or scope id, case-insensitive) the migration `python -m assist.projects_space` never reads or provisions. Also `--exclude-space`. The migration walks every space of the person by default (`--space ID` narrows it); run it with `--counts-only` to print counts and no names. |
| `PROJECT_FILES_URL` | filing Files URL | Where the Files server is for the Projects space (internal address). |
| `PROJECT_FILES_TOKEN_FILE` | empty | Path of a file holding the Files credential for the Projects space (mount it read-only). Wins over `PROJECT_FILES_TOKEN`; an unreadable or empty file means no token. Use the narrow `projects-service` credential (`docs/dev/eri-files.md`), never the installation's owner credential. |
| `PROJECT_FILES_TOKEN` | empty | The same credential as a plain variable (fallback when no `_FILE`). A secret: never logged or returned. |
| `SERVER_FILES_READ_CHARS` | `24000` | Characters `server_files` returns per read (2000-60000). A file up to this size is read whole in one call; a longer one comes with an outline and the offset to continue. The tool exists only with `PROJECT_FOLDER_LOCAL_ROOTS` and for the people in `PROJECT_FOLDER_LOCAL_USERS`. |

## Camera

The camera tool can take a short burst of frames to see what is happening. The values are read at call time.

| Variable | Default | What it does |
|---|---|---|
| `CAMERA_BURST_FRAMES` | `4` | Frames per burst. Clamped between 2 and the maximum number of images the tool puts in one vision call. |
| `CAMERA_BURST_WINDOW_MIN_S` | `3` | Lower bound in seconds of the watch window a request is clamped into. Minimum 1. |
| `CAMERA_BURST_WINDOW_MAX_S` | `10` | Upper bound in seconds of that window; never below the minimum. |

## Voice and speech-to-text

| Variable | Default | What it does |
|---|---|---|
| `STT_MIN_SPEECH_MS` | `250` | Milliseconds of detected voice below which a voice turn is treated as empty (stops the speech model inventing a "thank you" from a bump or noise). `0` turns the voice check off. |
| `NEWS_SPOKEN_AUDIO` | unset: off | `1`, `true`, `yes` or `on`: an ERI News edition with a spoken script (setting `edition.spoken_script`) can be played as audio, rendered on request by the instance's TTS voice at `GET /v1/news/spoken/{message_id}`. Nothing is stored. |
| `LOG_STT_TEXT` | unset: off | `1`, `true`, `yes` or `on` writes what people said into the log, for tuning the hallucination filter. Off by default because it is personal text: the log then only shows the length. Never in a temporary chat. |
| `STT_MODEL_OVERRIDE` | `deepdml/faster-whisper-large-v3-turbo-ct2` | Test only: read by `brain-assist/scripts/stt-noise-bench/evalstt.py` to choose the Whisper model it benchmarks. The service itself uses `STT_DIRECT_MODEL`. |

## ERI Files session

`POST /v1/files/session` gives the app a short-lived signed token for the ERI Files server, so the long-lived ERI token never reaches that host.

| Variable | Default | What it does |
|---|---|---|
| `FILES_SESSION_AUDIENCE` | `eri-files` | The audience written in the session token. It must be equal to the audience the Files server expects (a fixed string, not a URL). |
| `FILES_SESSION_TTL_S` | `600` | Lifetime of a session token in seconds, kept between 120 and 900. The app renews it before it expires. |
| `FILES_SESSION_PER_MIN` | `12` | How many sessions one person may ask for per minute (above that: HTTP 429). |
| `FILES_SESSION_GOLDEN_WRITE` | unset | Test only: `1` rewrites `shared/authz-golden/files-session.jsonl` from `packages/brain_core/test_files_session.py`. |

## OpenUI cards

OpenUI lets ERI answer with a small read-only visual card (the `mostra_ui` tool). WhatsApp cannot run the viewer, so a card can be drawn as a PNG by the Gotenberg service of the convert profile. All four are passed through by the `brain-assist` block of `docker-compose.yml`.

| Variable | Default | What it does |
|---|---|---|
| `OPENUI_ENABLED` | unset: off | `1`, `true`, `yes` or `on` enables the `mostra_ui` tool for chat clients. |
| `OPENUI_WHATSAPP` | unset: off | Also send cards on WhatsApp as a PNG image with the short text as caption. Needs a renderer URL. |
| `OPENUI_RENDER_URL` | unset: falls back to `CONVERT_URL` | Base URL of the Gotenberg renderer, for example `http://gotenberg:3000`. Without any URL cards stay text on WhatsApp. |
| `OPENUI_PNG_TIMEOUT_S` | `8` | Seconds to wait for the PNG; clamped to 1-30. If the image is not ready the text is sent instead. |

The renderer is only given the card's sandboxed page, which cannot load anything from the network. Point `OPENUI_RENDER_URL` at an internal service, not at a public one.

## Operations and mail

| Variable | Default | What it does |
|---|---|---|
| `ASSIST_APP` | `assist.main:app` | The ASGI application the server entry point (`assist/serve.py`) runs. Do not change it. Related: `ASSIST_HOST` (`0.0.0.0`), `ASSIST_PORT` (8000). |
| `ACCESS_LOG` | `1` | One JSON line per request with the route template, status and duration. `0`, `false`, `no` or `off` turn the lines off; the in-flight registry used by the blocked-loop warning stays. |
| `ACCESS_LOG_SKIP` | `/health,/health/deep` | Comma-separated route templates that are never logged (the container healthcheck polls them). |
| `LOOP_LAG_WARN_MS` | `50` | Event-loop lag, in milliseconds, above which one warning line names the routes in flight (at most one every 10 seconds). `0` never warns. |
| `MAIL_READ_PAGE_CHARS` | `8000` | Characters of a message body one `mail_read` call returns, clamped to 1000-30000 (anything unreadable gives 8000). A longer message is read in pages with `offset`. Also editable in Settings, Mail. |
| `OPS_SSH_BIN` | unset: `ssh` from the `PATH` | Path of the ssh client used by the operations tool. The tool counts as configured only if this binary exists and the key and target are set. Mostly for tests. |
| `NEVER_REPLY` | unset: none | Read as `MAIL_AUTOREPLY_NEVER_REPLY` (the prefix of the former product name is still read as a fallback). Comma-separated full addresses the mail auto-reply never answers; entries without an `@` are ignored. Addresses are matched lowercased. See [mail profiles](../mail-profiles.md). |
| `ALIASES` | unset: none | Read as `MAIL_AUTOREPLY_ALIASES`. Comma-separated extra addresses of the assistant mailbox (server-side aliases of the same inbox). A reply is sent FROM the address the person wrote to when it is the primary or a listed alias (matched on Delivered-To, X-Original-To, To, Cc), otherwise from the primary; mail from these addresses is treated as our own (never answered). Invalid entries are ignored. |

The real environment name of `NEVER_REPLY` and `ALIASES` carries the `MAIL_AUTOREPLY_` prefix, like every other mail auto-reply setting.

## Evaluation scripts

Used only by the evaluation tooling, never by the running service.

| Variable | Default | What it does |
|---|---|---|
| `EVAL_MODEL` | `local` | The model alias under test. Read by `brain-assist/scripts/architect_eval.py` (default `local`), by `scripts/eval/run.py` (`--model`, default empty) and required by `scripts/eval/nightly.sh` (see `scripts/eval/nightly.cron.example`). |
| `EVAL_DRY` | unset | Test only: any non-empty value makes `architect_eval.py` skip the model and use a canned answer, to check the wiring. |
| `EVAL_POCKET` | `http://pocket-tts-proxy:8000/v1` | Text-to-speech endpoint `scripts/stt-eval/gen_corpus.py` uses to synthesise the voice corpus. |
| `EVAL_KOKORO` | `http://whisper-gpu:8000/v1` | Second text-to-speech endpoint (Kokoro voices) used by the same corpus script. |

## ERI Mail AI (summaries, triage, drafting)

| Variable | Default | What it does |
|---|---|---|
| `MAIL_AI_DB` | `/data/mail_ai.sqlite` | Path of the sealed store of the mail AI layer (vault, cached summaries, background budget). |
| `MAIL_AI_FAST_MODEL` | `MAIL_ASSIST_MODEL`, then `MAIL_MODEL`, then the batch model | Model alias for the cheap, fast mail AI calls (triage, summaries). |
| `MAIL_AI_QUALITY_MODEL` | the fast model | Model alias for the calls where quality matters more than speed (drafting, rewrites). |
| `MAIL_AI_BG_TOKENS_PER_HOUR` | `300000` | Token budget per hour for background mail AI work; `0` turns the background work off. |
| `MAIL_AI_CONCURRENCY` | `1` | Parallel background mail AI calls, clamped to 1-4. |
| `MAIL_AI_LONG_MSGS` | `5` | A thread with at least this many messages counts as a long thread (long_thread() in the summary service). |
| `MAIL_AI_LONG_CHARS` | `5000` | A thread with at least this many characters counts as a long thread (long_thread() in the summary service). |
| `MAIL_AI_SUMMARY_TOKENS` | `3000` | Output token cap of a thread summary, clamped to 500-12000. |
| `MAIL_AI_AGENTS_PAGE` | unset (off) | `1` switches on the suggestions block of the agents page of ERI Mail: triage suggestions, screening proposals, the person's decisions and their ids-only audit trail. The agents' own mailboxes and their timeline need no switch: see [`mail-client.md`](mail-client.md#the-agents-mailboxes-page). |
| `MAIL_AI_EXPLAIN` | unset (off) | `1` switches on «Explain» (why a message got its label, why a screening rule is proposed). Local models only; quotations are verified against the message. |
| `MAIL_AI_TRIAGE_LIVE` | unset (off) | `1` is the operator's half of the live smart inbox: triage of NEW mail after each sync becomes proposals the person accepts (a local label and priority, never written to the provider). The mailbox's own `triage_live` setting is the other half; both must be on. Switching the setting off removes the labels. |
| `MAIL_AI_REPLIES` | unset (off) | `1` switches on smart replies (2-3 one-line suggestions per message; suggestions with an invented figure are dropped). |
| `MAIL_AI_ASK` | follows `MAIL_AI_REPLIES` | Questions about one conversation (`POST .../threads/{tid}/ai/ask`, read-only: answer plus the messages it relied on). Unset: on when `MAIL_AI_REPLIES` is on. `0`/`1` decides explicitly. |
| `MAIL_AI_ASK_TOKENS` | `4000` | Token budget of the conversation given to the model for a question (1000-12000). |
| `MAIL_AI_TRANSLATE` | follows `MAIL_AI_REPLIES` | Translate one message (`POST .../messages/{id}/ai/translate`, read-only). Unset: on when `MAIL_AI_REPLIES` is on. `0`/`1` decides explicitly. |
| `MAIL_ASSIST_ENABLED` | on | Kill switch of the mail writing help (`POST /v1/mail/assist/draft` and the `mail_assist` feature flag). `0`/`false`/`off` turns it off. |
| `MAIL_ASSIST_RATE_PER_HOUR` | `30` | Writing-help requests per person per hour. |
| `MAIL_AI_REPLY_CONTEXT` | unset (off) | `1` lets reply drafting read the Brain read-only: CRM contact of the sender, busy times (no titles) and a few memories. |
| `MAIL_AI_FINANCE_ORDER` | unset (off) | `1` switches on «Send to the Finance agent» in ERI Mail (`POST|GET .../messages/{id}/ai/finance-order`): a message that is an order the person made becomes ONE approval card for the native portfolio. Local model only; nothing is recorded before the person approves on the phone. Needs `FINANCE_WRITES_ENABLED`. |
| `MAIL_AI_EXTRACT` | unset (off) | `1` switches on extraction proposals (dates, tasks, commitments); each one is created only when the person accepts it. Local model only. |
| `MAIL_AI_SEMANTIC` | unset (off) | `1` allows the opt-in semantic index of a mailbox (also needs the mailbox's own setting). Local embeddings only. |
| `MAIL_AI_BRIEF` | unset (off) | `1` adds a line to the daily brief's mail section: how many messages need a reply and how many extraction proposals wait. Counts only, read from the sealed store; no model call. |
| `MAIL_AI_EMBED_MODEL` | `local-embed` | Local embedding alias of the semantic index; a cloud alias is refused. |
| `MAIL_AI_BENCH_LIVE` | unset | Test only: `1` lets `brain-assist/scripts/mail_ai_bench/bench.py --live` run against the live model (a deliberate act, only when inference is idle). |
| `CALLS_MAX_BYTES` | `157286400` (150 MB) | Largest call recording accepted; the upload is also refused by size before the form is read. |
| `CALLS_MAX_DURATION_S` | `10800` (3 h) | Longest call recording that is decoded: checked on the declared duration and while decoding (a small file of low-bitrate audio can last for days). |
| `DICTATION_IDLE_S` | `60` | Seconds the dictation socket waits for the next audio frame or message before it closes with `ws.idle`. |
| `DICTATION_MAX_PER_USER` | `6` | Open dictation sockets per person. |
| `DICTATION_MAX_PER_IP` | `100` | Open dictation sockets per client address (high on purpose: behind a proxy every web user shares one address). |
| `ASSIST_RATE_VOICE` | `60` | Spoken or typed turns per minute and person on the assistant's socket, and dictations per minute (`0` turns the tier off). |
| `USAGE_PAGE` | `on` | `GET /v1/usage`, the per-day / model / agent usage view (SPEC §1007). `off`, `0`, `false` or `no` makes the route answer 404. |

## LLM context telemetry

Off by default. See [LLM context telemetry](../llm-context-telemetry.md) for what a row holds (sizes and counts only, never text).

| Variable | Default | What it does |
|---|---|---|
| `LLM_CONTEXT_TELEMETRY` | `0` | `1` records one row of sizes per model call (system, tool schemas, messages, tool-result share, tokens in/out, cache ratio, model alias, lane, agent and project slug, duration) and exposes bounded counters on `/metrics`. |
| `LLM_CONTEXT_TELEMETRY_DB` | `<DATA_DIR>/llm-context.sqlite` | SQLite file for the rows (30 days kept, written in batches by a background thread). |
