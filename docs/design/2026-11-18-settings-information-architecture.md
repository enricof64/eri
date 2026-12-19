# Settings: an information architecture by scope (Me / Admin)

- Status: **proposed, v2 (owner decisions of 2026-11-18 applied: at most 6 Me pages and 4 Admin pages, condensed cards, first-run onboarding)**; 2026-11-18
- Grounded in `main` at `0b8502f9` (`726b38e51`). Every line number below is from that commit.
- Companion files: `docs/design/assets/settings-ia/settings-ia-mock.html` (clickable, phone + desktop, light + dark)
  and `mem0-dashboard/tests/smoke/settings_smoke.py` (the headless smoke test of §7, see `docs/dev/settings-smoke.md`).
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

- **Io** (tutti, **6 pagine**): Profilo e aspetto · Collegamenti e stato · Chat e modelli · Notifiche e ERI proattivo ·
  App e dispositivi · Memoria, accessi e spazi.
- **Amministrazione** (solo admin, ingresso e colore viola propri, **4 pagine**): Panoramica e aggiornamenti · Servizi e
  automazioni · Modelli e istanza · Persone e accessi.
- **Schede condensate**: ogni scheda è una riga con lo stato («Collegato · 2 account», «Fornito dal server», «Da fare»),
  si apre al tocco; le spiegazioni stanno dietro un «?».
- **Primo accesso**: «Conosciamoci» e l'importazione dalle altre AI diventano un percorso a schermo intero, una volta per
  persona, saltabile e riprendibile (§9); poi restano solo in Profilo › «Rifai l'introduzione».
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
| `interview` (Conosciamoci) | Personale | both | ME | short interview (`interview.js`) | memories | onboarding trio | was «not defined» before `726b38e51` |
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
`connectorCard` was fixed in `726b38e51` (`serverProvided` guard, `:699-700`). **Possibly still open (read from the code, not reproduced; verify in PR 2):** `multiConnectorCard`
computes `missing` per instance without the guard (`:808-813`); only `email` is `multi` in the catalog and it is filtered out of a
person's own page, so it can only show in the admin / acting views. `renderSharedConnectors` builds `connectorCard` with no integration
item (`:1460`): for an administrator configuring the server service «Mancano» may even be legitimate, the defect is the missing
`provided_by_server` distinction when the same card is shown to a member.

**D5. Same thing, several places; same word, several meanings.**
Telefono e app vs Collega l'app; Accessi vs Accessi alle memorie vs Visibilità (and the shell tab `accessi` means a
third thing); models in Istanza, Modelli, I miei modelli and Chat; three import/onboarding sections; the GitHub App card
(admin) inside the member's «mine» page; «Amministrazione del server» inside Spazi. Plus **the alias logic exists in
nine places** (§1.3), and was already wrong in one (D1). Before `726b38e51`, `collegamenti` threw «renderMailConnect is not
defined» and `interview` «renderInterview is not defined» (reproduced with the new smoke test against the parent of `726b38e51`).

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

## 3. Proposed structure (v2: as few pages as possible)

**Owner decision, 2026-11-18:** at most **6 pages in «Me»** and **4 in «Admin»**, condensed cards, one list on the phone
and two columns on the web. Pages are merged aggressively; the 23 old sections become **cards** (collapsed by default)
or are folded into one of the pages. Nothing is deleted: every card keeps an «era: …» provenance in the mock and every old id still resolves (§4).

URL: canonical ids are `me-<page>` and `admin-<page>`; `?settings=<id>&focus=<card>` keeps its shape.

### 3.1 «Me» (everyone, 6 pages)

