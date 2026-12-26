# integrations/

Code that talks to a **service outside ERI**, organised by that service (not by
the agent that uses it).

```
integrations/
├── mealie/            ERI Chef: Mealie recipes, meal plan, shopping list
├── wealthfolio/       ERI Finance: Wealthfolio portfolio + the bank feed (n8n -> Postgres, read-only)
├── open-wearables/    ERI Health: Open Wearables (and noop-bridge data), labs, medicines
├── hermes/            optional add-on: ERI as the memory layer of Hermes Agent
├── eri-capture/       records the sessions of any coding CLI into the Second Brain (client-side hooks)
└── broker-example/    minimal tool server (broker contract, SPEC §32)
```

## Tool-server integrations (`mealie/`, `wealthfolio/`, `open-wearables/`)

These ARE run by ERI: each one is a compose service (own profile) built from
`server/Dockerfile`. Layout of one:

| Path | What |
|------|------|
| `server/` | the OpenAPI tool server: Python package, `Dockerfile`, `requirements.*`, `tests/`, `docs/` |
| `agent/` | the agent preset JSON packaged into brain-assist (`/app/presets`) |
| `scripts/` | register/build scripts run by the operator |
| `sql/` | database objects the server needs (finance only) |

Image names, compose service names, profiles and Python package names are
unchanged by this layout (`ghcr.io/enricof64/eri/chef-agent`, `finance-agent`,
`health-agent`; packages `chef_agent`, `finance_agent`, `health_agent`): only
the build context moved. `.github/images.json` points at each Dockerfile with
`dockerfile`. How to add one: [docs/dev/tool-servers.md](../docs/dev/tool-servers.md).

## Host integrations (`hermes/`, `eri-capture/`, `broker-example/`)

Code ERI does **not** run: another program does (Hermes, or the coding CLI whose hooks `eri-capture` installs). They are optional, no ERI
service depends on them and the compose does not start them. Each host brings
its own way of being distributed, so the procedure lives in the host's README
([`hermes/`](hermes/README.md), end to end in [Hermes as a memory layer](../docs/install/hermes-memory-layer.md); [`eri-capture/`](eri-capture/README.md)). Hermes is not ERI's default assistant:
brain-assist is.
