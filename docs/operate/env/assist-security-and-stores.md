[Index](README.md)

# brain-assist: stores, secrets and messaging

These variables belong to the `brain-assist` container: where it keeps its small state files, which secret files it reads, how it rotates the encryption key, and the limits of the messaging (Matrix) features, the secretary log and the mail card. Set them in the brain-assist env file (`brain-assist.env`, or the `.env` that the base `docker-compose.yml` passes in as `env_file`). The Matrix and bridge variables are wired by the overlay `docker-compose.matrix.yml`. Unless a path is given, state files live in the data directory (`DATA_DIR`, default `/data`), which is the volume you back up. See [configuration](../configuration.md), [hardening](../hardening.md) and [retention](../retention.md).

Secrets: pass them as a `*_FILE` mount or from your secret store, never commit them, and never put them in the compose file. Files with secrets should be mode 600.

## State stores and paths

Each store is a single file in `/data`. Most have a default, so you only set them to move a file (for example onto another volume). A relative or missing directory is created on first use for the SQLite stores.

| Variable | Default | What it does |
|---|---|---|
| `AGENT_POLICY_STORE` | `agent_policy.sqlite` next to the chat history file (`CHAT_HISTORY_STORE`, default `/data/history.sqlite`) | SQLite file with the per-agent ticket policy. Set an explicit path to move it. |
| `APPROVAL_POLICY_STORE` | `$DATA_DIR/approval_policy.json` (`/data/approval_policy.json`) | JSON file with the approval-policy configuration (which actions run automatically and which wait for a person). A missing file means an empty policy. |
| `BOOKING_STORE` | `/data/booking.sqlite` | SQLite store of the public booking link (profile, hours, types, invites, bookings, audit). Visitor data in it is erased after `BOOKING_PII_DAYS`. Every other `BOOKING_*` variable (public address, trusted client-address header, proof of work, limits, visitor mail caps) is in [booking](../booking.md). |
| `CHECKINS_STORE` | `/data/checkins.sqlite` | SQLite store of check-ins: the questions ERI asks on a schedule, their answers and the send log. |
| `PEOPLE_INGEST_STORE` | `/data/people-ingest.sqlite` | SQLite store of the interactions ingest (roadmap C2): the addresses that could not be matched with certainty (masked label, hash, the contact ids they could be, counts and days) and the person's choices (hash to contact id). Never an address, a name or a text. |
| `PEOPLE_INGEST_CALLS` | `off` | `on` makes the call pipeline add each processed call (and after-call note) to the contact's timeline through eri-brain-api (`/v1/people/call-entry`, the server needs the same switch); the undo of a call removes the entry again. Best effort: a refusal is logged by code and never fails the call. |
| `PEOPLE_SUMMARIES` | `off` | `on` lets the `people-ingest` job write a short summary of each day's exchange with a contact, for the people who also turned on `summaries` in `PUT /v1/people-ingest/prefs` (two separate opt-ins; the server needs `PEOPLE_INGEST_SUMMARIES=on` as well). The model is the background-job model of the person's settings (a cloud model is refused for private text unless the install allows it); the messages are read at run time and never stored. |
| `PEOPLE_SUMMARIES_MAX` | `40` | Most summaries the job writes per person and run (1-200, newest days first); the rest wait for the next run. |
| `PEOPLE_PROACTIVE_STORE` | `/data/people-proactive.sqlite` | SQLite store of the proposals about people (roadmap C3): which proposal went out, its kind and day, and the days a proposal stays quiet after being sent, dismissed or snoozed. Ids and dates only, never a name or a text. |
| `SAFETY_SETTINGS_STORE` | `/data/safety_settings.json` | JSON file with the safety settings, one record per person (extra known hosts, autonomy default, human-gate default). Read by the web app and the mobile apps. |
| `UNATTENDED_STOP_STORE` | `/data/unattended_stop.json` | JSON file with the emergency stop of unattended agents (on/off, since when, by whom). Off when the file is absent; an unreadable file counts as on. Owner route: `/v1/app/settings/unattended-stop`. |
| `CREWS_BUDGET_SMART` | off | Smarter cost control of crew runs: refuse a run whose budget cannot buy a minimum useful result, keep a wrap-up reserve for the lead, per-member cap `step_token_cap`. Off = a reached cap is a hard failure, as before. |
| `CREWS_WRAP_RESERVE_PCT` | `15` | Share (5-40) of a run's token cap kept for the lead's summary when `CREWS_BUDGET_SMART` is on. |
| `CREWS_EST_MEMBER_TOKENS` | `4000` | Estimated tokens of one crew member before the run has measured any (200-200000); used by the affordability check when `CREWS_BUDGET_SMART` is on. |
| `SECRET_CARD_STORE` | `/data/secret_cards.sqlite` | SQLite store of secret cards (one-time secret requests with an expiry). Temporary chats use an in-memory store instead. |
| `MESSAGING_DIGEST_DB` | `$DATA_DIR/messaging_digest.db` | SQLite file with the per-room digest of Matrix conversations (summary, awaiting-reply flag, expiry) used by the pending-replies view. |
| `WA_ALERT_STATE` | `/data/wa_alert_state.json` | Remembers which WhatsApp outage alarms were already sent, so a restart or deploy does not repeat them. |
| `TASKS_STORE` | `tasks.sqlite` next to the chat history file (`CHAT_HISTORY_STORE`) | SQLite file of ERI's own task store, used only by people whose `tasks` connector says `internal` (no CalDAV or Vikunja server). Set an explicit path to move it. |
| `WA_ARCHIVE_STORE` | `/data/wa_chat_archive.json` | JSON map of the WhatsApp chats the owner archived in the app. |
| `WA_CURSOR_STATE` | `wa_cursor.json` next to `WA_ALERT_STATE` | Remembers how far the WhatsApp inbound poll got, so a restart does not replay or skip messages. |
| `WA_INJECTION_STATE` | `wa_injection.json` next to `WA_ALERT_STATE` | Counts (only counts, never text or senders) of unknown-sender WhatsApp messages blocked as injection attempts, for the daily owner digest. |
| `WA_TURN_TIMEOUT_S` | `900` | Wall-clock cap, in seconds, of handling ONE inbound WhatsApp message, so a hung turn does not hold every other chat. A value of zero or less, or a non-number, means the default. |
| `ONBOARDING_TMP` | unset: the system temp directory | Directory where uploaded export files (chat exports, calendar files) are written during onboarding import. Point it at a volume with enough free space for large exports. |

