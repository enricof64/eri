# Restarting brain-assist without killing live work

SPEC §217, from `docs/design/2026-11-15-resilient-session-state.md`. brain-assist is one process (`--workers 1`: the
session state is in its memory), and a deploy recreates the container about six times a day. This is what makes a
restart cheap.

## What changed in the image

`CMD` is now `python -m assist.serve` (it is `uvicorn assist.main:app --workers 1 --proxy-headers` plus a SIGTERM
hook and `--timeout-graceful-shutdown`). The plain CLI had a real defect: uvicorn runs the lifespan shutdown (the
turn drain, the push flush, the WhatsApp stop) only after **every** connection has closed, and an open HTTP stream
(`/v1/chat/completions` with `stream: true`, ERI Code `/events`) kept it waiting until Docker's SIGKILL. Verified on
the uvicorn pinned in `requirements.lock`.

On SIGTERM now:

1. `draining` is set at once. `/health` reports it, new turns on a socket that races in are refused with close code
   **1012** (service restart, the clients reconnect and re-send), ERI Code event streams end (clients resume from
   `id: seq`), and an OpenAI-compatible stream still working a few seconds before the timeout says goodbye itself
   (a last chunk, `server.restarting`, `[DONE]`) instead of being cut.
2. uvicorn closes every WebSocket with 1012 and waits at most `SHUTDOWN_GRACEFUL_S` for HTTP streams, then cancels
   them. Chat turns are detached from their socket and keep running meanwhile.
3. The lifespan shutdown runs: turns suspended on a phone action get a note in the conversation, the running ones
   get `TURN_DRAIN_S` (clamped, see below), the leftovers are cancelled and each records
   «Interrotto dal riavvio del server: la richiesta non è stata completata, riprova.» with the same `turn_id`, so the
   client's re-send reuses the stored message (no second bubble). Their `turn_state` is `error: interrupted`.
   No push is sent for those.

## The budget, and the line to put in the compose file

```
SIGTERM ── up to SHUTDOWN_GRACEFUL_S (15) for HTTP streams ── up to TURN_DRAIN_S (20) for the turns ── cleanup
└────────────────────── never past  STOP_GRACE_S (45) - 8 s margin, counted from SIGTERM ──────────────┘
```

`STOP_GRACE_S` (default 45) tells the process what the container's grace is, because it cannot read it. Every wait
of the shutdown (the turn drain, the pushes still in their grace, the wait for cancelled turns to write their note) is
capped by what is left of `STOP_GRACE_S - 8` since SIGTERM, with a warning in the log when `TURN_DRAIN_S` had to be
cut: a host that still sets `TURN_DRAIN_S=30` cannot run into the SIGKILL that would skip the cleanup and make the
next start count an unclean restart. Keep the two numbers equal:

```yaml
  brain-assist:
    stop_grace_period: 45s        # the bundled docker-compose.yml already says so
    environment:
      STOP_GRACE_S: "45"          # same number, in seconds
      # SHUTDOWN_GRACEFUL_S: "15" # how long open HTTP streams may delay the shutdown
      # TURN_DRAIN_S: "20"        # how long running chat turns may finish their answers
```

(In the bundled `docker-compose.yml` `STOP_GRACE_S` is set for you, `${STOP_GRACE_S:-45}`; the other two go in
`brain-assist.env`.)

If you want a longer drain, raise `stop_grace_period` and `STOP_GRACE_S` together (60 s leaves 33 s for the drain).
A host compose file that overrides `command`/`CMD` with `uvicorn ...` loses all of this: use `python -m assist.serve`.
`assist.serve` does not read the CLI's `UVICORN_*` variables (`FORWARDED_ALLOW_IPS` still works); `ASSIST_HOST`
(default `0.0.0.0`) and `ASSIST_PORT` (default 8000) replace `--host/--port`.

## Deploy when idle

```bash
scripts/deploy-when-idle.sh                     # waits up to 5 min for active_turns == 0, then up -d brain-assist
scripts/deploy-when-idle.sh -t 120 -- -f /path/to/docker-compose.yml --env-file /path/to/.env
scripts/deploy-when-idle.sh -n                  # dry run
```

The first deploy of this image stops a container that still runs the old code: its `/health` has no `active_turns`, so the
script says «not answering» and deploys at once. It polls `/health` inside the container (`docker compose exec`, the image has no curl) and prints what it did: idle
after N s, or «deploying anyway (forced)» when the timeout ran out (exit 0: a deploy that never happens is worse than
a cut turn the restart note and the retry already cover), or «not answering» when the container is down.
`active_turns` counts running, detached and phone-suspended turns and open API requests. ERI Code viewer streams are
reported as `open_streams` and do **not** count, or an open screen would block every deploy. Background jobs are not
counted: they are persisted and resume at start.

## What to watch

`GET /health/deep` carries a `lifecycle` block (no auth, integers and timestamps only):

| Field | Meaning |
|---|---|
| `counters.restarts` | starts since the counters began (a file in the data volume, `LIFECYCLE_STORE`, default `$DATA_DIR/lifecycle.json`) |
| `counters.unclean_restarts` | starts whose previous process never reached the end of its shutdown: a SIGKILL, an OOM, a host reset |
| `counters.interrupted_turns` | chat/API turns cut by a restart (they left the note above) |
| `counters.suspended_at_shutdown` | turns waiting for a phone answer when SIGTERM came |
| `counters.action_result_without_pending` | a phone answer that found no suspended turn (after a restart). **The gate for phase 2** of the design: persist suspended turns only if this stays above about one a week |
| `loop_lag` | `last_ms`, `p99_ms`, `max_ms` over the last minute, `max_since_start_ms`: how late the event loop wakes up (answers the «one worker caps the loop» claim) |
| `active_turns`, `running`, `suspended`, `detached`, `api`, `open_streams` | live work, as on `/health` |

A Prometheus blackbox probe already scrapes the health URLs ([SPEC §38.3](../brain-assist/SPEC.md)); brain-assist has
no `/metrics` endpoint and no metrics dependency. To graph these numbers, add a JSON exporter (or a Healthchecks
pinger) on `/health/deep`. The shutdown also logs one line, `shutdown: SIGTERM with {...}`, with what was in flight.

## Suspended turns that survive a restart (experimental, off)

SPEC §219. A turn that asks the phone for an action waits in memory; a restart used to lose it (the phone's late
answer got `action.unexpected`). With `ASSIST_SUSPENDED_TURNS=1` the suspension is also written to
`$DATA_DIR/suspended_turns.sqlite` and the first `action_result` that finds no live turn resumes it, once.

**Turn it on only if `counters.action_result_without_pending` says it is worth it** (the design asks for more than
about one a week): it keeps a copy of a turn's messages (the person's text and the tools' results) on disk for a few
minutes. Safeguards: chat/API clients only (never voice), a TTL of `SUSPENDED_TURNS_TTL_S` (default 300 s), the row
is deleted by the claim itself (a turn resumes at most once), the person and the work space are re-checked on the new
socket, the file is 0600 with `secure_delete`, no token or principal is stored, and `sqlite-snapshot.py` skips it. A
turn that holds anything that cannot be rebuilt (an image, a location answer, tool packs, an agent, a ticking timer)
is not stored and is lost as before. An expired row writes the restart note in its conversation. Counters:
`suspended_saved`, `suspended_resumed`, `suspended_expired`.

To check it on a test install: start a chat turn that needs a phone action, `docker kill -s KILL brain-assist`, start
it again, reconnect the app with the same conversation: the phone's answer continues the turn. Not verified against a
real app (see SPEC §219).
