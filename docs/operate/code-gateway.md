[Index](README.md)

# ERI Code egress gateway

An optional service that gives ERI Code sandboxes in **full access** a network boundary: they run on an internal
network and reach the internet only through the gateway, which allows a list of hosts and nothing else. Design and
threat model: [eri-code-egress-gateway](../dev/eri-code-egress-gateway.md). Without it, full-access sandboxes use a
normal network and rely on the approval policy alone.

## What it does

- Tunnels HTTPS (`CONNECT`) to allowlisted hosts on port 443 (configurable). Nothing else is proxied.
- Resolves names itself and refuses any host that resolves to a private, loopback, link-local, shared (CGNAT),
  multicast or otherwise non-public address, and any IP literal.
- Answers DNS only for allowlisted names (A/AAAA); everything else is refused, so names cannot carry data out.
- Requires a per-session token; counts bytes and refusals per session; alerts on large uploads and on bursts of
  denied requests; cuts a session that exceeds a hard upload cap.

## Turn it on

1. In `.env`: `CODE_GATEWAY_KEY` (`openssl rand -hex 32`; **not** the same as `CODE_EGRESS_KEY`), and optionally
   `CODE_GATEWAY_ALLOW` for your own hosts (for example `docs.example.org,*.registry.example.net`).
2. Pull the image and start the service:

   ```
   docker compose -f docker-compose.yml -f docker-compose.code.yml --profile code-gateway up -d code-gateway
   ```

3. Check it: the container is healthy and its log shows a `start` event. `GET /health` on the gateway returns 200 only
   when the key is set.
4. Apply the network block and switch the runner over together (see "Rollout and rollback" in the design document; the block belongs to whoever owns the host firewall, and is applied with the owner's go). Switch the runner over (needs the runner release that supports it): set `CODE_GATEWAY=1` in `.env` and recreate
   `code-runner`. Run the egress self-test of the runner, then open a session and try a clone and a package install.

## Existing installations: one check before pulling the compose file

The overlay now also defines the internal `code-sandbox-gw` network and attaches `code-egress` to it (fixed
address), even when the gateway profile is off. If the default subnet (`172.29.240.0/24`) is already used on your host, set `CODE_GATEWAY_SUBNET`, <!-- privacy-guard: allow (example default) -->
`CODE_GATEWAY_IP` and `CODE_GATEWAY_EGRESS_IP` in `.env` first, or compose will fail to create the network.

## Limits and tokens

- **TLS server name.** After `CONNECT` the gateway reads the TLS ClientHello and requires its server name to equal the
  host that was allowed (no server name, a second one or Encrypted Client Hello closes the tunnel). A host on a shared
  CDN therefore no longer opens the other sites of that CDN. `CODE_GATEWAY_REQUIRE_SNI=0` turns it off (only for a
  non-TLS port).
- **Connection caps.** `CODE_GATEWAY_MAX_TOTAL_CONNS` (default 512) open client connections in all and
  `CODE_GATEWAY_MAX_PEER_CONNS` (default 96) per source address, counted before any authentication; the extra ones are
  closed at once. `CODE_GATEWAY_MAX_CONNS` (64) limits the open tunnels of one session, and `CODE_GATEWAY_IDLE_S` (120)
  cuts a tunnel that carries no data.
- **Bound tokens.** With `CODE_GATEWAY_BIND_PEER=1` on the runner, each run's token is tied to the first address that
  uses it (the sandbox's) and is refused from any other (`peer_mismatch` in the gateway log). A new run of the same
  session gets a new token and is bound on its own. `CODE_GATEWAY_TOKEN_TTL_S` shortens the token (default 0: as long
  as the run). A container's proxy settings cannot be changed while it runs, so a token cannot be refreshed in place:
  keep the value at least as long as the longest run you allow; each new run already gets a fresh token.

## Sandbox to sandbox

Sandboxes share the `code-sandbox-gw` network, so by default each can reach the ports another one opens (a dev server,
for example). To stop that without cutting the gateway and the egress proxy off:

1. `scripts/code-sandbox-icc.sh print` shows the firewall rules (nothing is run); `apply` installs them in a chain of
   their own that `DOCKER-USER` jumps to: the sandbox subnet may reach the gateway and the egress proxy addresses, any
   other traffic on that bridge is dropped. `remove` takes it back.
2. Set `CODE_GATEWAY_ICC=false` in `.env` (it sets `com.docker.network.bridge.enable_icc` on the network; the default
   `true` is Docker's own) and recreate the network: stop the sandboxes, bring the code services down, then up again.
3. `CODE_ICC_IMAGE=<sandbox image> scripts/code-sandbox-icc.sh check` starts two throwaway containers named
   `tmp-eri-code-icc-*` and verifies that the gateway and the egress proxy answer and the other container does not.
   Run it after every change.

Rollback: `CODE_GATEWAY_ICC=true`, recreate the network, `scripts/code-sandbox-icc.sh remove`.

## Turn it off (rollback)

Set `CODE_GATEWAY=0` (or remove it) and recreate `code-runner`. New sessions use the previous network again. The
gateway can stay up or be stopped with `docker compose ... --profile code-gateway stop code-gateway`; nothing else
depends on it.

## Operating it

- **Logs.** JSON lines on stdout (`docker logs code-gateway`): `connect`, `deny` (with a code such as
  `host_not_allowed`, `address_blocked`, `ip_literal`, `port`, `volume_cap`), `dns`, `alert`, `start`. Tokens are never
  logged. Forward them to your log stack and alert on `"event": "alert"`.
- **Stats.** `GET /stats` with `Authorization: Bearer <CODE_GATEWAY_KEY>` returns per-session counters and the last
  alerts.
- **A host people need is denied.** Add it to `CODE_GATEWAY_ALLOW` and restart the gateway. Entries under domains that
  anyone can publish to or receive data on (paste, file-sharing, object storage, static hosting, chat services) are
  rejected at start and logged as `allowlist_rejected`: pick the project's own download host instead.
- **Subnet clash.** Set `CODE_GATEWAY_SUBNET` and `CODE_GATEWAY_IP` (an address inside it) together before the
  network is first created; if the network already exists, remove it while no session runs and bring the service up
  again.

Variables are listed in [code-sandbox](env/code-sandbox.md#code-gateway).