The two `*_DB` and `*_STORE` names above are the path to one file, not a directory. If you move a store, move the existing file first, otherwise brain-assist starts with an empty one.

## Secretary log

The secretary tools keep a local JSONL archive of messages left by outside senders (`SECRETARY_STORE`, default `/data/secretary-messages.jsonl`). The file rotates by size, and rotated generations are removed after the retention age.

| Variable | Default | What it does |
|---|---|---|
| `SECRETARY_STORE_MAX_BYTES` | `2097152` (2 MiB) | Size in bytes at which the current file rotates to `.1`. Values below 1024 are raised to 1024. A bad value falls back to the default. |
| `SECRETARY_STORE_GENERATIONS` | `3` | How many rotated files (`.1` to `.N`) are kept. The oldest is deleted at each rotation. `0` keeps none. |
| `SECRETARY_RETENTION_DAYS` | `180` | Rotated files older than this many days are removed. Minimum 1. |

The log holds names and message text from outside senders: lower the retention if you do not need history, and see [retention](../retention.md).

## Tokens, keys and key rotation

| Variable | Default | What it does |
|---|---|---|
| `ATTACH_GATE_TOKEN_FILE` | unset: falls back to `ATTACH_GATE_TOKEN` | Path to a file whose content is the bearer token for the attachment gate. If the file is set but unreadable the token is empty and the gate counts as not configured. The gate also needs `ATTACH_GATE_URL`. |
| `ATTACH_GATE_TIMEOUT_S` | `150` | Seconds to wait for a scan verdict from the attachment gate (large files and the virus scan take time). A failed or timed-out scan blocks the file. |
| `LITELLM_ADMIN_KEY_FILE` | unset: falls back to `LITELLM_ADMIN_KEY` | Path to the file with the LiteLLM admin key, used only to create and delete paid-provider models (bring your own key). It is a different key from the chat key (`LLM_API_KEY`); keep it read-only for that one purpose. The URL comes from `LITELLM_ADMIN_URL`, or the LLM base URL without `/v1`. |
| `MCP_SECRET_KEY_PREVIOUS` | unset: no previous keys | Comma-separated list of earlier encryption keys. Values sealed with them (MCP server auth, forge tokens, API keys) can still be opened. Same key formats as `MCP_SECRET_KEY`. |
| `MCP_SECRET_KEY_FILE_PREVIOUS` | unset: no previous keys | Path to a file with earlier encryption keys, one per line. Added to the keys from `MCP_SECRET_KEY_PREVIOUS`. An unreadable file is logged and ignored. |
| `ERI_AUTH_ALLOW_HTTP_ISSUER` | unset: plain-http OIDC issuers are refused | Set to exactly `1` to accept an `http://` single sign-on issuer. For tests and a closed lab LAN only: anyone on the network path could swap the signing keys. Never set it in production. |

