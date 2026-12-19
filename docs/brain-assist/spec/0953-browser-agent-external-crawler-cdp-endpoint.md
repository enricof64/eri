## 953. ERI's browser image: an isolated CDP endpoint for an external crawler (2026-12-19, branch `feat/browser-crawler-cdp`)

**Off by default.** Some installs run a web crawler of their own (a separate service, not part of ERI) that renders client-side pages
through the Chrome DevTools Protocol (CDP) over a WebSocket. It needs a Chromium. The image of ERI's browser (§157) already ships one,
plus the egress proxy that only lets a browser reach public addresses (§157.5). This section adds a **separate mode** of that image:
a Chromium for any external crawler that speaks CDP, sharing nothing with `browser-agent`. Decision record: ADR 0013. Operator
guide: `docs/operate/browser-crawler-cdp.md`.

Not done, on purpose: no change to `browser-agent` (its API, sessions, saved logins and credential hand-off are untouched; with the flag
off the stack is identical), no CDP access to `browser-agent`'s own Chromium (it has none and gets none), no crawler integration in ERI
(brain-assist's readers are unchanged), no stealth or anti-bot measures, no persistent browser profile.

### 953.1 Why not reuse `browser-agent`

`browser-agent` drives Chromium through Playwright over a pipe: there is no CDP port to connect to. Adding one would hand an external
service the browser in which saved logins are loaded (encrypted per owner in `/data/profiles`) and in which the credential hand-off
(§232) fills passwords; a hostile page read by the crawler would run in the same browser, the same user and the same process tree, and
the invariant «one session = one owner» would break. A compromised renderer next to the agent's API process could also read that
process's environment (the profile key and tokens). Hence a different process **in a different container** from the same image: no new
image to build or pull.

### 953.2 Shape

- Module `browser_agent/crawler_cdp.py`, run as `python -m browser_agent.crawler_cdp` by the compose service `browser-crawler`
  (overlay `docker-compose.browser-crawler.yml`, profile `crawler-cdp`). The base `docker-compose.yml` is unchanged.
- `BROWSER_CRAWLER_CDP` must be `1`; otherwise the process prints why and exits 0 without binding anything.
- It refuses to start (exit 2) when anything of `browser-agent` is in its environment: `BROWSER_PROFILE_KEY(_FILE)`,
  `BROWSER_AGENT_TOKEN(_FILE)`, `CREDENTIAL_HANDOFF` on, `/data` mounted, a non-empty saved-logins directory; and when
  `BROWSER_CRAWLER_CDP_TOKEN` (at least 24 characters) or `BROWSER_PROXY` is missing.
- At start the process is made non-dumpable (its `/proc/<pid>/environ` is not readable by Chromium, which runs as the same user) and
  core dumps are off.

### 953.3 Chromium: lazy, ephemeral, behind the egress proxy

- Started on the **first CDP message** of a client (not on the WebSocket handshake, so probes and health checks never start it), stopped
  after `BROWSER_CRAWLER_IDLE_S` seconds (default 60) without clients. Measured in a container: `docker stats` 21 MiB before the first use; after
  an idle stop the front's process is about 30 MiB resident (cgroup `anon` ≈ 19 MiB) and Chromium's process group is gone, while
  `docker stats` shows about 150 MiB because the cgroup keeps the page cache of the Chromium binary, which the kernel reclaims under
  memory pressure.
- Each start gets a fresh `--user-data-dir` under `/tmp` (tmpfs in compose); it is deleted at every stop. No profile survives a stop.
- Launched as the image's headless shell with a minimal environment (no secret of the front), output discarded, the debugging port on
  `127.0.0.1` with a random port and **no** `--remote-allow-origins`; the network flags shared with the agent's browser
  (`netpolicy.CHROMIUM_EGRESS_ARGS`: no QUIC, WebRTC only through the proxy, no DNS over HTTPS, no background networking), extensions
  off, `--no-sandbox` as the agent's Chromium already runs (Playwright's default; the container drops every capability).
- `--proxy-server` points at a relay on `127.0.0.1` inside the container (`AuthRelay`), with `--proxy-bypass-list=<-loopback>` (even
  localhost goes to the proxy). The relay adds `Proxy-Authorization` with `BROWSER_PROXY_SECRET` (Chromium cannot carry proxy credentials
  on its command line and the external client will not answer the 407) and chains every request to `browser-egress`, which applies its
  usual policy (§157.5: public addresses only, no cloud metadata, the name resolved once and the connection made to the vetted address).
  If the egress proxy does not answer, the relay answers 502 and the navigation fails (`ERR_TUNNEL_CONNECTION_FAILED`): Chromium has no
  direct path, and in compose the container is only on internal networks, so it has no route out either.
- The front's own CDP connection (`Admin`) turns downloads off (`Browser.setDownloadBehavior: deny`) for the default context and for
  every context a client creates, and watches every target (`Target.setDiscoverTargets`) to enforce the caps.

### 953.4 The front: authentication and the CDP allowlist

- One listener (`BROWSER_CRAWLER_CDP_PORT`, 9222). `GET /health` without a token answers `{"ok", "chromium", "clients"}`. Everything
  else needs the token, as `?token=` or `Authorization: Bearer`, compared in constant time. A request with an `Origin` header (a web
  page) is refused. `/json/version` answers a WebSocket URL for generic clients; `/json/new`, `/json/list` and the rest answer 404. The
  WebSocket is accepted on any path, so a client that connects directly to the configured URL works. More than
  `BROWSER_CRAWLER_MAX_CLIENTS` connections: 503.
