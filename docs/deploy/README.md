# Deployment documentation

Operational documentation for running Second Brain on a machine that is not the
author's: exposing it safely, wiring it to an identity provider, and getting it
back after a disaster.

| Document | What it answers |
|---|---|
| [`reverse-proxy.md`](reverse-proxy.md) | How to put the dashboard behind a reverse proxy without opening the identity hole. The two-port model and why the port — not a header — decides who you are, then concrete configurations for **Caddy**, **nginx** and **Traefik**. |
| [`oidc.md`](oidc.md) | How to turn on OIDC login with oauth2-proxy: the container flags and why each one, client setup for **Pocket ID**, **Authentik** and **Keycloak**, how an email becomes a scope, and the traps this project has already paid for. |
| [`backup-restore.md`](backup-restore.md) | What is stateful, what the shipped scripts protect, what they do **not** protect, how to back up and restore, and how to prove the restore works. |
| [`tracker-webhooks.md`](tracker-webhooks.md) | Optional: GitHub webhooks for tracker sync — the one public path, routed around the login proxy (no `--skip-auth-route`), the Cloudflare rule, the self-test. Polling works without it. |
| [`../operate/`](../operate/README.md) | upgrades, rollback, troubleshooting, configuration reference |

Read them in that order if you are deploying from scratch: the reverse proxy is
a precondition for OIDC being meaningful, and both are worth having in place
before you have data worth restoring.

## Pin the versions of the services you bring

`docker-compose.yml` pins the project's own images through `SB_TAG`. LiteLLM
(and SearXNG, Home Assistant, Mealie…) are **yours**, outside this stack, and
deserve the same treatment: never a moving tag like `main-latest`. LiteLLM in
particular sits on the path of every assistant turn, and an unplanned update
can change tool calling or streaming for everything at once.

```yaml
  litellm:
    # a release tag (pick a `-stable` one from the LiteLLM releases page) ...
    image: ghcr.io/berriai/litellm:main-vX.Y.Z-stable
    # ... or, stricter, the digest of the image you tested:
    # image: ghcr.io/berriai/litellm@sha256:<digest>
```

`docker image inspect <image> --format '{{json .RepoDigests}}'` prints the
digest of what you run today. Update on purpose: change the pin, run a chat
turn with a tool call, keep the previous pin to roll back.

## Scope and honesty

These documents describe the system as it is, with citations to the file and
line that implement each claim. They were written by reading the repository, not
by operating a deployment: **no command in them was executed while writing**,
and every section ends with an explicit "what is not verified". A procedure
nobody has run says so.

The security reasoning behind all of it lives in
[`../identity/`](../identity/) — `oauth2-proxy.md` (flags and the
GHSA-7x63-xv5r-3p2x advisory) and `verify.sh` (the read-only checker). Those are
in Italian: they are internal engineering records, not installation
documentation. Everything under `docs/deploy/` is in English, like the README,
CONTRIBUTING and [`../i18n.md`](../i18n.md).

## Gaps these documents found

Real defects and missing pieces, uncovered while documenting. Roadmap material,
not fixed here:

1. ~~**`OIDC_DEFAULT_SCOPE` defaults to the author's user id**~~ — **fixed
   2026-08-13**: it now follows `BRAIN_DEFAULT_USER`, like every other identity
   fallback in the project. Kept here because the guide was written against the
   old behaviour, and because it is the clearest example of what this list is
   for: documenting a system honestly is a way of finding its defects.
2. **Pocket ID's non-standard token endpoint is hard-coded** —
   `AUTH_MODE=oidc` on the MCP servers builds `{issuer}/api/oidc/token`, so no
   other provider works in that mode without a code change
   ([`shared/brain_oauth.py:49-50`](../../shared/brain_oauth.py)). The dashboard
   login is unaffected.
3. **No automated backup of most persistent state** — the Markdown mirror,
   `agentmemory`, Kuzu, Monica's attachment store and vdirsyncer's sync state
   have no script at all. Two of those cannot be reconstructed from anything
   else ([`backup-restore.md`](backup-restore.md) §3.1).
4. **The restore drill never restores onto a fresh cluster**, and the nightly
   dump carries no cluster globals — the exact scenario a backup exists for is
   the one never rehearsed ([`backup-restore.md`](backup-restore.md) §3.2).
5. **The drill does not check the user registry or the grants table.** A dump
   that restores the memories perfectly and `brain_users` empty passes — and an
   empty registry means every authenticated request answers 403.
6. **Backups are unencrypted, single-copy, on the same host as the data**, and
   contain every connector credential in cleartext
   ([`backup-restore.md`](backup-restore.md) §6).
7. **Both backup scripts hard-code container names, database names and paths**
   from one host and depend on Unraid-specific helpers; neither reads `.env`
   ([`backup-restore.md`](backup-restore.md) §4.1).
8. **If the API port is published on the LAN**, it
   lets anyone holding a valid MCP token forge an identity header and bypass
   nginx entirely — keep it unpublished
   (see [`reverse-proxy.md`](reverse-proxy.md) §2).
