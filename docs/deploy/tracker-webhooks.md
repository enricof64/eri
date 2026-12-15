# Tracker webhooks (optional)

Tracker sync ([SPEC §68–§70](../brain-assist/SPEC.md)) **polls** GitHub by
default, every `TICKETS_SYNC_POLL_S` seconds per tracker (120 by default), and
needs nothing from your network for that. Webhooks cut the delay to seconds. In
exchange, one path is reachable from the internet:

```
POST https://hooks.example.org/hooks/github/<hook_id>
```

If you cannot or do not want to expose it, skip this page: polling stays
correct.

The recommended layout puts nothing of the private site on the internet:

```
GitHub ──https──▶ public edge proxy (hooks.example.org only)
                    · CrowdSec / WAF check
                    · POST /hooks/github/<id> from GitHub's hook ranges, else 404
                  ──http──▶ <LAN IP>:8791  brain-assist's webhook-only listener
```

- The edge proxy is **separate from the private one**. It serves only this
  hostname and never chains to the private proxy, the dashboard or
  oauth2-proxy, so no login exemption (`--skip-auth-route`) is needed anywhere.
  Such an exemption is what made GHSA-7x63-xv5r-3p2x exploitable here
  ([`oidc.md`](oidc.md) §5.4).
- brain-assist answers webhooks on a **listener of its own** (container port
  `8001`, published as `SB_HOOKS_PUBLISH`, loopback `127.0.0.1:8791` by
  default). That listener serves `POST /hooks/github/{hook_id}` and nothing
  else: no API, no health, no docs, 404 for every other path. Point the edge
  proxy at it, **never at brain-assist's API port 8790**. That way a proxy rule
  that is too wide still reaches nothing but the hook handler.

## 1. What the path accepts

The handler is `brain-assist/assist/tickets/sync/hooks.py`. Before it does any
work, it checks:

- that the install has turned webhooks on (§2). Otherwise every request gets `404`.
- that the `hook_id` is 16–64 URL-safe characters and belongs to a configured
  tracker. Otherwise `404`.
- that the body is at most 1 MiB (`413`).
- that `X-Hub-Signature-256` is the HMAC-SHA256 of the raw body under **that
  hook's own secret**, compared in constant time. Otherwise `401`.
- that the event is `issues`, `issue_comment`, `label`, `pull_request` or
  `ping`. Anything else gets `204` and no work.
- that the `X-GitHub-Delivery` has not been seen in the last 7 days (stored in
  eri-brain-api). A replay gets `204` and no work.
- that the repository in the payload is the tracker's own. Otherwise `204`.
- a rate limit of 120 deliveries per minute per hook (`429`).

These checks hold whatever the proxy in front does; the proxy rules of §3 are
an extra layer, not the security of the handler.

**The payload is a trigger, never data.** Nothing in it is written anywhere.
The worker re-reads the tracker through the GitHub API with the space's own
credential, exactly as a poll would. A forged delivery that somehow passed the
signature check could therefore only make the server poll early.

While deliveries arrive, polling for that tracker slows to a reconcile every
30 minutes. If they stop for 2 hours, normal polling resumes.

## 2. Turning it on

**brain-assist** (`brain-assist.env`):

```
TICKETS_SYNC_ENABLED=1
TICKETS_WEBHOOKS_ENABLED=1
TICKETS_WEBHOOK_BASE_URL=https://hooks.example.org   # https only; hook URL = <this>/hooks/github/<id>
# TICKETS_WEBHOOK_PORT=8001                          # the listener inside the container (default)
```

**Compose** (`.env` of the stack): publish the listener on the LAN address that
the edge proxy uses, and only there:

```
SB_HOOKS_PUBLISH=192.0.2.11:8791      # default 127.0.0.1:8791 = not reachable from other hosts
```

The listener starts only while `TICKETS_WEBHOOKS_ENABLED=1`. Otherwise the
published port has nothing behind it.

**Secrets.** There is no secret in the environment. Each tracker's webhook has
its own random secret (256 bits), created by the server when the webhook is set
up. It is stored encrypted with the key brain-assist already uses for connector
secrets (`MCP_SECRET_KEY` or `MCP_SECRET_KEY_FILE`) in `ticket_hooks.sqlite`
next to the chat history (`TICKET_HOOKS_STORE` to move it). One repository, one
tracker, one hook, one secret. Recreating the webhook rotates it, and deleting it
removes it.

Then, in a project's **Collegamenti → tracker** (owners and admins), choose
«Webhook» (`POST /v1/app/spaces/{sid}/projects/{pid}/tracker/webhook`). There
are two outcomes:

- **The token may manage hooks** (classic `admin:repo_hook`, or fine-grained
  «Webhooks: read and write»): the hook is created on GitHub for you, with its
  secret. The secret never leaves the server again.
- **It may not**: the answer shows the URL and the secret **once**. In GitHub,
  open *Settings → Webhooks → Add webhook*, paste both, set content type
  `application/json`, and pick the events listed in the answer. The secret is
  never shown again: to change it, recreate the webhook.

