[Index](README.md)

# The demo server: an isolated stack with invented data, for store review

A demo server lets the App Store and Google Play reviewers sign in to every ERI app with a demo account and try it,
holding **invented data only**. This page is the runbook. The checklist it implements is
[../dev/demo-server.md](../dev/demo-server.md); the threat model it follows is
[../dev/public-exposure.md](../dev/public-exposure.md) (the publication profile and the blast radius).
The review notes and the privacy statements for the stores are in the [App Review pack](../release/app-review/README.md).

**Where to host it is the owner's decision.** The recommendation: a **separate small VPS in the EU**, behind the usual
TLS reverse proxy, with nothing else on it. Never on the machine that holds real data: the design allows it (own
Compose project, own network) but a kernel-level escape from a container is the one thing no overlay can bound
(public-exposure.md section 1).

Nothing in this repository starts it by itself, and nothing here is run on a production install.

## 1. What it is

```
reviewer's phone ──HTTPS──> your TLS proxy ──> 127.0.0.1:8443 ──> demo-edge (Caddy, the ONE door)
                                                                      │  only /v1/* and /health, never /v1/internal/*
                                                                      v
        eri_demo_internal  (Docker `internal` network: NO route to the Internet or the LAN)
          brain-assist ── eri-core (api, search, dashboard) ── postgres
                 │                                  └── demo-llm   (canned answers, no key of anyone's)
                 └── eri-files (profile `files`)   radicale + caldav (profile `calendar`)
```

| Choice | How |
|---|---|
| Own Compose project and volumes | `name: eri_demo` in `docker-compose.demo.yml`; `scripts/demo-server.sh` refuses to run if `.env` says otherwise |
| No egress | `default` is an `internal` network. The model is a local stub, so nothing needs the Internet. The only container with a second network is `demo-edge`, and it holds no secret |
| One door, one published port | `demo-edge` publishes `127.0.0.1:8443` (and `8444` for the Files host); every other port of the normal stack is removed except the dashboard on `127.0.0.1:18769` for the operator (SSH tunnel) |
| No real folders, no connectors | no bind mount of host data; `eri-brain-ingest` (the connector puller) is switched off; no contacts or cloud-storage connector, no mail account, no home-automation link |
| Dangerous features off | `WEB_SEARCH_PROVIDER` and `SEARXNG_URL` empty, `MODEL_BYOK=off`, `CLOUD_MODELS` empty, `CODE_OWNERS` and `OPS_OWNERS` empty, the code overlay not loaded, no `whatsapp` profile. The mailboxes are read-only archives: nothing in the stack can send mail |
| A model with nothing to leak | `demo/llm-stub`: a fixed reply that says it is a demo, and deterministic embeddings (a document is found again by its own words). No spending cap is needed because there is no spend |
| Limits | per-person and per-address request budgets (`ASSIST_RATE_USER`, `ASSIST_RATE_EXPENSIVE`, `ASSIST_RATE_IP`), a body cap at the door (8 MB, 12 MB for files), a 20 MB notes quota, `ERI_FILES_MAX_UPLOAD_MB=10`, a memory limit per container |

### Blast radius, in the words of the publication profile

If the one public container (`demo-edge`) is fully owned, the attacker holds a reverse proxy with no credential, in a
network that has no way out, in front of an application that holds **invented data**: they can deface the demo or
fill it with junk, which the nightly reset removes. If `brain-assist` is owned (a bug in the API), they get the demo
data and the demo database; there is nothing else on the host to find, no real token, no connector, no other network.
What stays the host's job: a firewall that drops traffic **from** the Docker subnets to the host's own addresses and the
LAN (public-exposure.md P2/P3: run `scripts/public-exposure-check.sh` against it), IPv6 off or covered, automatic OS
updates, SSH by key only.

## 2. Deploy on a generic VPS

1. **The machine.** 4 vCPU, 8 GB RAM, 40 GB disk, a recent Linux with Docker Engine and Compose 2.24 or newer. Nothing
   else installed that holds data. Firewall: allow 22 (SSH, keys only) and 443; deny the rest, including from the
   Docker subnets to the host (the check script of public-exposure.md section 7 proves it).
2. **The code.** `git clone --depth 1 <the repository> eri-demo && cd eri-demo`.
3. **The configuration.**
   ```bash
   cp demo/env.demo.example .env
   scripts/demo-server.sh init          # generates the empty secrets into .env, mode 600, prints nothing secret
   ```
   `COMPOSE_PROJECT_NAME=eri_demo` must stay (the script checks it). Do not put a real key anywhere in this file.
4. **Start.** `scripts/demo-server.sh up` builds the images (the first time takes a while), waits for health, applies the database migrations of a new database and restarts the two application containers once: what `install.sh` does, because nothing else runs the versioned migrations.
5. **TLS and the domain.** In your usual reverse proxy, route `demo.example` to `127.0.0.1:8443` (the apps) and, for the
   Files app, `demo-files.example` to `127.0.0.1:8444`. Sample (Caddy):
   ```
   demo.example       { reverse_proxy 127.0.0.1:8443 }
   demo-files.example { reverse_proxy 127.0.0.1:8444 }
   ```
   The addresses are examples; use your own. Keep the usual rate limit of your proxy in front of the stack's own.
6. **The data.** `scripts/demo-server.sh seed` (every module; each says what it did or why it skipped).
   For Files: `scripts/demo-server.sh files` (profile `files`). For Finance: `scripts/demo-server.sh finance` (profile `finance`, native store,
   section 6). **Calendar accounts are not provisioned by these scripts**: the profile starts the CalDAV server, and the demo people's
   calendars are created as on any install (`install/calendar_provision.py`); until then the calendar module reports `skipped`.
