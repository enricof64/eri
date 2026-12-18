# Deploying your own instance

The installation steps are in the README's
**[Quickstart](../install/quickstart.md)**. Follow it; this page does not
repeat it. Every variable is documented inline in
[`.env.example`](../../.env.example).

In short:

1. Clone the repo and run `cp .env.example .env`.
2. Fill in the required block: Postgres, `BRAIN_ADMIN_TOKEN`,
   `BRAIN_REST_TOKEN`, an OpenAI-compatible `LLM_*` endpoint and
   `EMBED_MODEL`.
3. Run `docker compose up -d` and open the dashboard on port 8769.

Optional parts are behind Compose profiles:

- `auth` (OIDC login);
- `code` (code graph);
- `chef`, `finance`, `health` (the agent tool servers);
- `agentmemory`.

Then read these:

| Topic | Document |
|---|---|
| Reverse proxy, and the two-port model (8769 admin, 8770 identity) | [`docs/deploy/reverse-proxy.md`](../deploy/reverse-proxy.md) |
| OIDC login with oauth2-proxy (Pocket ID, Authentik, Keycloak…) | [`docs/deploy/oidc.md`](../deploy/oidc.md) |
| Backups and a restore drill | [`docs/deploy/backup-restore.md`](../deploy/backup-restore.md) |
| Why identity headers are trusted only on one port | [`docs/deploy/reverse-proxy.md`](../deploy/reverse-proxy.md) |

Notes for operators who also develop:

- **Pin your images.** `SB_TAG` pins every image at once, for example
  `SB_TAG=sha-<commit>` or a release tag. `dev` changes whenever `main`
  changes; `latest` changes only at a stable release.
- **Trust the identity header deliberately.** Keep
  `BRAIN_TRUST_IDENTITY_HEADER=0` until an authenticating proxy is really in
  front of the API.
- **Generate a connector key** before people link their accounts:
  `CONNECTOR_KEY_FILE`, created with
  `python -m brain_core.connector_crypto genkey`.
- **Tool servers** need the following in brain-assist's environment:
  - the operator's trust (`MCP_BROKER_TRUSTED=http://<x>-agent:8000`);
  - a network allowlist (`MCP_ALLOWED_NETWORKS` or `MCP_ALLOWED_HOSTS`) for
    the Docker network.

  Each server is registered once with its `scripts/register.py`; see
  [tool-servers.md](tool-servers.md#5-register-the-server-and-the-agent).
- **Images.** GHCR images are published under the repository owner's
  namespace (`SB_IMAGE_PREFIX`). A fork either publishes its own, through the
  same workflows, or builds locally with `docker compose build`.
- **Android APKs** from a fork are signed with the fork's key, so they cannot
  update APKs signed by another key. Set `brain.defaultServerUrl` and the app
  names through Gradle properties ([android.md](android.md)).
