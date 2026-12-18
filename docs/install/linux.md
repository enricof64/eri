# Install on Linux

Any distribution with Docker Engine works (amd64 or arm64).

## What you need

- Docker Engine with the compose plugin, Docker Compose **2.24 or newer**
  (`docker compose version`), and `git`.
- At least 6 GB of RAM for Docker and about 15 GB of free disk.
- The model endpoint described in the [Quickstart](quickstart.md#what-you-need).

## Install

Follow the [Quickstart](quickstart.md): `./install.sh` sets up the
`essential` profile by default. Your user must be able to run `docker` (member of the `docker`
group, or rootless Docker).

## A model server on the same machine

`host.docker.internal` does **not** work on Linux Docker Engine out of the box, and `localhost` is the container itself.
Use the `docker0` gateway address (`http://<docker0 address>:<port>/v1`; `ip addr show docker0` prints it), or add the name with
`--add-host=host.docker.internal:host-gateway` (in Compose: `extra_hosts: ["host.docker.internal:host-gateway"]` in a
`docker-compose.override.yml`, which the installer includes). The server must listen beyond loopback. Full steps:
[Quickstart](quickstart.md#notes-for-linux-a-model-server-on-the-same-machine).

## Restart policy and memory limits

`SB_RESTART_POLICY` (default `unless-stopped`) and `SB_POSTGRES_MEM_LIMIT`, `SB_ASSIST_MEM_LIMIT`,
`SB_INGEST_MEM_LIMIT`, `ERI_CORE_MEM_LIMIT` in `.env`: [Quickstart](quickstart.md#restart-policy-memory-limits-and-your-own-overrides).

## Where the data goes

The databases and indexes are Docker **named volumes** (`docker volume ls`).
A few optional host folders are variables in `.env`; their defaults are
folders next to `docker-compose.yml`:

| Variable | Mounted into | Example |
|---|---|---|
| `SB_UPDATES_DIR` | `eri-brain-api` (read-only): the container-updates snapshot for *System → Updates* | `/srv/eri/updates` |
| `CONNECTOR_SECRETS_DIR` | `eri-brain-api` (read-only): the key that encrypts connector credentials | `/srv/eri/secrets/connectors` |
| `FINANCE_SECRETS_DIR` | `finance-agent` (read-only, `finance` profile) | `/srv/eri/secrets/finance` |
| `HEALTH_SECRETS_DIR` | `health-agent` (read-only, `health` profile) | `/srv/eri/secrets/health` |
| `HEALTH_NOOP_DIR` | `health-agent` (`health` profile) | `/srv/eri/noop` |

## ERI Code

Leave `ERI_HOST_PLATFORM` unset (`generic`). The rules it applies are in
[Install by platform](README.md#host-platform-profile-eri_host_platform).
