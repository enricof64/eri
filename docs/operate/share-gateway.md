[Index](README.md)

# ERI Share gateway: publishing links for people outside

The gateway (`eri-share`) serves **published bundles** (a snapshot of some files, with a password and an expiry) on a public hostname. It is
a separate, tiny service: it has no credential of any other ERI service, no route to them, and sees only a read-only copy of the bundles.
Design, threat model and the API contract: [`../dev/eri-files-share-links.md`](../dev/eri-files-share-links.md). The profile every public ERI service must meet, and what a fully owned gateway is worth to an attacker: [`../dev/public-exposure.md`](../dev/public-exposure.md). This page is the
setup. Hosts below are invented (`share.example`, `files.example`).

Nothing here is on by default. `ERI_FILES_PUBLIC_LINKS` is off, so the Files server's `/v1/share-links` routes answer 404 until you turn
it on, and without this gateway a created link opens nowhere.

One public host serves every producer of published bundles: the producer is the first path segment (`/files/<id>`, later `/finance/<id>`),
and the gateway applies a policy per producer (for example a financial report: a shorter life, no ZIP, no inline images). The reasons for
one host rather than one per producer are in the design page, section 6.1.

## 1. What runs where

| Piece | Where | Reachable from |
|---|---|---|
| ERI Files server (`eri-files`) | private network only | your devices (VPN) |
| Bundle area `<volume>/.eri/shares` | on the Files volume | written by the Files server, mounted **read-only** in the gateway |
| Staging area `<volume>/.eri/shares-work` | same volume | the Files server only. **Never mount it in the gateway** |
| `eri-share` | its own container and network | the public edge, on one host port |
| Gateway state `/state` | a small volume of its own | the gateway (read-write), the Files server (read-only, for the report) |

## 2. Files server settings

