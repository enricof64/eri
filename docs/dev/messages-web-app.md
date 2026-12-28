# ERI Messages, the web app on its own address

The conversations (WhatsApp, SMS/RCS, Instagram, Matrix rooms) used to live only as the «Messages» tab of the dashboard. They are now also a page of
their own, `messages.html`, with an address of its own like Mail, Finance and Files. The tab stays, and links to the page when `MESSAGES_WEB_URL` is set.

## The pattern the sibling pages follow

Every «app on its own address» is the same four pieces. There is no per-app container, no build step and no extra bundle: they are static pages of the
dashboard image.

| Piece | Where | Finance / Mail / Chat / Files | Messages |
|---|---|---|---|
| Page | `eri-brain-dashboard/<app>.html` (`data-page`, `<title>`, favicon links, `theme-boot.js` before the stylesheets, `config.js`, one `type="module"` entry) | `finance.html`, `mail.html`, `chat.html`, `files.html` | `messages.html` |
| Entry module and code | `js/<app>/boot.js` (never imports `js/app.js`, which boots the whole dashboard), plain ES modules, prefix CSS in `css/<app>-app.css` | `js/finance-app/`, `js/mail-app/`, `js/chat-page.js`, `js/files/page.js` | `js/messages-app/` (model + boot), `css/messages-app.css`, prefix `mg-` |
| Image | one `COPY` per page in `eri-brain-dashboard/Dockerfile` **and** `eri-core/Dockerfile` (without it `/<app>.html` falls back to `index.html`); `js/`, `css/`, `icons/`, `locales/` are copied whole | yes | yes (page + manifest) |
| Short address | `location = /<app>` and `/<app>/` in `nginx.conf` → `302 /<app>.html` (`absolute_redirect off`, behind the login proxy nginx would write its internal `:8770`) | `/files`, `/finance`, `/mail`, `/chat` | `/messages`, plus `/room/<id>` and `/call/<id>` deep links |
| Security headers | none per app: the page is served by `location /` and inherits the dashboard's CSP (`script-src 'self'`, `connect-src 'self' ${MATRIX_HOMESERVER_ORIGIN}`), `X-Frame-Options`, `Referrer-Policy: no-referrer` | inherited | inherited, unchanged |
| Identity | **no login of its own in the page**: same origin, same session cookie as the dashboard. Identity reaches the page only on the authenticated nginx port 8770 | all | all |
| PWA manifest | only Chat has one (`chat-manifest.json`, linked with `crossorigin="use-credentials"`), icons from `icons/` (`icon-192/512`, `maskable-192/512`, `apple-touch-icon`, `favicon.ico`: the repo's icon canon) | Chat | `messages-manifest.json`, same icons |
| Service worker | none (`sw.js` is a kill switch; `push-sw.js` is Chat's Web Push) | – | none |
| Own host name | a reverse-proxy site block that rewrites `/` to the page and proxies to **a sign-in proxy of its own** for that host (own `--redirect-url`, own `--cookie-name`, so the cookies of two hosts never collide), upstream `eri-brain-dashboard:8770`. The shipped one is `brain-auth` in `docker-compose.yml`; a second host gets a copy of it. [desktop-login.md](../deploy/desktop-login.md) shows the chat host this way (`chat.example.org`, its own proxy and `_oauth2_chat` cookie) | yes | the same, with `_oauth2_messages`: see [../operate/messages-web-client.md](../operate/messages-web-client.md) |
| Navigation between apps | Chat has an «apps» menu (`js/chat-page-model.js` `APPS`, `dashboardOrigin`: `chat.<domain>` → `brain.<domain>`); the dashboard Finance tab links to `finance.html` | | the page links back to the dashboard (`dashboardOriginFor`: `messages.<domain>` → `brain.<domain>`); the dashboard tab links to the page with `messagesUrl` |
| Settings | no `*_WEB_URL` exists for the siblings: the hosts live only in the reverse proxy, and the dashboard's tabs link to the same-origin page (`finance.html`). The Android apps derive the Files host from the assistant host (`assist.` → `files.`, `Profile.filesUrl` wins) | | `MESSAGES_WEB_URL` (dashboard env) → `/config.js` `messagesUrl`; the tab links to the same-origin `messages.html` when it is empty |
| Tests | `node --test eri-brain-dashboard/tests/*.test.mjs` (CI `checks.yml`): pure models, nginx text checks (`nginx-*.test.mjs`, `host-guard`), `config-js`, closure tests that keep `app.js` out of the page (`chat-page.test.mjs`), headless smoke scripts `scripts/*-ui-smoke.py` (run by hand) | | `messages-app.test.mjs`, `config-js.test.mjs` |

Contacts has **no page of its own** in this repository: it is the `crm`/«Contatti» section of the dashboard (`js/people/`, `js/tabs/crm.js`), so there is
no Contacts pattern to copy.

What differs for Messages: the data does not come from brain-assist but from the Matrix homeserver, called **directly by the browser**
(`MATRIX_HOMESERVER_ORIGIN`, CORS; [../operate/web-messages.md](../operate/web-messages.md)). So (1) the homeserver must allow the new page origin in CORS, and (2) the
Matrix access token lives in `sessionStorage` of **that origin**: signing in on `messages.<domain>` is a separate sign-in from the dashboard's tab.

## What was built

- `messages.html`: the shell (header with title, link to the dashboard, shortcuts sheet, theme toggle) and one `<main>`.
- `js/messages-app/boot.js` mounts the **same module as the dashboard tab** (`js/tabs/messaggi.js`), so the Matrix view, the SMS-copy view and every
  feature of the tab are one code path. Nothing was copied or rewritten. `messaggi.js` gained an options argument (`dedicated`, `initialRoom`, `onRoom`) and
  `showRoom(id)`; the Matrix view gained `showRoom` and the two callbacks. The tab without options behaves as before.
- Routes in the URL hash (like Mail and Finance): `#/` list, `#/room/<id>` a conversation, `#/call/<id>` a placeholder page for the video-call feature (it says
  so and links back; the video work will replace `callView` in `boot.js`). The ids are Matrix room ids, percent-encoded. nginx turns `/room/<id>` and
  `/call/<id>` into `/messages.html#/room/<id>` (nginx matches the decoded path, so `/room/%21a%3Ab` answers `Location: /messages.html#/room/!a:b`; the page decodes either form), so a link from a notification or from the app works on any host that serves the dashboard. **This claims the `/call/<id>` path on the dashboard's nginx**: the video-call work builds on it (replace `callView` in `boot.js`), it does not add a competing route.
- Shortcuts: `/` focus search and `Esc` back (both already in the Matrix view), `j` / `k` next/previous conversation, `?` the list. Single keys never fire while
  typing in a field or with Ctrl/Cmd/Alt, and the sheet has an off switch for `j`/`k` (WCAG 2.1.4; one look word in `localStorage`, nothing else).
- Layout: the tab's box (`calc(100vh - 150px)`) becomes the whole window; below 760 px the list and the thread alternate (the tab's existing rule); from 1100 px the list
  column is wider. Safe-area insets are honoured for phones.
- `MESSAGES_WEB_URL` (dashboard env, one `http(s)://host[:port]` origin, no path): validated in `gen-config.sh`, written to `config.js` as `messagesUrl`, read
  by `messagesUrlFromConfig`. It feeds the dashboard tab's «Open Messages in its own window» link (empty: the link goes to the same-origin `messages.html`) and is **never** a CSP source.
  **Not done:** the Android app `app-messaggi` does not know the address. `config.js` is browser-only, and `Profile` (`core/network/.../profile/Profiles.kt`) is filled by the app, not by the server; a `messages_url` field there is a separate Kotlin change.

## Rollback

Remove the two `COPY` lines (Dockerfile and `eri-core/Dockerfile`) and the `messages` locations of `nginx.conf`; unset `MESSAGES_WEB_URL`. The dashboard tab is untouched.

## Desktop

See [ADR 0018](../adr/0018-messages-desktop-wrapper.md).
