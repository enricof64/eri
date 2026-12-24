[Index](README.md)

# Public exposure: the threat model and the publication profile

Rule for every ERI service that is reachable from the open Internet (today `eri-share`; later perhaps a report publisher or a DAV
front): **assume the public entry point is fully owned by an attacker, and design so that this gives them nothing but what was
published on purpose.** This page is the contract. Each public service must meet the *publication profile* (section 3), and the
operator can check the network part with `scripts/public-exposure-check.sh` (section 7). The first service built to it is the
ERI Share gateway ([eri-files-share-links.md](eri-files-share-links.md), setup in [../operate/share-gateway.md](../operate/share-gateway.md)).
Hosts below are invented (`share.example`, `192.0.2.x`).

The host side (reverse proxy, firewall, Docker networks, tunnel) is the operator's; this page says what ERI needs from it, and what
ERI itself does so that the host side is the *second* line, not the only one.

## 1. Threat model

**Attacker.** Anyone on the Internet, who can send any bytes to the public port, and who then **gets code execution inside the public
service** (a bug in the service, in a dependency, in the image). We do not argue about how likely that is: we bound what it is worth.

**Assets, from most to least precious.**

1. Everything that is not published: the private spaces, the index, the database, the Brain, mail, finance.
2. The credentials of every other ERI service (tokens, keys, signing secrets).
3. The host: the Docker socket, other containers, the LAN, the Tailnet.
4. The published bundles (public by definition, but each one is only for the people who got the link and the password).
5. The reputation of the public hostname (the attacker serves something else under it).

**What we do not defend against** (said plainly): a kernel-level escape from the container (the answer is a separate machine, and the
design already allows it: the gateway needs only a read-only copy); a recipient who forwards a link and its password; a
compromised owner account; the edge (TLS, CDN, tunnel) being owned by someone else.

**The design in one sentence.** The public service sits alone in its own container and network, with no credential and no route to
anything else, and reads a **read-only snapshot copy** of only what was published; the private side never exposes a live view of
anything to it.

## 2. Blast radius: what a fully owned public service gives the attacker

This is the table the whole profile exists to keep short. Status: **done** (in the code today), **host** (the operator's layer, see
section 5), or the step of the hardening series that closes it.

| What the attacker gets | Why it is accepted | Status of the limit |
|---|---|---|
| The **bundles currently published**: files, names, sizes | public by definition; a snapshot, so no more than the owner chose | done |
| Their **password hashes** (argon2id, per-share salt), so offline guessing | passwords are generated (about 90 bits) or at least 12 characters; short life of links | done |
| The gateway's **state directory**: access history (time, kind, a truncated client prefix) and download counters | nothing secret by design; no full address, no password, no link | done |
| Control of what the **public hostname serves** (phishing, malware to recipients, defacement) | cannot be prevented from inside; mitigated by short lives, the kill switch, and the recipient seeing a known page | kill switch: done (section 6) |
| The ability to **falsify the owner's access report** and counters | the report is advisory; the private side parses it as hostile input | done (bounded, strict parser) |
| The gateway's **in-memory session key** and the live sessions | a session opens one bundle for two hours | done |
| **Outgoing traffic from the container**, if the firewall is missing | this is the one thing ERI cannot enforce alone | host; `scripts/public-exposure-check.sh` (step 4) |

**What the attacker does not get**, and which control makes it true:

| Not reachable | Because |
|---|---|
| Any other file of the Files volume, any other space | the gateway mounts only the bundle area, read-only; bundles are copies, never links (section 4) |
| The Files server, its index, the Brain, the database, mail, finance, the other ERI services | own Docker network shared only with the reverse proxy; no route to `eri-bus` or any other network; a host firewall drops what leaves the subnet |
| Any credential of another service | the public container has none in its environment or mounts (self-check, step 3) |
| The Docker socket, the host, the LAN, the Tailnet | no socket mount; non-root; no capabilities; egress denied by the host firewall |
| A way to change what is published | the bundle area is mounted read-only; the gateway refuses to start if it can write there |
| Persistence across a restart | read-only root filesystem; state is one small volume that the operator can delete (the gateway holds nothing that needs rotating) |

