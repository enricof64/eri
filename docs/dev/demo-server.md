# A public demo server (app-store review, try-it-yourself)

> The ready-made version of this checklist is `docker-compose.demo.yml` with the runbook [../operate/demo-server.md](../operate/demo-server.md).

The owner may want a demo instance that anyone, and the App Store / Google Play reviewers in particular,
can sign in to with **demo credentials**, holding no personal data. This page is the checklist for such
an instance. **Nothing here is created by the repository**; do not run any of it on a production install.
The data is the one of `./install.sh --demo` ([SPEC §831](../brain-assist/spec/0831-demo-mode-and-opt-in-response-style.md)):
the same seeder (`scripts/demo-seed.py`) feeds both.

## 1. A separate stack, never the production one

- Its own checkout and its own Compose project (`COMPOSE_PROJECT_NAME=eri_demo`), so volumes, networks and
  container names cannot collide with a real install. No shared database, no shared secrets: generate fresh
  `.env` values for it.
- Its own ports (`SB_*_PORT` in `.env`), its own domain behind the reverse proxy (for example
  `demo.<your-domain>`), its own TLS certificate. The dashboard and the apps get their server address from that
  domain only.
- Nothing of the real stack is reachable from it: no common Docker network, no mounted real folders, no Tailscale
  or VPN route to the home network.

## 2. Install and seed

```bash
git clone --depth 1 <repo> eri-demo && cd eri-demo
cp .env.essential .env     # then fill the model lines (section 5) and use a new COMPOSE_PROJECT_NAME
./install.sh -y --demo
```

On a clean machine the installer's refusal on real data never fires. The same command seeds every module the apps use
(next section). To reload the data every night see section 6.

### What the seed covers

`scripts/demo_world.py` is a pure generator (a function of an anchor day and a seed: the same household for the same
day, no clock, no network); `scripts/demo-seed.py` writes it through the public routes, as each demo person. A module
whose backend the install does not run is **skipped with its reason**, never faked.

| Module | Seeded | Through | Needs |
|---|---|---|---|
| Brain | 10 documents, ~15 memories, journal lines | RAG + Brain API | core |
| Tasks | ~25 tasks (one overdue on purpose) | `/v1/tasks` | a task store for the demo people |
| Notes | 11 notes in folders | brain-assist `/v1/notes` | notes store |
| Chat | 6 conversations (turns stored as written, no model call) | `/v1/history` | core |
| Contacts | 12 contacts, notes, interactions, yearly birthday reminders. **No relations route exists**: the relation is written in the note | `/v1/crm` | a contacts backend (native contacts service or the CRM connector) |
| Calendar | ~42 events: a weekly dinner and bins (recurring), yearly birthdays, one-offs, an invitation | `/v1/calendar` | a calendar backend |
| Mail | ~320 messages in two read-only archives, with invitations and attachments | `/v1/mail/import` | `MAIL_CLIENT_ENABLED`, `MAIL_IMPORT_ENABLED` |
| Files | 30 documents and images in three spaces (`scripts/demo-seed-files.py`, a folder tree) | folder + `eri-files scan` | the Files server |
| Finance | 4 accounts (personal and joint), 18 months of movements, a payslip-like income each month (`scripts/demo-seed-finance.py`) | statement import of the native store | finance native mode |
| Phone, Message | calls and threads, **export only** (`--export-dir`): no server-side store exists for them | n/a | the apps' demo modes, see the review pack |

Not seeded because no write path exists: declared reserves, recurring items and a forecast in Finance (the statements
contain the recurring movements, the engine derives from them), contact relations, a shared Files folder and a public
link (the review-account script of the same series creates them). Reset: `--demo-reset` removes tasks, events, notes and
chats by title; contacts, mail archives and Finance rows have no delete route, so the nightly job of the demo overlay
wipes their volumes.

## 3. Demo login

- The seeded scopes (`demo-alice`, `demo-bob`, `demo-family`) have no password and no token. Give reviewers an
  account that can sign in: create a person (for example `demo-reviewer`, member of `demo-family`) with a
  **throwaway** password or one-time pairing code printed on the *Connect an app* page, and list it in the
  review notes of the store. Keep it out of the repository and rotate it after each review.
- Sign-in with an identity provider (`auth` profile) is not needed for a demo; the pairing code path works
  without OIDC.
- The administrator of the demo instance is a different, strongly protected account; reviewers never get it.

## 4. No external connectors, outbound egress off

- Do not link any connector (Nextcloud, mail, WhatsApp, Home Assistant...). Leave `COMPOSE_PROFILES` at the
  essential set: no `whatsapp`, `calendar`, `search` or `convert` profile unless you want those features shown.
- Switch the tools that leave the server off in the demo person's settings and at the instance level: web
  search, reading web pages, e-mail sending, cloud models (BYOK) and ERI Code. The demo must not be able to
  contact anything of yours.
- At the network level, deny egress from the application containers except to the model endpoint of
  section 5 (a firewall rule on the host, or a Compose `internal` network plus a single proxy to the model).
  The outbound allow-list should be exactly: the model provider, and the push endpoint if you demo
  notifications.

## 5. Models and a spending cap

- Use **one small model**: a small local model (`./install.sh --with-models --models-tier tiny` or `cpu`) or a
  small cloud model on a **dedicated API key** created only for the demo. Which one is your call; do not hard-code
  a model name in the repository (set `LLM_MODEL` in the demo's `.env`).
- A cloud key must carry a **hard spending cap** at the provider (a monthly budget with the key disabled when
  reached) plus an alert; never reuse a key that can reach anything else. In ERI, keep the per-person monthly
  cap low and the reasoning level at the default.
- Rate-limit the public hostname at the reverse proxy (requests per minute per IP) so one visitor cannot burn
  the budget; keep the demo behind a store-review-friendly login rather than open sign-up.

## 6. Nightly reset

Visitors can add memories and documents; reset so the demo is always the same:

```cron
# 03:10 every night, on the demo host only
10 3 * * *  cd /srv/eri-demo && ./install.sh --demo-reset && ./install.sh -y --demo --skip-smoke >> /var/log/eri-demo-reset.log 2>&1
```

`--demo-reset` removes only the `demo-*` accounts' documents and memories (SPEC §831.1). Data created by
reviewers under *other* accounts (such as `demo-reviewer` above) is not touched by it: remove it in the same
cron job with your own script, or wipe the whole demo volume weekly (`docker compose down -v`, then install
again) if you prefer a clean slate.

## 7. Before you submit to a store

- The privacy policy and the store questionnaire must say that the demo holds synthetic data only.
- Check from outside: sign in with the review account on a phone; no real name, address, number or photo
  appears anywhere; the Settings pages of connectors are empty; `docker compose ps` shows only the essential
  services.
- Keep the review credentials, the demo domain and the model key in your own password manager, not here.