| Variable | Default | Meaning |
|---|---|---|
| `ERI_FILES_PUBLIC_LINKS` | off | `1` turns the owner routes on |
| `ERI_FILES_SHARE_VOLUME` | the first volume | the volume that holds `.eri/shares` (reflinks need the same filesystem as the files) |
| `ERI_FILES_SHARE_EVENTS_DIR` | unset | the gateway's `/state/events`, mounted read-only here: the source of the owner's access report |
| `ERI_FILES_SHARE_PUBLIC_URL` | unset | the gateway's public address (`https://share.example`): the Files server then returns the full `url` of every link, so clients need no setting of their own |
| `ERI_FILES_SHARE_SCAN` | on | the virus scan of every file of a public link is **required**: see section 2.1. `0` turns it off |
| `ERI_FILES_SHARE_SCAN_URL`, `ERI_FILES_SHARE_SCAN_TOKEN` | unset | the attachment gate (the `clamav` stack's `attachment-gate`); needed while the scan is on |
| `ERI_FILES_SHARE_SCAN_OVER_LIMIT` | `allow_unscanned` | what to do with a file the scanner cannot take (above its limit): `allow_unscanned` creates the link and marks that file "not scanned"; `block` refuses the link (422 `unscanned`). A scanner that is down is not this case: it stays fail closed. Section 2.1 |
| `ERI_FILES_SHARE_SCAN_MAX_MB` | 2000 | the gate's own limit (its `ATTACH_MAXSCAN_BYTES`): a bigger file is not even sent. Keep it equal to the gate's |
| `ERI_FILES_SHARE_MAX_LIFE_DAYS` | 90 | total life of a link, creation plus extensions: 1 to 90. It can only be lowered. A link lasts 7 days unless the creator asks for another number |
| `ERI_FILES_SHARE_MAX_MB` | 0 (no limit) | largest snapshot of one link, in MB |
| `ERI_FILES_SHARE_MAX_ACTIVE` | 0 (no limit) | active links per person |
| `ERI_FILES_SHARE_QUOTA_MB` | 0 (no limit) | bytes of active snapshots per person, in MB |
| `ERI_FILES_SHARE_RATE_PER_HOUR` | 120 (0 = no limit) | links one person may create per hour, revoked ones counted. Generous: it stops a loop, not a person. Answer 429 `rate_limited` |
| `ERI_FILES_SHARE_PERSON_LIMITS` | unset | the limits above for one person (`max_mb`, `max_active`, `quota_mb`, `rate_per_hour`), as JSON over the instance values (section 2.1) |
| `ERI_FILES_SHARE_SHOW_SHARER_NAME` | 1 (on) | the link page says "<first name> shared files with you" (EN/IT/FR) instead of the neutral title. Off: always neutral. A link can also ask for no name (`"show_name": false` when creating) |
| `ERI_FILES_SHARE_SHARER_NAMES` | unset | `{"alice":"Alice"}`: the name shown for a sign-in name. The Files identity has no display name of its own; without an entry the sign-in name is used when it is a plain first name (letters only), capitalised, otherwise the title stays neutral |
| `ERI_FILES_SHARE_NOTIFY_URL`, `ERI_FILES_SHARE_NOTIFY_TOKEN` | unset | where the creator is told that somebody else extended a link (a small JSON, never the link): an extension by somebody else, and a report that put a link on hold. With a token the body is also signed (`X-Hub-Signature-256: sha256=<HMAC-SHA256 of the raw body, keyed by the token>`) and sent as a bearer. The assistant's receiver is `POST <assistant>/v1/internal/share-events` (see below) |

### 2.1 Limits are policy, off by default; the scan is on

**No size or count limit applies unless you set one.** `ERI_FILES_SHARE_MAX_MB`, `ERI_FILES_SHARE_MAX_ACTIVE` and
`ERI_FILES_SHARE_QUOTA_MB` are `0` (no limit) by default, and a value of `0` always means "no limit". To give one person other values than
the instance, list them (the keys are the sign-in names):

```
ERI_FILES_SHARE_PERSON_LIMITS={"alice":{"max_mb":500,"max_active":5,"quota_mb":2048,"rate_per_hour":30},"bob":{"max_active":0}}
```

A field a person does not have falls back to the instance value; `0` for a person means no limit for that person, whatever the instance
says. An unknown key or a wrong type stops the service at start.

**What stays fixed, because it is not policy:** the free-space reserve (a new link is refused while it would leave less than 10% of the
volume free: 507 `no_space`), 2000 files and 16 levels per link, the longest life of 90 days, and the gateway's own protection: ZIP
archives are built in "stored" mode from the files of the manifest and the gateway never extracts anything, so a ZIP bomb cannot be
inflated by it; time-outs on headers, body and stalled downloads; the bounds on connections, downloads, archives and password checks
(table below). Files are scanned in a stream, up to the gate's limit (2 GiB by default, section 9): a bigger file is published marked
"not scanned" unless you ask for `block`.

**The scan.** `ERI_FILES_SHARE_SCAN` is on unless you switch it off. A public link is created only when every file went through the gate
(`ERI_FILES_SHARE_SCAN_URL`) and came back clean. A link whose files cannot be scanned **fails closed** and nothing is published:

| Case | Answer |
|---|---|
| no scanner is configured | 503 `scan_unavailable`: the message names `ERI_FILES_SHARE_SCAN_URL` |
| the scanner does not answer, or answers without a verdict | 503 `scan_unavailable`, "try again later" |
| the scanner is up but its antivirus is not (`av_unavailable`) | 503 `scan_unavailable` |
| a file is above what the scanner can take (the gate's limit, or clamd's own limits) | **the link is created** and that file is marked "not scanned" (`ERI_FILES_SHARE_SCAN_OVER_LIMIT=allow_unscanned`, the default). With `block`: 422 `unscanned`, with the file name |
| the scanner refuses a file (malware, or a name it rejects) | 422 `blocked`, with the file name, always |

**"Not scanned" is shown per file.** The public page marks every file that did not go through the scan and says so at the top; the
owner's list (web and the Android app) shows the label on the link, with an explanation. The mark is the recipient's warning: tell
them when you publish a file that could not be scanned.

With `ERI_FILES_SHARE_SCAN=0` the link is made without any scan (the gate, if configured, is still tried) and every file is marked "not
scanned". It is the only way to publish while the scanner is down. A long scan outlasts the timeouts of the clients that call `POST /v1/share-links` (the assistant, the web app, the app): the link is still created, so a client that retried may make a second one; revoke the duplicate. Do that only on a server where the files are yours and trusted.

The Files server sends each file from disk (never into memory) and, after the body went out, waits for the verdict up to 120 s plus the file's size at 1 MiB/s
(a 2000 MiB file: about 35 minutes), while it holds the writer lock of the shares, so other changes to links wait behind a long scan. Set
`ERI_FILES_SHARE_SCAN_MAX_MB` to the gate's maxscan (`ATTACH_MAXSCAN_BYTES`) so that a file above it is not even sent. Sending and connecting keep a 120 s limit per operation, so a gate that hangs is dropped quickly. The gate and
clamd settings for big files, and what they cost, are in section 9.

**Upgrade order:** update the `eri-share` gateway before the Files server. A manifest that marks a file "not scanned" has a field the
previous gateway does not know, and it refuses such a bundle (the page answers like an unknown link).

Make the areas group-readable for the gateway. Give **both** `<volume>/.eri/shares` and `<volume>/.eri/shares-work` the gateway's group and
the setgid bit (`chgrp 10003 shares shares-work && chmod 2750 shares shares-work`, owner = the Files uid). Both, because the Files server
builds a bundle in `shares-work/stage-<id>` and then **renames** it into `shares/<id>`: setgid makes a new entry inherit the group when it
is *created*, not when it is renamed, so a staging area without the group delivers bundles the gateway cannot read, and a link that cannot
be read looks exactly like a link that does not exist. Check with a throwaway link: `stat -c %g shares/<id>` must print `10003`.

The gateway's `/state` is created `0750` for uid 10002, group 10003 (`events/` and `counters/` too). The Files server reads
`ERI_FILES_SHARE_EVENTS_DIR` from `/state` mounted read-only, so give the **Files container** the same group
(`group_add: ["10003"]`); without it the owner's access report is empty and says `available: false`. Add no other group to the Files
container, and none to the gateway.

### Gateway settings (all optional)

| Variable | Default | Meaning |
|---|---|---|
| `ERI_SHARE_HEADER_TIMEOUT_SECS` | 10 | time a client has to send its request head; also the idle time of a kept-alive connection |
| `ERI_SHARE_BODY_TIMEOUT_SECS` | 10 | time to receive the (at most 4 KiB) body of the password form |
| `ERI_SHARE_WRITE_STALL_SECS` | 30 | a download that makes no progress for this long (the client stopped reading) is cut and its slot freed |
| `ERI_SHARE_LOCKOUT_ATTEMPTS`, `ERI_SHARE_LOCKOUT_SECS` | 10, 3600 | wrong passwords from one client address on one link before that client is blocked for that link, and for how long (0 attempts = off). The block answers 429 with `Retry-After` and a neutral "try again later" page, is the same for a link that does not exist, and is also written under `<state>/locks/` so it survives a restart. It comes on top of the growing delay after the third wrong password |
| `ERI_SHARE_MAX_CONNS` | 512 | open connections, in all |
| `ERI_SHARE_MAX_STREAMS`, `ERI_SHARE_MAX_ZIPS`, `ERI_SHARE_VERIFY_SLOTS` | 32, 4, 2 | concurrent downloads, archives and password checks |

## 3. Compose

```yaml
services:
  eri-share:
    image: ghcr.io/example/eri/eri-share:sha-0000000        # pin by digest in production
    pull_policy: always
    user: "10002:10003"                                        # its own uid; group = the area's group
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]                   # and never `seccomp:unconfined`: the default profile stays on
    privileged: false
    pids_limit: 128
    mem_limit: 256m
    memswap_limit: 256m                                        # equal: no swap
    cpus: "1.0"
    ulimits: { nofile: { soft: 2048, hard: 2048 }, core: 0 }
    restart: unless-stopped
    stop_grace_period: 10s
    tmpfs: ["/tmp:size=16m,noexec,nosuid,nodev"]
    logging: { driver: json-file, options: { max-size: "10m", max-file: "5" } }
    environment:
      ERI_SHARE_LISTEN: "0.0.0.0:8800"
      ERI_SHARE_BUNDLES: /bundles
      ERI_SHARE_STATE: /state
      ERI_SHARE_TRUSTED_PROXY: "192.0.2.10"                    # the edge as the gateway sees it
      ERI_SHARE_CLIENT_IP_HEADER: "X-Real-Client-Ip"
      ERI_SHARE_CONTACT: "abuse@share.example"
      # ERI_SHARE_SELF_CHECK: enforce                          # the default: see section 5
    # No other variable: the gateway needs no credential, and the self-check refuses one that looks like another service's.
    volumes:
      - /srv/eri-files/.eri/shares:/bundles:ro                 # ONLY this directory, read-only
      - eri-share-state:/state                                 # a volume of fixed size
    ports: ["192.0.2.10:8800:8800"]                            # the edge's address only, never 0.0.0.0
    networks: [eri-share-net]
    # no `volumes_from`, no Docker socket, no `network_mode: host`, no `extra_hosts`, no `depends_on` a private service
networks:
  eri-share-net:
    driver: bridge
    enable_ipv6: false                                         # or give it a subnet and cover it in the firewall rules below
    ipam: { config: [{ subnet: 172.29.40.0/29 }] }
volumes:
  eri-share-state: {}
```

The gateway checks its own sandbox before it listens (`ERI_SHARE_SELF_CHECK`, default `enforce`) and **refuses to start** when it runs
as root, when it can write into `/bundles`, when a container-runtime socket is visible, or when the environment holds a variable that
looks like a credential of another service (only the *names* are printed, never the values). It only **warns** about a writable
root file system, capabilities that are still present, a missing `no-new-privileges`, a disabled seccomp filter and other unexpected
variables. `warn` reports everything and starts anyway; `off` skips the check. Leave it on `enforce`.

## 4. The public edge (Caddy)

A separate site block on the **public** instance, in the style of the other public routes: the CrowdSec check first, an upstream by host
address (the public instance shares no Docker network with the private stack), and **no** route to the Files server.

```caddyfile
share.example {
	import crowdsec
	# overwrite, never append: the gateway reads exactly one address from this header
	reverse_proxy 192.0.2.10:8800 {
		header_up X-Real-Client-Ip {remote_host}
		header_up -X-Forwarded-For
		header_up -X-Forwarded-Host
		transport http {
			read_timeout 10m          # a large download
			response_header_timeout 15s
		}
	}
	request_body {
		max_size 8KB
	}
	log {
		output file /var/log/caddy/public-share.log { roll_size 20mb roll_keep 5 }
	}
}
```

* Do **not** import a shared security-header snippet that sets `Referrer-Policy`, `X-Frame-Options` or a CSP: the gateway sends its own
  (`no-referrer`, `DENY`, a CSP without scripts), and a snippet that overwrites them weakens the page. Check with
  `curl -sI https://share.example/` that you see `referrer-policy: no-referrer` and `content-security-policy: default-src 'none'; ...`.
* There is no rate-limit module in the edge image, on purpose: the gateway enforces its own limits, and CrowdSec bans by behaviour.
* The private Files hostname stays on the private instance only.

## 5. Isolation of the container (mandatory)

A published port needs a normal bridge network, so "no way out" is a **host firewall rule**, not a property of Docker. There are two
paths to close, and the second is the one that is forgotten: traffic to **other containers and the LAN** goes through the *forwarding*
chain (`DOCKER-USER`), but traffic to **the host's own addresses** (its LAN address, the bridge gateway, a service on the host network)
goes through the *input* chain. Drop everything that leaves the gateway's subnet in both, except the replies to the edge:

```sh
# adapt the subnet and the edge address
iptables  -I DOCKER-USER -s 172.29.40.0/29 -d 192.0.2.10 -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
iptables  -I DOCKER-USER 2 -s 172.29.40.0/29 -j DROP
iptables  -I INPUT -s 172.29.40.0/29 -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
iptables  -I INPUT 2 -s 172.29.40.0/29 -j DROP            # the host's own addresses, from inside the subnet
ip6tables -I DOCKER-USER -s fd00:40::/64 -j DROP           # if the network has IPv6 at all (the example network has not)
ip6tables -I INPUT -s fd00:40::/64 -j DROP
```

Verify it from inside the network with the operator script. It starts one throwaway container on the gateway's network (no mounts, read-only,
no capability), tries a TCP connection to each target you name and prints PASS or FAIL per target; the first run after any change to the
firewall, the network or the compose file should be this one:

