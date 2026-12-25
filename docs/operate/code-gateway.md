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
