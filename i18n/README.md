# i18n — central translation source

This folder is the future single source of truth for every user-visible string
in ERI. Design and rationale:
[`docs/design/2026-11-18-centralized-i18n-community.md`](../docs/design/2026-11-18-centralized-i18n-community.md).
Today (phase 0) it holds the web catalogs; Android, backend and desktop follow.

## Layout

```
i18n/
  config.json              source language, domains, language status
  baseline.json            grandfathered legacy problems (ratchet, only shrinks)
  legacy/web-order.json    top-level key order of the generated web catalogs
  src/<lang>/<domain>.json one flat map per language and domain
```

## Phase 0 workflow (current)

The web dashboard still reads `eri-brain-dashboard/locales/{en,it}.json`; those files
do not move and their content does not change. The new files are derived:

```
eri-brain-dashboard/locales/*.json  --import-->  i18n/src/  --generate-->  eri-brain-dashboard/locales/*.json
```

1. Edit `eri-brain-dashboard/locales/*.json` as before (it is still the edit point).
2. `node scripts/i18n-import.mjs` re-imports into `i18n/src`. It is idempotent
   and can be re-run after any merge; `context` notes you added are kept.
3. `node scripts/i18n-generate.mjs --roundtrip` proves the generator reproduces
   the current locales byte for byte (CI runs it); `--check` compares the
   committed `i18n/src` against them.
4. `node scripts/i18n-check.mjs` validates the catalogs (see below).

When the generator becomes the edit point (phase 1), step 1 flips: you edit
`i18n/src` and run `node scripts/i18n-generate.mjs`.

## File format

`i18n/src/<lang>/<domain>.json` is a flat JSON map. Each value is either a plain
ICU MessageFormat string, or an object with a translator note:

```json
{
  "task.reminder.title": {
    "text": "{count, plural, one {# task due today} other {# tasks due today}}",
    "context": "Notification title, shown on the lock screen"
  },
  "app.boot_failed": "Startup failed: {message}"
}
```

- Keys are dotted paths. A literal dot inside one segment is written `\.`
  (five legacy keys such as `maps.network` need it).
- Allowed ICU subset: `{name}`, `{n, number}`, `{d, date|time}`, `plural`,
  `selectordinal`, `select`, and `#` inside plural branches. Every plural and
  select needs an `other` branch. Apostrophes follow ICU: `'` quotes only before
  `{` or `}`; write `l''{name}` (two apostrophes) for a literal apostrophe before
  a placeholder.
- Placeholders keep their names in every language; only the text around them is
  translated.
- Order: keys keep the order of `en`.

## Key conventions

- `domain.area.thing`, lowercase ASCII, dot-separated. A key names the meaning,
  never the English wording. Changing the wording keeps the key; changing the
  meaning mints a new key and deletes the old one in the same PR. Keys are never
  reused.
- Shared API errors: the key is `error.<code>` where `<code>` is the stable code
  the server returns (`X-Error-Code` / `ApiError.code`). Each client resolves the
  text; the server message is English and only for logs.
- No platform prefix in shared keys. Platform-only strings use their domain.
- Legacy keys (for example `tab.*`) are imported as they are; do not rename them
  just to follow these rules.

## Fallback

`xx-YY` then `xx` then `en`. A key is never shown raw to the user.

## Domains

| Domain | Status | Content |
|---|---|---|
| `web` | active | web dashboard and ERI Chat: everything not claimed by another domain |
| `errors` | active | `error.<code>` texts, shared by every client; safety domain (100% required) |
| `common` | planned | strings shared by several surfaces |
| `shared-ui` | planned | shared Compose UI (Android, iOS) |
| `android` | planned | Android-only strings |
| `notifications` | planned | push and notification texts (backend) |
| `cards` | planned | agenda, mail and brief cards (backend) |
| `desktop` | planned | Tauri setup screen |

A top-level key prefix is mapped to a domain in `config.json`.

## What is not translated

System prompts and tool descriptions, tool names and IDs, error codes, API field
names, log lines, connector keys, product names (ERI, Brain, Chat, Note, Task) and
user content (memories, journal, documents).

## Checks (CI)

| Command | Blocks CI when |
|---|---|
| `node scripts/i18n-generate.mjs --roundtrip` | importing then generating the current web catalogs does not reproduce them byte for byte (in memory, so it never depends on `i18n/src` being fresh) |
| `node scripts/i18n-check.mjs` | a NEW problem appears: invalid ICU, placeholders that differ from `en`, plural categories incomplete for the language (CLDR), duplicate keys, a safety string missing in a published language; or missing/extra/out-of-order keys rise above `baseline.json` |
| `node scripts/i18n-import.mjs --check` | never blocks yet (warning): `i18n/src` is stale after a hand edit of the locales; run the importer |
| `node --test scripts/i18n.test.mjs` | the tooling itself breaks |

Legacy problems are listed in `baseline.json` and may only disappear. Run
`node scripts/i18n-check.mjs --update-baseline` after fixing some, never to hide
a new problem. The existing `scripts/i18n-lint.mjs` keeps checking the code
against `en.json` and is unchanged.

## Pilot language: French (preparation only)

French is the first outside language (the backend already has FR texts). Nothing
is translated in bulk yet. Needed before starting: the `i18n/config.json` entry
as `draft`, a glossary of product terms, a native reviewer, and the generator in
place for the target (phase 1 for web).
