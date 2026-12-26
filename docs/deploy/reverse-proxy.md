# Putting ERI Brain behind a reverse proxy

How to expose the dashboard without opening the identity hole. Read the
principle once; the Caddy, nginx and Traefik sections below are three
translations of the same four rules.

Every claim here points at the file and line that implements it. Where a claim
comes from a vendor's documentation rather than from something measured in this
repository, it says so — see [What is not verified](#7-what-is-not-verified).

---

## 1. The principle

A reverse proxy proves who you are by **setting** a header — oauth2-proxy sets
`X-Forwarded-Email` after a successful login. But a header is exactly what an
attacker sends. No rule that inspects headers can tell "this came from the
authenticating proxy" from "a client typed this by hand", because the two are
byte-identical.

The only thing a client cannot lie about is **which socket the request came in
through**.

So the dashboard image listens on two ports and decides identity from
`$server_port`, which nginx derives from the accepting listener and not from
anything the client sent
([`eri-brain-dashboard/nginx.conf`](../../eri-brain-dashboard/nginx.conf)):

| Port | Published on the host? | Identity headers | Admin token injected |
|---|---|---|---|
| `8769` | yes — LAN, unauthenticated | **never**, whatever arrives (the `map` blocks above `server`, `$brain_identity_*`) | yes (`$brain_admin_token`) |
| `8770` | **no** — reachable only from the container network | believed (`$brain_identity_email`) | no (`$brain_admin_token` is empty there) |

Both are declared by the same `server` block
([`nginx.conf` (`listen 8769;` and `listen 8770;`)](../../eri-brain-dashboard/nginx.conf)) and both are exposed
by the image ([`eri-brain-dashboard/Dockerfile`](../../eri-brain-dashboard/Dockerfile)).
`EXPOSE` publishes nothing by itself; what matters is that your compose file
maps `8769` and **not** `8770`.

Consequences you have to accept before exposing anything:

- **The LAN port is NOT an administrator any more (SPEC 321).** nginx marks it
  (`X-Brain-Origin: lan`) and eri-brain-api / eri-rag-api resolve the primary person
  with that person's own scopes and no admin rights, so `user_id=<someone else>`
  on that port is refused. Administration needs the authenticated address; the
  old break-glass behaviour comes back with `BRAIN_LAN_NARROW=0` on both
  services. What follows describes that legacy mode.
- **(Legacy mode)** The LAN port is an administrator. `8769` injects `X-Admin-Token`
  (`proxy_set_header X-Admin-Token $brain_admin_token`), and `_from_admin_token()` returns
  `is_admin=True` for the primary user
  ([`packages/brain_core/auth/actor.py`](../../packages/brain_core/auth/actor.py) ·
  `ActorResolver._from_admin_token()`).
  This is deliberate: it is the break-glass path for when OIDC is down
  ([`oidc.md`](oidc.md) §5). Do not port-forward
  it, do not `reverse_proxy` to it from the internet.
- **Who can reach `8770` is a setting, not an accident.** By default (`DASHBOARD_LOGIN_PEERS` unset) any
  container on the internal Docker network can reach it and therefore forge an identity: the same level of
  trust those containers already have by holding `BRAIN_ADMIN_TOKEN` and `BRAIN_REST_TOKEN`
  ([`docs/identity/oauth2-proxy.md`](../identity/oauth2-proxy.md)). To narrow it, put the sign-in proxies and
  the dashboard on a small dedicated network with an explicit subnet and set `DASHBOARD_LOGIN_PEERS` to a
  regular expression matching the proxies' addresses on it (for example `10\.20\.0\.(2|3|4|5)` for an
  invented range). nginx then answers 403 on `8770` to every other peer address (the TCP peer, which a client
  cannot forge) before any identity header is copied. `8769` and the loopback healthcheck are not affected.
  The check is on addresses: if the proxies' addresses are not pinned (dynamic assignment on a network that other
  services also use) the expression must cover the whole range of that dedicated network, so keep the network
  to the proxies and the dashboard only. A peer address that is not stable is a reason to give the network its
  own subnet, not to widen the expression. The variable is read at container start.