**The back-channel, stated honestly.** The gateway's state directory is the one place where bytes written by an untrusted process
are read by the private side (the Files server reads `/state/events` read-only to build the owner's report). So that reader is
hostile-input code: bounded size, regular files only, strict line format, escaped on output. Any future producer that reads
anything the public service writes must do the same.

**Answer, in one line.** If the gateway is fully owned, the attacker gets **only the bundles currently published and their password
hashes** (plus the gateway's own harmless state, the right to deface its own public hostname, and the in-memory sessions of the
moment). Nothing else of the server.

## 3. The publication profile

Every public ERI service must meet all of it, or say in its own doc which line it does not meet and why. "Check" is how it is
verified. Status: **done**, **host**, or the hardening step (the series: code audit, self-check and examples, operator script; all three are in).

### 3.1 Isolation

| # | Requirement | Check | Status (eri-share) |
|---|---|---|---|
| P1 | Its **own container** and its **own Docker network**, shared with nothing but the reverse proxy that fronts it | compose review; `scripts/public-exposure-check.sh` | done (example), host |
| P2 | **No route to `eri-bus`, `eri-ai` or any other ERI network**, and no published port of another service reachable from its subnet. The host firewall must cover **both** the FORWARD path (traffic to other containers and the LAN) **and** the INPUT path (traffic to the host's own addresses: the LAN address, the bridge gateway, services on the host network) | script probes host:port pairs | host; script done |
| P3 | **Egress deny-all**, except what the service strictly needs (for the gateway: replies to the proxy, nothing else; no DNS, no Internet) | `scripts/public-exposure-check.sh` | host; script done |
| P4 | **One host port**, bound to the **edge address only**, never `0.0.0.0` | compose review | done (example) |
| P5 | **No Docker socket**, no `/proc` or `/sys` writes, no privileged mode, no host network, no `host` PID/IPC | self-check refuses a visible socket | done |
| P6 | IPv6 either off on its network or covered by the same rules | script probes an IPv6 target | host; script done |

### 3.2 No credentials, no live data

| # | Requirement | Check | Status |
|---|---|---|---|
| D1 | **No credential of any other service** in the environment, mounts, image layers or build args | self-check lists foreign variable **names** (never values) and refuses | done |
| D2 | Its data is a **read-only snapshot copy of only what was published**: reflinks or full copies, **never a hard link, a symlink or a live path** into a space. Each blob is hashed on publish against the source and verified again before it is visible | producer tests | done |
| D3 | Every published unit has an **expiry** (short, with a hard maximum per producer) and can be **revoked**; both take effect on the next request without any signal, because the service re-reads the unit each time | tests | done |
| D4 | The data area is mounted **read-only**; the service **refuses to start** if it can write there | self-check, tests | done |
| D5 | A **kill switch** disables every public unit at once, without deleting anything | test | done |
| D6 | The service **never opens an outbound connection** and links none of the private crates (no client for the Files index, no HTTP client) | `cargo tree`, review | done |

### 3.3 Hardened runtime

| # | Requirement | Check | Status |
|---|---|---|---|
| R1 | **Non-root**, with its own uid (not the producer's uid) | self-check refuses uid 0 | done (image sets the uid; the self-check refuses uid 0) |
| R2 | `read_only: true` root filesystem; the only writable places are a `tmpfs` (`noexec,nosuid,nodev`) and its own small state volume | compose review; self-check warns | done |
| R3 | `cap_drop: [ALL]`, `no-new-privileges`, the **default seccomp profile** (never `unconfined`) | self-check reads `CapEff`, `NoNewPrivs`, `Seccomp` | done |
| R4 | **Limits**: `pids_limit`, `mem_limit` (with `memswap_limit` equal), `cpus`, open-files `ulimit`, log rotation | compose review | done |
| R5 | Minimal image: static binary, no shell, no package manager, no compiler (`FROM scratch`) | Dockerfile review | done |
| R6 | A health endpoint that **returns no data** (`ok`), and a health check that needs no shell | test | done |

### 3.4 What the service does with a request

| # | Requirement | Status |
|---|---|---|
| W1 | **Unguessable ids** (128 random bits, one canonical spelling); **one uniform answer** for unknown, expired, revoked and wrong password (same page, same status, same work) | done |
| W2 | **Constant-time** comparison of every secret (the session MAC; passwords go through argon2 with a dummy verification for an unknown id) | done |
| W3 | **Rate limits** per link and per client address, **password back-off** (0, 0, 1, 2, 4... seconds, capped), all applied **before** the expensive step; per-client limits keyed on the address **prefix an attacker cannot rotate** (a whole `/64` for IPv6) | done (a whole `/64` is one client; limit keys are built only from valid ids) |
| W4 | **Connection and request bounds**: header read timeout, body cap (4 KiB), write-stall timeout, a cap on connections, on concurrent downloads and on concurrent archives | done (`ERI_SHARE_HEADER_TIMEOUT_SECS`, `_WRITE_STALL_SECS`, `_BODY_TIMEOUT_SECS`, `_MAX_CONNS`) |
| W5 | Files are served as **attachments** with a fixed `application/octet-stream`; only a short list of image kinds is ever shown inline, decided from magic bytes by the producer, with a sandbox CSP; `nosniff`, `no-store`, `no-referrer`, `frame-ancestors 'none'`; no CORS header | done |
| W6 | A **name from a bundle never decides** a path, a content type or a header: files are addressed by index; names are shown escaped and with bidirectional controls refused | done (bidirectional controls and a name that is both a file and a folder are refused by the manifest) |
| W7 | **Logs without secrets**: JSON lines with a short hash of the link id, never the id, the password, a full path or a full address | done |
| W8 | **Short sessions**: a cookie bound to one link and one password epoch, `__Host-`, `Secure`, `HttpOnly`, `SameSite=Strict`, two hours | done |
| W9 | An **access report the owner can see** (time, kind, a client prefix), so a leak shows | done |

## 4. The producer side: a bundle is a snapshot, verified

The public service is only as safe as what lands in its area. The producer (today the Files server) therefore:

* **Opens each source once**, without following a symlink, checks with `fstat` on **that** descriptor that it is a regular file of
  the expected size, and clones or copies **from that descriptor**: there is no window between a check on a path and a use of another
  file.
* **Hashes** the copy and compares it with the index hash of the source when there is one, and records the BLAKE3 of the copy in
  the manifest.
* **Checks the staged tree before it becomes visible**: exactly `manifest.json` and `f/0..n-1`, every blob a regular file with one
  link (a hard link to a live file is a live view), the sizes of the manifest. A staged tree that fails this is deleted, never
  published.
* Publishes by **atomic rename** from a staging directory that the public service cannot see, and retires by rename out of its view.
* Never writes anything into the area except complete bundles; the public service **also** refuses, on read, a symlinked bundle
  directory, a symlinked blob directory, a blob that is not a regular file, a blob with more than one link, or a size that differs from
  the manifest. 

## 5. What ERI needs from the host (not done by ERI)

ERI cannot enforce these alone; the operator does, and verifies with the script.

1. **Egress rules on both paths.** A rule only in the forwarding chain does not stop a container from reaching the host's own
   addresses (the LAN address, the bridge gateway, a service on the host network): that traffic goes through the **input** chain.
   Drop the public subnet in both chains, allowing only replies to the proxy.
2. **Nothing else on the public network**, and the public proxy on its own network too, with upstreams called by host address.
3. **The tunnel or CDN credential** must not be visible to the proxy that fronts the gateway beyond what that proxy needs (a token
   limited to one zone and to DNS edits, not an account key).
4. **A way to stop it now**: `docker stop` of the container, or removing the site block at the edge. This is the real kill switch;
   the in-service one (section 6) is for the case where you want to keep the process up.

## 6. Kill switch and incident response

* **Soft kill switch** (D5): create the sentinel file `.disabled` in the **bundle area** (the directory the gateway mounts
  read-only). While it exists the gateway answers every request with the uniform "no such link" page and serves nothing. The
  producer, or the operator on the host, creates and removes it; the gateway cannot, since it mounts the area read-only. A compromised
  gateway ignores it, so it is a convenience for a suspected leak, **not** a defence against a compromise.
* **Hard stop:** stop the container (or remove the edge block). Delete the state directory. Revoke and re-issue the live links with
  new passwords. Rotate nothing else: the gateway held no secret.
* **Owner's view:** the access report of each link shows what happened and when, up to the cap.

## 7. Verifying it

* **At start**, the service checks itself (`ERI_SHARE_SELF_CHECK`): bundle area writable, running as root, foreign credentials in the environment, a
  Docker socket visible, capabilities present, privileges not locked. It refuses to start on the first four and warns on the rest;
  both are configurable.
* **From the host**, `scripts/public-exposure-check.sh` starts a throwaway container on the public service's network, with
  no mounts, and tries a list of host:port targets you give it (a LAN host, the bridge gateway, the host's own address, the services
  of the private bus, an IPv6 target). It prints PASS or FAIL for each, a positive control for the proxy upstream, and exits
  non-zero on any FAIL; if nothing is reachable at all, including the control, it says INCONCLUSIVE rather than PASS.
  **Host firewall rules are often per container (name or address), not per network.** To test a real policy, give the throwaway the
  name that those rules already cover, the same as the service (`--name NAME`, alias `--container-name`; the script refuses if a
  container with that name exists, and removes only its own, by exact name). Without `--name` the probe has a random name and may
  fall outside the rules, which shows up as **false FAILs**.
  **Rules that are regenerated periodically** (say every minute) do not cover a just-created container yet, which gives false FAILs
  even with the right name. Pass `--settle SECS` (env `PUBEXP_SETTLE`, default 0): the probe waits that long inside the throwaway
  container before testing. Use **75-90** when the host rules are generated every minute. The self-test only checks the syntax of
  the option, so it stays fast.
* **In CI**, the image smoke test runs the gateway the way the profile says (read-only root, a read-only bundle mount, no capabilities,
  no-new-privileges, no test switch) so a change that needs more fails before it ships.

## 8. Checklist for adding a new public service

Copy this into the PR description. Every line is yes, or the doc says why not.

- [ ] It needs to be public at all (could a private link, VPN or a signed request do?).
- [ ] Its own container, own network, one port bound to the edge address.
- [ ] The host firewall rules cover forwarding **and** input for its subnet; `scripts/public-exposure-check.sh` passes with the targets of this deployment, positive control included.
- [ ] It mounts a **read-only snapshot** of only what is published; never a live path, link or database.
- [ ] No credential of another service in its environment, mounts or image; it makes no outbound connection and links no private client.
- [ ] Non-root own uid, read-only root, `cap_drop: [ALL]`, `no-new-privileges`, default seccomp, limits on pids, memory, CPU and files.
- [ ] Uniform answers, unguessable ids, per-link and per-address limits, back-off, constant-time compare, connection timeouts.
- [ ] Short expiry with a hard maximum; revoke effective at once; a kill switch.
- [ ] Logs without secrets, passwords or full paths; a data-free health endpoint.
- [ ] The owner can see an access report, and the code that reads anything the service wrote treats it as hostile.
- [ ] An entry in the blast-radius table of this page: what an attacker gets if this service is fully owned. The answer must be "only what is published".
- [ ] A self-check at start-up, and an image smoke test that runs it under the profile.