- Each client gets **its own upstream connection** to Chromium: Chromium scopes sessions per connection, so a client cannot use another
  client's `sessionId`, and contexts created with `disposeOnDetach` die with the connection.
- Every message is checked (`check`), and a refusal is answered as a CDP error (`blocked by crawler policy: …`):
  - domains allowed: Page, Runtime, Network, Fetch, Emulation, DOM, DOMSnapshot, CSS, Accessibility, Input, Log, Performance, Inspector,
    Security, Console, Target (filtered), Browser (only `getVersion`, and `setDownloadBehavior` with `deny`). Everything else (Storage,
    IO, SystemInfo, Tracing, Tethering, ServiceWorker, Extensions, Memory, …) is refused;
  - refused inside them: `DOM.setFileInputFiles`, `DOM.getFileInfo`, `Input.dispatchDragEvent`, `Input.setInterceptDrags` (local files
    into a page), `Network.loadNetworkResource`, `Network.getAllCookies`, the certificate overrides of `Security`, `Page.crash`,
    `Page.setDownloadBehavior` other than `deny`, `Target.getTargets`, `attachToBrowserTarget`, `exposeDevToolsProtocol`,
    `setRemoteLocations`, `sendMessageToTarget`, `openDevTools`;
  - page methods need a `sessionId`; at browser scope only target management and `Browser.getVersion` are allowed (so no browser-wide
    `Target.setAutoAttach` or `Fetch.enable`); non-flat sessions are refused;
  - `Target.createBrowserContext` with `proxyServer`, `proxyBypassList` or `originsWithUniversalNetworkAccess` is refused (a per-context
    proxy would bypass the egress proxy); `disposeOnDetach` is forced on;
  - URLs (`Page.navigate`, `Target.createTarget`, the `url` of `Fetch.continueRequest`): `http(s)`, `about:blank` and `data:` only —
    never `file:`, `chrome:`, `devtools:`, `view-source:`, `javascript:`;
  - ownership: a `targetId` or `browserContextId` must belong to a context this client created. A `Target.createTarget` without a
    context goes into a context the front creates for that client (the default context, with Chromium's first page, is never handed out).
    Target discovery events and `Target.getBrowserContexts` show the client only its own.
- Caps: contexts (`BROWSER_CRAWLER_MAX_CONTEXTS`), pages (`BROWSER_CRAWLER_MAX_PAGES`, also popups: the front closes the extra one), page
  lifetime (`BROWSER_CRAWLER_PAGE_TIMEOUT_S`), connection lifetime (`BROWSER_CRAWLER_MAX_CONN_S`), WebSocket message size
  (`BROWSER_CRAWLER_MAX_MESSAGE_MB`), Chromium's resident memory (`BROWSER_CRAWLER_MAX_RSS_MB`, the whole process group, checked every
  second: over the cap Chromium is restarted and the clients disconnected).
- Logs: connection counts, starts and stops, the method name and reason of a refusal. Never a URL, a parameter or the token (the
  `websockets` logger is held at WARNING because the request path carries the token).

### 953.5 Networks (compose)

Two new networks, both `internal: true` and with a fixed name: `eri-browser-crawler-egress` (only `browser-crawler` and `browser-egress`)
and `eri-crawler-cdp` (only `browser-crawler` and the external crawler, which declares it `external: true`). The crawler container is on
nothing else: not on `browser` (where `brain-assist` and `browser-agent` live), not on `default`. No port is published. The external
crawler points at `ws://browser-crawler:9222/?token=<token>`.

### 953.6 Tests

- `tests/test_crawler_cdp.py` (CI, no Chromium): the flag, the startup refusals, the allowlist and the URL rule, per-client ownership and
  event filtering, the token as header or query and the HTTP routes, the relay over local sockets (secret added, the client's own
  `Proxy-Authorization` dropped, 502 when the egress proxy is down), the idle stop and the memory cap with a fake browser.
- `python -m browser_agent.crawler_selftest` (image smoke test, `--network none`): the real Chromium of the image behind the real front,
  a raw CDP client, the fixture site and the in-process egress proxy **with a secret**: token and Origin refused, lazy start, a page read
  through the egress proxy, private addresses and subresources refused, the policy refusals, no download saved, another client's target
  and context refused, the implicit context, egress proxy down = no page, page lifetime cap, idle stop with the profile directory
  deleted, no URL nor token in the logs.
- Checked by hand (not in CI): an external CDP crawler in its own container on `eri-crawler-cdp`, rendering a client-side page through
  the front and `browser-egress`; with `browser-egress` stopped the render failed with `ERR_TUNNEL_CONNECTION_FAILED`.

### 953.7 Residual risks

- Chromium runs without its own sandbox (as the agent's): a renderer exploit gets the container's user, with every capability dropped,
  a read-only root, no secret readable, and only two internal networks. From there it can reach `browser-egress` (public addresses only)
  and whatever else is on `eri-crawler-cdp` — the external crawler's own API, which must be protected or treated accordingly.
- The token travels in clear on an internal Docker network and sits in the crawler's configuration. Anyone holding it can browse the
  public web through the egress proxy, nothing more.
- Page JavaScript is fully available to the client (`Runtime.evaluate`): the allowlist protects the container and the other clients,
  not the pages the crawler chooses to read.
- `data:` URLs are allowed (crawlers use them); top-level `data:` navigation started by a page is blocked by Chromium itself.