Rotating the encryption key (no flag day): generate a new key (`openssl rand -hex 32`), move the old value of `MCP_SECRET_KEY` (or the content of `MCP_SECRET_KEY_FILE`) into `MCP_SECRET_KEY_PREVIOUS` or `MCP_SECRET_KEY_FILE_PREVIOUS`, put the new key in `MCP_SECRET_KEY`, and restart. New writes use the new key; old values keep opening and are re-sealed the next time they are saved. Keep the previous keys until every secret has been re-saved, then remove them. If you drop a previous key too early those secrets fail to open and must be entered again.

## Model endpoint (stack-provided names)

| Variable | Default | What it does |
|---|---|---|
| `ERI_STACK_LLM_BASE_URL` | unset | Last-resort name for the OpenAI-compatible endpoint. The base `docker-compose.yml` fills it from `LLM_BASE_URL`; the code uses it only if `LLM_BASE_URL` and `LITELLM_BASE` are both empty. If nothing names an endpoint, the built-in default `http://litellm:4000/v1` applies. |
| `ERI_STACK_LLM_KEY` | unset | Same, for the API key: filled from `LLM_API_KEY` by compose, read only if `LLM_API_KEY` and `LITELLM_KEY` are empty. It is a secret: keep the real value in your `.env`, not in the compose file. |

Do not set these two by hand. They exist so that the compose `environment:` block (which beats the env file) cannot silently override what you set in `brain-assist.env`. Set `LLM_BASE_URL` and `LLM_API_KEY` instead.

## Owner identity

| Variable | Default | What it does |
|---|---|---|
| `OWNER_NAME` | see below | Display name of the owner used by the mail auto-reply. The real variable is `MAIL_AUTOREPLY_OWNER_NAME`; when it is empty the name falls back to `BRAIN_OWNER_NAME`, then to the display name in the user registry. |
| `OWNER_MXID` | unset | Matrix ID of the one human owner, for example `@alice:chat.example.org`. On `matrix-login-proxy` it is a required variable (the proxy answers 503 without it). On brain-assist the same value is read as `MATRIX_MONICA_OWNER_MXID`: it decides whose invitations are accepted and whose bridged rooms are read; empty means invitations stay pending. |
| `STATE_DB` | `$DATA_DIR/matrix_monica.db` | The real name is `MATRIX_MONICA_STATE_DB`: the SQLite file with the Matrix-to-CRM sync cursors and state. It lives in brain-assist's own data, never in the CRM or the memory store. |

The table names are the suffixes the code appends a prefix to (`MATRIX_MONICA_` and `MAIL_AUTOREPLY_`); set the prefixed name in your env file. Mail auto-reply also still reads the former name of its prefix as a fallback.

## Mail intake and mail card

The mail intake job is documented in [mail-intake](../mail-intake.md); the mail composer card in [mail-client](../mail-client.md).