| page (id) | cards (one line each when collapsed) | comes from |
|---|---|---|
| Profile & appearance (`me-profile`) | Appearance · Introduction («Redo the introduction») · Who changed my profile | `aspetto`, `interview`, `importai`, `importchats` (now the onboarding flow, §9), member view of `gestisci` |
| Connections & status (`me-connections`) | What works (from core to full) · Google · Mail (guided) · GitHub and forges · my per-user services · «Provided by the server» rows · Access log | `collegamenti` minus the admin card, `funzioni` |
| Chat & models (`me-chat`) | Chat preferences · Models available to me (read-only) · My own keys | `chat`, `mymodels` |
| Notifications & proactive (`me-notifications`) | What ERI does by itself · Places and times · Weekly review | `proattivo` |
| App & devices (`me-devices`) | Link the app (QR, phones) · App settings | `app`, `telefono` |
| Memory, access & spaces (`me-memory`) | Who can read my memories · Spaces (only with spaces on) | `memaccess`, `spazi` minus the admin card |

### 3.2 «Admin» (administrators only, 4 pages; own entry, purple header and «Admin» badge)

| page (id) | cards | comes from |
|---|---|---|
| Overview & updates (`admin-overview`) | Health · Updates | `panoramica`, `aggiornamenti` |
| Services & automations (`admin-services`) | Shared services (**Family space**) · Server add-ons · Automations (the GitHub App card stays in Connections for administrators until `renderCollegamenti` is split) | `servizi`, `connettori`, `sorgenti`, GitHub App card, `automazioni` |
| Models & instance (`admin-models`) | Model roles and server keys (the **only** place models are edited) · Instance (name, timezone, voice, STT) | `modelli`, `istanza` |
| People & access (`admin-people`) | People and groups · Configure as… · Who sees whom (visibility, grants, agent scopes, admins read spaces) · Onboarding reset | `utenti`, `gestisci`, `visibilita`, `accessi`, admin card of `spazi` |

A member never sees the entry, the pages or their bundle (lazy `import()`); the server already refuses the data (`403`).

### 3.3 The condensed card (one component)

- **Collapsed (default):** title on the left, one-line state pill on the right (`Connected · 2 accounts`, `Provided by the server`,
  `Needs action`, `Off`), 56 px high, whole row is the button (`aria-expanded`). Nothing else is printed.
- **Expanded:** the controls only. Explanatory text lives behind a «?» button (48 px target, popover), never inline.
- **Deep link:** `?settings=<page>&focus=<card>` opens the page, expands that card and flashes it (as today).
- **Phone:** list of pages with a one-line summary, then page, then back; sticky header, targets at least 48 px, one column, no horizontal scroll, search on top.
- **Web:** two columns (page list at the left, page at the right); same cards.
- **States are honest:** `Connected` (own credentials), `Needs action` (only then the missing part is shown), `Provided by the server` (nothing to enter; own account is an optional section). The state comes from the integration item (`/v1/integrations`), never from comparing fields.
- **Tokens:** the dashboard's own design tokens; the admin colour is the purple `--admin`.

### 3.4 «Configure as» (built on `feat/admin-enter-as-banner`)

Entry only **Admin › People › Configure as…**; sticky orange banner (`--acting`), only `me-*` pages re-targeted, Admin disabled, state in `sessionStorage`,
mail addresses masked. The top-bar user selector changes the data lens of Memories/Tasks, **never Settings**.

### 3.5 Search

One box at the top of the list; a static index `{page, card, keywords it/en, old ids, area}` + connector labels. Members never get Admin results. A result opens `?settings=<page>&focus=<card>`.

### 3.6 «What changed»

Shown once, dismissible, stored per person server-side: «Settings are now six pages. Admin tools have their own purple area. Nothing was removed: every card says where it used to be.»

## 4. Redirect map (every existing id keeps working)

One pure module `mem0-dashboard/js/settings-routes.js` (table tested equal to `settings-routes.json`) exports
`resolveSettingsLink({section, focus, isAdmin})` → `{page, card, legacy, notice?}`. `legacy` is the section id the *current* strip understands, so the table
can ship before the new pages exist (PR 1) and the new pages later only switch which field the UI reads. **Aliases are permanent.**

