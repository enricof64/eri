# Settings: an information architecture by scope (Me / Admin)

- Status: **proposed** (analysis + design + a clickable mock; no dashboard code is touched by this PR); 2026-11-18
- Grounded in `main` at `0b8502f9` (#462). Every line number below is from that commit.
- Companion files: `docs/design/assets/settings-ia/settings-ia-mock.html` (clickable, phone + desktop, light + dark)
  and `docs/design/assets/settings-ia/settings_smoke.py` (the improved headless smoke test of §8).
- Not in scope: the «Configura come» (admin acts as another person) flow itself, which is being built on
  `feat/admin-enter-as`; this doc only fixes where its entry point lives and what the banner should say.
- Names are generic («member», «administrator»); no personal data, hostnames or addresses.

---

## Riepilogo in italiano

**Il problema.** Le Impostazioni mescolano tre ambiti nella stessa striscia di schede: *le mie cose*, *le cose
di un'altra persona* e *il server*. Un amministratore apre «I miei collegamenti» e vede quelli di un altro
(la pagina segue il selettore utente in alto, `sistema.js:1371-1376`), la scheda «Gestisci utenti» sta nel gruppo
«Personale» insieme alle sue impostazioni, e le tre vie per configurare un'altra persona condividono una variabile
globale. Da qui «Stai configurando come: [membro]», la scheda Posta nuova accanto al vecchio modulo e-mail, e le
schede «Fornito dal server» che dicono «Mancano».

**La proposta.** Due aree, un solo posto per ogni cosa:

- **Io** (tutti): Profilo e aspetto · Collegamenti · Chat e modelli · Notifiche e ERI proattivo · Telefono e app ·
  Memoria e accessi · Importa · Cosa funziona · Spazi.
- **Amministrazione** (solo admin, ingresso e colore propri, mai nella stessa striscia): Panoramica · Istanza ·
  Servizi · Modelli e chiavi · Persone (utenti e «Configura come») · Visibilità e permessi · Automazioni · Aggiornamenti.
- La famiglia è uno **spazio**, non una persona: i servizi condivisi portano il bollino «Spazio Famiglia».
- Ricerca unica su tutte le impostazioni; «Cosa è cambiato» una volta sola, chiudibile.

**La garanzia.** Nessun id esistente sparisce: ogni `?settings=<id>&focus=<x>` oggi emesso da dashboard, server, app,
notifiche e documenti passa da **una sola tabella di redirect** (id vecchio, focus, ruolo → posto nuovo), coperta da test
che scandiscono tutto il repo. Gli alias sono permanenti: gli APK installati non si aggiornano da soli.

**Un difetto già vivo, da correggere subito (PR 1).** `parseSettingsLink` accetta solo 6 id: i link «Modifica sul web»
di ERI Brain verso `proattivo`, `mymodels`, `memaccess` e `app` vengono scartati in silenzio e la pagina si apre dove
era rimasta.

---

## 1. Inventory (read only)

### 1.1 How it is built today

- One tab, `sistema` (sidebar label «Impostazioni»), rendered by `mem0-dashboard/js/tabs/sistema.js` (2533 lines).
  A single strip of buttons, `SECTIONS` (`sistema.js:88-152`), split by `group` into **«Impianto»** (admin) and
  **«Personale»**. The section is held in `localStorage['sb-set-section']`; a card focus in
  `sessionStorage['sb-set-focus']`.
- Section ids are Italian identifiers that double as i18n keys (`tab.sistema.section.<id>`) and as stored state, which is
  why they were never renamed (docs/i18n.md §3). **Aliases are therefore the only way to move things.**
- Two more entry shapes exist outside the strip: the old shell tabs `accessi` and `gestisci` (alias of `sistema`,
  `shell-model.js:120`, `SETTINGS_ALIASES` `:123`) and the standalone `initManage` page (`sistema.js:1050`).
- «Who am I» comes from `GET /v1/me` (`getMe`, `:167`); admin-only sections are filtered at `:204`.
- **The top-bar user switcher (`state.user`) leaks into Settings**: for an administrator `renderCollegamenti` uses
  `target = who.is_admin && state.user ? state.user : who.user_id` (`:1377`).

### 1.2 Sections (all 23 ids + the aliases)

Scope key: **ME** = my account, **MYC** = my connections, **OTH** = another person's, **SRV** = the whole server,
**FAM** = shared/household. «Role» is what `SECTIONS.admin` says today.

| id (label) | group today | role | scope | cards / content (module) | writes | overlaps | defects observed |
|---|---|---|---|---|---|---|---|
| `panoramica` (Panoramica) | Impianto | admin | SRV | service health, ingest totals, memories per user, recent failures (`sistema.js`) | nothing | `servizi` ingest rows | none found |
| `istanza` (Istanza) | Impianto | admin | SRV | assistant name, timezone, models, voice, STT vocabulary (`istanza.js`) | instance registry | **models also in `modelli`**; household members also in `visibilita` | model roles shown in two places |
| `servizi` (Servizi; aliases `connettori`, `sorgenti`) | Impianto | admin | SRV + FAM | connector catalog, shared connectors (Paperless, SiYuan, AFFiNE…), server add-ons, ingest sources (`renderServizi` `:1137`, `catCard`, `renderSharedConnectors`) | `PATCH /v1/services/<k>` | shared vs per-user forms of the same connector; `collegamenti` | shared path passes no integration item, so it uses the legacy badge (`:1460`, see D4: to verify) |
| `modelli` (Modelli) | Impianto | admin | SRV | model roles table, shared `ai` connectors (`renderModelli` `:1279`) | `PATCH /v1/services/llm\|embeddings` | `istanza`, `mymodels`, default model in `chat` | model fields spread over 4 places |
| `utenti` (Utenti) | Impianto | admin | SRV + OTH | user registry, groups, personas, **«Collegamenti di un altro utente»** (`#svc-user`), shared-services note (`renderUtenti` `:1409`) | users, groups, `/v1/users/<u>/services/*` | **third way to act as another person** | writes through the module-global `svcTargetUser` |
| `visibilita` (Visibilità) | Impianto | admin | SRV + FAM | who-sees-whom matrix, shared groups | grants | `accessi`, `memaccess` | none found |
| `accessi` (Accessi, settings section) | Impianto | admin | SRV | all grants, agent scopes and owners, tokens (`accessi.js`) | grants, MCP tokens | **same word as the shell tab `accessi`, which opens `memaccess`** | two meanings for one id |
| `automazioni` (Automazioni) | Impianto | admin | SRV | cron jobs, ingest hour, extract limits, routing, install paths | schedule | none | none found |
| `aggiornamenti` (Aggiornamenti) | Impianto | admin | SRV | containers behind (`aggiornamenti.js`) | nothing | none | none found |
| `collegamenti` (I miei collegamenti) | Personale | both | MYC (+ OTH for admins) | **GitHub connect, Google, Mail (guided), my service forms, audit log, ERI Code forges, GitHub App (admin only), integration extras** (`renderCollegamenti` `:1371`) | `/v1/users/<me>/services/*`, Google/GitHub/mail connect | Mail card vs generic e-mail form; **admin acting view** | follows `state.user` for admins (see D2); GitHub App card is admin-only inside a «mine» page |
| `funzioni` (Funzioni) | Personale | both | SRV status, shown to all | «from core to full» checklist, profile/env actions (`features.js`) | nothing (shows lines to copy) | `servizi` add-ons | actions are meaningless to a member |
| `chat` (Chat) | Personale | both | ME | chat prefs: default model, sampling, thinking (`renderChatPrefs` `:1942`) | `/assist` prefs | `modelli`, `mymodels`, `istanza` | none found |
| `proattivo` (ERI proattivo) | Personale | both | ME | sources, budget, quiet hours, digest, places and times, weekly self-review (`proattivo.js`, `self-review.js`) | proactive prefs | notifications also in `telefono` | none found (see note 1) |
| `telefono` (Telefono e app) | Personale | both | ME | wake phrase, earcons, calls, screen privacy, devices (`app-settings.js`) | app settings | **`app` (Collega l'app)** | none found (see note 1) |
| `memaccess` (Accessi alle memorie) | Personale | both | ME | who may read my memories, connect an agent (`accessi.js`) | grants on my scope | `accessi`, `visibilita` | name clashes with `accessi` |
| `gestisci` (Gestisci utenti) | **Personale** | both | OTH (admin) / ME (member: own audit) | admin picker + that person's connector forms + audit; for a member only the audit of who touched their profile (`renderGestisci` `:1008`, `gestisci.js`) | `/v1/users/<u>/services/*` | `utenti`, `collegamenti` | **admin tool in the same strip as my own settings (the reported confusion)** |
| `importai` (Importa da un altro assistente) | Personale | both | ME | export import (`import-ai.js`) | memories | `importchats`, `interview` | none found |
| `interview` (Conosciamoci) | Personale | both | ME | short interview (`interview.js`) | memories | onboarding trio | was «not defined» before #462 |
| `importchats` (Importa le chat) | Personale | both | ME | ChatGPT/Claude/Google exports (`import-chats.js`) | memories | onboarding trio | none found |
| `mymodels` (I miei modelli) | Personale | both | MYC | cloud models with my own API key, per-space keys (`paid-models.js`) | per-user keys | `modelli`, `chat` | none found |
| `spazi` (Spazi; only with spaces on) | Personale | both | ME + FAM | my spaces, members, projects, space tools, work prefs, and for admins «Amministrazione del server» (`spazi.js`) | spaces | `altro` tab (per-space members/forges/accounts/folders/agents) | admin card inside a personal page |
| `app` (Collega l'app) | Personale | both | MYC | QR with my own `sbmcp_` token, linked phones (`collega-app.js`) | tokens | **`telefono`** | none found |
| `aspetto` (Aspetto) | Personale | both | ME | theme, accent, font, density (`renderAspetto` `:2049`) | local prefs | none | none found |

Note 1: `proattivo`, `chat` and `telefono` talk to brain-assist, which needs a verified identity from the proxy; they only report «no verified identity» when the dashboard is opened bypassing the edge. That is an environment condition, not a product defect, but a smoke run must go through the edge (§7).

Other surfaces that configure things and are **not** in this strip: the `altro` tab (per-space settings), Studio
(`?studio=<tab>`, agents/skills/tools), the chat page's own preferences, and the apps' read-only mirrors
(ERI Brain profile cards, ERI Chat → Settings). Settings are edited on the web; the apps only read and link.

### 1.3 Deep links in use (whole repo)

| Emitter | What it emits | File |
|---|---|---|
| Dashboard parser | accepts `collegamenti, servizi, connettori, modelli, sorgenti, spazi` **only** | `mem0-dashboard/js/settings-link.js:9` |
| Dashboard `sistema.js` | own alias map `connettori/sorgenti → servizi`, stored-section read | `sistema.js:64-66, 186` |
| Shell | tab aliases `accessi → memaccess`, `gestisci → gestisci` | `shell-model.js:120-123`, `app.js:292` |
| Return flows | `sb-set-section=collegamenti` (+ focus `google`) | `google-return.js:18`, `github-return.js:18`, `spazi.js:484` |
| Welcome / Oggi | sections `collegamenti`, `app` | `welcome.js:114-115`, `oggi.js:138` |
| «From core to full» | `/?settings=<section>&focus=` built from server data | `features-model.js:53-61`, `brain-assist/assist/features.py:86-110` (`collegamenti` + focus `nextcloud, paperless, immich, monica, email, home_assistant`) |
| Integrations list | `settings.links → collegamenti`, `settings.connectors → servizi`, `settings.models → modelli`, `settings.github_app → collegamenti&focus=github-app`, `settings.spaces → spazi`, focus = connector key, `forges`, `github`, `google`, space ids | `brain-assist/assist/integrations.py:38-40, 66, 122-211` |
| Studio | fallback `/?settings=collegamenti` | `mem0-dashboard/js/chat/studio-ui.js:446` |
| Google worker notification | `deep_link: /?settings=collegamenti&focus=google` | `mem0-api/mem0api/google_worker.py:92` |
| ERI Brain (Android) | `settingsPath("collegamenti")`, `settingsPath("spazi", id)`, **`WebLink(web, "proattivo"\|"mymodels"\|"memaccess"\|"spazi"\|"app")`** | `LinksCard.kt:95,112`, `WorkMore.kt:261,271`, `PersonPrefsCards.kt:242,260,338,353,363,376`, `CodeScreens.kt:1606` |
| Apps' labels | hard-coded «Impostazioni › Collegamenti / Servizi / Modelli / Spazi», «Studio › Strumenti» | `Integrations.kt:108-113`, `ChatSettings.kt:54-59` |
| Desktop shell | a `/?settings=…` link navigates the already open window; exact-match list keeps `/?settings=x` as a dashboard link | `apps/eri-desktop/src-tauri/src/lib.rs:336`, `product.rs:95,238` |
| iOS apps | no literal link in `apps/brain-ios`, **but** `Integrations.kt` is KMP `commonMain`, so ERI Chat/Brain on iOS inherit the same server-emitted `configure_at.web` paths and the same hard-coded labels | `Integrations.kt:61-121,159` |
| Docs/specs | SPEC 0107, 0108, 0188, 0202, 0289, 0310 name `?settings=` ids | `docs/brain-assist/spec/` |
| Focus values | `google, github, github-app, forges, nextcloud, paperless, immich, monica, email, home_assistant`, connector keys, space ids | as above |

### 1.4 The five biggest problems (with evidence)

**D1. Most `?settings=` links are silently dropped (open today).**
`LINK_SECTIONS` has 6 entries (`settings-link.js:9`). Running the parser: `collegamenti` is accepted; `chat, proattivo, mymodels,
memaccess, app, telefono, gestisci, funzioni, utenti` return `null`. `PersonPrefsCards.kt` links to four of those, so
the «edit on the web» buttons of ERI Brain land wherever the last section was. The prototype smoke test hid it: it
opened `/?settings=<id>` and printed OK for everything, including `gestisci`, which was ignored (so it also did not trigger the audited read).

**D2. «I miei collegamenti» is not mine for an administrator (open until «Configura come» lands).**
`renderCollegamenti` (`:1371-1377`) retargets to `state.user`, the top-bar switcher. When the target is not the
administrator, the guided Google/Mail/GitHub cards are skipped (`:1389`) and the generic or redacted forms appear; the
page title becomes «Collegamenti di <other>». That is exactly «Stai configurando come: [member]» on a page called «mine»,
and the overlap between the new Mail card, the old e-mail form and the admin view.

**D3. Three places to act as another person, one shared global.**
`collegamenti` (via `state.user`), `utenti › Collegamenti di un altro utente` (`#svc-user`) and `gestisci` (`#mg-user`)
all call `renderConnectorForms`, which writes the module-level `svcTargetUser` (`:922, :937`); `saveService`,
`testService`, `clearService` and the instance handlers (`:877-1118`) read it. Whoever drew last decides whose data is
written. `gestisci` is `admin:false` and sits in «Personale» next to the administrator's own settings.

**D4. Misleading «Fornito dal server» + «Mancano».**
`connectorCard` was fixed in #462 (`serverProvided` guard, `:699-700`). **Possibly still open (read from the code, not reproduced; verify in PR 2):** `multiConnectorCard`
computes `missing` per instance without the guard (`:808-813`); only `email` is `multi` in the catalog and it is filtered out of a
person's own page, so it can only show in the admin / acting views. `renderSharedConnectors` builds `connectorCard` with no integration
item (`:1460`): for an administrator configuring the server service «Mancano» may even be legitimate, the defect is the missing
`provided_by_server` distinction when the same card is shown to a member.

**D5. Same thing, several places; same word, several meanings.**
Telefono e app vs Collega l'app; Accessi vs Accessi alle memorie vs Visibilità (and the shell tab `accessi` means a
third thing); models in Istanza, Modelli, I miei modelli and Chat; three import/onboarding sections; the GitHub App card
(admin) inside the member's «mine» page; «Amministrazione del server» inside Spazi. Plus **the alias logic exists in
nine places** (§1.3), and was already wrong in one (D1). Before #462, `collegamenti` threw «renderMailConnect is not
defined» and `interview` «renderInterview is not defined» (reproduced with the new smoke test against the parent of #462).

---

## 2. Principles

1. **One place per thing**, chosen by *scope*: whose is it? (me / the server / a space).
2. **«Me» is always the signed-in person.** Nothing in `me-*` reads `state.user`. Acting as someone else is one
   deliberate, loud, reversible mode with a single entry point.
3. **Admin is a different place**, not a different group: own entry, own header colour and label, never in the same strip,
   never shipped to a member's page.
4. **Never remove, merge or move** (owner rule): every old section, card and link keeps working; the mock shows «era: …» on every card.
5. **Settings are edited on the web; apps only read** (owner rule). Apps keep linking to the web by id.
6. **The household is a space, not a person.** Shared services belong to «Spazio Famiglia».
7. State is honest: «provided by the server» is a state of its own, never «missing».

## 3. Proposed structure

URL: canonical ids are `me-<page>` and `admin-<page>` (hyphenated, so the existing `[a-z0-9_-]` sanitising in
`features-model.js` keeps them). The area follows from the prefix; `?settings=<id>&focus=<card>` keeps its shape.

### 3.1 «Io» (everyone; entry: Settings in the sidebar / avatar menu)

| page (id) | contains (cards) | comes from |
|---|---|---|
| Profilo e aspetto (`me-profile`) | Appearance · «Conosciamoci» · Who modified my profile (my audit) | `aspetto`, `interview`, `gestisci` (member view), audit at the foot of `collegamenti` |
| Collegamenti (`me-connections`) | Google · Mail (guided; replaces the raw e-mail form for me) · GitHub · ERI Code forges · my per-user services (Nextcloud, Vikunja, media…) · read-only strip «provided by the server» | `collegamenti` minus the admin card |
| Chat e modelli (`me-chat`) | chat prefs · cloud models with **my** key | `chat`, `mymodels` |
| Notifiche e ERI proattivo (`me-notifications`) | proactive sources, budget, quiet hours, digest, places and times, weekly review · notification channels | `proattivo` |
| Telefono e app (`me-devices`) | link the app (QR, phones) · app settings | `app`, `telefono` |
| Memoria e accessi (`me-memory`) | who may read my memories · connect an agent | `memaccess` |
| Importa (`me-import`) | from another assistant · from chat exports | `importai`, `importchats` |
| Cosa funziona (`me-features`) | «from core to full», status for all; server actions appear only to admins and link to Admin | `funzioni` |
| Spazi (`me-spaces`) | my spaces, members, projects, space tools, work prefs | `spazi` minus the admin card |

### 3.2 «Amministrazione» (admins only; entry: its own item below Settings; purple header + «Admin» badge)

| page (id) | contains | comes from |
|---|---|---|
| Panoramica (`admin-overview`) | health, ingest, memories per person | `panoramica` |
| Istanza (`admin-instance`) | name, timezone, voice, STT vocabulary (models shown read-only with a link to Modelli) | `istanza` |
| Servizi (`admin-services`) | shared services as **Spazio Famiglia** · server add-ons · ingest sources · the GitHub App | `servizi`, GitHub App card of `collegamenti`, `connettori`, `sorgenti` |
| Modelli e chiavi (`admin-models`) | roles, endpoints, **server** provider keys | `modelli` |
| Persone (`admin-users`) | users, groups, assistants · **«Configura come…»** (the only entry) · audit of admin actions | `utenti`, `gestisci`, `utenti › Collegamenti di un altro utente` |
| Visibilità e permessi (`admin-visibility`) | who sees whom · all grants and agent scopes · «admins read all spaces» | `visibilita`, `accessi`, admin card of `spazi` |
| Automazioni (`admin-automations`) | cron, ingest hour, extract limits, routing, paths | `automazioni` |
| Aggiornamenti (`admin-updates`) | containers behind | `aggiornamenti` |

A member never sees the entry, the pages or their bundle (lazy `import()`); the server already refuses the data
(`403`), this removes the dead door.

### 3.3 «Configura come» and the banner (built by the other agent; this fixes the contract)

- Entry: **only** Admin › Persone › «Configura come…». The two other entry points (`utenti › Collegamenti di un altro utente`,
  `gestisci`, and the `state.user` retargeting) go away or become that entry.
- Mode: a sticky banner above everything: «Stai configurando come: [name] · ogni lettura e modifica è registrata nel suo registro · Esci».
  Orange (`--acting`), never purple (purple = admin area), always with an Exit.
- While active: only `me-*` pages, re-targeted to that person; Admin is disabled; the page title says «Collegamenti di [name]»;
  the target is passed explicitly to every handler (no `svcTargetUser`). State lives in `sessionStorage`, not `localStorage`, so a new
  session starts as the administrator.
- The top-bar switcher changes the *data lens* of tabs (Memorie, Task…), never Settings.

### 3.4 The «provided by the server» card (the pattern, one component)

Three honest states: **Collegato** (own credentials), **Da collegare** (one action needed: only then show what is
missing), **Fornito dal server** (nothing to enter; own account is an optional `<details>`). The state comes from the
integration item (`/v1/integrations`), never from comparing fields. One shared component for `connectorCard`,
`multiConnectorCard`, `catCard` and the shared path. The mock shows all three.

### 3.5 Search

One box in the Settings header (and the existing search palette gets a «Settings» source): a static index
`{page, card, keywords it/en, old ids, area}` + the connector catalog labels. Members never get Admin results. A result
opens `?settings=<page>&focus=<card>`.

### 3.6 «What changed» (for the owner)

> Le impostazioni sono ordinate per ambito. **Io**: tutto ciò che riguarda te. **Amministrazione**: solo per chi
> amministra, con un ingresso e un colore a parte. «Gestisci utenti» ora è «Persone › Configura come», con una barra
> arancione che dice per chi stai configurando. Niente è stato tolto: ogni scheda ha l'etichetta «era: …» e ogni vecchio
> link continua ad aprire la scheda giusta. «Fornito dal server» non dice più «Mancano».

Shown once, dismissible, stored per person server-side like the welcome preference.

## 4. Redirect map (every existing id keeps working)

One module `mem0-dashboard/js/settings-routes.js` (pure, no DOM) exports
`resolveSettingsLink({section, focus, isAdmin, catalogScope})` → `{page, focus, notice?}`. It replaces the alias code in
`settings-link.js`, `sistema.js` and `shell-model.js`. Data is a JSON file (`settings-routes.json`) so the tests, and later
the server, can read the same table. **Aliases are permanent**: installed APKs keep `settingsPath("proattivo")` forever.

| old id | admin lands on | member lands on | notes |
|---|---|---|---|
| `panoramica` | `admin-overview` | `me-profile` + notice | |
| `istanza` | `admin-instance` | `me-profile` + notice | |
| `servizi`, `connettori`, `sorgenti` | `admin-services` | `me-connections` (+focus) + notice | the focus connector is resolved by catalog scope |
| `modelli` | `admin-models` | `me-chat` + notice | |
| `utenti` | `admin-users` | `me-profile` + notice | |
| `visibilita` | `admin-visibility` | `me-memory` + notice | |
| `accessi` (settings) | `admin-visibility` › grants | `me-memory` + notice | the shell tab `accessi` stays → `me-memory` |
| `automazioni`, `aggiornamenti` | `admin-automations`, `admin-updates` | `me-profile` + notice | |
| `collegamenti` | `me-connections` | `me-connections` | focus below |
| `collegamenti&focus=github-app` | `admin-services` › github-app | `me-connections` › github + notice | |
| `collegamenti&focus=<connector>` | by `catalogScope`: per-user → `me-connections`, shared → `admin-services` | `me-connections` | read-only «provided by server» row for a member |
| `collegamenti&focus=google, github, forges, email` | `me-connections` | same | |
| `funzioni` | `me-features` | same | |
| `chat` | `me-chat` | same | |
| `mymodels` | `me-chat` › byok | same | |
| `proattivo` | `me-notifications` | same | |
| `telefono`, `app` | `me-devices` (› appset / app) | same | |
| `memaccess`, shell tab `accessi` | `me-memory` | same | |
| `gestisci`, shell tab `gestisci` | `admin-users` › actas | `me-profile` › audit | a member keeps their own audit log |
| `importai`, `importchats` | `me-import` | same | |
| `interview` | `me-profile` › interview | same | |
| `spazi` (+ `&space=<id>`) | `me-spaces` | same | admin card → `admin-visibility` |
| `aspetto` | `me-profile` › appearance | same | |
| stored `sb-set-section` values | resolved on read with the same table | | |
| unknown id | first `me-*` page + notice «link non riconosciuto» | same | never silent |

Rules: (1) a role-restricted target never falls back silently; it lands on the nearest «Io» page with a notice that says why;
(2) `focus` survives every redirect and is resolved by connector scope at runtime; (3) emitters (server, apps, notifications)
may keep sending old ids forever, and may switch to canonical ones after the resolver is deployed, since the browser
resolves them; (4) the apps' hard-coded labels («Impostazioni › Collegamenti») stay valid as free text.

## 5. Tests that guard the map

1. **Coverage.** Parse `SECTIONS` from `sistema.js` (+ `SECTION_ALIASES`, shell `ALIASES`, `SETTINGS_ALIASES`) and assert every id
   has a row in `settings-routes.json`. Adding a section without a mapping, or deleting a row, fails: this enforces «never delete, only move».
2. **Emitter scan.** A Node test greps the repo for the literal ids in `settings=`, `settingsPath("`, `WebLink(web, "`, `_settings("`,
   `SECTION = {`, `sb-set-section` and `deep_link`, and asserts each is in the JSON. A new emitter with an unknown id fails CI.
3. **Resolver unit tests** per role: every row, every focus above, member-to-admin notice, unknown id, stored values.
4. **Landing e2e** (the smoke test of §8, fixture mode, both personas): open every old link and assert the landing page, the focused card, and no errors.
5. **«Me is me»:** a lint that forbids `state.user` in `me-*` modules, plus an e2e that switches the top-bar user and checks that
   `me-connections` still shows the person's own name and no acting banner.
6. **Provided-by-server:** a unit test per card builder: `state=provided_by_server` plus a non-empty `missing` must never print «Mancano».
7. **Parity:** the existing `settings-link.test.mjs` expectation «unknown id → null» is replaced by «unknown id → notice».

## 6. Migration plan (small PRs, in this order)

| # | PR | size | risk | why this order |
|---|---|---|---|---|
| 1 | `settings-routes.js` + JSON + tests 1-3, 7; `parseSettingsLink`/`sistema.js` use it; **accepts every existing id**. No visible UI change | S | low | fixes D1 now (ERI Brain links work again) and creates the safety net |
| 2 | Smoke test in CI (fixture, 2 personas) + post-deploy live run; guard for `multiConnectorCard` and the shared path (test 6) | S | low | catches the next «is not defined» before the owner does; closes D4 |
| 3 | «Me is me»: drop `state.user` retargeting and `svcTargetUser` (pass the target explicitly); test 5 | M | medium | land after `feat/admin-enter-as`, which provides the replacement entry point (D2, D3) |
| 4 | Split `sistema.js` into `settings-me.js` / `settings-admin.js` / shared card components; no visible change | M | medium | pure refactor under the smoke test; unblocks 5 and 6 |
| 5 | The «Io» area: 9 pages (merge `chat+mymodels`, `app+telefono`, `importai+importchats`, `aspetto+interview+audit` as cards in one page; nothing deleted); canonical ids | M | medium | additive: old ids alias in |
| 6 | The «Amministrazione» area: own entry, purple header and badge, 8 pages, lazy bundle; `gestisci` and `utenti › other user` fold into «Persone» | M | medium-high | biggest visible change; ship behind a flag for a day |
| 7 | Search + the single «provided by the server» card component | S | low | |
| 8 | Emitters switch to canonical ids (`integrations.py SECTION`, `features.py`, `google_worker.py`); apps' labels at their next release | S | low | optional and last: old ids work forever |
| 9 | «Cosa è cambiato» note, it/en strings, SPEC section | S | low | |

## 7. CI guard: what runs where

`docs/design/assets/settings-ia/settings_smoke.py` (rewritten from the prototype; the old one reported OK for everything).

- **Drives the page for real**: seeds `sb-tab=sistema` and `sb-set-section=<id>`, waits for the spinner to disappear (selector-based, the real
  nginx CSP forbids string `eval`), asserts the **active** nav button is the requested one, and fails on console errors,
  uncaught exceptions, a `.empty.settings-err` box, or the texts «Errore nel caricamento» / «is not defined» / «Cannot read prop».
- Section ids come from `SECTIONS` in `sistema.js`, so a new section is covered automatically.
- **`--mode fixture`** (CI, hermetic): serves `mem0-dashboard/` itself and answers `/api/**` from fixtures; two personas (admin, member);
  the member run also asserts no admin section is in the strip. Validated: against the parent of #462 it fails on
  `collegamenti` («renderMailConnect is not defined») and `interview` («renderInterview is not defined»); against `main` it is green for both personas.
- **`--mode live`** (post-deploy): same checks against the real install through its authenticated edge (`--header` carries the identity;
  without it chat/proattivo/telefono report «no verified identity»). It **skips `gestisci` and `utenti`** by default, because for an
  administrator they read another person's services and the server records each read in that person's audit log (`--allow-audit-reads` to override).
- **Where to wire it:** (a) a `settings-smoke` job in `tests.yml`, running when `mem0-dashboard/**` changes, with the browser-agent image
  (`docker run --entrypoint python3 …`), ~1 min, fixture mode for both personas; Playwright is not in `requirements-ci.lock`, so the image
  avoids adding a dependency; (b) the post-deploy checklist runs live mode and notifies the administrator channel on failure (no auto-rollback).
- Known gaps, listed in the script: `spazi` is feature-flag gated and needs a fixture; fixtures return `{}` for unknown routes, so a
  render that needs rich data is covered only as far as the fixtures go (extend them when a section grows).

## 8. Open questions for the owner

1. **«Funzioni»**: keep it under «Io» (status for everyone, actions only for admins), as proposed, or move it fully to Admin?
2. **«Conosciamoci»** under Profile, or with the imports?
3. **Models**: OK to show model roles only in Admin › Modelli (and read-only in Istanza)?
4. **Top-bar user switcher**: OK that it never changes Settings, only the data tabs?
5. **Admin colour**: purple as in the mock, or another? Should the apps show an «Admin» hint at all (they only read)?
6. **«Spazio Famiglia»**: may any member edit the family-shared services, or only administrators (as today)?
7. **Redacted mail**: in «Configura come», should the administrator keep seeing a member's mailbox addresses redacted?
8. **Spazi** under «Io», or fold it into the work area (the `altro` tab already has members/forges/accounts/folders/agents per space)?