```sh
scripts/public-exposure-check.sh --network eri-share-net \
  --target 192.0.2.50:22 --target 192.0.2.50:8080 \          # a LAN host, and the host's own address
  --private-container eri-files --private-container eri-brain-api \   # the services of the private bus (their addresses and exposed ports)
  --expect-open 192.0.2.10:8800                              # the positive control: what the gateway MUST reach (its edge)
```

The script also tries the network's own gateway address (the host as the container sees it) on ports 22, 80, 443 and 8080, takes
`--internet HOST:PORT` for an address that must be unreachable, and exits 0 only when every target is closed **and** the control is
open; with every target closed but no control connecting it says INCONCLUSIVE, because a container with no connectivity at all would pass
the same way. `scripts/public-exposure-check.sh --self-test` proves on your host that it reports PASS and FAIL where it should.

A container shares the host kernel: if you need the gateway to stay
out of reach even after a kernel-level escape, run it on a separate machine; nothing in the design changes, it only needs a read-only
copy of the bundles.

## 6. Cutover from the previous transfer service

The hostname you want (`share.example`) is probably in use by the service this replaces, so the new gateway does not take it first:

1. **Bring the gateway up on a temporary hostname** (`share-new.example`): a second site block like the one in section 4, the same
   upstream. Run the first test below from a phone outside your network.