- **Identity beats the admin token.** `resolve_headers()` tries identity first
  and only then the admin token
  ([`actor.py`](../../packages/brain_core/auth/actor.py) ·
`ActorResolver.resolve_headers()`), so on the
  authenticated port a logged-in non-admin stays a non-admin.

### The header list

The bundled nginx overwrites the believable three and *erases* the rest of the
family on every proxied location (the `proxy_set_header X-Forwarded-… ""` lines of each proxied `location`). The authoritative list
of names that count as an identity assertion lives in
[`packages/brain_core/auth/headers.py`](../../packages/brain_core/auth/headers.py):
every `X-Forwarded-*`, plus `X-Auth-Request-Email`, `X-Auth-Request-User`,
`X-Auth-Request-Preferred-Username`, `X-Auth-Request-Groups`,
`X-Auth-Request-Access-Token` and `X-Real-Ip`.

Two nginx behaviours make the "erase" part non-obvious, both verified against
the nginx documentation rather than from memory
([the header comment of `nginx.conf`](../../eri-brain-dashboard/nginx.conf)):

1. **Deleting the `proxy_set_header` line does not close the hole.** nginx
   forwards every client header to the upstream except `Host` and `Connection`.
   A header nobody mentions still goes through. You must *overwrite* it.
2. **`proxy_set_header X-Foo "";` removes the header** — an empty value means
   "not passed to the proxied server". That is the only standard way to delete
   one.
3. **`proxy_set_header` does not accumulate across levels.** One
   `proxy_set_header` inside a `location` discards the entire `server`/`http`
   list. This is why the bundled config repeats the whole block in every
   `location` that proxies (see the header comment of `nginx.conf`) — verbose on purpose.

---

## 2. The four rules for your edge

Whatever proxy you run, it must do these and only these:

1. **Terminate TLS and forward to oauth2-proxy** (`:4180` by default), not to
   the dashboard.
2. **Strip the identity headers from the inbound request**, at the outermost
   hop, before anything else sees them. Nothing legitimate ever sends them
   inbound.
3. **Never route to `8769` from outside the trusted network**, and never
   publish `8770` at all.
4. **Do not buffer `/api/v1/ask/answer`** — it is a Server-Sent Events stream
   (`location /api/v1/ask/answer` in `nginx.conf`). A buffering proxy still "works": the whole answer
   arrives at once, ten seconds late, with no error anywhere. That defect is
   why an earlier proxy in this project was retired
   ([`nginx.conf`](../../eri-brain-dashboard/nginx.conf)).

Rule 2 is not paranoia about a theoretical bug. With oauth2-proxy 7.5.0–7.15.1,
`--reverse-proxy=true` and any skip-auth rule, a single inbound
`X-Forwarded-Uri: /sw.js` skipped authentication entirely, and the nginx behind
it still injected the admin token — administrator access to the whole brain,
from the internet, with no credentials
([`docs/identity/oauth2-proxy.md`](../identity/oauth2-proxy.md), advisory
GHSA-7x63-xv5r-3p2x). Stripping at the edge is the fix that took thirty seconds;
the version upgrade is the fix that takes a maintenance window. Do both.

### Also close these

- **Do not publish the API port, and keep `BRAIN_PROXY_SECRET` set.** Since the 2026-12-04 audit
  `eri-brain-api` and `eri-rag-api` believe `X-Forwarded-Email` only when the request also carries
  `X-Brain-Proxy-Secret` equal to `BRAIN_PROXY_SECRET` (>= 32 characters; falls back to
  `ASSIST_PROXY_SECRET`, which `install.sh` generates). The bundled nginx adds it on the authenticated
  port 8770 only, and never on the LAN port 8769. Without a secret the header is ignored even with
  `BRAIN_TRUST_IDENTITY_HEADER=1` (`BRAIN_ALLOW_UNSIGNED_IDENTITY=1` is the break-glass for a closed
  network, not a setting to keep). If you write your own front config, add the same header
  (`proxy_set_header X-Brain-Proxy-Secret "<secret>";` next to the `X-Forwarded-Email` line of every
  location that reaches `eri-brain-api` or `eri-rag-api`, authenticated listener only). The secret never
  reaches a browser. Still bind `:8050` to `127.0.0.1` or drop the mapping: defence in depth.