## 3. The edge proxy

### Caddy (a public instance of its own)

```caddy
hooks.example.org {
	# defines @github_hooks: POST /hooks/github/<id> from GitHub's hook ranges,
	# kept current by scripts/github-hook-ranges.py (§4)
	import /etc/caddy/snippets/github-hooks.caddy

	route {
		# your CrowdSec check first, as on the rest of the public proxy
		# (e.g. forward_auth to the bouncer, from your own snippet)
		import crowdsec_check

		handle @github_hooks {
			request_body {
				max_size 1MB
			}
			reverse_proxy 192.0.2.11:8791 {
				header_up -X-Forwarded-Email
				header_up -X-Forwarded-User
				header_up -X-Forwarded-Groups
				header_up -Authorization
			}
		}
		respond 404
	}
}
```

The essentials, whatever your exact Caddyfile looks like:

- the site answers **only** `POST /hooks/github/<id>` **from the `@github_hooks`
  ranges**, and `404` to everything else, including `/`;
- it proxies to the **webhook listener** (`<LAN IP>:8791`), never to 8790 and
  never to the private proxy;
- the body is capped at 1 MB, identity and `Authorization` headers are stripped
  on the way (the handler ignores them anyway);
- the CrowdSec check comes before the route, as on the rest of the public site.

With nginx or Traefik the same four rules apply: `location ~
^/hooks/github/[A-Za-z0-9_-]{16,64}$`, `limit_except POST`, `allow` the ranges
and `deny all`, `client_max_body_size 1m`, `proxy_pass http://<LAN IP>:8791`.
For Traefik, a router with ``PathRegexp(...) && Method(`POST`)`` and an
`ipAllowList` middleware with the ranges.

If a CDN or WAF (Cloudflare…) sits in front, the proxy sees the CDN's address:
configure `trusted_proxies` so `client_ip` is GitHub's, and skip the CDN's
browser challenge for this path only (GitHub cannot solve it).

## 4. Keeping GitHub's ranges current

GitHub publishes the addresses its webhooks come from in the `hooks` key of
`https://api.github.com/meta`, and they change from time to time.
`scripts/github-hook-ranges.py` (standard library only, no token) writes them
as one Caddy matcher (method, path and source ranges together):

```caddy
# generated by scripts/github-hook-ranges.py …
@github_hooks {
	method POST
	path_regexp ^/hooks/github/[A-Za-z0-9_-]{16,64}$
	client_ip 140.82.112.0/20 143.55.64.0/20 185.199.108.0/22 192.30.252.0/22 2606:50c0::/32 2a0a:a440::/29
}
```

It replaces the file only when the list changed (atomically). It keeps the old
file on any error, or when the new list is suspiciously short. Its exit codes
are `0` unchanged, `10` changed, `1` error. Run it daily (cron, Unraid User
Scripts) and reload Caddy only on `10`:

```sh
scripts/github-hook-ranges.py --out /path/to/caddy/snippets/github-hooks.caddy
case $? in
  10) docker exec caddy-public caddy reload --config /etc/caddy/Caddyfile ;;
  1)  echo "hook ranges not refreshed; the previous list stays in force" >&2 ;;
esac
```

If the list ever lags behind GitHub, deliveries from a new range are refused
by the proxy. GitHub then shows them as failed and redelivers on request, and
polling (a reconcile every 30 minutes while hooks are active, normal polling
after 2 hours without deliveries) catches up in the meantime. A stale list
costs latency, never data.

## 5. Self-test

The «Prova» button (`POST …/tracker/webhook/test`) signs a `ping` with the hook's
secret and sends it to the **public** URL from the server itself, the way
GitHub would:

| Result | Meaning |
|---|---|
| `reachable: true`, `204` | the path reaches brain-assist and the signature checks out |
| `302` | the login proxy intercepted it: the route of §3 is missing or ordered after the catch-all |
| `403` | a firewall rule blocked it (§4) |
| `404` | the path reaches something that is not brain-assist, or webhooks are off (§2) |
| `401` | the request arrived but the body was changed on the way (a proxy that rewrites bodies) |

The test goes out from the server and comes back in through your public
address. With the source-range rule of §3 it is **expected to get 404**, unless
you allow the server's own public address too. The authoritative test is
GitHub's: *Settings → Webhooks → Recent deliveries*, «Redeliver» on the `ping`,
which must show `204`.

## 6. Turning it off

Delete the webhook from the project (`DELETE …/tracker/webhook`, which also removes it
from GitHub when the token may), or set `TICKETS_WEBHOOKS_ENABLED=0`. From then
on the path answers `404` and polling continues as before.

## 7. What is not verified

The Caddy, nginx, Traefik and CDN snippets follow those projects'
documentation. They have not been run against a live GitHub here. The handler
and the listener are tested with recorded requests
(`brain-assist/tests/test_ticket_hooks.py`), and the ranges script with a
recorded `meta` answer (`tests/test_github_hook_ranges.py`).
