[Index](README.md)

# External-crawler CDP endpoint

An optional Chromium for **an external crawler that speaks CDP** (the Chrome DevTools Protocol over a WebSocket), built from the image of
ERI's browser and isolated from it. It is **off by default**: nothing starts and no port opens unless you add the overlay file, start its
profile and set `BROWSER_CRAWLER_CDP=1`. Design and policy: SPEC §953 (`docs/brain-assist/spec/`), ADR 0013.

## What you get, and what you do not

- A `browser-crawler` container from the same `browser-agent` image (no extra image), running `python -m browser_agent.crawler_cdp`.
- Chromium starts on the first CDP request and stops after `BROWSER_CRAWLER_IDLE_S` seconds without clients (default 60). At rest
  the process holds about 30 MiB; after a stop `docker stats` can show about 150 MiB, which is the reclaimable page cache of the
  Chromium binary, not resident memory. Each start uses a fresh profile directory in `/tmp` (tmpfs), deleted at every stop.
- All its traffic goes through `browser-egress`: public addresses only, the same rules as ERI's browser (`BROWSER_ALLOWED_NETWORKS` /
  `BROWSER_ALLOWED_HOSTS` apply to both, since they share the proxy). If `browser-egress` is down, pages fail; nothing goes out directly.
- Nothing of `browser-agent`: no saved logins, no credential hand-off, no sessions. The process refuses to start if it finds
  `BROWSER_PROFILE_KEY`, `BROWSER_AGENT_TOKEN`, `CREDENTIAL_HANDOFF` or a mounted `/data`.
- Not raw CDP: a front checks a token and an allowlist of CDP methods (no `Browser.*` management, no downloads, no file uploads, no
  `file:`/`chrome:` URLs, no per-context proxy, only the targets and contexts the client created). See SPEC §953.4 for the full list.

## Turn it on

1. The browser profile must already run (`browser-egress` with `BROWSER_PROXY_SECRET`): see [integrations](env/integrations.md#browser-agent).
2. In `.env`:

   ```sh
   BROWSER_CRAWLER_CDP=1
   BROWSER_CRAWLER_CDP_TOKEN=<openssl rand -hex 32>
   ```

3. Start it with the overlay:

   ```sh
   docker compose -f docker-compose.yml -f docker-compose.browser-crawler.yml \
     --profile browser --profile crawler-cdp up -d browser-egress browser-crawler
   ```

   `browser-egress` is recreated once, to join the new network `eri-browser-crawler-egress`.
4. Check: `docker logs browser-crawler` shows `external-crawler CDP endpoint on 0.0.0.0:9222 (Chromium starts on first use)`, and
   `docker exec browser-crawler python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:9222/health').read())"`
   prints `"chromium": false` until a client connects.

## Connect a crawler

The crawler's container joins the network `eri-crawler-cdp` (internal: it keeps its own networks for everything else) and uses
`ws://browser-crawler:9222/?token=<BROWSER_CRAWLER_CDP_TOKEN>`. In the crawler's compose:

```yaml
services:
  my-crawler:
    environment:
      CDP_URL: ws://browser-crawler:9222/?token=${BROWSER_CRAWLER_CDP_TOKEN}   # the variable name is the crawler's own
    networks:
      default: {}
      eri-crawler-cdp:
        gw_priority: -1      # keep the default route on the crawler's own network
networks:
  eri-crawler-cdp:
    external: true
```

- The token may also be sent as `Authorization: Bearer <token>` by clients that can set headers. A client that first asks
  `/json/version` gets a WebSocket URL with the same query string.
- The WebSocket is accepted on any path, so a client that connects straight to the configured URL works without discovery.
- Clients must create their own browser context (`Target.createBrowserContext`) or let the front create one: a bare
  `Target.createTarget` gets a context of its own. Sessions must be flat (`flatten: true`).
- A refused call answers a CDP error whose message starts with `blocked by crawler policy:`; the log of `browser-crawler` shows the method
  name and the reason.

## Network and security

- Two networks, both `internal: true` (no gateway): `eri-browser-crawler-egress` (`browser-crawler` and `browser-egress` only) and
  `eri-crawler-cdp` (`browser-crawler` and the crawler only). The crawler container is on nothing else. If your installation requires
  explicit subnets for new networks, add an `ipam` block to both in a local override.
- **Never publish port 9222** and never attach `browser-crawler` to another network. CDP gives full control of the pages it opens.
- The token is the only credential on `eri-crawler-cdp`. Keep it in `.env` (or a secret file through `BROWSER_CRAWLER_CDP_TOKEN_FILE`),
  rotate it by changing it in both places and recreating both containers.
- The crawler itself sits on `eri-crawler-cdp`: a compromised Chromium could reach it there. If the crawler has an API without
  authentication, make sure that API cannot do more than the crawler is meant to.
- Chromium runs with `--no-sandbox` like ERI's browser; the container drops every capability, has a read-only root, `no-new-privileges`,
  `pids_limit`, `mem_limit` and `init: true`.

## Limits

| Variable | Default | What it does |
|---|---|---|
| `BROWSER_CRAWLER_IDLE_S` | 60 | Seconds without clients before Chromium is stopped and its profile deleted (minimum 5). |
| `BROWSER_CRAWLER_MAX_CLIENTS` | 4 | Simultaneous CDP connections; more get HTTP 503. |
| `BROWSER_CRAWLER_MAX_CONTEXTS` | 8 | Browser contexts across all clients. |
| `BROWSER_CRAWLER_MAX_PAGES` | 8 | Pages across all clients, popups included (the front closes the extra one). |
| `BROWSER_CRAWLER_PAGE_TIMEOUT_S` | 120 | A page older than this is closed by the front. |
| `BROWSER_CRAWLER_MAX_CONN_S` | 900 | A client connection older than this is closed. |
| `BROWSER_CRAWLER_MAX_RSS_MB` | 1024 | Resident memory of Chromium's whole process group; over it Chromium is restarted and clients disconnected. Keep it below the container's `mem_limit` (1536m). |

Size `BROWSER_CRAWLER_MAX_CLIENTS` on the crawler's own concurrency: many crawlers open one CDP connection per page they render
(plus, sometimes, a short probe connection), and a connection over the cap is refused with 503.

Every variable is listed in [env/integrations.md](env/integrations.md#external-crawler-cdp-endpoint).

## Turn it off / roll back

Set `BROWSER_CRAWLER_CDP=0` (the container exits and stays stopped) or `docker compose ... stop browser-crawler`, then point the crawler
back to its own renderer. To remove it completely, stop it, drop the overlay from your command and recreate `browser-egress` without it;
the two networks can then be removed with `docker network rm eri-crawler-cdp eri-browser-crawler-egress`. Nothing is stored: there is no
data to migrate or delete.
