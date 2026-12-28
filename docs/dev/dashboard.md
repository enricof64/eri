# Dashboard (web UI) development

`eri-brain-dashboard/` is the web UI and the edge reverse proxy. It is plain HTML,
CSS and **native ES modules**, served by nginx. There is **no build step**: no
`package.json`, no bundler, no `node_modules`, no CDN. What is in the repo is
what the browser loads.

## Layout

```
eri-brain-dashboard/
├── index.html
├── js/
│   ├── app.js          # shell: NAV, routing, lazy tab loading (NO top-level await)
│   ├── api.js          # api(path, {method, body}) → eri-brain-api via /api, RAG via /rag
│   ├── ui.js           # escHtml(), empty(), small helpers
│   ├── i18n.js         # t(), n(), d(), setLang() — a leaf module: imports NOTHING
│   ├── tabs/<id>.js    # one module per tab: export init(el), refresh()
│   └── chat/*.js       # the assistant chat (brain-assist via /assist)
├── css/  fonts/  icons/  vendor/      # vendor = d3, leaflet, qrcode… (self-hosted, no CDN)
├── locales/en.json  locales/it.json   # GENERATED from i18n/src (node scripts/i18n-generate.mjs)
├── nginx.conf          # rendered with envsubst at start (explicit variable whitelist)
├── Dockerfile          # FROM nginx:alpine, build context = repo root
└── tests/*.test.mjs    # node:test, zero dependencies
```

nginx listens on **8769**, the LAN port with no per-person identity (it acts as the primary person, not as an administrator, unless `BRAIN_LAN_NARROW=0`), and
**8770**, which is reachable only through oauth2-proxy and believes
`X-Forwarded-Email`. It proxies:

- `/api/` to eri-brain-api;
- `/rag/` to eri-rag-api;
- `/assist/` to brain-assist.

The `/assist/` route is **an explicit allowlist regex** of brain-assist paths.
A new endpoint that the browser calls must be added to it, or it returns 404.
Internal endpoints (`/api/v1/internal/`, RAG job routes) are blocked on purpose.

## Adding a tab

1. **Register it.** Add an item to the right group of `NAV` in `js/app.js`:

   ```js
   { id: 'dispensa', icon: '▣', mobile: 'sheet' },   // mobile: 'nav' (bottom bar) or 'sheet'
   ```

   Tab ids are Italian, and they stay that way: they key `localStorage`, the
   import path and the locale keys.
2. **Create the module.** Add `js/tabs/dispensa.js`. The smallest valid module
   is `js/tabs/_stub.js`; the reference for an i18n-clean tab is
   `js/tabs/cerca.js`.

   ```js
   import { api } from '../api.js';
   import { escHtml, empty } from '../ui.js';
   import { t } from '../i18n.js';

   let root;
   export async function init(el) { root = el; await refresh(); }
   export async function refresh() {
     const items = await api('/v1/pantry');
     root.innerHTML = items.length
       ? `<ul>${items.map(i => `<li>${escHtml(i.name)}</li>`).join('')}</ul>`
       : empty(t('tab.dispensa.empty'));
   }
   ```

   `app.js` loads the module lazily (`import('./tabs/<id>.js')`) the first
   time the tab opens.
3. **Strings.** Add `nav.tab.dispensa` and every `tab.dispensa.*` key to
   `i18n/src/en/web.json` (the reference) and translate them in `i18n/src/it/web.json`,
   then run `node scripts/i18n-generate.mjs`: `locales/*.json` is generated, never edited by hand.
4. **Logic.** Put any non-trivial logic in a pure module (`js/tabs/<id>-model.js`
   or `js/chat/<x>.js`) and test it in `tests/<x>.test.mjs`. Existing examples
   are `aggiornamenti-model.js`, `paid-models-model.js` and
   `code-forges-model.js`.

## Settings: Transformations

