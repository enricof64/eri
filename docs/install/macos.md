# Install on macOS

*Italiano: [macos.it.md](macos.it.md)*

Apple Silicon and Intel Macs, with Docker Desktop or OrbStack.

## What you need

- [Docker Desktop](https://docs.docker.com/desktop/) or
  [OrbStack](https://orbstack.dev/), running; Docker Compose **2.24 or newer**.
- At least 6 GB of memory and 4 CPUs for Docker (Docker Desktop:
  *Settings → Resources*), about 15 GB of free disk, and `git`.
- The model endpoint described in the [Quickstart](quickstart.md#what-you-need).

## Install

Follow the [Quickstart](quickstart.md) and its
[Notes for macOS](quickstart.md#notes-for-macos) (Apple Silicon images, a
model server on the Mac itself, sleep).

## Where the data goes

The databases and indexes are Docker named volumes, inside the Linux virtual
machine of Docker Desktop or OrbStack. The optional host folders in `.env`
(`SB_UPDATES_DIR`, `CONNECTOR_SECRETS_DIR`, `FINANCE_SECRETS_DIR`,
`HEALTH_SECRETS_DIR`, `HEALTH_NOOP_DIR`; table in [linux.md](linux.md#where-the-data-goes))
must be in a folder shared with that VM: your home folder is shared by
default, e.g. `/Users/<you>/eri/secrets/connectors`.

## ERI Code

Leave `ERI_HOST_PLATFORM` unset (`generic`). The "host" that the containers
and the ERI Code host tools see is the Linux VM, not macOS: the generic rules
are the right ones.
