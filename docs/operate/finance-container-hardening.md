[Index](README.md)

# finance-agent: container hardening

The `finance-agent` service in `docker-compose.yml` (profile `finance`) carries these settings. They also apply to a stack kept outside this repository: copy the block.

```yaml
  finance-agent:
    logging: *default-logging          # json-file, 10 MB x 3 files (the Docker default never rotates)
    security_opt: [no-new-privileges:true]
    cap_drop: [ALL]
    user: "65534:65534"                # the image already runs as this user; stated so a changed image cannot silently run as root
    read_only: true                    # no write on the container's own filesystem
    tmpfs:
      - /tmp:size=64m,mode=1777,noexec,nosuid,nodev
    mem_limit: 384m                    # SB_FINANCE_MEM_LIMIT
    pids_limit: 128
    volumes:
      - ./secrets/finance:/run/secrets/finance:ro
    # healthcheck: in the image (GET /health every 60 s)
```

What writes where, and why this is enough:

* The only scratch file of the service is the market cache (`FINANCE_MARKET_CACHE`, default `/tmp/finance-market-cache.sqlite`). It is a cache: on `tmpfs` it is
  rebuilt after a restart. To keep it across restarts mount a folder read-write and point `FINANCE_MARKET_CACHE` into it (that folder, and only that one, is writable).
* Host jobs run with `docker exec` inside this container (`docs/operate/finance-cron.md`). Anything they write to a path of the container's own filesystem fails under `read_only`: use `/tmp`
  for throwaway output, and mount a read-write folder for `--out FILE` of `legacy_feed export`, the parity state file (`--record`), the boundary files and any file a CLI keeps. Check these
  paths before turning `read_only` on where a scheduler is already wired.
* Secrets are mounted read-only. Files that host jobs write through a mount (`FINANCE_PORTFOLIO_PARITY_STATE_FILE`, the boundary files) need their folder mounted read-write;
  `read_only: true` does not affect mounted volumes.
* `noexec` on `/tmp`: nothing in the service executes from it. If a future dependency needs to, drop `noexec` for that reason, not the whole block.
* Checked 2026-12-22 on a throwaway container of the image `sha-d95b589` (a recent build, not necessarily main; no network, no secrets, no data): it starts with these flags and `/health` answers `{"ok":"yes",...}`.
  With the real secrets and the market cache enabled, check `docker logs` and a read call after the first restart (a `Read-only file system` error would name the path to mount).

Changing a running install: add the block, `docker compose --profile finance up -d finance-agent`, check `docker inspect --format '{{.State.Health.Status}}' <container>` and one
call from the app. Rollback: remove the five new lines and recreate the container.