- `/api/v1/internal/*` returns credentials in cleartext and is already refused
  with a 404 by the bundled config (`location /api/v1/internal/ { return 404; }`). If you write your own
  front config, keep that refusal.

---

## 3. Caddy

The author's edge is Caddy. Generalised, with no host names or paths from that
machine:

```caddyfile
brain.example.org {
	log

	reverse_proxy 192.0.2.10:4180 {
		# Rule 2. Caddy sets X-Forwarded-For/-Proto/-Host itself; every other
		# member of the family passes through from the client untouched —
		# X-Forwarded-Uri is the one that was actually exploited here.
		header_up -X-Forwarded-Uri
		header_up -X-Forwarded-Email
		header_up -X-Forwarded-User
		header_up -X-Forwarded-Groups
		header_up -X-Forwarded-Preferred-Username
		header_up -X-Forwarded-Access-Token
		header_up -X-Auth-Request-Email
		header_up -X-Auth-Request-User
		header_up -X-Auth-Request-Preferred-Username
		header_up -X-Auth-Request-Groups
		header_up -X-Auth-Request-Access-Token

		# Rule 4. Caddy streams by default; this only raises the ceiling for
		# long answers.
		transport http {
			read_timeout 300s
		}
	}
}
```

The first eight `header_up -` lines are the ones applied in production on
2026-07-28 and reproduced in
[`docs/identity/oauth2-proxy.md`](../identity/oauth2-proxy.md); the
remaining three cover the rest of `EXTRA_IDENTITY_HEADERS`.

Reload without restarting:

```bash
caddy reload --config /etc/caddy/Caddyfile
```

---

## 4. nginx at the edge

This is a *second* nginx, in front of oauth2-proxy — not the one inside the
dashboard image. All three traps from §1 apply to it as well.

```nginx
server {
    listen 443 ssl http2;
    server_name brain.example.org;

    ssl_certificate     /etc/ssl/brain.example.org/fullchain.pem;
    ssl_certificate_key /etc/ssl/brain.example.org/privkey.pem;

    # A header name containing underscores is invalid and dropped, so a client
    # cannot smuggle X_Forwarded_Email past the overwrites below. Both are
    # already the default; declared explicitly because we are relying on them.
    underscores_in_headers off;
    ignore_invalid_headers on;

    client_max_body_size 50m;   # voice notes and document uploads

    location / {
        proxy_pass http://192.0.2.10:4180;
        proxy_http_version 1.1;

        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host  $host;

        # Rule 2 — empty value REMOVES the header. Do not delete these lines
        # thinking that removes the headers: it does the opposite.
        proxy_set_header X-Forwarded-Uri                 "";
        proxy_set_header X-Forwarded-Email               "";
        proxy_set_header X-Forwarded-User                "";
        proxy_set_header X-Forwarded-Groups              "";
        proxy_set_header X-Forwarded-Preferred-Username  "";
        proxy_set_header X-Forwarded-Access-Token        "";
        proxy_set_header X-Auth-Request-Email            "";
        proxy_set_header X-Auth-Request-User             "";
        proxy_set_header X-Auth-Request-Preferred-Username "";
        proxy_set_header X-Auth-Request-Groups           "";
        proxy_set_header X-Auth-Request-Access-Token     "";

        # Rule 4 — SSE on /api/v1/ask/answer.
        proxy_buffering    off;
        proxy_cache        off;
        proxy_read_timeout 300s;
    }
}
```

If you split this into several `location` blocks, **repeat the whole
`proxy_set_header` list in each one**. Inheritance stops at the first
`proxy_set_header` in the block (see the header comment of `nginx.conf`); a location that sets one
header and forgets the rest silently reopens the bypass on that route.

