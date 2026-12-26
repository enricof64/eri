# ERI Code egress gateway: a network boundary for the sandboxes

Status: design plus the gateway service (PR 1), runner integration behind a flag (PR 2). Nothing changes for an
installation until an operator turns the flag on. Operator guide: [code-gateway](../operate/code-gateway.md).
Background: ADR 0005 (full access, gated), SPEC §83.

## 1. The gap

In the default regime a sandbox sits on an `internal` Docker network whose only peer is `code-egress`: the network
itself is the boundary. In **full access** (SPEC §83) that network is made non-internal so that git, package managers
and web research work, and the boundary is replaced by the approval policy (the phone). The policy only sees what goes
through the agent's tools. It does not see what a script or a build step does with the sandbox's own network, and
the sandbox's network is then a route to the internet, to the LAN, to the host's listeners and to the DNS resolver.
A review of the code and of the live posture found two consequences:

- **F1.** Anything a sandbox process can reach with a credential it can read (the per-session token in the agent
  directory) is reachable without a phone tap if the policy does not classify the process as an outbound action.
- **F2.** There is no network control at all: no filter on destinations, on DNS names or on volume, and no log of
  what left.

The fix for F2 (and the precondition for closing F1) is to put the boundary back in the network, without losing the
internet that full-access sessions need.

## 2. Goals and non-goals

Goals: a sandbox can reach exactly one peer for outbound traffic; that peer enforces a destination allowlist, refuses
private/LAN/loopback/metadata destinations whatever the name resolves to, answers DNS only for allowlisted names,
authenticates each session, and records volumes and refusals with alerts. ERI Code keeps working in full access with
the gateway on; turning it off is one setting.

Non-goals: inspecting or terminating TLS (no interception: it adds a credential-bearing component and breaks
pinning); filtering by URL path or HTTP method inside a tunnel; replacing the approval policy (the gateway is a
second, independent layer); changing what the egress proxy does for model and MCP traffic.

## 3. Components

```
 sandbox (internal network code-sandbox-gw)
   |  HTTPS_PROXY / DNS = gateway          LLM + MCP (direct, by name)
   v                                          v
 code-gateway ----- code-gateway-out -->   code-egress  (unchanged role)
   (NAT network that nothing else joins)
```

- **Network `code-sandbox-gw`**: `internal`, fixed subnet. Peers: the sandboxes, `code-gateway`, `code-egress`.
  A new network, not a flip of `code-sandbox`: rollback is a setting, not network surgery.
- **Control network `code-gateway-ctl`**: internal, peers: the runner and the gateway only. The runner asks
  `/health` there at every sandbox start. The sandboxes are not on it.
- **`code-gateway`** (own image, standard library only, no capability, read-only root, own HMAC key):
  1. *CONNECT-only HTTP proxy.* Plain-HTTP forwarding is refused. For `CONNECT host:port`: the name must be a DNS
     name (IP literals in any spelling are refused), in the allowlist, on an allowed port (443 by default); it is
     resolved by the gateway; **every** returned address must be public unicast, otherwise the whole name is
     refused; the tunnel is opened to the address that was checked (no second lookup). After the `200` the gateway reads the
     TLS ClientHello (the first record(s), replayed upstream unchanged) and requires its SNI to equal the CONNECT host:
     a missing SNI, a second name, an Encrypted Client Hello or anything that is not a TLS handshake closes the tunnel
     (deny codes `sni_mismatch`, `sni_missing`, `ech`, `not_tls`). This closes the shared-CDN case, where an allowlisted
     host's address also serves other tenants. `CODE_GATEWAY_REQUIRE_SNI=0` turns the check off (only for a non-TLS port).
  2. *DNS forwarder (UDP).* Answers A/AAAA for allowlisted names only, from addresses it has checked. Every other
     type, class or name is REFUSED; malformed packets get FORMERR; per-source rate limit. Names cannot carry data.
  3. *Ledger.* Per session: connects, denials, bytes up/down, open tunnels. JSON-lines events on stdout. Alerts
     (once per kind per session): upload volume over a threshold, denial burst. A **hard cap** on bytes up per
     session cuts the tunnel and refuses new ones.
  4. *`/health`* (open) and *`/stats`* (needs the gateway key).
- **Session token**: `Proxy-Authorization` (Basic, token as password), HMAC with `CODE_GATEWAY_KEY`, its own prefix and
  claim. The gateway never holds the egress key and the egress proxy never holds the gateway key: the gateway is
  reachable from the sandboxes, so its compromise must not allow minting model or MCP tokens.
- **Page fetch for web research** (`gateway_fetch.py`, a library of the *runner*, not a network endpoint). An
  arbitrary-URL fetch with a token-authenticated endpoint would hand a script in the sandbox a free
  "fetch any URL" primitive, and the URL is itself a data channel. So the fetch runs where the policy runs: the
  agent's web tool call reaches the runner over the RPC pipe (which scripts cannot speak), the policy decides, and
  the runner fetches with the same destination checks (https only, 443, public addresses, vetted again on every
  redirect, size and time caps) and returns the page as data wrapped in an untrusted-content block whose markers
  cannot be forged. Wiring the web tool to it is PR 3.

