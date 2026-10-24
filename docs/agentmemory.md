# agentmemory: a side dependency

[agentmemory](https://github.com/rohitg00/agentmemory) (Rohit Ghumare,
Apache-2.0) is the memory of the **coding agents**: Claude Code, Pi, Hermes or
any agentmemory client record sessions and observations into it through hooks,
and it hands back the relevant lessons, decisions and context when the next
session starts. Second Brain does not reimplement that: it puts its own
identity and ownership model in front of it and reads from it.

It is a **side dependency**. Second Brain starts and works without it; the
coding-agent memory, the dashboard's *AgentMem* tab and ERI Code's lessons are
what you get when you add it. It is **not one of the published images** and you
build it yourself, from upstream, with the files in this repository.

## Why it is not published

agentmemory runs on the [iii](https://github.com/iii-hq/iii) engine, licensed
**Apache-2.0 AND Elastic-2.0**. Elastic-2.0 lets you use and redistribute the
software but forbids offering it to third parties as a hosted or managed
service. A public container image of it, published by this project, would be
exactly such a redistribution, with that restriction attached to everyone who
pulls it. So:

* `agentmemory/` stays in the repository: a Dockerfile that takes
  `iiidev/iii` and a **pinned** `@agentmemory/agentmemory` from upstream (same
  recipe as upstream's `deploy/coolify`), the engine config and a small
  entrypoint;
* the CI does **not** build or publish that image unless the repository
  variable `PRIVATE_IMAGES` names it (the author keeps it in a private GHCR
  package that way; forks never build it);
* you build it locally with the compose overlay below. Using it yourself, for your own
  agents, is what both licences allow.

## Where it fits

```
coding agents ──token──▶ agentmemory-gateway :3110 ──AGENTMEMORY_SECRET──▶ agentmemory :3111
dashboard /api/agentmemory/ ──X-Gateway-Secret──┘        │
                                                         └─▶ mem0-api /v1/memory-access/agent-namespaces
brain-assist (ERI Code) ──CODE_AGENTMEMORY_URL──▶ gateway /agentmemory/smart-search
mem0-api /v1/health/services ──AGENTMEMORY_URL──▶ /agentmemory/health
```

* **agentmemory-gateway** (published image, profile `agentmemory`) is the only
  way in. agentmemory has no users; the gateway authenticates every request
  with a Second Brain token, asks mem0-api which agent scopes the caller may
  read and write, and forces agentmemory's `agentId` namespace to that scope.
  The model is in [`docs/identity/agent-memory.md`](identity/agent-memory.md).
* **mem0-dashboard** routes `/api/agentmemory/` to the gateway, forwarding the
  signed-in identity with `AGENTMEMORY_GATEWAY_SECRET`.
* **brain-assist** (ERI Code) reads lessons for a task from
  `CODE_AGENTMEMORY_URL` + `/agentmemory/smart-search`; optional, best effort.
* **mem0-api** lists it among the services of `/v1/health/services`.

## Run it

1. Secrets in `.env` (`openssl rand -hex 32` each):

   ```
   AGENTMEMORY_SECRET=...           # gateway ↔ agentmemory; agents never see it
   AGENTMEMORY_GATEWAY_SECRET=...   # dashboard (nginx) ↔ gateway
   # where agents on other machines reach the gateway (default loopback):
   # SB_AGENTMEM_BIND=100.x.y.z     # e.g. the server's Tailscale IP
   # SB_AGENTMEM_PORT=3110
   ```

2. Save this overlay as `docker-compose.agentmemory.yml` next to
   `docker-compose.yml` and build/start agentmemory plus the gateway:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.agentmemory.yml \
     --profile agentmemory up -d --build agentmemory agentmemory-gateway
   ```

   ```yaml
   services:
     agentmemory:
       build: { context: ., dockerfile: agentmemory/Dockerfile }
       image: agentmemory:local
       profiles: ["agentmemory"]
       # no `ports:` — 3111 published = every agent's memory open to the LAN
       mem_limit: 2g            # engine + worker + vector index, ~1 GiB in use
       stop_grace_period: 30s   # stop = worker, engine flush to /data, engine
       environment:
         AGENTMEMORY_SECRET: ${AGENTMEMORY_SECRET:?set AGENTMEMORY_SECRET in .env}
         # 0.9.30+ refuses writes whose Origin is not allowed, and the gateway
         # forwards the browser's: list the dashboard origins here.
         VIEWER_ALLOWED_ORIGINS: ${CORS_ORIGINS:-http://localhost:8769}
       volumes: [agentmemory-data:/data]
       healthcheck:
         test: ["CMD", "node", "-e", "const h=require('http');const r=h.get('http://localhost:3111/agentmemory/mcp/tools',{headers:{authorization:'Bearer '+(process.env.AGENTMEMORY_SECRET||'')}},res=>process.exit(res.statusCode===200?0:1));r.on('error',()=>process.exit(1))"]
         interval: 30s
         timeout: 10s
         start_period: 60s
     agentmemory-gateway:
       depends_on: { agentmemory: { condition: service_healthy } }
   volumes:
     agentmemory-data:
   ```

3. Optional consumers:

   | Variable | Service | Value |
   |---|---|---|
   | `AGENTMEMORY_UPSTREAM` | agentmemory-gateway | default `http://agentmemory:3111` |
   | `AGENTMEMORY_URL` | mem0-api (health page) | `http://agentmemory:3111` |
   | `CODE_AGENTMEMORY_URL` | brain-assist (ERI Code lessons) | `http://agentmemory-gateway:3110` |
   | `CODE_AGENTMEMORY_TOKEN_FILE` | brain-assist | file with a «Collega un agente» token for the code agent's scope |

4. Connect each agent with a token from **Accessi alle memorie → Collega un
   agente** (see [`docs/identity/agent-memory.md`](identity/agent-memory.md)):
   `AGENTMEMORY_URL=http://<server>:3110` and `AGENTMEMORY_SECRET=<token>` in
   the agent's environment.

## Health check

```bash
# agentmemory itself (inside the network; public route)
docker compose exec agentmemory-gateway python -c \
  "import urllib.request;print(urllib.request.urlopen('http://agentmemory:3111/agentmemory/health').status)"   # 200
# the gateway: 200 only when agentmemory's worker answers (503 otherwise)
curl -s -w '\n' http://127.0.0.1:3110/healthz              # {"status":"ok","agentmemory":"ok"}
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3110/agentmemory/sessions          # 401 without a token
# from another machine: port 3111 must NOT answer
curl -s -m 3 http://<server>:3111/agentmemory/health || echo "closed, as it should be"
```

The image has its own healthcheck on `/agentmemory/livez`, which the worker
serves: an engine running without its worker (every route 404) is
*unhealthy*. The overlay's healthcheck calls an authenticated route
(`/agentmemory/mcp/tools` with `AGENTMEMORY_SECRET`), so a secret that does not
match the gateway's shows up as an *unhealthy* container rather than as a
stream of 401s.

## Upgrading

`agentmemory/Dockerfile` pins everything with build ARGs:
`AGENTMEMORY_VERSION` (npm, currently 0.9.30) and `III_VERSION` =
`III_SDK_VERSION` (currently 0.22.1). The worker speaks the wire protocol of
the engine it was built against, so the engine moves with the `iii-sdk`
dependency of the agentmemory release, never alone; the build refuses a
mismatch and fails if npm resolves another agentmemory version.

How it runs: the upstream `agentmemory` CLI starts the iii engine with
`agentmemory/iii-config.yaml` (state in `/data`), then runs the worker.
`agentmemory/entrypoint.sh` routes `docker stop` through `agentmemory stop`
so the engine flushes its state before it exits.

To move to a newer upstream:

1. Read the release notes (`CHANGELOG.md` upstream), especially breaking
   changes and the `iii-sdk` version in its `package.json`.
2. Bump the ARGs; diff `agentmemory/iii-config.yaml` against the new
   `dist/iii-config.docker.yaml` of the package.
3. Back up the data volume, try the new image in a throwaway container on a
   **copy** of it, then roll out. Read both licences again.

Never install it unversioned: a rebuild can silently pick up a release whose
engine config no longer starts the worker (0.9.30 did), and the next recreate
leaves the engine up with every route returning 404. Pin the version.
Data lives in the `agentmemory-data` volume and survives a rebuild; 0.9.30
migrates it by itself on first start (audit log, vector index, graph
provenance).