| old id | admin lands on | member lands on | notes |
|---|---|---|---|
| `panoramica` | `admin-overview` | `me-profile` + notice | |
| `aggiornamenti` | `admin-overview` › updates | `me-profile` + notice | |
| `istanza` | `admin-models` › instance | `me-profile` + notice | |
| `modelli` | `admin-models` | `me-chat` + notice | |
| `servizi`, `connettori`, `sorgenti` | `admin-services` | `me-connections` + notice | focus connector resolved by catalog scope |
| `automazioni` | `admin-services` › automations | `me-profile` + notice | |
| `utenti`, `visibilita`, `accessi` (settings) | `admin-people` | `me-memory` (visibilita, accessi) or `me-profile` (utenti) + notice | shell tab `accessi` stays → `me-memory` |
| `gestisci`, shell tab `gestisci` | `admin-people` › actas | `me-profile` › audit | |
| `collegamenti` (+ focus `google, github, forges, email, <connector>`) | `me-connections` | same | shared connector focus: admin → `admin-services` |
| `collegamenti&focus=github-app` | `me-connections` › connections (the GitHub App card stays in the Connections renderer for administrators until it is split out) | `me-connections` + notice | |
| `funzioni` | `me-connections` › status | same | |
| `chat` / `mymodels` | `me-chat` / `me-chat` › keys | same | |
| `proattivo` | `me-notifications` | same | |
| `telefono`, `app` | `me-devices` | same | |
| `memaccess`, shell tab `accessi` | `me-memory` | same | |
| `spazi` (+ `&space=<id>`) | `me-memory` › spaces | same | admin card → `admin-people` |
| `aspetto` | `me-profile` › appearance | same | |
| `interview`, `importai`, `importchats` | `me-profile` › introduction | same | open the matching onboarding step (§9) |
| stored `sb-set-section` | resolved with the same table | | |
| unknown id | first `me-*` page + notice «link not recognised» | same | never silent |

Rules: (1) a role-restricted target never falls back silently: nearest «Me» page plus a notice; (2) `focus` survives every redirect; (3) emitters
(server, apps, notifications) keep sending old ids forever; (4) the parser runs at boot **before** `/v1/me`, so the URL step only maps to the
role-independent `legacy` id and the role-dependent step happens inside the settings page.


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

## 6. Migration plan (small PRs; those touching `sistema.js` wait for `451cd8997`)

| # | PR | touches `sistema.js` | why this order |
|---|---|---|---|
| 0 | this design v2 + mock v2 (the owner approves the structure by looking at the mock) | no | |
| 1 | `settings-routes.js` + JSON + tests; `parseSettingsLink` accepts every id (repairs the silently dropped `?settings=`) | no | fixes D1 now |
| 2 | headless smoke test in CI (fixture: admin + member) + post-deploy live mode | no | the net for everything below |
| 3 | onboarding state (server, no migration) + first-run flow (new files, §9) | no | independent of the strip |
| 4 | after `451cd8997` merges and main is merged: split `sistema.js` into per-page modules + the condensed card component | yes | pure refactor under the smoke test |
| 5 | new Me (6) and Admin (4) pages behind a flag (`localStorage sb-set-v2`); **the new layout is the default since 2026-11-18** (no value stored → new). The classic layout is kept and reachable with «Back to classic settings» in the new one (sets `sb-set-v2=0`) and «Switch to the new settings» in the classic one (sets `1`). Implemented as `tabs/settings-shell.js` + `settings-pages-model.js`: each card expands into the existing renderer of its old section, nothing is rewritten | yes | old ids alias in |
| 6 | cleanup: remove the legacy strip and the dead alias code; emitters may switch to canonical ids | yes | last |

The onboarding state needs **no migration** (existing row, new `flow` key), so PR 3 has no manual production step.


## 7. CI guard: what runs where

`mem0-dashboard/tests/smoke/settings_smoke.py` (rewritten from the prototype; the old one reported OK for everything).

