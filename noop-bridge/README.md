# noop-bridge: NOOP → Open Wearables, without Google

Brings the WHOOP wristband data read by **NOOP** (the offline app,
[ryanbr/noop](https://github.com/ryanbr/noop)) into **Open Wearables**, from which
the Brain already reads it (the "wearables" connector, ERI Health, ingest). No Health
Connect, no Google services, no WHOOP cloud.

```
NOOP (Android) ──PUSH_PROTOCOL 1.0, HTTPS/LAN──▶ noop_sync (one per user, SQLite)
                                                    │ read-only
                                                    ▼
                                               noop-bridge ──SDK sync──▶ Open Wearables ──▶ Brain
```

## Why this way

* **The phone side already exists, in the official app.** Since v11.0 NOOP Android has
  *Settings → Advanced → Self-hosted push* (experimental, off by default,
  upstream old PR 1631): it sends new data after every sync with the
  wristband, with cursors, idempotency, retry and a "last push" status. The format
  is documented in
  [`docs/PUSH_PROTOCOL.md`](https://github.com/ryanbr/noop/blob/main/docs/PUSH_PROTOCOL.md).
  No fork of the app is needed.
* **The reference receiver already exists:**
  [bhelm/noop_sync](https://github.com/bhelm/noop_sync), written by whoever wrote
  the protocol (full validation, multi-part replacement windows,
  per-batch idempotency). It is used as is, one per user: one token and one
  database each is also the simplest possible multi-user isolation.
* **This service only does the translation** towards Open Wearables' SDK endpoint
  (`POST /api/v1/sdk/users/{user_id}/sync`, Health Connect format).

## What arrives in Open Wearables

| NOOP (stream · field) | Open Wearables | Notes |
|---|---|---|
| `dailyMetric.restingHr` | `resting_heart_rate` | at 04:00 local of the day (inside the night) |
| `dailyMetric.avgHrv` | `heart_rate_variability_rmssd` | NOOP computes RMSSD, like Health Connect |
| `dailyMetric.spo2Pct` | `oxygen_saturation` | night average |
| `dailyMetric.respRateBpm` | `respiratory_rate` | night average |
| `dailyMetric.steps` | `steps` | at 12:00 local (NOOP's estimate) |
| `sleepSession` (+ `stagesJSON`) | sleep session with in_bed / light / deep / rem / awake stages | manually corrected start respected |
| `workout` | workout (type, duration, kcal, avg/max HR, distance, steps) | WHOOP sport → OW type, otherwise `other` with the name in the title |
| `hrSample` | `heart_rate` | average per bucket (`NOOP_BRIDGE_HR_BUCKET_S`, default 60 s) |

These do **not** go into Open Wearables (it has no matching type): WHOOP *recovery* and
*strain*, skin temperature deviation, estimated daily kcal,
diary. They stay in noop_sync's database; its optional MCP endpoint
(`noop_health_summary`) exposes them read-only if ERI needs them one day.

## Deployment (server)

1. **Receivers.** For each user a long token and one noop_sync. See
   [`compose.example.yml`](compose.example.yml): user names and ports must be
   adapted, the tokens live in files outside the repository:

   ```sh
   install -d -m 700 secrets
   python3 -c 'import secrets; print(secrets.token_urlsafe(48))' \
     | sudo install -o 10001 -g 10001 -m 0400 /dev/stdin secrets/noop_sync_token_<user>
   ```

   The example's `NOOP_SYNC_STREAMS` limits the receiver to what the bridge
   uses (HR, days, nights, workouts): NOOP will not send R-R, IMU or the raw
   sensor logs.

2. **Reachability from the phone.** NOOP accepts:
   * **HTTPS** to any host name, e.g. a Caddy entry
     `noop.<domain>` that forwards to each receiver (with a different
     `NOOP_SYNC_PREFIX` per user, e.g. `/alice/noop-sync`, and a
     `handle_path`/`reverse_proxy` per prefix). The proxy must let
     `Authorization` and `Content-Encoding: gzip` through and accept 4.1 MiB bodies.
   * **HTTP** only to *numeric* private IPs: LAN (`http://<LAN-IP>:8091/noop-sync`)
     or Tailscale's ULA IPv6 (`http://[fd7a:…]:8091/noop-sync`, reachable
     anywhere with Tailscale on). The Tailscale IPv4 `100.x` is **not** allowed
     (it is not RFC 1918) and neither are plain host names.

3. **Bridge.** Mount each receiver's volume at `/noop/<Brain user>`
   (the folder name *is* the user) and give it `ERI_BRAIN_API_URL` +
   `BRAIN_REST_TOKEN`: it takes the Open Wearables credentials from that user's
   "wearables" connector, the same as eri-brain-ingest. Alternatively, for a
   single user, `WEARABLES_URL`/`WEARABLES_TOKEN`/`WEARABLES_USER_ID` +
   `WEARABLES_OWNER`. A user without a configured connector is skipped.

   The bridge runs with UID 10001 like noop_sync (the database is in WAL mode and even
   a reader must open the `-shm` file), but opens the database read-only.

## Phone configuration (NOOP ≥ 11.0)

*Settings → Advanced → Self-hosted push*:

1. **Endpoint URL**: the one from step 2 (ends with the prefix, `/noop-sync`).
2. **Bearer token**: the content of the file `secrets/noop_sync_token_<user>`
   (NOOP keeps it encrypted in the Keystore).
3. **Save destination → Verify connection**: it must say "the receiver
   supports 4 of 12 data types". No health data is sent in
   this check.
4. **Enable automatic export**. *Wi-Fi only* is on by default:
   turn it off if the endpoint is also reachable on the move (Tailscale/HTTPS).
5. **Export now** for the first push; then it runs by itself after every
   sync with the wristband and at app start. The screen shows
   the last push and any error.

## Variables

| Variable | Default | What it does |
|---|---|---|
| `NOOP_BRIDGE_DATA_ROOT` | `/noop` | one folder per user containing `noop_sync.sqlite3` |
| `NOOP_BRIDGE_DB_NAME` | `noop_sync.sqlite3` | database name inside each folder |
| `NOOP_BRIDGE_STATE` | `/state/noop_bridge.sqlite3` | what has already been delivered |
| `NOOP_BRIDGE_INTERVAL_MIN` | `15` | minutes between rounds |
| `NOOP_BRIDGE_HR_BUCKET_S` | `60` | HR resolution; `0` raw, `-1` do not send it |
| `NOOP_BRIDGE_HR_DAYS` | `30` | HR older than this is not sent (`0` = all) |
| `NOOP_BRIDGE_TZ` | `TZ` or `Europe/Rome` | time zone used to anchor the daily values |
| `ERI_BRAIN_API_URL`, `BRAIN_REST_TOKEN` | | the Brain's connector registry |
| `NOOP_BRIDGE_WEARABLES_BASE` | `WEARABLES_URL` | allowed Open Wearables bases (comma-separated), e.g. `http://open-wearables-app:8000`. Each user's connector URL must have the same scheme, host and port (and be under the path); otherwise the user is skipped. No base = nothing sent. Redirects are not followed. |

## How it behaves

* **Incremental and idempotent.** Days, nights and workouts: only what
  whose translation changed is resent (per-element fingerprint). HR: bookmark on
  noop_sync's rowid; a minute completed by a late catch-up is recomputed
  in full and overwrites the partial one (same instant, same ID). The state
  advances only after a 2xx response.
* **Errors.** Network, 408, 429, 5xx: 3 quick attempts per request, then the round
  is abandoned and retried with growing back-off (up to 6 h); the bookmark never moves
  past undelivered data. HR and daily items are independent: a failure in one does
  not stop the other.
  401/403/404/422: configuration error, written to the log. A user in
  error does not stop the others. Tokens and bodies never end up in the log.
* **Receiver recreated** (`receiverStateId` changed): the bridge starts over
  for that user. `python -m noop_bridge --reset <user>` does the same by
  hand.

## Operating it: status, health, replay, freshness

* `python -m noop_bridge --status` prints the aggregate delivery state (last OK
  round, consecutive failures, HR backlog in rows, age of the newest HR sample
  received and delivered). It never prints health records.
* The container `HEALTHCHECK` is `--health`: unhealthy after 3 failed rounds in a
  row, or when no round succeeded for 6 h, or when the loop stopped. (The old check
  only looked at the loop heartbeat and stayed green while every round failed.)
* `python -m noop_bridge --replay <user> <days>` re-sends the HR of the last N days
  and ALL daily items and workouts (a few dozen rows) as a reconciliation; Open
  Wearables upserts on stable ids/instants. Nights are NOT replayed unless you add
  `--include-sleep`: Open Wearables merges a re-sent night by union of stages (read in
  its code, not verified in production), so only do that on purpose.
* `tools/noop_freshness.py` is a host-cron check (wrap it in `hc-run`) that
  separates PHONE (no new samples reach noop_sync), BRIDGE (receiver has data Open
  Wearables lacks) and LOOP (bridge stopped) and can push gauges to a Pushgateway.
  It also works with the old image: it only reads the two SQLite files.

## Known limits

* Open Wearables processes the SDK asynchronously: a 202 means "queued",
  not "saved". A worker-side error is visible only in Open Wearables' logs.
* Workouts edited in NOOP after the first push are not updated
  (Open Wearables ignores a workout with the same start/end; if the start
  or end change, a second workout appears). Edited nights are
  merged with the one already present (union of stages), not replaced.
* A daily value that goes back to `null` in NOOP stays in Open Wearables with the
  previous value.
* In Open Wearables the data appears with provider "google" (the SDK endpoint accepts
  only apple/samsung/google); the real origin is in the source field: app `com.noop`,
  device "WHOOP (NOOP)".
* Self-hosted push is **experimental** in NOOP and Android only.

## Licences

NOOP and noop_sync are under PolyForm Noncommercial 1.0.0 (personal use
allowed). This bridge copies no code from them: it reads the protocol's documented format
and noop_sync's SQLite schema.
