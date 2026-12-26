# ERI Finance numeric engine (sidecar)

Two parts of ERI Finance need the Rust engine and have no Python twin by design: the **bands** of the cash forecast (the p10/p50/p90 of the
cash of each pool) and the **tax estimate** of ERI Fiscale. Without the engine nothing breaks and nothing is invented:

| Without `FINANCE_ENGINE_URL` | What the person sees |
|---|---|
| Cash forecast | the deterministic line only: `engine: python`, `paths: 0`, `bands: false` |
| Tax estimate | «not available» (the tax part says the engine is not running; no number is shown) |

Off by default. It is a separate container so that the numeric code runs with nothing: no network, no volume, no secret, no file.

## Switch it on

1. Make sure the image exists for your tag (`eri-finance-engine`, built by the Publish workflow from `rust/bins/eri-finance-engine-server/Dockerfile`).
2. Start it next to finance-agent, **in the same command** (it shares the network namespace of finance-agent, so recreating finance-agent
   recreates the sidecar's network):

   ```sh
   docker compose --profile finance --profile finance-engine up -d finance-agent finance-engine
   ```
3. Tell finance-agent where it is, in `finance-agent.env` (or the environment of the compose project): `FINANCE_ENGINE_URL=http://127.0.0.1:8802`,
   then `docker compose ... up -d finance-agent finance-engine` again.
4. Turn on the parts that use it: `FINANCE_PLAN_CASHFLOW_FORECAST` (bands) and, once the tax caller is deployed, `FINANCE_PLAN_CASHFLOW_TAX`.

## What the sidecar is

- `network_mode: service:finance-agent`: it listens on that container's `127.0.0.1:8802` and nowhere else. The server **refuses to start** on any
  non-loopback address, so a wrong `FINANCE_ENGINE_LISTEN` cannot expose it. No published port, no network of its own.
- Image: a static binary on `scratch`, user `10001`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, `mem_limit` 1g (`SB_FINANCE_ENGINE_MEM_LIMIT`), 4 cpus,
  `pids_limit` 128.
- Health: `HEALTHCHECK` runs `/eri-finance-engine --health` (the image has no shell). `docker inspect --format '{{.State.Health.Status}}' <container>`.
- Knobs: `FINANCE_ENGINE_THREADS`, `FINANCE_ENGINE_CONCURRENCY`, `FINANCE_ENGINE_TIMEOUT_SECS` (see [env](env/integrations.md)).
- Pin the image by digest in a real deployment ([pinning](../dev/pinning.md)).

## Checks

- `docker compose --profile finance --profile finance-engine config` shows the sidecar with `network_mode: service:finance-agent`.
- From finance-agent's container the engine answers on loopback; from any other container it does not exist.
- A cash forecast reply says `engine: rust`, `bands: true`. If it says `engine: python` the engine is down, not reachable, or an older one that does not know the operation:
  the answer stays correct, only without bands.

Design and the request format: [eri-finance-engine](../dev/eri-finance-engine.md).
