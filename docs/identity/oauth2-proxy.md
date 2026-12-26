# brain-auth (oauth2-proxy v7.7.1): what already passes, what to add

Reference configuration of a `brain-auth` instance (invented values), as shown by `docker inspect`:

```
--http-address=0.0.0.0:4180   --reverse-proxy=true
--provider=oidc               --oidc-issuer-url=https://auth.example.org
--client-id=…                 --client-secret=…
--redirect-url=https://brain.example.org/oauth2/callback
--upstream=http://eri-brain-dashboard:8769
--email-domain=*              --cookie-secret=…  --cookie-secure=true
--cookie-expire=720h          --cookie-refresh=30m
--skip-auth-route=^/sw\.js$   --skip-provider-button=true
--code-challenge-method=S256  --insecure-oidc-allow-unverified-email=true
```

## 1. Correction to a premise: the identity is already passed

The starting hypothesis ("oauth2-proxy does not pass the identity to the upstream today")
does not hold against the documentation. In oauth2-proxy v7 **two flags are `true` by
default** and neither is turned off here:

| Flag | Default | Official description |
|---|---|---|
| `--pass-basic-auth` | `true` | "pass HTTP Basic Auth, X-Forwarded-User, X-Forwarded-Email and X-Forwarded-Preferred-Username information to upstream" |
| `--pass-user-headers` | `true` | "pass X-Forwarded-User, X-Forwarded-Groups, X-Forwarded-Email and X-Forwarded-Preferred-Username information to upstream" |
| `--set-xauthrequest` | `false` | "set X-Auth-Request-User, X-Auth-Request-Groups, X-Auth-Request-Email and X-Auth-Request-Preferred-Username response headers (useful in Nginx auth_request mode)" |
| `--pass-access-token` | `false` | "pass OAuth access_token to upstream via X-Forwarded-Access-Token header" |
| `--skip-auth-strip-headers` | `true` | "strips `X-Forwarded-*` style authentication headers & `Authorization` header if they would be set by oauth2-proxy" |

So `X-Forwarded-Email` **already arrives** at eri-brain-dashboard on every authenticated
request. The missing piece is not oauth2-proxy: it is that nginx copies it
indiscriminately from anyone (see `eri-brain-dashboard/nginx.conf`, which currently overwrites it) and that eri-brain-api has
`BRAIN_TRUST_IDENTITY_HEADER=0`, so `ActorResolver._from_identity()` does not
even read it.

**Not verified directly.** I could not observe the header on the wire:
that would need an upstream that mirrors it (a new container) or a `docker logs`
of the dashboard with an extended `log_format`; both involve a change.
The above comes from the 7.7.x documentation, not from a measurement.
It must be measured before relying on it (`docs/deploy/oidc.md` §6.3).

## 2. Flags to add

None is indispensable for it to work; they serve to **not depend on the
defaults** and to make the contract readable in the compose file.

```yaml
      # Identity towards the upstream: explicit, not inherited from the defaults.
      - --pass-user-headers=true      # X-Forwarded-User/-Email/-Groups/-Preferred-Username
      - --pass-basic-auth=false       # no Authorization: Basic — the Authorization field
                                      # on the /api/ route is already used by the service token
      - --skip-auth-strip-headers=true  # deletes the client's X-Forwarded-* (default, made explicit)
      - --prefer-email-to-user=true   # X-Forwarded-User = email instead of Pocket ID's opaque subject
      - --set-xauthrequest=true       # optional: adds X-Auth-Request-Email as a cross-check
```

Beware of `--pass-basic-auth`: leaving it `true` makes
oauth2-proxy set an `Authorization: Basic …` header. On the `/api/` location nginx
overwrites it anyway with `Bearer ${BRAIN_REST_TOKEN}`, but on any route that does not
overwrite it that Basic would reach the upstream. Setting it to
`false` removes the edge case.

`--prefer-email-to-user=true` is cosmetic for us: `brain_core.auth` binds the
user through `Registry.by_email()`, that is `X-Forwarded-Email`. It only serves to
avoid finding a Pocket ID UUID in the logs.

## 3. The change that really matters: the upstream

```yaml
      - --upstream=http://eri-brain-dashboard:8770   # was :8769
```