## 4. The allowlist

Exact host names, plus `*.suffix` entries (subdomains only). Default: the git forge and its artifact hosts, the
package registries of the mainstream ecosystems, language and platform documentation, a model hub. Operators extend it
with `CODE_GATEWAY_ALLOW`. Entries are refused (and logged) if they sit under a domain where anyone can publish or
receive data (paste services, object-storage domains, static-hosting domains, chat and file-sharing services), if they
are a one-label wildcard, or if they are an IP. Because a tunnel is not inspected, **an allowed host must not accept
anonymous writes**: that is the property the list is built on, and the byte counters and the cap are the backstop for
the rest.

## 5. How a session uses it

With the flag on, for a full-access session the runner: starts the sandbox on `code-sandbox-gw`; mints a gateway token
for the session (same lifetime as the session's egress token); sets `HTTPS_PROXY`/`https_proxy` to the gateway with the
token, and `NO_PROXY` to the egress proxy so model and MCP traffic stays direct; points the sandbox's DNS at the
gateway address. The egress proxy is referred to by address on that network (the sandbox's DNS server answers
allowlisted names only, so the proxy's name would not resolve). Tools that honour the proxy variables (git, pip, npm, cargo, go, curl) work for allowlisted hosts.
Everything else (a script opening a raw socket, a tool that ignores the variables) finds no route.

## 6. Runner behaviour (PR 2)

`sandbox.network_ok` is the guard that refuses to start a sandbox on a network with the wrong posture. It becomes:

| Regime | Required posture |
|---|---|
| default | internal (unchanged) |
| full access, `CODE_GATEWAY` off | not internal (unchanged) |
| full access, `CODE_GATEWAY` on | the gateway network is internal **and** the gateway answers `/health` |

It fails closed (the existing «sandbox network» error of the apps, with a message that names the gateway) and never
falls back to the open network. The egress self-test flips in
gateway mode: direct internet must be unreachable, a tunnel to an allowlisted host must open, a tunnel to an unlisted
host and to a private address must be denied. The docker proxy gains one permitted `HostConfig.Dns` value: exactly the
configured gateway address (nothing else).

## 7. Residual risks

- A tunnel to an allowed host carries bytes the gateway cannot read: write access to such a host with a credential the
  sandbox does not have is the only way to use it, which is why the sandbox holds no credentials (pushes run in the
  runner). A compromised allowed host is out of scope.
- The session token lives in the sandbox (it must, to use the proxy). It is valid only at the gateway, only for
  allowlisted destinations, until expiry; it cannot reach model or MCP routes.
- The MCP route through the egress proxy is a separate control (tool allowlist, in progress elsewhere): this gateway
  does not change it.
- DNS answers real addresses of allowlisted names; this reveals nothing the allowlist does not.

## 8. Rollout and rollback

Decision: the **network block and the gateway ship together, in one deployment step**, applied by whoever owns the
host firewall (on the reference installation the router component), with the owner's explicit go at deploy time. There is
no interim firewall-only state: a block without the gateway stops ERI Code from reaching anything, and a gateway
without the block leaves the old route open beside it.

Preparation (no effect on running sessions):
1. Merge both PRs; pull the images; start `--profile code-gateway` (the `code-sandbox-gw` network is created, nothing
   uses it yet). Check `/health` and the `start` event.
2. A throwaway container on `code-sandbox-gw` (`tmp-...`, removed after) reaches an allowlisted host through the gateway
   and nothing else; the DNS checks of section 3 pass.
3. Prepare the firewall change (below) as a file the firewall owner can apply and revert with one command.

Switch (one step, owner's go): (a) the firewall owner applies the block for the old sandbox network: the sandbox
subnet may reach only the egress proxy and the gateway, on their ports, and nothing on the host or the LAN, in the
input path and in the forward path alike; (b) `CODE_GATEWAY=1` and `CODE_GATEWAY_KEY` are set on the runner, which is
recreated. Then `POST /selftest/egress`, then one session with a clone, a package install and a docs fetch.
Sessions that were running keep their container until they end; they hold the old network and are cut by (a), which
is intended.

Afterwards: watch the gateway log for denials of hosts people actually need; extend `CODE_GATEWAY_ALLOW` deliberately.

Rollback, in this order: unset `CODE_GATEWAY` and recreate the runner (sandboxes go back to `code-sandbox` with the
previous posture); the firewall owner reverts the block with the same one command; the gateway can stay up or be
stopped. No network or volume is removed. The firewall change must be reversible by a single revert and must never be
the only copy of the rules (the file lives next to the other firewall rules of the host).

## 9. Tests

Pure tables (address classifier, host normaliser including every IP spelling, allowlist matcher, token claims and key
separation, DNS packets, thresholds); an asyncio loopback integration with an injected resolver and a fake upstream
(a private answer is never dialled, a name with one private address is refused, the vetted address is the one
dialled, caps and alerts, auth); image and compose invariants; the `network_ok` matrix and the self-test in PR 2.