Settings > Admin > Services & automations > **Transformations** (`js/tabs/transformations.js`, pure part `transformations-model.js`)
manages the named prompts of eri-brain-api `/v1/transformations`: create and edit (a prompt must contain `{text}`; `{title}` is the
document title), switch on or off, delete, read the stored results, and apply one to a document by its id. The document view of the
Documents (RAG) tab also offers "Transform this document" with the enabled transformations. The routes are owner only
(`require_owner`): anyone else gets a plain explanation. A stored result is returned again unless **Redo** is ticked. No nginx change:
`/api/` already proxies eri-brain-api.

## Lavoro (work spaces)

In a work space the shell switches to Lavoro's sections (`js/shell-model.js`
`WORK_NAV`): `js/tabs/lavoro.js`, `progetti.js`, `ticket.js`, `altro.js`, with
the shared pieces in `js/work/` (`api.js` the calls, `model.js` the pure rules
tested in `tests/work.test.mjs`, `ui.js` cards and rows, `ticket-ui.js` the
ticket drawer). SPEC §80 lists what each page reads.

## Icons and fonts

- Fonts are self-hosted in `fonts/` (Geist, Geist Mono, Material Symbols
  Rounded); `css/fonts.css` says where each comes from.
- Icons are Material Symbols names: `icon('search')` from `js/icons.js`
  (re-exported by `js/ui.js`), or `<span class="ms" aria-hidden="true">search</span>`
  in `index.html`. The font is a **subset**: a new icon goes into
  `fonts/material-symbols.txt`, then `node scripts/fetch-dashboard-fonts.mjs icons`
  regenerates the woff2. `tests/icons.test.mjs` fails on an icon missing from
  the list.
- Colours are the tokens of `css/tokens.css` (`--bg`, `--s1…3`, `--line`,
  `--t1…3`, the tones `--amber --lilac --aqua --rose`). The UI is monochrome:
  colour comes from the ERI orb and from small dots and badges.

## i18n

The full rules are in [`docs/i18n.md`](../i18n.md). The essentials:

- **Interface text is localised; user content never is.**
- Keys have the form `<namespace>.<area>.<name>`, with these namespaces:
  `app.`, `nav.`, `common.`, `tab.<id>.`, `layer.`, `user.kind.` and
  `connector.<key>.*`.
  - Connector English lives in the backend catalog, and the linter exempts
    it.
  - Placeholders are written `{name}`.
  - Plurals use the suffixes `_one` / `_other`.
- `t()` is synchronous. `i18n.js` must stay a leaf module that imports
  nothing. An import there brings back a circular-import deadlock that shows a
  blank page with no console error.
- **Adding a language:**
  1. Copy `en.json` to `<lang>.json`.
  2. Translate the values only.
  3. Add one line to `AVAILABLE` in `i18n.js`.
  4. Run `node scripts/i18n-lint.mjs`.
- **Status of the conversion.** It is partial: the shell and some tabs use
  `t()`, while many older tabs still contain Italian literals. When you touch
  a tab, converting its strings is welcome. Do it in a separate commit.

## Checks (as CI runs them)

```bash
node scripts/i18n-lint.mjs                 # errors: key used in code but missing from en.json, bad JSON,
                                           # placeholder mismatch, incomplete plurals; --strict for warnings
node scripts/ui-lint.mjs                   # see below
node --test eri-brain-dashboard/tests/*.test.mjs
```

These need Node ≥ 22: the tests import `.js` ES modules without a
`package.json`.

`ui-lint.mjs` has two kinds of rule:

- **Invariants**, which fail immediately:
  - no top-level `await` in `js/app.js`;
  - no `import` in `js/i18n.js`.
- **Ratchets**, counted against `scripts/ui-lint-baseline.json` and failing
  only when a count **rises**:
  - external URLs in `js/` (no CDNs);
  - hard-coded colours (`#rrggbb`, `rgba()`) in `js/tabs/`. Use the CSS
    variables instead.
  - `${…}` interpolated into markup without `escHtml()` or `t()`.

If you lowered a count by cleaning up, run `node scripts/ui-lint.mjs --update`
and commit the new baseline. Lowering the baseline is a decision, not a side
effect.

## Running it while you develop