This line is what makes the whole scheme meaningful: 8770 is not published
on the host, so nginx knows that whatever arrives there went through authentication.
Residual trust boundary: any container on the network
`second_brain_default` (the `default` network of the compose project) can talk to 8770 and forge the
identity. It is the same level of trust that `BRAIN_ADMIN_TOKEN` and
`BRAIN_REST_TOKEN` have today, which live in the environment of those containers, so it does not
make anything worse, but it must be known.

## 4. GHSA-7x63-xv5r-3p2x: with this configuration it is active, not theoretical

The advisory concerns versions **7.5.0 – 7.15.1** with `--reverse-proxy` **and**
skip-auth rules. `brain-auth` is 7.7.1, has `--reverse-proxy=true` and has
`--skip-auth-route=^/sw\.js$`: all three conditions.

Reproducible on a test instance with this configuration, with two read-only GETs:

```
$ curl -o /dev/null -w '%{http_code}\n' http://192.0.2.10:4180/api/v1/me
302                       # → login, correct

$ curl -H 'X-Forwarded-Uri: /sw.js' http://192.0.2.10:4180/api/v1/me
200 {"user_id":"alice","is_admin":true,"via":"admin-token",…}

$ curl -H 'X-Forwarded-Uri: /sw.js' https://brain.example.org/api/v1/me
200 {"user_id":"alice","is_admin":true,"via":"admin-token",…}
```

The second line is the serious part: **from the Internet, without credentials**, with a
single header you get the Second Brain API as administrator, because the
nginx behind it injects `X-Admin-Token` anyway. It has nothing to do with
`BRAIN_TRUST_IDENTITY_HEADER`: it goes through the token door, not the identity
one. It is not a side effect of the identity work: it exists
now, and that is why it must be closed first.

Remedies, in order of preference:

1. **Update oauth2-proxy to ≥ 7.15.2** and set `--trusted-proxy-ip`
   to Caddy's IP. Note: since 7.15.2 the default remains permissive for
   backward compatibility, so the update **alone is not enough**.
2. **Clean the header at the edge (Caddy).** `brain.example.org` is served from
   `/srv/appdata/caddy/Caddyfile` (line ~630) with a bare `reverse_proxy
   192.0.2.10:4180`. It is enough to use:
   ```caddyfile
   brain.example.org {
       log
       reverse_proxy 192.0.2.10:4180 {
           header_up -X-Forwarded-Uri
           header_up -X-Forwarded-Email
           header_up -X-Forwarded-User
           header_up -X-Forwarded-Groups
           header_up -X-Forwarded-Preferred-Username
           header_up -X-Forwarded-Access-Token
           header_up -X-Auth-Request-Email
           header_up -X-Auth-Request-User
       }
   }
   ```
   (Caddy sets `X-Forwarded-For/-Proto/-Host` itself; it is `X-Forwarded-Uri`
   that passes through intact from the client.)
3. **Remove `--skip-auth-route=^/sw\.js$`.** It closes the vulnerability because
   it removes its precondition, but it brings back the service-worker deadlock
   described in the compose comment: `/sw.js` would return a login 302 and the
   browser could no longer replace an old service worker. Use only
   as an emergency stopgap.

Remedy 2 is independent of everything else in this work and applies in
30 seconds with a `caddy reload`.

## 5. How to verify that the header really arrives

None of the three methods requires trusting the documentation.

**a. From the actor itself, downstream (the simplest, works only with
`BRAIN_TRUST_IDENTITY_HEADER=1`).** From an authenticated browser on
`https://brain.example.org/api/v1/me`: if `via` is `oidc` and `email` is
the Pocket ID address, the chain is complete. If `via` is `admin-token`
the header did not arrive (or is not believed).

**b. From the nginx logs, without touching the application.** Add a
`log_format` that prints the variable and look at `docker logs eri-brain-dashboard`:
```nginx
log_format ident '$remote_addr $server_port "$request" '
                 'fwd-email="$http_x_forwarded_email" -> "$brain_identity_email"';
access_log /var/log/nginx/access.log ident;
```
It shows together what came in and what goes out, i.e. exactly the point of the
overwrite. It requires a `docker restart eri-brain-dashboard`.

**c. By mirroring the request.** Temporarily point
`--upstream=http://<echo>:8080` at a container that mirrors the headers
(`mendhak/http-https-echo`) and load `https://brain.example.org/`: you read
the full list of what oauth2-proxy emits. It is the definitive method but
takes the dashboard offline for the duration of the test, so do it outside working hours.

Check (a) is already automated in `verify.sh`, which prints `via` before and
after activation and also tries to forge the header.