2. **Do not move live links.** Let the last live share of the old service expire (its own list shows the date), or create it again here
   and send the new link and password. Create nothing new on the old service from now on.
3. **Switch the assistant**: its existing share-link provider (the operate page about external link providers) must create links with
   `POST /v1/share-links` instead of the old service (`SHARE_PROVIDER=eri`, see [`share-links.md`](share-links.md)), and a link it makes must open on the temporary hostname. Until this is done the
   old service stays.
4. **Move the name** only when 2 and 3 are done: remove the old service's block from the public edge and from the private reverse proxy, and
   put the site block of section 4 on `share.example`. Links made with the temporary name stop working then: do it when none is live.
5. Stop the old service (`restart: no`), close its published port, keep it and its data untouched for 14 days (so it can be started again), then delete it.

Nothing in this repository names the real hosts: the names above are the invented ones, and the steps are the same with yours.

## 7. First test

1. Set `ERI_FILES_PUBLIC_LINKS=1` and restart the Files server.
2. Create a link: `POST /v1/share-links` with a space and an item (the app does this from "Share with link"). Keep the returned password.
3. Open `https://share.example/files/<id>` from a phone outside your network: the password form appears; the files after the password.
4. Wrong password five times: the form answers more slowly each time. A second device is not slowed.
5. `DELETE /v1/share-links/<id>`: reload the page, it is the plain password form again.
6. The owner's report (`GET /v1/share-links/<id>/report`) lists the visit.