- **Fastest.** Serve the static files against a running instance. The page
  needs the nginx proxy paths (`/api`, `/rag`, `/assist`), so the simplest
  setup is to run the `eri-brain-dashboard` container itself.
- **`docker-compose.dev.yml`** is an overlay that bind-mounts code over the
  published images:

  ```bash
  docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d eri-brain-dashboard
  ```

  As committed, its paths are absolute and point to the original author's
  server layout. Adapt the bind-mount sources to your clone before you use it,
  and do not commit your own paths. Remember two things:
  - Compose **concatenates** `volumes:` lists.
  - While the overlay is active, `docker inspect` still shows the image tag,
    even though the code is served from disk.
- **Production.** The production image copies `index.html`, `js`, `css`,
  `icons`, `locales`, `vendor` and `fonts`. A new top-level folder must be
  added to the `Dockerfile`. The entry in `.github/images.json` already
  watches the whole `eri-brain-dashboard` directory.

## Security notes specific to the UI

- **Escape interpolations.** Everything interpolated into HTML goes through
  `escHtml()`. Markdown from the model goes through the chat's renderer
  (`js/chat/markdown.js`, which is tested). Never assign raw model output to
  `innerHTML`.
- **No secrets in the browser.** Tokens are injected by nginx on the server
  side (`envsubst` whitelist in the `Dockerfile`).
- **Port 8769 has no identity** (it acts as the primary person; an administrator only with `BRAIN_LAN_NARROW=0`). Do not add per-person behaviour that relies on it.
  Identity exists only on port 8770.

## ERI Finance page (`finance.html`)

The new Finance UI is a page of its own, like `files.html`: `finance.html` + `js/finance-app/*` + `css/finance-app.css`.
Still plain ES modules, **no build step** (same reasons as above: what is in the repo is what the browser loads, the CSP
stays `script-src 'self'`, the tests are `node --test`). It reads the same `/v1/finance/view/*` contract as the Finance tab
(`js/finance/contract.js`, `client.js`), and the classic views stay reachable under `#/legacy`.

- `fmt.js` is the one place every amount is formatted: with "hide amounts" on it returns a mask, so no value is left in
  the DOM text, an `aria-label` or a chart axis (the blur class is only the look). Pure modules (`router`, `palette`,
  `prefs`, `fmt`, `states`, `shell` builders, and from the next step `chart`, `model`) have node tests; `interact.js`,
  `app.js` and the palette's DOM part are covered by the browser smoke test.
- Colours are CSS classes backed by the `--fa-*` tokens of `finance-app.css` (light, dark, high contrast); never a
  literal in JS. Nothing sensitive is stored: three words (`hidden`, `person`, `range`) in session/local storage.
- Smoke test, on the demo fixtures only (invented data, `?finance-demo=1` on localhost): `scripts/finance-ui-smoke.py`
  (header of the file has the `docker run` line; Playwright is in the `browser-agent` image). It checks no console
  errors, no horizontal scroll, no amount in the DOM while hidden, the palette by keyboard, and, when you mount an
  `axe.min.js`, no serious axe violation. axe-core (MPL-2.0) is test tooling you mount, never vendored here.

## ERI Mail page (`mail.html`)

The new Mail client is a page of its own, like `finance.html`: `mail.html` + `js/mail-app/*` + `css/mail-app.css` (prefix `ma-`).
Plain ES modules, no build step. It talks to the same `/assist/v1/mail/…` contract as the classic Posta section
(`js/mail/client.js`); the classic page stays reachable under `#/legacy` until the new client covers every item of the
«nothing removed» map. The mail core behind the contract may change language: the page depends only on the HTTP contract.

- `source.js` is the ONE data interface the screens call. The live backend fans the existing per-mailbox routes out into a
  unified inbox with a composite cursor; the demo backend (`fixtures.js`, invented mail, localhost + `?mail-demo=1` only)
  is what the tests and the smoke test use. When the core publishes cross-mailbox list/search routes, only `list` and
  `search` of `source.js` change.
- Privacy: the hash holds a destination and two opaque ids, never a search text or a filter; storage holds look words only
  (density, split, shortcuts on/off); «hide» masks sender and subject in the DOM text, not only with a blur.
