## 157. ERI's browser: an agent that acts on web sites, with approvals only where it matters (2026-11-05, branch `feat/browser-agent`)

**Why.** ERI could read the web (`web_search`, `read_url`, firecrawl) but not ACT in a browser: fill a form, log in, click through a site, download a file behind a page. This adds a local, sandboxed Chromium and a group of `browser_*` tools for a specialist agent («ERI Browser», created as data, §157.7). The owner's rule for approvals: **not an approval for everything** («se no lo faccio io») — only payments, orders, sends that commit the person, deletions, legal terms, account settings and stored credentials ask the phone. The trade-offs are in [ADR 0009](../../adr/0009-browser-agent-sandbox-and-approvals.md).

### 157.1 The service: `browser-agent` (+ `browser-egress`)

- New image `browser-agent` (`browser-agent/`, Python 3.14 + Playwright 1.64 + its pinned Chromium headless shell). One Chromium per process, **one isolated `BrowserContext` per session** (own cookies, storage, cache), never shared between owners. A session belongs to the owner that created it: any other owner gets 404, in the service and in brain-assist.
- API (bearer `BROWSER_AGENT_TOKEN`, constant-time compare; no token = 503; one client, brain-assist, which names the owner — the same trust as code-runner's API): `POST /sessions`, `GET|DELETE /sessions/{id}`, `POST /sessions/{id}/navigate|snapshot|inspect|act|screenshot|download|input|holder|login/save|login/load`, `GET /logins`, `DELETE /logins/{site}`, `GET /health`.
- Context: viewport 1280×800, `BROWSER_LOCALE`, the install's time zone, a normal desktop Chrome user agent, service workers blocked, no permissions, downloads only through `download`, dialogs (alert/confirm/prompt) dismissed and reported unless the step was approved (then accepted), new tabs adopted as the current page (at most `BROWSER_MAX_TABS`, 5).
- Limits: `BROWSER_MAX_SESSIONS` (6), `BROWSER_MAX_SESSIONS_PER_OWNER` (2: the oldest makes room), `BROWSER_IDLE_S` (900), `BROWSER_MAX_AGE_S` (3600), `BROWSER_MAX_ACTIONS` (300), `BROWSER_NAV_TIMEOUT_S` (30), `BROWSER_ACT_TIMEOUT_S` (15); one action at a time per session (a lock: the model and the person never interleave).
- **Reading** (`snapshot`): one script runs in every frame (≤ 12), numbers what a person can interact with (links, buttons, fields, selects, checkboxes, ARIA widgets) with a per-session **random** data attribute (`data-eri-<16 hex>`, which a page cannot pre-set), and returns per element role, accessible name, type, value (never of a password), options, form, dialog/cookie-banner context, `password`/`payment`/`autocomplete`/field name, frame host; per form method, action, field counts, password/payment/file fields, search, submit labels; the page's headings, a window of its visible text (`text_offset`, `text_chars`) and scroll position. Form facts are read with `getAttribute` (an input named «action» cannot clobber them).
- **What runs is what was judged.** `inspect` returns the element's facts and a `fingerprint` (tag, type, accessible name, link target, form action, computed by the same script helpers); `act`/`download` with `expect` refuse (409 `changed`) if the element there now is not that one.

### 157.2 The tools (agents only)

Built-ins **outside `CANONICAL`**: offered only to an agent that lists them (or a channel profile naming them), never in plain ERI's block — they cost its prompt nothing (§154). Offered only when `BROWSER_URL` and `BROWSER_TOKEN` are set (`ServerTool.allow`).

| Tool | Does |
|---|---|
| `browser_open(url, use_saved_login?)` | opens a page in the conversation's browser session (created on first use) and returns its reading |
| `browser_read(find?, part?)` | the reading again; `part=2,3…` for more text, `find` filters elements |
| `browser_look()` | a screenshot to the model (vision path; `ctx.images`) |
| `browser_click(ref, intent?)` / `browser_type(ref, text, submit?, intent?)` / `browser_select(ref, option)` | act on a numbered element |
| `browser_scroll(direction)`, `browser_wait(text?, seconds?)`, `browser_back()` | move, then read |
| `browser_download(ref | url)` | a file into the chat (§157.4) |
| `browser_login(url)` | opens the login page and asks the PERSON to log in in the live view (§157.6) |
| `browser_close()` | ends the session (its cookies go; saved logins stay) |

The reading is compact: our header line («Page «title» url (seen down to N% of M screens)», notes such as a new tab or a dismissed dialog), then **one `<dati_esterni fonte="web page: host">` block** (§39) with headings, at most 50 elements as lines (`[5] button «Invia» (submits form 1) · asks approval (send)`), the forms, and up to 1 800 characters of text. Element names are page content too, so they are inside the block. Each element line says whether acting on it will ask the phone (or «allowed for this session»), so the model can tell the person before it gets there. Results are capped at 7 000 characters. A tool step's `detail` (§153.2) is the host and the element; the live line has `now_tool_browser_*` words.

### 157.3 Approvals: only consequential steps

`assist/browser/policy.py` `classify(action, element, form, page, intent)` (pure, tested case by case):

| Category | When |
|---|---|
| `payment` | Paga/Acquista/Compra/Conferma ordine/Procedi al pagamento/Abbonati/Dona, Pay/Buy/Place order/Checkout/Subscribe (FR/DE/ES too); a submit of a form with card/IBAN fields; a button in a payment provider's frame (Stripe, PayPal, Adyen, Klarna, Satispay, Nexi…); typing into a payment field; a submit on a checkout page that is not «Continua/Avanti» |
| `delete` | Elimina/Cancella/Rimuovi/Disiscriviti/Chiudi account, Delete/Remove/Unsubscribe/Deactivate — also as a link (a GET that deletes) |
| `send` | Invia/Manda/Pubblica/Prenota/Registrati/Iscriviti/Crea account/Candidati/Conferma, Send/Submit/Post/Publish/Book/Reserve/Sign up/Apply; «Continua» on a form that sets a password (creates an account); Enter (`browser_type submit=true`) in a box outside any form that is not a search box (a chat or comment box sends) |
| `submit` | a POST form with fields and no clearer word (**when unsure, ask**) |
| `legal` | accepting terms/conditions/contracts (a checkbox or «Accetto» in that context) — **never cookie banners**, privacy notices or unticking |
| `settings` | Salva/Aggiorna/Cambia on an account/profile/security/settings page |
| `credentials` | `browser_open(use_saved_login=true)` |
| `exfil` | sending data out after this conversation read private data (§157.5) |

Free: navigating, reading, scrolling, searching (search forms, GET forms, «Cerca»), filling fields, ticking ordinary boxes, selecting options, ordinary links and buttons, «Avanti/Continua» steps, adding to the cart, logging in (the password is typed by the person), cookie banners, downloads. The model also declares an `intent` on click/type (`purchase`, `send`, `submit`, `delete`, `accept_terms`, `change_settings` ask; `navigate`, `fill`, `search`, `open`, `login`, `other` do not): a consequential intent always asks, a harmless one never makes a risky element free. The model never types into a password field (refused, «use browser_login»), here and in the service.

- **The request** is approval kind `browser` (`approvals.create_custom`): label «<what> su <host> — Clic su «Invia»», parameters `sito`, `azione`, `testo`; the frozen payload is the session, the step, the element's ref and fingerprint. The tool returns «NOTHING has been done yet… when it is approved the step runs by itself».
- **Screenshot on the card** (generic, any kind may use it): `create_custom(image=JPEG)` stores the page with the element outlined next to the approvals store (`OPS_APPROVAL_IMAGES`, default `<store dir>/approval_images/<id>.jpg`, 0600, removed after 24 h by the sweeper) before the card goes out; cards, `GET /v1/app/approvals[/{id}]` and the push carry `image: "/v1/app/approvals/{id}/image"`; `GET /v1/app/approvals/{id}/image` serves it to whoever may see the request (`mine`: the web chat too, whose token cannot approve) and 404 to anyone else.
- **«Consenti su <host> per questa sessione»** (like §97.5/§138.2): `create_custom(remember=label)` — kinds that register `approvals.register_remember_handler` only — adds `remember: <label>` to the pending card and the push; `POST /v1/app/approvals/{id} {decision: "approve", nonce, remember: true}` approves AND records the rule before the step runs. For the browser: `host|category` on that browser session (at most 20), for `send`, `submit` and `exfil` (`exfil`: the whole session) only — **payments, deletions, credentials, legal terms and account settings ask every time**. `remember` on a card that does not offer it is ignored.
- **Executor** (`execute_approved`): the frozen step on the same session, with dialogs accepted; a closed session fails («la sessione del browser è stata chiusa: non è stato eseguito nulla»); the outcome says where the browser is now plus a short wrapped excerpt of the page. The continuation (§26.5) of an agent that has the browser may also call **`browser_read` and `browser_look`** (`egress.AUTORESUME_AGENT_TOOLS`: read the resulting page; no navigation, no typing, no clicks).

### 157.4 Downloads

`browser_download(ref)` clicks and waits for the download; `browser_download(url)` navigates to it (`url` after a private read asks `exfil`). Capped at `BROWSER_DOWNLOAD_MAX_MB` (25). The type is read from the BYTES (`downloads.sniff`), never from the header or the name: PDF, images, text/CSV/JSON/HTML, RTF, legacy and OOXML/OpenDocument office files, EPUB, ZIP archives without programs; refused: executables (PE/ELF/Mach-O), scripts (`#!`), APKs/JARs, archives containing programs, unknown binaries. The file becomes a held attachment of the session (`attachments.from_bytes` + `store`: its id works with `artifact from_attachment`, `convert_file`, `paperless_upload`… for `ATTACH_TTL_S`), and a PDF also a binary `pdf` artifact of the conversation (a Download button, §81.3). A click that starts a download outside `browser_download` is cancelled and reported.

### 157.5 Safety

- **Egress.** Every browser request goes through the egress proxy (`browser_agent/proxy.py`; Chromium is launched with it for every scheme and bypass `<-loopback>`, QUIC off, WebRTC non-proxied UDP off): `CONNECT` and absolute-form HTTP only, the name resolved ONCE, every address public (`netpolicy.check_ip`: no RFC 1918, loopback, link-local, CGNAT/Tailscale, ULA, multicast, IPv4-mapped/NAT64 private, never cloud metadata), ports `BROWSER_ALLOWED_PORTS` (80,443), and the connection goes to the vetted address (no DNS rebinding); plain HTTP is forced to `Connection: close` both ways (a kept-alive connection cannot carry a second request to another host). Private addresses only when the owner allows them: `BROWSER_ALLOWED_NETWORKS` (CIDR), `BROWSER_ALLOWED_HOSTS`. In the compose the proxy is its own container, **`browser-egress`**, and `browser-agent` sits only on the internal network `browser` (`internal: true`, with brain-assist): even a compromised renderer has no route to the LAN (verified: public page 200, LAN and private IPs blocked, a direct socket from the browser container impossible). Without `BROWSER_PROXY` the service runs the same proxy in-process (development, tests, one container).
- **Exfiltration guard** (like §83.2/§138, for an interactive chat): after any tool of the conversation that may read private data (anything but `PUBLIC_TOOLS`, the browser tools and a few UI tools), `browser_open`, `browser_login`, `browser_download(url)` and `browser_type` ask (`exfil`, rememberable for the session). **Unattended runs** (background tasks, schedules) never get the browser tools: they are `egress.EGRESS_TOOLS` and not `PUBLIC_TOOLS` (a logged-in page is private data).
- **Prompt injection.** The reading and the outcome excerpts are `<dati_esterni>` blocks; a page cannot close the block (`untrusted.neutralise`), and the system prompt's rule applies. Approvals are never decided by the model (the phone's button, the nonce outside the model's text).
- **Budgets.** Per browser session in brain-assist: `BROWSER_TASK_MAX_STEPS` (80) steps and `BROWSER_TASK_MAX_S` (1800) — over them the tools say «Stop here… browser_close ends this session»; per step the tool timeouts (20–120 s) and the service's timeouts; per turn the orchestrator's step budget and loop guard (§155).

### 157.6 Live view, takeover, saved logins

Same endpoints for the web and the apps (`assist/browser/routes.py`), for the caller only (another person's session: 404):

| Endpoint | |
|---|---|
| `GET /v1/browser/sessions` | the caller's sessions `{id, url, title, steps, created, conversation_id, allowed}` |
| `GET /v1/browser/conversations/{cid}` | `{session}` the conversation drives, or null |
| `GET /v1/browser/sessions/{id}/screen` | JPEG of the page now (`no-store`) |
| `POST /v1/browser/sessions/{id}/control {holder: user|agent}` | take over / hand back; while the person holds it the model's steps are refused («the user is controlling the browser»); handing back queues a note for the model («read the page again») |
| `POST /v1/browser/sessions/{id}/input {kind: click|type|key|scroll|back|navigate, x, y, text, key, dy}` | the person's input (keys: Enter, Tab, Escape, Backspace, arrows, PageUp/Down…) — never to the model, the history or the logs |
| `POST /v1/browser/sessions/{id}/login {site?}` | save this site's login (cookies of the site and its subdomains) |
| `DELETE /v1/browser/sessions/{id}` | close |
| `GET /v1/browser/logins`, `DELETE /v1/browser/logins/{site}` | saved logins |

- **WebSocket event** `{"type": "browser", "session", "conversation_id", "url", "title"}` after each browser step: clients show a chip with a live thumbnail under the conversation. Older clients ignore it.
- **Saved logins**: ERI never sees a password. `browser_login` opens the login page and tells the person to tap «Guarda il browser», log in, press «Salva accesso» and «Restituisci a ERI». The cookies are stored per owner and site, **AES-256-GCM** with a key derived by HKDF from `BROWSER_PROFILE_KEY` (`_FILE`) and the owner, associated data owner+site (a file copied to another owner or renamed does not decrypt), file names an HMAC of the site, an encrypted index; no key = saved logins off (503). Using one later is `browser_open(url, use_saved_login=true)` → a `credentials` approval every time.
- **Web** (`mem0-dashboard`): the approval card shows the picture and, when offered, «Consenti su … per questa sessione» (the web token cannot approve today: the card says so and the phone shows it); the chip (`js/chat/browser-ui.js`, helpers `js/chat/browser.js`); the live view (picture refreshed every second, a click on it is scaled to 1280×800, address bar, type box with «Nascondi (password)», keys, scroll, back, take/give back, «Salva accesso», «Chiudi browser»; closing the view hands the browser back).
- **Android** (`app-chat`): `ApprovalCard.image`/`remember` (`imageId` only for our own path and id, `canRemember` while pending), the inline card shows the picture (`SectionsApi.approvalImage`) and a third button «Consenti … per questa sessione» after the same unlock (`ApprovalDecision.remember`). The push «Approva» from the notification approves only that step. The live view and the chip are web-only for now (same APIs).

### 157.7 «ERI Browser»: an agent made of data

No preset is shipped: the owner creates it through the agents API (`POST /v1/agents`) or the Studio, e.g. `{"name": "ERI Browser", "summary": "Acts on web sites in its own browser: forms, bookings, logins, downloads. Not for: just reading the web (ERI's web_search), the person's own data.", "keywords": ["compila", "modulo", "prenota", "sito", "scarica dal sito", "accedi al sito"], "tools": ["browser_open", "browser_read", "browser_look", "browser_click", "browser_type", "browser_select", "browser_scroll", "browser_wait", "browser_back", "browser_download", "browser_login", "browser_close", "web_search"], "instructions": "Work step by step: open the page, read the numbered elements, fill, click. Steps that commit the user ask their approval by themselves: when a tool says an approval is pending, stop and say so. Never ask for passwords: use browser_login."}`. Main ERI then delegates to it (§154). Adding the tools to another agent works the same way.

### 157.8 Configuration

brain-assist: `BROWSER_URL` (empty = no browser tools), `BROWSER_TOKEN` / `BROWSER_TOKEN_FILE`, `BROWSER_TASK_MAX_STEPS` (80), `BROWSER_TASK_MAX_S` (1800), `BROWSER_CALL_TIMEOUT_S` (45), `OPS_APPROVAL_IMAGES`. browser-agent: `BROWSER_AGENT_TOKEN` (`_FILE`), `BROWSER_PROXY` (empty = in-process), `BROWSER_PROFILE_KEY` (`_FILE`), `BROWSER_PROFILES_DIR` (`/data/profiles`), `BROWSER_ALLOWED_NETWORKS`, `BROWSER_ALLOWED_HOSTS`, `BROWSER_ALLOWED_PORTS`, `BROWSER_LOCALE`, `BROWSER_TIMEZONE`, `BROWSER_USER_AGENT`, `BROWSER_HEADLESS`, the limits of §157.1, `BROWSER_DOWNLOAD_MAX_MB`. browser-egress: `BROWSER_PROXY_LISTEN` (`0.0.0.0`), `BROWSER_PROXY_PORT` (3128) and the three `BROWSER_ALLOWED_*`. Compose: `--profile browser` (`browser-agent`, `browser-egress`, network `browser`, volume `browser-agent-data`, `SB_BROWSER_MEM_LIMIT` 2g, read-only root, `cap_drop: ALL`, tmpfs `/tmp`, no published port).

### 157.9 Tests and measurements

- **brain-assist** `tests/test_browser_policy.py` (≈120 cases: Italian/English/FR/DE/ES labels for payments, deletions, sends; ordinary buttons, links, cookie banners, privacy vs terms checkboxes, search/GET/login forms, the unsure POST form, Enter in a field, checkout steps, payment fields and provider frames, account settings, declared intents both ways); `tests/test_browser_tools.py` against a fake service (offered only when configured and never in `CANONICAL`, unattended runs drop them, the reading wrapped and marked, the page cannot close its block, typing/links free, passwords never typed, submit → card with image and remember → approve → the frozen click with `expect`, remember per site then free and not on another site, payments never remembered, declared intent, deny runs nothing, closed session fails, the exfiltration guard for open and type, a second person gets 404 everywhere, the budget, a download into the chat as attachment + PDF artifact, `browser_login` + save + `use_saved_login` approval, an agent's real turn: open/type free, submit asks).
- **browser-agent** `tests/`: netpolicy (private/special refused, ports, allowlists, metadata always, rebinding), the proxy over real local sockets (refused destinations, `Connection: close` both ways, CONNECT tunnel, non-HTTP refused), encrypted logins (only that site, nothing readable at rest, another owner and a tampered file refused), download types, API auth and owner isolation; `test_e2e.py` drives the **real Chromium** against the local fixture site (skipped where Chromium is missing). CI runs that same scenario **inside the built image** (`image-smoke.sh`: `python -m browser_agent.selftest`, offline), then the real CMD and its health check.
- **Dashboard** `tests/browser.test.mjs` (session cleaning, click scaling, sites, card picture/remember); **Android** `InlineApprovalsTest.browserCardCarriesPictureAndRememberWhilePending`, `ConversationViewModelTest.allowForTheSessionIsSentOnlyWhenTheCardOffersIt`.

Measured on the install's host (2026-11-05; real browser-agent image, local fixture site, the real tool handlers and approval creation, the model `eri-nothink` = qwen38-27b through LiteLLM; push replaced by a no-op): **search + read 6.2–7.1 s** (3–4 model steps 0.7–2.5 s each; `browser_open` ~540 ms, `browser_type`+Enter ~530 ms, no approval); **fill + submit 6.1–7.6 s to the approval** (open ~540 ms, each field 30–50 ms, checkbox ~280 ms, the submit's classification + screenshot + request ~30 ms, then the card), the **approved click 540 ms**, the continuation's answer 1.0–1.8 s. The self-test in the image: launch 0.4–0.5 s, navigation ~0.5 s (half of it the 500 ms network-idle wait), reading 5–7 ms.

### 157.10 Limits (not done here)

Shadow DOM and canvas UIs are not read (use `browser_look`); CAPTCHAs need the person (live view); saved logins keep cookies only (not localStorage); a site's "registrable domain" is the host without `www.` (no public-suffix list); the live view and the chip are not in the Android apps yet; unattended (scheduled) browser runs are not possible by design; the web chat cannot approve (as for every approval, §26.3).