| Variable | Default | What it does |
|---|---|---|
| `MAIL_BOT_MAX_PER_DAY` | `60` | One shared rolling-24-hour ceiling on unattended outbound mail: secretary replies, profile replies, owner-intake replies and the fixed abuse-report reply together. `0` = no ceiling. When it is reached the mail is left for the next run and one `bot_cap.hit` audit row an hour is written. |
| `MAIL_BOT_CAP_STATE` | `/data/mail_bot_cap.json` | Where that ceiling keeps its timestamps (no addresses, no content). |
| `MAIL_INTAKE_` | prefix family | Every mail-intake setting is read as `MAIL_INTAKE_<KEY>`: `MODE` (`off`, `dry_run` default, `live`), `STATE`, `MAX_PER_DAY` (20), `MAX_PER_HOUR` (8), `MAX_PER_RUN` (4), `FINANCE_SLUG`, `PAPERLESS_TAGS`, `PAPERLESS_WAIT_S` (20), `IDLE_WARN_DAYS` (7). The prefix alone is not a variable. |
| `MAIL_OWNER_REPLY_` | prefix family | Every setting of the assistant's e-mail answers is read as `MAIL_OWNER_REPLY_<KEY>`: `MODE` (`off` default, `dry_run`, `live`), `STATE`, `SENDER_PER_HOUR` (6), `SENDER_PER_DAY` (30), `MAX_PER_DAY` (60), `MAX_PER_RUN` (4), `SERVERS` (tool-server selectors offered to the owner, none by default), `TOOLS` (`read` default, `full`: in `live` the owner's mail gets the whole WhatsApp tool set, writes still ask the phone; a trial is always read-only). The prefix alone is not a variable. See docs/operate/mail-client.md. |
| `MAIL_INTAKE_` | prefix family | Every mail-intake setting is read as `MAIL_INTAKE_<KEY>`: `MODE` (`off`, `dry_run` default, `live`), `STATE`, `MAX_PER_DAY` (20), `MAX_PER_HOUR` (8), `MAX_PER_RUN` (4), `FINANCE_SLUG`, `FINANCE_TARGET`, `PAPERLESS_TAGS`, `PAPERLESS_WAIT_S` (20), `IDLE_WARN_DAYS` (7). The prefix alone is not a variable. |
| `FINANCE_TARGET` | `wrapper` | The real variable is `MAIL_INTAKE_FINANCE_TARGET`: where a forwarded order is proposed. `wrapper` (default) keeps the old tracker path. `native` proposes it in the native ERI Finance portfolio as ONE approval card (see [orders by e-mail](../finance-orders-by-mail.md)); it needs `FINANCE_WRITES_ENABLED`, `FINANCE_VIEW_ENABLED` and, on the finance service, `FINANCE_PORTFOLIO_SCREEN_WRITES`. |
| `IDLE_WARN_DAYS` | `7` | The real variable is `MAIL_INTAKE_IDLE_WARN_DAYS`: when intake is `live` and no owner mail was ever handled after this many days, `/health/deep` shows a `mail_intake:idle` warning (degraded) and one audit row a day. |
| `FINANCE_SLUG` | `finance` | The real variable is `MAIL_INTAKE_FINANCE_SLUG`: project slug for documents the intake classifies as finance. An empty value falls back to `finance`. |
| `FINANCE_WEEKLY_BRIEF` | off | Turns on the `finance-weekly` job: the weekly portfolio brief (a page in the person's Brain plus one short notification). Needs `FINANCE_VIEW_ENABLED`. Guide: `docs/operate/finance-weekly-brief.md`. |
| `FINANCE_WEEKLY_BRIEF_USERS` | the owner | Comma-separated user ids that get the brief (each reads their own portfolio through the finance view). |
| `FINANCE_WEEKLY_BRIEF_DAY` | `6` | Weekday of the brief, 0 = Monday ... 6 = Sunday. |
| `FINANCE_WEEKLY_BRIEF_AT` | `19:00` | Local time (the instance timezone) from which the brief is due. |
| `FINANCE_WEEKLY_BRIEF_GRACE_H` | `20` | Hours after the due time during which a cron tick may still send it (1-96). |
| `FINANCE_WEEKLY_BRIEF_STATE` | `/data/finance_brief_state.json` | Which weeks and months were already sent (week and month keys only: no amounts). |
| `FINANCE_WEEKLY_BRIEF_NEWS` | on | `0` skips the news section (no web search, no model call). |
| `FINANCE_WEEKLY_BRIEF_NEWS_MAX` | `8` | How many of the largest positions get a news search (0-20). The query is the instrument's name and symbol only. |
| `FINANCE_WEEKLY_BRIEF_MACRO_QUERIES` | two general market queries | `|`-separated general (non-personal) queries for market and macro news; empty = none. |
| `FINANCE_WEEKLY_BRIEF_CONCENTRATION_PCT` | `25` | A position above this share of the positions is listed as a concentration risk. |
| `FINANCE_WEEKLY_BRIEF_NONBASE_CCY_PCT` | `40` | Share held outside the base currency that raises the currency risk. |
| `FINANCE_WEEKLY_BRIEF_REGION_PCT` | `60` | Share in one region that raises the area risk. |
| `FINANCE_WEEKLY_BRIEF_CASH_MIN_PCT` | `3` | Cash and savings below this share of the account total raise the liquidity risk. |
| `FINANCE_WEEKLY_BRIEF_DROP_PCT` | `3` | A weekly fall of the net worth beyond this raises the performance risk. |
| `FINANCE_SCREEN_WRITES_ENABLED` | off | Turns on the writes of the ERI Finance app screens (record, correct, delete, restore) in brain-assist. Needs `FINANCE_VIEW_ENABLED`; the finance service has its own switch (`FINANCE_PORTFOLIO_SCREEN_WRITES`). Design: `docs/dev/eri-finance-app-writes.md`. |
| `FINANCE_CARD_SECRET` / `FINANCE_CARD_SECRET_FILE` | unset | Secret shared with the finance service: brain-assist signs every approved plan card with it (`X-Finance-Card-Proof`), the service accepts `via: card` only with a valid proof. Unset = the plan cards are refused. See `docs/operate/finance-plan.md`. |
| `FINANCE_SCREEN_WRITES_PER_MINUTE` | `10` | Screen writes one person may make in a minute. |
| `FINANCE_SCREEN_WRITES_PER_HOUR` | `60` | Screen writes one person may make in an hour. |
| `FINANCE_SCREEN_CHECKS_PER_HOUR` | `240` | Confirmation-token checks one person may make in an hour. |
| `FINANCE_SCREEN_UNDO_WINDOW_S` | `600` | Seconds during which a successful screen write can be undone with its inverse. |
| `FINANCE_SCREEN_CONFIRM_ABOVE` | `5000` | A value at or above this number (compared as written, no currency conversion) needs a single-use confirmation token, like a delete or a restore. |
| `FINANCE_SCREEN_SECRET` | random per start | Secret (24 or more characters) that signs the confirmation tokens; set it when more than one worker must accept each other's tokens. |
| `FINANCE_SCREEN_IDEM_STORE` | next to the approvals store | Path of the SQLite file that remembers the operation ids already applied (idempotent retries). |
| `PAPERLESS_TAGS` | `mail-intake` | The real variable is `MAIL_INTAKE_PAPERLESS_TAGS`: comma-separated Paperless tags put on uploaded documents. At most the first 4 are used. |
| `MAIL_CARD_SENDS_PER_MIN` | `5` | Per person, how many sends of mail cards are allowed in one minute. Over the limit the API answers 429. A non-numeric value falls back to 5. |

The per-day limit for the same check is `MAIL_CARD_SENDS_PER_DAY` (default 100). Raise the limits only if a person legitimately sends many mails from the app; the limits are a brake against a runaway tool or a stolen token.

## Matrix and messaging

ERI Messaging reads Matrix rooms with brain-assist's own account. The limits below keep each request bounded. Values are read as numbers; a non-numeric value falls back to the default.

| Variable | Default | What it does |
|---|---|---|
| `MATRIX_LOGIN_PROXY_URL` | unset: feature off | Base URL of the read-only `matrix-login-proxy` sidecar, used to find which WhatsApp number a room uses. The Matrix overlay sets it to `http://matrix-login-proxy:8000` on the `eri-bus` network. |
| `MATRIX_LOGIN_PROXY_TOKEN` | none: required by the overlay | Shared bearer token between brain-assist and `matrix-login-proxy`. The compose overlay refuses to start without it. Generate with `openssl rand -hex 32`; the proxy also accepts `MATRIX_LOGIN_PROXY_TOKEN_FILE`. Rotate by changing it on both containers. |
| `GMESSAGES_PROVISIONING_SECRET` | unset | Provisioning shared secret of the Google Messages bridge, used to read its login health (`GET /v1/messaging/bridge-status`). Prefer `GMESSAGES_PROVISIONING_SECRET_FILE` (mode 600, mounted into brain-assist); the plain variable wins if both are set. Needs `GMESSAGES_PROVISIONING_URL`. Never logged or returned. |
| `MESSAGING_AUDIO_MAX_BYTES` | `26214400` (25 MiB) | Largest voice-note upload accepted for transcription. Bigger files get HTTP 413. |
| `MESSAGING_CACHE_MAX_ENTRIES` | `2000` | Size cap of the in-memory cache of model results (summaries, translations). When full, new entries are not added until old ones expire (`MESSAGING_CACHE_TTL_S`, default 3600 seconds). |
| `MESSAGING_PENDING_CAP` | `5` | How many conversations the "who have you not answered" view shows at most, oldest first. |
| `MESSAGING_CHAT_ASSIST_MAX_MESSAGES` | `30` | How many of the most recent messages of a chat are sent to the model when you ask a question about it. |
| `MESSAGING_CHAT_ASSIST_MAX_CHARS` | `6000` | Character budget for that transcript. Each message is also cut to `MESSAGING_CHAT_ASSIST_BODY_CHARS` (600). |
| `WA_ALERT_REPEAT_S` | `86400` (24 h) | Seconds a WhatsApp outage stays quiet before the alarm is repeated. A value of zero or less, or a non-number, means the default. |

Larger values cost model time and tokens on every call; lower them if a small model times out. The pending-replies and ask-panel features are single-tenant: they act for the primary user only.

## Test and tooling variables

| Variable | Default | What it does |
|---|---|---|
| `BRAIN_ASSIST_HISTORY_DB` | `./history.sqlite` | Read only by `brain-assist/scripts/packs_latency_report.py` as the default for `--db`. Not read by the server; the server's history file is `CHAT_HISTORY_STORE`. |
| `BRAIN_ASSIST_TOKEN_FILE` | `test-token` | Read only by the helper scripts `brain-assist/scripts/bench.py` and `ws_client.py` as the default for `--token-file`: a file holding a bearer token for a test run. Not read by the server. |

## Tasks and maps

| Variable | Default | What it does |
|---|---|---|
| `TASKS_BACKEND` | unset | `pim`: every person's tasks (a shared scope such as `family` too) are their task lists in ERI's own PIM (`eri-pim`), with no connector per person: the Brain signs, per request, an actor that names that person and nothing else. A stored external `tasks` connector is ignored, not deleted. Unset: the store each person's `tasks` connector names, as before. Read at every request (the rollback is unsetting it; the resolver cache is keyed by it). Needs `ERI_PIM_ACTOR_SECRET` (or `_FILE`) and, on `eri-pim`, `ERI_PIM_DAV_ACTOR_ALLOW`. See `docs/operate/task-store-move.md`. |
| `TASKS_PIM_DAV_URL` | `http://eri-pim:8801` | The DAV listener of `eri-pim` that `TASKS_BACKEND=pim` talks to. The host name must be allowed for outbound calls (`OUTBOUND_ALLOWED_HOSTS` or `MCP_ALLOWED_HOSTS`). |
| `ERI_PIM_ACTOR_SECRET` / `ERI_PIM_ACTOR_SECRET_FILE` | none | brain-assist: the secret (at least 32 bytes, the same value `eri-pim` and the Brain API hold) the Brain signs the actor of `TASKS_BACKEND=pim` with. Without it every task call answers 503 `tasks.pim_secret_missing`. |
| `TASKS_DEFAULT_LIST_NAME` | `Inbox` | Name of the task list that is created when a person has no writable list of their own and no default list is chosen. An existing list named like "inbox", "tasks" or "reminders" is used first, so this only applies to a fresh account. |
| `OSM_LANGUAGE` | unset: the server language followed by `,en` | Value of the `Accept-Language` header sent to the OpenStreetMap services for place lookups, for example `fr,en`. Set it if place names should come back in a language other than the server's (`ASSIST_LANG`). |

## Urgent call (the assistant rings the person)

The assistant can ring a person's phone like an incoming call. Everything is off unless `URGENT_CALL_ENABLED` is set; how to turn it on, the policy and the audit rows are in [urgent-call.md](../urgent-call.md).

| Variable | Default | What it does |
|---|---|---|
| `URGENT_CALL_ENABLED` | `0` (off) | Master switch. Off: every `/v1/app/urgent-call/...` route answers 404 `urgent_call.off`, the model tool is not registered and the sweeper does not start. On is still not enough to ring anybody: each person must also switch it on for themself in ERI Chat. |
| `URGENT_CALL_STORE` | `/data/urgent_call.sqlite` | SQLite file with the calls, the audit rows, the registered automations, the quiet-hours choices and the global kill switch. |
| `URGENT_CALL_DAILY_LIMIT` | `3` | Calls per person per local day. A retry does not count. |
| `URGENT_CALL_COOLDOWN_S` | `1800` | Seconds between two calls to the same person. The automatic retry is exempt. |
| `URGENT_CALL_QUIET_START` / `URGENT_CALL_QUIET_END` | `23:00` / `07:00` | Default quiet hours (`HH:MM`, in the instance timezone `ASSIST_TZ`). A person can set their own with `PUT /v1/app/urgent-call/settings`. |
| `URGENT_CALL_WORKER` | `1` | The sweeper that marks unanswered rings as missed and sends the one retry. Only `0`, `false` or `no` turn it off; it never starts while the feature is off. |
| `URGENT_CALL_TICK_S` | `15` | Seconds between two sweeps. Minimum 1. |

## Assistant calls the person, assistant contact, low-data voice

Three small features of the voice side. Design and contracts: [SPEC 1004](../../brain-assist/spec/1004-low-data-voice-profile.md), [SPEC 1005](../../brain-assist/spec/1005-assistant-as-a-contact.md), [SPEC 1006](../../brain-assist/spec/1006-assistant-outbound-call.md). Each person also has their own switch in the app settings (`assistant_calls_enabled`, `assistant_contact_enabled`, both default off).

| Variable | Default | What it does |
|---|---|---|
| `ASSISTANT_OUTBOUND_CALLS` | `0` (off) | Master switch for the assistant phoning the person (`incoming_assistant_call` push). Off: every `/v1/app/assistant-call/...` route answers 404 `assistant_call.off`, the `call_me` tool is not registered and the sweeper does not start. |
| `ASSISTANT_CALL_DAILY_LIMIT` | `3` | Calls per person per local day started by jobs (morning brief, alarm, reminder escalation). |
| `ASSISTANT_CALL_PERSON_CEILING` | `10` | Hard ceiling per local day for calls the person asked for themself. |
| `ASSISTANT_CALL_EXPIRES_S` | `45` | How long a ring lives (clamped 15-120): the push TTL and `expires_s` in the payload. |
| `ASSISTANT_CALL_PUSH_APPS` | `phone` | Comma list of the push apps the ring goes to (the person's own registrations with encryption keys only). |
| `ASSISTANT_CALL_STORE` | `/data/assistant_call.sqlite` | SQLite file with the call sessions and the audit rows (codes and ids, no text). |
| `ASSISTANT_CALL_TICK_S` / `ASSISTANT_CALL_WORKER` | `10` / `1` | Sweeper interval, and `0` to keep the sweeper off. |
| `ASSISTANT_CONTACT_SYNC` | `1` | Instance switch for the assistant's own card in people's contacts. Needs eri-pim and `PIM_API=on`; each person must opt in. |
| `ASSISTANT_PHONE_E164` | unset | The assistant's own mobile/WhatsApp number in E.164 (`+...`), written on the contact card. Unset: taken from the linked device of wa-bridge, else the card goes without a number. Never logged. |
| `ASSISTANT_VOIP_URI` | `sip:assistant@eri.invalid` | The call endpoint on the contact card (a `sip:` URI the phone app recognises). |
| `ASSISTANT_CONTACT_RECONCILE_S` / `ASSISTANT_CONTACT_WORKER` | `21600` / `1` | How often the card of everybody who opted in is re-checked (minimum 300), and `0` to keep that loop off. |
| `VOICE_LOW_DATA` | `1` | `0`: the voice WebSocket never offers the Opus profile (`ready.features` loses `low_data`). libopus comes with the `av` package. |

## Video calls (links to a call with a guest)

A person creates a call link in an app or the dashboard; a guest opens it in a browser. Everything is off unless `VIDEO_CALLS_ENABLED` is set; the whole set-up (media server, DNS, ports) is in [video-calls.md](../video-calls.md). Secrets are read from files only.

| Variable | Default | What it does |
|---|---|---|
| `VIDEO_CALLS_ENABLED` | `0` (off) | Master switch. Off: every `/v1/calls/video...` route and the whole `/c/` guest page answer 404 `video.off`, and the sweeper does not start. |
| `VIDEO_CALL_STORE` | `/data/video_calls.sqlite` | SQLite file with the calls, the lobby, the recordings (ids and times only) and the audit rows (event codes, no names). Never holds an end-to-end key. |
| `VIDEO_CALL_BASE_URL` | unset | The `https://` origin of the guest page (for example `https://calls.example.org`), no path. Links are built from it, never from a request. Unset = calls cannot be created (`video.not_configured`). |
| `VIDEO_CALL_PUBLIC_HOST` | host of `VIDEO_CALL_BASE_URL` | The host `/c/` answers on. On that host ONLY `/c/` exists. Must be a different host from `BOOKING_PUBLIC_HOST`. |
| `VIDEO_CALL_ALLOW_ANY_HOST` | `0` | Development only: serve `/c/` on any Host. |
| `LIVEKIT_URL` | unset | The `wss://` address browsers use to reach the media server (signalling), for example `wss://rtc.example.org`. Also allowed in the page's CSP. |
| `LIVEKIT_API_URL` | `LIVEKIT_URL` with `http(s)`; the overlay sets `http://livekit:7880` | The address brain-assist calls the room API on (create/delete a room, count people), inside the Docker network. |
| `LIVEKIT_KEYS_FILE` | unset | Path of the file with ONE line `<api key>: <api secret>`, mode 600: the same file the media server reads with `--key-file`. brain-assist reads the key and the secret from it. |
| `LIVEKIT_API_KEY_FILE` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET_FILE` | unset | Alternative to `LIVEKIT_KEYS_FILE`: the key (it is an identifier, not a secret: a plain variable is accepted) and the secret, as separate files. There is no plain `LIVEKIT_API_SECRET` variable. |
| `VIDEO_CALLS_E2EE_OFF` | `0` | Allow a call to be made WITHOUT end-to-end encryption. Off: `e2ee: false` is refused (422 `video.e2ee_required`) and the apps keep their encryption switch locked on (capability `video_calls_e2ee_off` is false). |
| `VIDEO_CALL_TTL_S` | `3600` | Default life of a link and its call when the app does not ask for one. 60 s to 7 days. |
| `VIDEO_CALL_MAX_TTL_S` | `86400` | The longest life an app may ask for with `ttl_s` (a larger value is clamped). |
| `VIDEO_CALL_MAX_PARTICIPANTS` | `8` | People in one call at the same time (the room's cap on the media server). A link also cannot hand out more than three times that many join tokens. 2 to 50. |
| `VIDEO_CALL_JOIN_TOKEN_TTL_S` | `3600` | Life of the media-server token a guest gets when joining (never longer than the call). |
| `VIDEO_CALL_CREATE_PER_HOUR` | `20` | Calls one person may create per hour. |
| `VIDEO_CALL_MAX_ACTIVE` | `5` | Active calls one person may have at once. |
| `VIDEO_CALL_JOIN_PER_MIN` | `20` | Join attempts per client address per minute on the public page. |
| `VIDEO_CALL_PASSWORD_FAILS` | `5` | Wrong passwords per client address and call in 10 minutes before that address is locked out of that call. |
| `VIDEO_CALL_WORKER` | `1` | The sweeper that closes the rooms of expired calls and deletes old rows. Only `0`, `false` or `no` turn it off; it never starts while the feature is off. |
| `VIDEO_CALL_TICK_S` | `30` | Seconds between two sweeps. |
| `VIDEO_CALL_RETENTION_DAYS` | `7` | Days an ended call's row stays before it is deleted. |
| `VIDEO_CALLS_RECORDING_ENABLED` | `0` (off) | The host's record button (`POST /v1/calls/video/{id}/recording`). Needs a recorder (the hidden participant of the recorder image, installed with `recorder.install`): while none is installed the button answers 503 and nothing is ever shown as recording. See [video-call-recording.md](../../dev/video-call-recording.md). |
| `VIDEO_CALL_RECORDING_KEEP_DAYS` | `7` | Days the raw audio of a recorded call is kept before it is purged (the sweeper deletes the files and the names that went with them; the note and the contact entry stay). 1 to 90. |
| `VIDEO_CALL_RECORDING_DIR` | `/data/video_recordings` | Where the recorder writes the audio, one folder per recording. Only files inside it are ever read or deleted. |
| `VIDEO_CALL_NOTE_CATEGORY` | `Calls` | The Notes folder the finished call's note goes to. |
| `VIDEO_CALL_RECORDING_ATTEMPTS` | `3` | Times the processing of one recording is tried (5 minutes apart, then 10, ...) before it is marked failed. 1 to 10. |

Compose-only variables of `docker-compose.video.yml`: `LIVEKIT_CONFIG_FILE` (config file, default `./install/video-livekit.yaml`), `LIVEKIT_SIGNAL_BIND` (default `127.0.0.1:7880`), `LIVEKIT_MEDIA_BIND` (address the media ports 7881/tcp and 7882/udp are bound to, default `127.0.0.1`: nothing is reachable from outside until you set it), `LIVEKIT_MEM_LIMIT` (`512m`), `LIVEKIT_CPUS` (`2`).

## WhatsApp to other people (off by default)

The assistant can text a person from the owner's address book ("send a message to Nova") **from the assistant's own WhatsApp number** (the number wa-bridge is paired with). It is a two-step tool: it prepares a draft with the recipient (number partly masked) and the exact text, and sends only after the owner's explicit yes in their next message. The first message to a number starts with a one-line introduction ("Hi, I'm <assistant>, <owner>'s assistant.") in the owner's language; later messages do not. Sending from the owner's *own* number is not available yet.

**Ban risk.** WhatsApp bans numbers that message many people who did not expect it, especially new numbers. Keep volumes low, only write to people who know the owner, and do not enlarge the caps on a fresh number. A banned assistant number takes the whole WhatsApp channel down.

| Variable | Default | What it does |
|---|---|---|
| `WHATSAPP_THIRD_PARTY_SEND` | off | Kill switch. Unset or `0`: the tool refuses with a clear message, even for a draft already prepared. Set `1` to enable. |
| `WHATSAPP_THIRD_PARTY_NEW_PER_DAY` | `20` | Per person, in the last 24 h: how many numbers never written to before may receive a first message. |
| `WHATSAPP_THIRD_PARTY_MSGS_PER_DAY` | `100` | Per person, in the last 24 h: how many messages to other people in total. |
| `WHATSAPP_THIRD_PARTY_GAP_S` | `4` | Minimum pause in seconds between two sends. |
| `WHATSAPP_THIRD_PARTY_JITTER_S` | `3` | Random extra pause (0 to this many seconds) added to the gap. |
| `WA_OUTBOUND_STORE` | `/data/wa-outbound.sqlite` | SQLite file with the audit log (one row per attempt: who, contact id, last 2 digits, time, result, text length; never the text or the full number) and a salted hash of each number already written to. |

Never-contact list: numbers in `secretary.blocklist` of `channels.json` are never written to (the same list that silences them as inbound senders). Numbers the bridge reports as not on WhatsApp (landlines, typos) and groups are never written to. A reply from the person arrives on the normal inbound path: an unknown sender is handled by the secretary role (the reply is kept for the owner with `leave_message`), a trusted contact by name; the assistant does not treat it as a continuation of the owner's chat.