- Single-key shortcuts have an off switch (WCAG 2.1.4); Ctrl/Cmd+K and Esc always work; nothing fires while typing in a field.
- Writes follow the account: a read-only account (or the operator switch off) shows the reason instead of a broken button.
- Smoke test: `scripts/mail-ui-smoke.py` (the `docker run` line is in its header; same image and conventions as the Finance one).

## Contacts: "What the brain knows"

The card lists only memories that are really about the contact (`js/tabs/crm-know-model.js`, pure and unit-tested):

1. Linked first: a memory carrying the contact id (`metadata.contact_id` / `person_id`, or a `contact:<id>` tag).
2. Otherwise the whole name as a phrase with word boundaries (full name, first + last in either order, or the alias), case and accent blind; a multi-word name may also match when all of its distinctive tokens appear.
3. Tidy: a stub with no value ("Residence of X") is dropped, "Label of X: value" is shown as "Label: value", near-duplicates collapse. Identity-document facts (residence, birth date and place, citizenship, ID expiry, tax and ID numbers) never appear in the list: they sit in one collapsed "Identity data" row on the owner's own card (`is_self`) and are hidden for every other contact. The birth date belongs in the Birthday field.
4. A name token (first, last or nickname) carried by two or more contacts never matches by itself, in either direction: a memory saying only "Nova" attaches to no "Nova"; only the full name, a unique alias or an explicit link does. The index is built once per loaded contact list.
5. A token never counts on its own when it is a stop word, a number, a generic trade/street/place word, a city of the contact's own addresses, or it occurs in more than 20 of the fetched candidates. A single-word name only matches for a person, not for a business.

Rows are ranked (linked, longer phrase, token match, then search order), capped at 5 with "Show more", and an empty result shows "Nothing recorded about this contact yet". The role / organisation is the first line. Notes, interactions and reminders keep their own sections below.

The phone "What ERI knows" card does not search memories by name: it reads the CRM person card and open tasks. Its task matching (`assist/calls.py::_mentions`) follows the same whole-name rule.

## Note: trash, shared with me, export and import, sharing

The **More** button next to "New note" opens a pane (`js/tabs/note-extras.js`, pure part `note-extras-model.js`) with three parts:

- **Trash**: `GET /v1/notes/trash`, **Restore** (`POST .../trash/<item>/restore`), **Delete for good** and **Empty the trash** (`DELETE`). The item id is
  one path segment the server shapes (Nextcloud file names, or `<id>.d<time>` on ERI's stores). A restore reloads the list.
- **Shared with me**: `GET /v1/notes/shared`, read only, each note by its Files item id.
- **Export and import**: only on ERI's own store (`backend: internal`). Export downloads the vault `.zip`; import first runs the dry run
  (`POST /v1/notes/import?apply=false`) and shows the counts, then **Import now** repeats it with `apply=true`. The proxy limit for the upload is 60 MB.

Sharing one note ("Share" in the note's header) exists only on the ERI Files store: `GET/POST /v1/notes/<id>/shares`, `DELETE .../shares/<member>`.
The nginx entries ride in the allowlist block that also carries Crews (the main block is at nginx's 4096-byte limit).
## Memorie: "Guesses about you" (beliefs)

`js/tabs/memory-beliefs.js` (pure part `memory-beliefs-model.js`) is a section of the Memorie tab, mounted by `memorie.js`. It lists
`GET /v1/beliefs?user_id=`: inferences the nightly reflect step made from stored memories, each shown as a **guess** with how sure it is
(three words, never a number) and how many memories it rests on. **It is true** calls `POST /v1/beliefs/<id>/confirm` and turns it into
an ordinary confirmed fact (the memory list reloads); **Not true** calls `.../reject`, which archives it with a tombstone so the same idea
is not proposed again. The routes answer `status: "disabled"` unless `BRAIN_BELIEFS_ENABLED` is on in eri-brain-api; the section then draws
nothing. No nginx change: `/api/` already proxies eri-brain-api.