---

## 5. Traefik

Traefik's entrypoint `forwardedHeaders` setting governs the standard
`X-Forwarded-For/-Proto/-Host/-Port/-Server` set. The identity headers this
project cares about — `X-Forwarded-Email`, `-User`, `-Groups`, `-Uri`,
`X-Auth-Request-*` — are **not** in that set and pass through like any other
client header, exactly as they do in Caddy
([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). You need an explicit
middleware.

In Traefik, a `customRequestHeaders` entry with an empty value removes the
header. **Verify this rather than trusting it** — see §6; if your Traefik
version forwards an empty header instead of dropping it, the request reaches
oauth2-proxy with `X-Forwarded-Email: ` and the strip has not happened.

Dynamic configuration (file provider):

```yaml
http:
  middlewares:
    brain-strip-identity:
      headers:
        customRequestHeaders:
          X-Forwarded-Uri: ""
          X-Forwarded-Email: ""
          X-Forwarded-User: ""
          X-Forwarded-Groups: ""
          X-Forwarded-Preferred-Username: ""
          X-Forwarded-Access-Token: ""
          X-Auth-Request-Email: ""
          X-Auth-Request-User: ""
          X-Auth-Request-Preferred-Username: ""
          X-Auth-Request-Groups: ""
          X-Auth-Request-Access-Token: ""

  routers:
    brain:
      rule: "Host(`brain.example.org`)"
      entryPoints: [websecure]
      middlewares: [brain-strip-identity]
      service: brain-auth
      tls:
        certResolver: letsencrypt

  services:
    brain-auth:
      loadBalancer:
        servers:
          - url: "http://192.0.2.10:4180"
        # Rule 4: Traefik streams responses; do not add a buffering middleware
        # in front of this router.
        responseForwarding:
          flushInterval: 100ms
```

The same as compose labels on the oauth2-proxy service:

```yaml
    labels:
      - traefik.enable=true
      - traefik.http.routers.brain.rule=Host(`brain.example.org`)
      - traefik.http.routers.brain.entrypoints=websecure
      - traefik.http.routers.brain.tls.certresolver=letsencrypt
      - traefik.http.routers.brain.middlewares=brain-strip-identity
      - traefik.http.services.brain.loadbalancer.server.port=4180
      - traefik.http.services.brain.loadbalancer.responseforwarding.flushinterval=100ms
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Forwarded-Uri=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Forwarded-Email=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Forwarded-User=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Forwarded-Groups=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Forwarded-Preferred-Username=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Forwarded-Access-Token=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Auth-Request-Email=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Auth-Request-User=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Auth-Request-Groups=
      - traefik.http.middlewares.brain-strip-identity.headers.customrequestheaders.X-Auth-Request-Access-Token=
```

Note the trailing `=` with nothing after it. A label written
`...X-Forwarded-Email` with no `=` is not a value of `""`, it is a malformed
label, and depending on the provider it may be ignored without an error.

---

## 6. Proving it, from outside

Do not take the config on faith. Two checks, both read-only GETs; they are the
same shape as sections 4 and 5 of
[`docs/identity/verify.sh`](../identity/verify.sh), which automates them against
the author's deployment.

### 6.1 A forged identity must not change who you are

```bash
# Baseline: unauthenticated request to the public host.
curl -s -o /dev/null -w '%{http_code}\n' https://brain.example.org/api/v1/me
# expected: 302 (redirect to the OIDC login)

# Same request, claiming to be a registered user.
curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'X-Forwarded-Email: owner@example.org' \
     https://brain.example.org/api/v1/me
# expected: 302 — identical. Anything else is a finding.

# Underscore variant: nginx must reject the header name outright.
curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'X_Forwarded_Email: owner@example.org' \
     https://brain.example.org/api/v1/me
# expected: 302
```

From inside the trusted network, against the LAN port, the test is sharper
because you get a body back:

```bash
curl -s http://192.0.2.10:8769/api/v1/me
# expected: {"user_id":"…","is_admin":true,"via":"admin-token",…}

curl -s -H 'X-Forwarded-Email: owner@example.org' http://192.0.2.10:8769/api/v1/me
# expected: IDENTICAL — still via="admin-token".
```

`via` is the field to read: it is set to `oidc` only when the identity path
produced the actor ([`actor.py`](../../packages/brain_core/auth/actor.py) · `_from_identity()`).
If a forged header on `:8769` yields `via":"oidc"`, the port map is not in
effect and you have an authentication bypass — turn
`BRAIN_TRUST_IDENTITY_HEADER` back to `0` immediately.

> This test is only conclusive when `BRAIN_TRUST_IDENTITY_HEADER=1`. With it at
> `0` the API never reads the header at all
> ([`actor.py`](../../packages/brain_core/auth/actor.py) · the
> `trust_identity_header` guard at the top of `_from_identity()`), so a
> "correct" result proves nothing about your proxy —
> [`verify.sh`](../identity/verify.sh) says so in as many words.

### 6.2 The skip-auth smuggling check

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'X-Forwarded-Uri: /sw.js' https://brain.example.org/api/v1/me
# expected: 302. A 200 here is GHSA-7x63-xv5r-3p2x, live.
```

Run it against the oauth2-proxy port directly as well
(`http://192.0.2.10:4180/api/v1/me`): stripping at the edge does not protect
that path, only removing the skip-auth rule or upgrading does.

### 6.3 The definitive check: mirror the request

If you want to see exactly what reaches the upstream, point oauth2-proxy's
`--upstream` at a container that echoes headers back
(`mendhak/http-https-echo`) and load the site. It is conclusive and it takes the
dashboard offline for the duration
([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). Do it out of hours,
and use it to settle the Traefik question in §5.

A non-invasive alternative is to add a temporary `log_format` to the dashboard's
nginx that prints the inbound header next to the mapped variable, showing the
overwrite happening ([`oauth2-proxy.md`](../identity/oauth2-proxy.md)).

---

## 7. What is not verified

Written without a running deployment, a container runtime, or access to the
author's host. Specifically:

- **The Caddy block** is a generalisation of a configuration that was applied
  and verified in a real deployment
  ([`oauth2-proxy.md`](../identity/oauth2-proxy.md)). The three extra
  `header_up` lines beyond that original set have not been run anywhere.
- **The edge nginx block and both Traefik forms have never been run.** They are
  derived from the rules in §1, not from a working deployment. The nginx
  semantics they depend on (empty value removes, no inheritance, underscores
  dropped) *are* verified — against the nginx documentation, in
  [the header comment of `nginx.conf`](../../eri-brain-dashboard/nginx.conf).
- **Traefik's empty-value removal** comes from Traefik's own documentation. No
  measurement backs it here. Treat §6.3 as mandatory if you deploy the Traefik
  variant.
- **Service names, network names and port mappings are not stated here.** At the
  time of writing, [`README.md`](../../README.md) recorded that no
  publishable `docker-compose.yml` was in the repository; if one has since
  landed it is authoritative over the placeholders used above. Port
  numbers (`8769`, `8770`, `8050`, `8771`, `4180`) come from the image and the
  code ([`Dockerfile`](../../eri-brain-dashboard/Dockerfile),
  [`eri-brain-api/Dockerfile`](../../eri-brain-api/Dockerfile),
  [`eri-brain-ingest/ingest_core/config.py`](../../eri-brain-ingest/ingest_core/config.py)); the mappings
  are yours to choose.
- **TLS, certificate issuance and DNS are out of scope.** Nothing in this
  project depends on how you obtain a certificate.

---

## See also

- [`oidc.md`](oidc.md) — the oauth2-proxy side and the provider walkthroughs.
- [`../identity/oauth2-proxy.md`](../identity/oauth2-proxy.md) — flag-by-flag
  reasoning and the advisory. Italian.
- [`../../eri-brain-dashboard/nginx.conf`](../../eri-brain-dashboard/nginx.conf) — the
  active configuration; the whole argument is in its header comment. Italian.