## 8. Runbook

* **Stop everything now, softly:** create an empty file `.disabled` in the bundle area on the host (`touch <volume>/.eri/shares/.disabled`).
  The gateway then answers every link like an unknown one, sessions included, and keeps no bundle out of the area; remove the file to
  resume. It is for a suspected leak. A gateway that is itself compromised ignores it: for that, stop the container or remove the edge
  block.

* **Suspected compromise of the gateway:** stop the container, delete `/state`, revoke the live links and re-issue them with new passwords.
  Nothing else needs rotating: the gateway held no secret.
* **Disk:** snapshots are reflinks on a copy-on-write filesystem (almost free) or full copies elsewhere. The Files server refuses a new
  link under 10% free space, the free-space reserve applies even with no limit set, and the limits you set bound each person.
* **Backups:** snapshots are not backed up (short-lived, reproducible). The index (`share_link`, `share_audit`) is part of the Files index.
* **Logs:** JSON lines on stdout, with a short hash of the link, never the link or the password. Keep the container log rotation on.

## 9. Big files: the virus scan of a public link

Creating a public link sends every file of the snapshot to the attachment gate (`ERI_FILES_SHARE_SCAN_URL`), which hands it to ClamAV.
Nothing in this path loads a whole file in memory: the gate writes the body to its spool on the `attachment-state` volume as it arrives,
then streams it from disk to clamd in 64 KiB frames (the `INSTREAM` protocol). What limits a big file is **disk, time and clamd's own
limits**, not RAM. **ClamAV cannot scan a file above 2 GB at all** (its own documentation), so the limits below stop at 2000 MiB.

### What is decided where

