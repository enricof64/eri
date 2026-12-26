# Install on Unraid

Unraid 7.x, with the **Docker Compose Manager** plugin (Community
Applications). Same images and same `docker-compose.yml` as every other
platform.

## What you need

- Unraid 7.x with Docker enabled and the Docker Compose Manager plugin.
- At least 6 GB of free RAM and about 15 GB on a pool.
- The model endpoint described in the [Quickstart](quickstart.md#what-you-need).

## Install

1. Prepare the `.env`: run `./install.sh` from a clone on any Linux or macOS
   machine and copy the resulting `.env`, or start from
   `install/minimal.env.example` and fill it in as the
   [Quickstart](quickstart.md#install) explains.
2. In *Docker → Compose*, add a stack (e.g. `eri`), paste the repository's
   `docker-compose.yml` and put the `.env` next to it.
3. **Keep data off the USB flash.** The Compose Manager keeps the stack
   folder under `/boot/config/plugins/compose.manager/projects/<stack>/`,
   i.e. on the flash. The named volumes are already in Docker's storage
   (`docker.img` or the Docker directory on a pool), but the optional host
   folders default to folders next to `docker-compose.yml`: point them to
   appdata on a pool in `.env` (table in [linux.md](linux.md#where-the-data-goes)):

   ```bash
   SB_UPDATES_DIR=/mnt/cache/appdata/eri/updates
   CONNECTOR_SECRETS_DIR=/mnt/cache/appdata/eri/secrets/connectors
   FINANCE_SECRETS_DIR=/mnt/cache/appdata/eri/secrets/finance
   HEALTH_SECRETS_DIR=/mnt/cache/appdata/eri/secrets/health
   HEALTH_NOOP_DIR=/mnt/cache/appdata/eri/noop
   ```

   Use the pool path (`/mnt/cache/...`, or your pool's name) rather than the
   user share (`/mnt/user/...`) for anything with heavy or parallel I/O: the
   user share goes through the `shfs` FUSE process, and parallel I/O on it
   has frozen servers.
4. Start the stack (*Compose Up*) and enable **Autostart** for it, so it comes
   back after an array stop or a reboot.
5. Open `http://<server>:8769`.

## ERI Code

Set `ERI_HOST_PLATFORM=unraid` on `code-runner`, `code-hostd` and
`code-docker-proxy`. On top of the core rules it adds (full table in
[Install by platform](README.md#host-platform-profile-eri_host_platform)):

- `/boot/config/ssh`, `/boot/config/ssl`, `/boot/config/wireguard`, `/boot/config/plugins/dynamix.my.servers` and `/etc/ssh` (the host's SSH and TLS keys, WireGuard keys, the Unraid connect API key)
  are never read without approval;
- a host-wide `find` / `du` / `grep -r` starting from `/mnt`, the user share,
  a disk, the cache or a pool asks for approval;
- `/mnt/user` is refused as a workspace root and never bind-mounted into a
  sandbox: use a pool path, e.g. `CODE_ROOT=/mnt/cache/projects`;
- `/mnt/<pool>/x` and `/mnt/user/x` are treated as the same file, so the
  sandbox-writable trees are protected under every view.

## Why no Unraid image and no `compose.unraid.yml`

Everything Unraid-specific is either a rule (the `unraid` profile, chosen with
one variable) or a host path (already a variable in `.env`). A separate image
or override file would only duplicate them and drift from the tested ones.
