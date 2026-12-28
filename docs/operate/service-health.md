[Index](README.md)

# Service health

The «System health» card on the home page, the topbar pill and the **System** tab all read one route,
`GET /v1/health/services`. Nobody keeps a list of names: the list is built from the **effective configuration** each time
the answer is computed (cached 15 s), so a setting changed from the web UI shows up within a quarter of a minute, with no
redeploy.

## What decides whether a service is listed

| State | When | Shown as |
|---|---|---|
| not configured | no flag, no address, no saved connection | not listed (the answer carries a `not_configured` count) |
| `off` | its flag is set to a false value (`0`, `false`, `no`, `off`) and nothing else enables it | listed, grey, never counted as down |
| `up` | probed and answered in under 1.5 s with a status below 500 (401 and 404 count as alive) | green |
| `degraded` | answered with 5xx, or slower than 1.5 s, or the ingest is older than 12 h | amber |
| `down` | refused, timed out, DNS failure, database error | red, with a short code (`timeout`, `refused`, `dns`...) |
| `unknown` | enabled, but no address to probe | grey, «no address» |

Probes run server-side, in parallel, with a 2 s timeout, from the `eri-brain-api` container. The browser receives ids,
labels, groups, a status, a latency and a short code. **Addresses, headers and tokens never leave the server.** There is no
`docker.sock` involved: a service is reachable over the compose network or it is `down`.

## Where the entries come from

1. **Connectors.** Every integration in the connector catalogue (`packages/brain_core/connectors/`) that has a `url` field
   appears by itself, as soon as its address is set in the environment or saved from the web UI (Settings, Services).
   Adding a connector adds its health row with no other change. An optional `health_path` attribute on the connector class
   picks the probed path (default `/`).
2. **Declarations** in `eri-brain-api/brain_api/service_health_decls.py` for the native services and features. One call:

   ```python
   declare(id="eri-example", label="Example", group="files", what="What it is, in one line",
           url_env=("ERI_EXAMPLE_URL",), default_url="http://eri-example:8080", path="/health",
           flag_env=("ERI_EXAMPLE_ENABLED",), critical=False)
   ```

   `group` is one of `core, data, assistant, communication, files, finance, integrations, infrastructure`. `always=True` is
   for core pieces that need no setting. `flag_prefixes` lists the `<PREFIX>*_ENABLED` flags the declaration speaks for.
   `probe` is `http` (default), `tcp`, `self`, `postgres` or `ingest`. A `critical` service that is down turns the pill red.
3. **Scheduled-job freshness (optional).** If `HEALTH_FRESHNESS_FILE` names a JSON file written by a host job
   (`{"items": [{"id": "backup-db", "label": "Database dump", "last_ok_at": "<ISO time>", "max_age_s": 90000}]}`), each
   item becomes an *Infrastructure* row: up within `max_age_s`, degraded up to twice that, down after. No file, no rows.

A test (`eri-brain-api/tests/test_service_health.py`) fails when a `*_ENABLED` flag documented under `docs/operate` has no
declaration: add the flag to a declaration (`flag_env` or `flag_prefixes`) or, if it is only an in-process behaviour switch,
list it in `NO_PROBE` in `service_health_decls.py`.

## Address resolution

For each entry the address is, in order: `HEALTH_URL_<ID>` (the id upper-cased, `-` as `_`; also enables the entry), the
entry's `url_env` variables, the first saved connection of that service, the declaration's `default_url`. The default
applies only once something enabled the entry. A `url_env` variable set to an empty string on a core entry means «off on
purpose» (for example `RERANK_URL=`).

## Retired services

Monica was decommissioned and purged from the RAG: it is no longer probed, its connector never shows as a service, and its
leftover ingest rows are hidden from the «recent ingest» and «never ran» lists.

## Variables

Documented with the others in [env/brain-api-and-core.md](env/brain-api-and-core.md): `HEALTH_URL_<ID>`,
`HEALTH_FRESHNESS_FILE`, and the address variables `DASHBOARD_URL`, `BRAIN_AUTH_URL`, `ERI_MAIL_URL`, `WA_BRIDGE_URL`,
`ERI_SHARE_URL`, `FINANCE_AGENT_URL`; the flag `WHATSAPP_ENABLED`.
