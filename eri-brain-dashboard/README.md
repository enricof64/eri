# eri-brain-dashboard

ERI's web interface: the ERI Brain pages (memories, documents, journal, tasks,
contacts, map, graph, settings), ERI Chat on the web, ERI Work and ERI Code's
web views. Static ES modules with no build step, served by nginx, which also
proxies the APIs (`eri-brain-api`, `eri-rag-api`, `brain-assist` under `/assist/`).

What the server side does is in [`docs/brain-assist/SPEC.md`](../docs/brain-assist/SPEC.md);
the front-end conventions are in [`docs/dev/dashboard.md`](../docs/dev/dashboard.md).

## Layout

- `index.html`, `js/` (`app.js` entry, `tabs/` one module per page, `chat/`,
  `work/`), `css/`, `locales/` (i18n JSON, English is the base), `vendor/`
  (Leaflet, D3 — no CDN), `fonts/`, `icons/`, `sw.js` (service worker).
- `nginx.conf` — the active config, rendered with `envsubst` at start
  (explicit whitelist in the Dockerfile). Port 8769 is the LAN/admin-token
  door; port 8770 is the identity door, reachable only by the auth proxy.

## Run the checks

```sh
node --test eri-brain-dashboard/tests/*.test.mjs   # unit tests (Node >= 22)
node scripts/i18n-lint.mjs                    # every key used is in en.json
node scripts/ui-lint.mjs                      # no CDN, no new hardcoded colours…
```

All three run in CI (`.github/workflows/checks.yml`, job «Lint»), from the
repo root.

## Configuration

Only environment variables substituted into `nginx.conf` (tokens and upstream
URLs), set in the `eri-brain-dashboard:` block of the root `docker-compose.yml`
from the root `.env`. No state of its own: settings are stored by the APIs.