- **Drives the page for real**: seeds `sb-tab=sistema` and `sb-set-section=<id>`, waits for the spinner to disappear (selector-based, the real
  nginx CSP forbids string `eval`), asserts the **active** nav button is the requested one, and fails on console errors,
  uncaught exceptions, a `.empty.settings-err` box, or the texts «Errore nel caricamento» / «is not defined» / «Cannot read prop».
- Section ids come from `SECTIONS` in `sistema.js`, so a new section is covered automatically.
- **`--mode fixture`** (CI, hermetic): serves `mem0-dashboard/` itself and answers `/api/**` from fixtures; two personas (admin, member);
  the member run also asserts no admin section is in the strip. Validated: against the parent of `726b38e51` it fails on
  `collegamenti` («renderMailConnect is not defined») and `interview` («renderInterview is not defined»); against `main` it is green for both personas.
- **`--mode live`** (post-deploy): same checks against the real install through its authenticated edge (`--header` carries the identity;
  without it chat/proattivo/telefono report «no verified identity»). It **skips `gestisci` and `utenti`** by default, because for an
  administrator they read another person's services and the server records each read in that person's audit log (`--allow-audit-reads` to override).
- **Where to wire it:** (a) a `settings-smoke` job in `tests.yml`, running when `mem0-dashboard/**` changes, with the browser-agent image
  (`docker run --entrypoint python3 …`), ~1 min, fixture mode for both personas; Playwright is not in `requirements-ci.lock`, so the image
  avoids adding a dependency; (b) the post-deploy checklist runs live mode and notifies the administrator channel on failure (no auto-rollback).
- Known gaps, listed in the script: `spazi` is feature-flag gated and needs a fixture; fixtures return `{}` for unknown routes, so a
  render that needs rich data is covered only as far as the fixtures go (extend them when a section grows).

## 8. Open questions: decided by the owner (2026-11-18)

1. Feature status under «Me» (card in Connections), admin actions in Admin. 2. «Conosciamoci» becomes the first-run flow (§9), reachable from Profile.
3. Models are edited only in Admin › Models and are read-only elsewhere. 4. The top-bar user selector never changes Settings.
5. Admin colour purple. 6. Shared family services are admin-only. 7. An administrator sees mail addresses masked.
8. Spaces: a collapsible card inside «Memory, access & spaces» (spaces are an access scope), the admin card in «People & access».

## 9. First-run onboarding (Conosciamoci + import become a flow, not Settings items)

**What:** a skippable, resumable, full-screen flow shown **once per person at the first sign-in** (every new person of the same server, not just the first). Steps:
(a) *Get to know each other*: a few questions (reuses `interview-model.js`); (b) *Bring your memories* at the end: upload the exports of other assistants,
ERI builds its own memories from everything provided (reuses `import-ai-model.js` / `import-chats-model.js`; progress shown; processing runs in the background and **never blocks** using ERI);
(c) *Connect the useful things* (optional): the 2-3 most useful connections (calendar, mailbox, phone app) as **links** to the real pages, not forms.

**State (server, per person):** the per-person onboarding row that already exists (`GET/PUT /v1/me/onboarding`, SPEC 220) with its own `flow = {status, step}` (the row's `status` is also written by the interview and the welcome card, so it cannot mean «the flow is finished»); absent = new = due. **No new table and no migration.** The verified identity comes from the proxy header, never from the body. `POST /v1/users/{user}/onboarding/reset` is admin-only and **only removes `flow`** (an administrator never fills it for a person; a member resetting anyone gets 403; an administrator acting as a person is refused on PUT and the flow does not open in that session). All writes are idempotent. Existing people count as new: each sees it once after deploy and can Skip. SPEC 370.

**After done or skipped:** it disappears from the main Settings; the one quiet place is **Profile › Introduction › «Redo the introduction»**. Old ids `interview`, `importai`, `importchats` land there and open the matching step. Apps open the web flow by link.