| Setting | Where | Default | Meaning |
|---|---|---|---|
| `ATTACH_MAXSCAN_BYTES` (older name `ATTACH_SHARE_MAX_BYTES`) | gate (env) | 2000 MiB | the gate's "maxscan": the largest file it accepts on the `share` channel. A bigger one gets `413` at once, before any byte is read. **If you set the older name to a smaller value (it was 100 MiB), it still wins**: remove it to get the new default |
| `StreamMaxLength` | `attachment-clamav/clamd.conf` | 2000M | most bytes clamd takes over one `INSTREAM`. Must be **>=** the gate's maxscan, or clamd cuts the stream (the gate then answers `rejected` / `av_size_limit`). The image's own default is 100M |
| `MaxFileSize` | same | 2000M | the largest file (or member of an archive) the engine scans. Must be >= the gate's maxscan. Default 100M |
| `MaxScanSize` | same | 4000M | total bytes the engine scans for ONE file, counting what it unpacks from archives. Default 400M |
| `MaxScanTime` | same | 900000 | milliseconds one scan may take (default 120000: too short for a large archive) |
| `AlertExceedsMax yes` | same | set | **without it clamd answers `OK` for a file over `MaxFileSize`, without scanning it.** With it clamd says `Heuristics.Limits.Exceeded`, and the gate turns that into "not scanned" (`av_size_limit`), never into "clean". It applies to every channel: a mail attachment that exceeds `MaxRecursion` (17) or `MaxFiles` (15000) is now refused, not passed; a share of it is published as "not scanned" |
| `TemporaryDirectory` | same | `/var/tmp` | where clamd keeps the body of the scan in progress and what it unpacks: the volume `attachment-clamav-tmp` |
| `ATTACH_AV_TIMEOUT_S` | gate | 60 | one socket operation with clamd |
| `ATTACH_AV_TOTAL_TIMEOUT_S` | gate | 300 | base of the whole scan, plus `size / ATTACH_AV_MIN_MB_S` (default 2 MiB/s: a 2000 MiB file is allowed 300 s + 17 min). The wait for the verdict gets the same allowance: clamd scans **after** the last byte has arrived, so the socket stays silent for as long as the scan takes |
| `ATTACH_UPLOAD_TIMEOUT_S` | gate | 300 | base time to receive the body, plus the size at 4 MiB/s |

**The clamd limits are in a file, not in variables.** The ClamAV image applies `CLAMD_CONF_<Option>` variables only in its root
entrypoint; the `attachment-clamav` container runs as uid 100 with no capability (and `/etc/clamav` is not writable for it), so those
variables would be silently ignored and clamd would stay at 100M. The compose mounts `attachment-clamav/clamd.conf` read-only instead.
If you deploy the compose file without the repository, copy that file next to it. Check what clamd really uses with
`docker exec <clamav> clamconf -n | grep -E 'StreamMaxLength|MaxFileSize|MaxScanSize|AlertExceedsMax'`. Other options (`MaxRecursion`,
`MaxFiles`) stay at clamd's defaults: raise them only for archives you trust to be that deep, since each step costs time and disk.

### What it costs

