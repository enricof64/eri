# Translating ERI

Rules and process are in [CONTRIBUTING.md](../CONTRIBUTING.md#translations);
file format, keys and domains in [`i18n/README.md`](../i18n/README.md). This page
is the walk-through.

## Add a language (example: French)

1. Ask for it: open an issue "language: fr". A maintainer adds `fr` to
   `i18n/config.json` with status `draft`.
2. Translate, in one of two ways:
   - **Weblate** (when activated, see [`weblate/README.md`](../weblate/README.md)):
     open the project, pick the language, translate string by string. No Git.
   - **Files:** copy `i18n/src/en/<domain>.json` to `i18n/src/fr/<domain>.json`
     and translate the values, never the keys. Open a pull request (no
     sign-off needed: translations are offered under MPL-2.0).
3. Run `node scripts/i18n-check.mjs`: it refuses broken placeholders, invalid
   ICU and incomplete plurals for your language.
4. A second native speaker reviews. The language is published at 90% translated
   and reviewed and 100% of the safety strings.

## What you must not translate

System prompts and tool descriptions, tool IDs, error codes, product names
(ERI, Brain, Chat, Note, Task), API fields, and user content.

## Machine translation

Only as a draft, reviewed by a human before publication.

## Note on today's web catalogs

The web dashboard reads `eri-brain-dashboard/locales/*.json`, which are generated
from `i18n/src` (edit `i18n/src`, run `node scripts/i18n-generate.mjs`); see [`docs/i18n.md`](i18n.md) for the current
procedure and [`i18n/README.md`](../i18n/README.md) for the central source.
