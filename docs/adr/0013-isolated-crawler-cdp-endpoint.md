# ADR 0013: An isolated CDP endpoint for an external crawler, from the browser image, never from browser-agent

- Status: **accepted, implemented** (2026-12-19) by SPEC §953: `browser_agent/crawler_cdp.py`, compose overlay
  `docker-compose.browser-crawler.yml`, off by default

## Context

An install may run its own web crawler, outside ERI, that renders client-side pages through a Chromium it drives with the Chrome
DevTools Protocol (CDP) over a WebSocket. The usual answer is a stock headless Chromium container with port 9222 open on a network:
unauthenticated CDP, no egress control (the crawler's own URL checks are the only guard against the LAN and cloud metadata), and one
more image to pin and update. ERI's browser image (ADR 0009) already has a pinned Chromium and the egress proxy that only reaches public
addresses. The question was whether, and how, a crawler may use them.

## Decision

1. **Never `browser-agent`'s own Chromium.** That browser carries saved logins and the credential hand-off; it has no CDP port by design.
   A crawler's pages would share its process, user, cookies and storage.
2. **A separate mode of the same image, in its own container.** `python -m browser_agent.crawler_cdp`, service `browser-crawler`, no
   `/data` volume; it refuses to start with any of `browser-agent`'s secrets or flags in its environment. Same image, so nothing new
   to build or pull.
3. **Off unless asked twice.** A compose profile of its own in an overlay file, and the flag `BROWSER_CRAWLER_CDP=1`; without the flag the
   process exits and binds nothing. The base compose is unchanged.
4. **A filtering front instead of raw CDP.** A token (query or Bearer), no browser origins, one upstream connection per client, an
   allowlist of CDP domains and methods, no per-context proxy, only `http(s)`/`about:blank`/`data:` URLs, targets and contexts owned
   per client, downloads denied, caps on clients, contexts, pages, lifetimes, message size and memory.
5. **Egress only through `browser-egress`.** A relay on loopback adds the proxy secret; no bypass; the container sits only on two internal
   networks (to `browser-egress`, and to the crawler). If the proxy is down, nothing loads.
6. **Ephemeral and lazy.** Chromium starts on the first CDP message, stops after an idle timeout, with a fresh profile directory in tmpfs
   that is deleted at every stop.

## Consequences

- The crawler gets a browser with the same network policy as ERI's agent, and the host gets no always-on Chromium (about 30 MiB resident at rest; `docker stats` also counts the reclaimable page cache of the Chromium binary after a first use).
- A crawler needing CDP features outside the allowlist (file uploads, downloads, browser-wide interception, extensions) does not work
  here; that is the point. Widening the allowlist is a security change and needs a spec amendment.
- The token is a shared secret on an internal network; rotating it means restarting both containers.
- Chromium runs without its sandbox, like the agent's (Playwright's default in a container); the container's hardening is the boundary.

## Alternatives considered

- **A stock headless Chromium container with open CDP**: simplest, but no authentication, no egress filter, one more image.
- **A CDP port on `browser-agent`**: rejected (point 1).
- **A second, anonymous egress proxy for the crawler**: would avoid the relay, but means a proxy that accepts any client on its network.
