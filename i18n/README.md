# i18n — central translation source

This folder is the single source of truth for every user-visible string
in ERI. Design and rationale:
[`docs/design/2026-11-18-centralized-i18n-community.md`](../docs/design/2026-11-18-centralized-i18n-community.md).
Today it holds the web catalogs (phase 1: it is the edit point); Android, backend and desktop follow.

## Layout

```
i18n/
  config.json              source language, domains, language status
  baseline.json            grandfathered legacy problems (ratchet, only shrinks)
  legacy/web-order.json    top-level key order of the generated web catalogs
  src/<lang>/<domain>.json one flat map per language and domain
```

## Workflow (phase 1)

`i18n/src` is the source. `eri-brain-dashboard/locales/{en,it,...}.json` (what the
dashboard serves) is **generated** from it and committed; never edit it by hand.

```
i18n/src/<lang>/<domain>.json  --generate-->  eri-brain-dashboard/locales/<lang>.json
```

1. Edit `i18n/src/<lang>/<domain>.json` (a new key goes in `en` first, then `it`;
   a new language is a new `i18n/src/<lang>/` folder registered in `config.json`).
2. Run `node scripts/i18n-generate.mjs` and commit the regenerated locales with
   your change. The output order is recorded in `legacy/web-order.json`, so only
   the keys you touched move.
3. `node scripts/i18n-check.mjs` validates the catalogs (see below).

CI runs `node scripts/i18n-generate.mjs --check` and fails when the committed
locales differ from what the generator produces, with the command above in the
message. A **Weblate PR** only touches `i18n/src`: check it out, run
`node scripts/i18n-generate.mjs`, push the result to the PR branch (or let the
maintainer do it), and CI is green. Nothing is pushed from CI and no secret is
involved.

`node scripts/i18n-import.mjs --check` still compares the locales with `i18n/src`;
writing (`--force`) goes the wrong way round and exists only to recover from a
hand edit of the locales.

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

## The assistant's name

ERI is the fixed name of the platform and its modules; the **assistant** has a per-user
name. A string in which the assistant speaks or acts uses the ICU argument
`{assistantName}` (never the word `ERI`); module and platform names stay `ERI Code`,
`ERI Mail`, `authorize ERI on GitHub`. The tags live in `assistant-name.json`
(`speakerKeys`, `platformKeys`, `modulePatterns`) and `scripts/i18n-check.mjs` enforces
them, ratcheted by `baseline.json`. Wording rules, the placeholder for Android / iOS and
the full classification: [`docs/dev/i18n-assistant-name.md`](../docs/dev/i18n-assistant-name.md).

## What is not translated

System prompts and tool descriptions, tool names and IDs, error codes, API field
names, log lines, connector keys, product names (ERI, Brain, Chat, Note, Task) and
user content (memories, journal, documents).

## Checks (CI)

| Command | Blocks CI when |
|---|---|
| `node scripts/i18n-generate.mjs --check` | the committed `eri-brain-dashboard/locales/*.json` differ from what `i18n/src` generates (run `node scripts/i18n-generate.mjs`) |
| `node scripts/i18n-generate.mjs --roundtrip` | importing then generating the current web catalogs does not reproduce them byte for byte (in memory, so it never depends on `i18n/src` being fresh) |
| `node scripts/i18n-check.mjs` | a NEW problem appears: invalid ICU, placeholders that differ from `en`, plural categories incomplete for the language (CLDR), duplicate keys, a safety string missing in a published language; a bare `ERI` outside a module name in a key not declared in `assistant-name.json`, or a speaker-voice key without `{assistantName}`; or missing/extra/out-of-order keys rise above `baseline.json` |
| `node --test scripts/i18n.test.mjs` | the tooling itself breaks |

Legacy problems are listed in `baseline.json` and may only disappear. Run
`node scripts/i18n-check.mjs --update-baseline` after fixing some, never to hide
a new problem. The existing `scripts/i18n-lint.mjs` keeps checking the code
against `en.json` and is unchanged.

## Pilot language: French (preparation only)

French is the first outside language (the backend already has FR texts). Nothing
is translated in bulk yet. Needed before starting: the `i18n/config.json` entry
as `draft`, a glossary of product terms, a native reviewer, and the generator
(in place for web since phase 1).
