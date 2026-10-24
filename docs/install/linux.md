# Install on Linux

*Italiano: [linux.it.md](linux.it.md)*

Any distribution with Docker Engine works (amd64 or arm64).

## What you need

- Docker Engine with the compose plugin, Docker Compose **2.24 or newer**
  (`docker compose version`), and `git`.
- At least 6 GB of RAM for Docker and about 15 GB of free disk.
- The model endpoint described in the [Quickstart](quickstart.md#what-you-need).

## Install

Follow the [Quickstart](quickstart.md): `./install.sh` sets up the minimal
profile. Your user must be able to run `docker` (member of the `docker`
group, or rootless Docker).

## Where the data goes

The databases and indexes are Docker **named volumes** (`docker volume ls`).
A few optional host folders are variables in `.env`; their defaults are
folders next to `docker-compose.yml`:

| Variable | Mounted into | Example |
|---|---|---|
| `SB_UPDATES_DIR` | `mem0-api` (read-only): the container-updates snapshot for *System → Updates* | `/srv/eri/updates` |
| `CONNECTOR_SECRETS_DIR` | `mem0-api` (read-only): the key that encrypts connector credentials | `/srv/eri/secrets/connectors` |
| `FINANCE_SECRETS_DIR` | `finance-agent` (read-only, `finance` profile) | `/srv/eri/secrets/finance` |
| `HEALTH_SECRETS_DIR` | `health-agent` (read-only, `health` profile) | `/srv/eri/secrets/health` |
| `HEALTH_NOOP_DIR` | `health-agent` (`health` profile) | `/srv/eri/noop` |

## ERI Code

Leave `ERI_HOST_PLATFORM` unset (`generic`). The rules it applies are in
[Install by platform](README.md#host-platform-profile-eri_host_platform).