7. **The review account.** `scripts/demo-server.sh reviewer create` (the next page). Copy the file's content into the
   store review notes and delete the file.
8. **Check from outside.** `scripts/demo-smoke.sh` (section 5), then a phone: the server address, the review
   credentials, the five-minute path of each app in [the review pack](../release/app-review/README.md). No real name,
   address, number or photo appears anywhere; the `Settings` pages of connectors are empty.

## 3. The review account

`scripts/demo-reviewer.py` creates a person `demo-reviewer`, a member of `demo-family` (the shared demo scope), and
mints **device tokens**. The apps accept a pasted token with the server address (the pairing QR code is single-use and
lives five minutes, which does not suit a review that starts days later; OIDC is not needed). Details, rotation and
what it refuses to do: the header of the script and [the review pack](../release/app-review/README.md).

- The administrator of the demo is a different account (`demo-admin`, set by `BRAIN_PRIMARY_USER`), reachable only
  through the SSH tunnel to the dashboard. Reviewers never get it.
- Credentials are printed once, into a file with mode 600, never to the terminal or a log. Rotate after each review:
  `scripts/demo-server.sh reviewer rotate`.

## 4. Reset

| Command | When | What it does | Reviewers' tokens |
|---|---|---|---|
| `scripts/demo-server.sh reset` | nightly (cron) | the seeder removes what it made (tasks, events, notes, chats, documents, memories) and seeds again; `demo-reviewer.py wipe` removes what the reviewer added | **kept** |
| `scripts/demo-server.sh hard-reset` | weekly, or between review rounds | `docker compose down -v`, up, seed, new review credentials | **new** (a review in progress loses its sign-in) |

```cron
# 03:10 every night, on the demo host only
10 3 * * *  cd /srv/eri-demo && scripts/demo-server.sh reset >> /var/log/eri-demo-reset.log 2>&1
```

What the soft reset cannot remove, because no delete route exists: contacts, mail archives, Finance rows, Files
changes. The seeder is idempotent for them (same names, same message ids, same fingerprints), so nothing is duplicated;
what a reviewer adds there stays until the weekly `hard-reset`. Say so in the review notes if it matters.

## 5. Smoke test

`scripts/demo-smoke.sh` boots the stack on a throwaway Compose project and network with the invented data, then asks,
as the review account, the read route of each module. It is **opt-in** (it builds images, takes minutes and needs
Docker), never part of the default test run, and under the heavy lock on the maintainers' machine. A module whose
backend is not part of the boot is reported as `skipped`, not as a pass.

## 6. What is verified and what is not

Said plainly, so the review notes do not promise more than the server does.

**Verified by a real boot** (2026-12-24, `scripts/demo-smoke.sh`, a throwaway project on its own network, images built from this
checkout; it found and fixed eight faults that no unit test could see: an inline config refused on a read-only service, a missing
library in the seeding container, the shared scope the stack creates by itself, a first list on an empty memory store, the missing
migrations, a recurrence the calendar route does not accept, the mail store's key and its permissions, and a list route that answers
under another key):

| Check | Result |
|---|---|
| the stack starts and every container is healthy; the migrations apply | passes |
| the door answers `/health` and `/v1/*`, and returns 404 for `/v1/internal/*`, the dashboard path and `/` | passes |
| a container of the stack cannot reach the Internet; every published port is on `127.0.0.1` | passes |
| the seeder creates the accounts, ten documents and 21 memories and journal lines, eleven notes and six chats per person, and a mail archive per person (about 320 invented messages); a second and a third run add nothing | passes |
| the review account reads its identity, memories, notes, chats and mailboxes (its own twin of Alice's data) | passes |

**Not verified, or not available in this version** (the smoke test reports each as `skipped`, never as a pass):

| Part | State |
|---|---|
| Tasks | each person needs a task store linked (a task connector); none is linked on a fresh demo, so the seeder and the smoke test say `skipped`. The Tasks app shows an empty list until one is |
| Contacts | need a contacts backend. The native contacts service is not deployable yet; a personal-CRM connector needs its own bootstrap and is not in this overlay |
| Calendar | needs a CalDAV account for each demo person: the `calendar` profile starts the server but nothing here provisions the accounts (`install/calendar_provision.py` does, as on any install). The seeder answers `skipped` (HTTP 503) until then |
| ERI Files | the `files` profile builds the server from source; **not booted**. The shared folder and the public link need the share gateway (`eri-share`), which this overlay does not include: that part of the data is listed in `shares.json` and not created |
| Finance | needs the `finance` profile and its native store (`DEMO_FINANCE=1`, the database role of `finance-native-role.sql` under `integrations/`, the scopes file); `scripts/demo-seed-finance.py` loads the accounts and 18 months of movements through the statement import, **not run against a live store**. Declared reserves, recurring items and a forecast have no write path: the engine derives recurrences from the movements |
| Phone, Message | the apps read the phone's own call log and messages, or a Matrix home server; there is no server-side store. See the review pack for the in-app demo modes and what a reviewer can and cannot see |
| The mail store | normally sits on a host directory with a key file kept in the backup set. The demo keeps it in the service's own data volume (`MAIL_STORE_ALLOW_ROOTFS=1`, the documented test-only switch) with a key `scripts/demo-server.sh init` generates: acceptable for invented mail wiped every week, not for a real install |

## 7. Rollback and teardown

`scripts/demo-server.sh down` stops it; `docker compose down -v` removes its volumes; deleting the checkout and the VPS
removes everything. Nothing of it exists on any other machine.