* **Disk, per file in flight:** the gate keeps the spool (the file's size), and clamd writes its own copy of the stream to
  `/var/tmp` plus what it unpacks, up to `MaxScanSize`. With the defaults, one 2000 MiB file needs about 2 GiB in `attachment-state` and
  up to 6 GiB in `attachment-clamav-tmp`. The gate takes at most `ATTACH_MAX_INFLIGHT` uploads (three times `ATTACH_MAX_PARALLEL`, 6 by
  default) and `ATTACH_MAX_PARALLEL` (2) scans at once: size the volumes for that, or lower `ATTACH_MAX_PARALLEL`. The gate also keeps
  every scanned original in quarantine for `ATTACH_RETENTION_DAYS` (14): for big shares, lower it or give the volume room.
  **Both volumes are named volumes, so on a host such as Unraid they sit inside the Docker image file (`docker.img`), which is usually
  small:** check `df /var/lib/docker` first, or replace the two volumes with bind mounts on a large disk (`/mnt/cache/...`).
  clamd removes its temporary files when a scan ends; after a crash, empty the volume.
* **Memory:** the gate stays near 60 MiB per upload (measured with 100 MiB bodies; the file is not in memory). clamd needs its signature
  database (about 1.2 to 1.5 GiB resident) plus working buffers that grow with `MaxScanSize` when archives are unpacked. The compose
  gives clamd `mem_limit: 3g`: raise it (for example 4g to 6g) before you raise `MaxScanSize` or run several scans at once. A clamd killed
  by the memory limit looks like "the scanner does not answer" (a link is refused with 503, an attachment is blocked).
* **Time:** ClamAV scans plain files at tens of MB/s and archives much slower. A 2000 MiB archive can take many minutes: this is what
  `MaxScanTime` and the allowance above are for.

## 10. A reported link is held

`POST /<producer>/<id>/report` on the gateway (no password: whoever holds the address of a link can report it, and the person who receives
an abuse complaint rarely has the password) puts the link **on hold** at once:

* the gateway records the report in its own state (`holds/`) and logs a `report` event; the answer is the same neutral page whether or not
  the link exists, and at most 10 reports an hour are taken from one client address;
* until the owner acts, the link page, the unlock form, every file and the ZIP answer **403** with a neutral notice ("this link is on
  hold", no reason, no word on who reported). A session opened before the report stops working; nothing is deleted;
* within a minute the Files server notes the report in the link's audit trail (`reported`, actor `gateway`) and tells the owner through
  `ERI_FILES_SHARE_NOTIFY_URL` (`{"kind":"share_reported","to","title","reported_at","held"}`; never the link or the id);
* **Receiver.** The assistant (`brain-assist`) takes these events at `POST /v1/internal/share-events` and turns each into one low-priority
  push to the link's owner (the title and one sentence; no link, no id, no password). Set `ERI_FILES_SHARE_NOTIFY_URL` to that URL
  (`http://<assistant>:8790/v1/internal/share-events`) and `ERI_FILES_SHARE_NOTIFY_TOKEN` to a long random value, and give the assistant the
  same value as `PUSH_ROUTE_SECRET_SHARE_EVENTS` (or `share-events` in `PUSH_ROUTE_SECRETS_FILE`). Without that secret the route answers 403.
  Test it: make a link, report it from a second browser, and the owner's phone gets the push within a minute.
* **Held links count.** `/metrics` of the Files server has `eri_files_share_links_held`: the active links whose last audit row is a
  `reported` (not followed by a `released`). A monitor can alert on a value above zero that stays so for a day.
* the list and detail API show `held` and `reported_at`. The owner (or a manager of the space, or the administrator) answers either
  `DELETE /v1/share-links/{id}` (revoke) or `POST /v1/share-links/{id}/release` (audit `released`): release writes a `released` stamp in the
  bundle, and the link is held only while its last report is newer than that stamp, so a later report holds it again.

A hold is deliberately cheap to ask for and to undo: it costs the owner one tap, and it keeps something harmful from being served while
nobody has looked.

## 11. What the person sees

* **Language.** `Accept-Language` decides, by `q` value (`q=0` excludes a language): Italian, English or French, any other language is
  English. The legal page follows the same rule.
* **Name of the sharer.** The manifest may carry `sharer_label` (plain text, at most 60 characters, no control or bidi characters). The
  gateway escapes it. It shows on the password page and the list of a link that exists; this tells somebody who already holds the
  (unguessable) address that the link is live, which the neutral page did not. Set `ERI_FILES_SHARE_SHOW_SHARER_NAME=0` to keep every page
  neutral. A gateway older than this field refuses such a manifest: update the gateway before the Files server.
* **Wrong passwords** are answered with a redirect back to the form (`/<producer>/<id>?e=wrong`), never with a page that is the answer of a
  POST: the Back button of a phone cannot show such a page again without sending the password a second time, and says it cannot.
* **Legal page** carries a "Back" link to the link it was opened from (or to the start page). The "Report" button in a link page's footer is a
  small form that POSTS the link's reference (`ref=<producer>/<id>`) to `/legal`; the gateway no longer reads `?ref=`. So the reference of a
  link, which is its capability id, never appears in a URL: no access log, no referrer and no log filter needs to know about it. (A log
  filter that redacts `/<producer>/<id>` paths stays as it was.)
* **Throttle tables are bounded by eviction.** When a table of failed attempts reaches its cap, the quiet entries go first and then the
  oldest tenth; the table is never emptied, so a flood of random ids cannot reset the lockout of a link under attack. A client or a
  link that is blocked right now is the last to be evicted.
