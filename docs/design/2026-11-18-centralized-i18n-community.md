# Centralized i18n and community translation

Status: proposal (docs only, no code changes). Date: 2026-11-18.

Goal: every user-visible string in ERI lives in ONE source of truth, per-platform
files are generated from it, and a community of non-technical translators can add
languages through a web UI, with a CI that refuses broken placeholders. The repo
goes public under AGPL-3.0-only, so this has to work for people who never clone it.

This document starts from what already exists: the web catalogs and
`scripts/i18n-lint.mjs` (see [`docs/i18n.md`](../i18n.md)), PR `71c797ac6` «Brain Android
i18n 1» (ratchet test and string resources), and the `texts.py` dictionaries of
brain-assist. It does not redo any of them. Counts below were measured on
`origin/main` at 2970b10f with grep and small scripts.

## 1. Inventory: where user strings live today

| Surface | Location | Format | Strings (measured) | Languages | Notes |
|---|---|---|---|---|---|
| Web dashboard and ERI Chat | `mem0-dashboard/locales/{en,it}.json` | nested JSON, `{name}` placeholders, runtime `t()` | 5568 en / 5720 it leaf keys (4917 under `tab.*`, 215 `work.*`, 96 `settings2.*`, 51 `error.*`) | en, it | `en` is the base. 152 keys exist only in `it` (leftovers), 0 missing in `it`. Lint reports 0 errors and 622 warnings (mostly unused keys). Plurals via key suffix, no ICU. |
| Web, not yet converted | `mem0-dashboard/js/**`, `chat.html`, `desktop-login.html` | hard-coded Italian literals | not counted precisely; `docs/i18n.md` §11 estimates the dashboard at ~840 total strings with only part converted | it | The key count above already exceeds that estimate, so the remainder is probably small; re-measure in phase 1. |
| Android apps (7 apps, 6 libs) | `apps/brain-android/*/src/main/res/values{,-it}/strings.xml` and `core/*/src/commonMain/composeResources/values{,-it}/strings.xml` | Android XML and Compose Multiplatform XML | 3321 en / 3320 it entries in 26 files; 2934 unique keys | en, it | **270 key names are defined in more than one module** and 305 English values have more than one key (copy-paste drift risk). 1 entry missing in it. |
| Android hard-coded | `androidApp/src/test/resources/i18n-baseline.txt` | ratchet list (`NoHardCodedStringsTest`, two copies) | **674 literals** still in Kotlin sources | it | PR `71c797ac6` added the ratchet (only lines may be deleted) and moved visible screens to resources, plus device locale for dates and money. Remaining literals are the backlog. |
| iOS | `apps/brain-ios/*` | no own strings: the four apps are thin SwiftUI shells over the shared Kotlin UI (`app-ios-*`, Compose resources) | ~0 own | follows Android/KMP | `Info.plist` permission prompts and `AppShortcuts.swift` names are the only native strings (a handful). |
| Desktop (Tauri) | `apps/eri-desktop/ui/{index.html,setup.js}`, `src-tauri/src/*.rs` | inline JS/HTML | ~35 lines of UI in `setup.js`, 0 in Rust | it (hard-coded) | The shell loads the web dashboard, so only the setup screen is native. |
| ERI Code (pi) header | `eri-pi/core/src/i18n.ts` | TS object | 7 keys x it/en | it, en | Comment says locales will be generated from the web keys from M1; a test keeps shared keys equal. A second copy, by design but fragile. |
| brain-assist user texts | `assist/user_texts.py`, `browser/texts.py`, `code/texts.py`, `schedules/texts.py`, `mcp_client/texts.py` | Python dicts `{key: {it, en, fr}}`, `str.format` placeholders | ~211 keys (12 + 29 + 161 + 8 + 9), in 3 languages each | **it, en, fr** | The only place with French. Language is a process-wide env (`ASSIST_LANG`), not per user. |
| brain-assist inline Italian | `assist/**/*.py` (agenda cards, mail cards, briefs, push bodies, notifications) | f-strings and literals | ~567 lines with Italian text in 118 files (rough grep, includes comments and some model-facing text) | it | Includes `ApiError(status, code, message)`: 1504 call sites; the `code` is stable, the `message` is free text (mixed Italian and English). |
| mem0-api and other Python | `mem0-api/**`, `packages/**`, `health-agent`, `finance-agent`, `chef-agent`, `mem0-ingest` | literals | ~133 / 291 / 118 / 44 / 167 / 15 lines (rough grep) | mostly it | `HTTPException` detail strings (229 in mem0-api + brain-assist). Dashboard already maps 13 of them through `X-Error-Code` to `error.<code>`. |
| System prompts | `assist/prompt.py`, `prompt_blocks/`, tool descriptions | English by project rule | n/a | en | **Not translated.** Only the instruction "reply in the user's language" matters. |
| Documentation | `docs/**` | Markdown | 422 `.md` files, 21 `.it.md` mirrors (install, operate, guide, modules, README, CONTRIBUTING) | en, it | About 70 non-`.it.md` files still contain Italian prose. 297 files are SPEC sections under `docs/brain-assist/spec/`. |

Cross-platform duplicates (the same sentence in several catalogs): approval and
error wording exists in the web `error.*`, in Android `strings.xml`, and in
`texts.py`; the ERI Code banner exists in the web locales and in `i18n.ts`. No
tool today detects divergence between platforms, only within the web (lint) and
within Android (ratchet).

What `71c797ac6` settled and this proposal keeps: English is the base for new keys,
Italian is a full translation, strings.xml stays the Android source until the
generator exists, and the ratchet baseline only shrinks.

## 2. Proposed architecture

### 2.1 One source of truth

```
i18n/
  README.md              how to add/translate (links to CONTRIBUTING)
  config.json            languages, base=en, publish threshold, platform map
  src/
    en/<domain>.json     BASE. Reviewed by maintainers.
    it/<domain>.json
    fr/<domain>.json ...
  generated/             NOT committed (built in CI) except where a platform needs it at build time
scripts/i18n/            build.mjs, lint.mjs (extends today's scripts/i18n-lint.mjs)
```

Domains split the file, not the key space: `common`, `errors`, `web`,
`android`, `notifications`, `cards`, `desktop`. A domain declares the targets
that consume it, so `web` is never shipped to the phone and `errors` goes
everywhere.

Entry format (JSON, gettext-free, one flat map per file):

```json
"task.reminder.title": {
  "text": "{count, plural, one {# task due today} other {# tasks due today}}",
  "context": "Notification title, shown on the lock screen",
  "placeholders": {"count": "number of open tasks"},
  "targets": ["android", "ios", "web", "backend"]
}
```

Why JSON with ICU MessageFormat strings in the value: it is what the web already
uses (nested JSON, `{name}`), it is natively supported by Weblate and Crowdin
(as "i18next JSON" / "ARB-like"), it diffs well, and ICU gives plurals and
gender (`select`) in one syntax that is not tied to Android or Python. The
translator comment (`context`) travels with the key: it is the single most
useful thing for a translator and is absent from the web catalogs today.

### 2.2 Key rules (stable keys)

- `domain.area.thing` lowercase, dot-separated, ASCII, max 4 levels. Example
  `error.grant.bad_mode`, `tab.search.empty`, `notify.approval.title`.
- A key names the **meaning**, never the English text. Changing the English
  wording keeps the key; changing the meaning mints a new key (the old one is
  deleted in the same PR).
- Keys are never reused. No platform prefixes in shared keys. Platform-only
  strings use the domain (`android.permission.sms`).
- Android names are derived mechanically: `task.reminder.title` becomes
  `task_reminder_title`. The generator fails on collisions.
- Error codes: the `code` of an API error is the key `error.<code>`. The
  server returns the code; each client resolves the text (this already works in
  the dashboard). The server `message` stays English and is a log/debug aid only.

### 2.3 Generation per platform (script in CI)

| Target | Output | Mapping |
|---|---|---|
| Web | `mem0-dashboard/locales/<lang>.json` | keeps current runtime format; nested object rebuilt from dotted keys; ICU subset: `{name}` and `plural`. Needs a tiny plural evaluator in `js/i18n.js` (`Intl.PluralRules`), no new dependency. |
| Android and KMP | `values{,-xx}/strings.xml` and `composeResources/values{,-xx}/strings.xml`, plus `<plurals>` | `{name}` becomes `%1$s` by placeholder order; ICU plural becomes `<plurals>`; `select` is expanded or rejected by lint |
| iOS | via the shared Kotlin resources (no work); native `Info.plist`/shortcut strings to `Localizable.xcstrings` | generated, few keys |
| Desktop | JSON consumed by `setup.js` (or reuse the web catalog slice) | same generator, `desktop` domain |
| Backend | `brain-assist/assist/i18n_data/<lang>.json` loaded by one `t(key, lang, **kw)` helper that replaces the five `texts.py` dicts | `texts.py` keys keep working through a shim during migration |

Committed vs generated: Android and web resources are committed generated files
(a plain `git clone` must build and run with no toolchain; the web has no build
step by design, see `docs/i18n.md` §2). CI regenerates and fails if the committed
output differs from the source (`git diff --exit-code`). This keeps the current
workflow and is the main reason not to generate at build time.

### 2.4 Lint in CI (extends `scripts/i18n-lint.mjs`)

Errors (job fails): invalid JSON or schema; key used in code but not in `en`;
placeholder set or type differs from `en` in any language; ICU syntax error;
plural categories incomplete for the language (CLDR); Android name collision;
generated files out of date; a language below the publish threshold listed as
published. Warnings: missing translations (fall back to English, this is the
progress report), unused keys, English text changed without a key bump.

The Android hard-coded ratchet (`71c797ac6`) stays as is; it is the equivalent for code.

### 2.5 Fallback and language detection

Fallback chain per string: `xx-YY` then `xx` then `en`. Never show a key.
Detection: web `navigator.languages` then stored preference (already in
`i18n.js`); Android and iOS system locale (per-app language via the OS
setting); backend: **per user** `lang` setting, then `Accept-Language`, then
env default. The process-wide `ASSIST_LANG` is the thing to retire. Dates,
numbers and money use the locale APIs of each platform, not translated strings
(#405 already moved Android there).

### 2.6 What is not translated

System prompts and tool descriptions (English, project rule; only the
"reply in the user's language" instruction matters), tool names and IDs, error
`code`s, API field names, log lines, connector keys, user content (memories,
journal, documents). Product names ERI, Brain, Chat, Note, Task stay. Wake word
and the `jarvis` legacy identifiers are not strings.

## 3. Tooling for the community

| Criterion | Weblate | Crowdin | Transifex |
|---|---|---|---|
| Free for OSS | Hosted libre plan for libre projects, or self-host free | Free for OSS on request, limits on private data | OSS plan exists, history of tightening |
| License | Software is GPL-3.0+, self-hostable | Proprietary SaaS | Proprietary SaaS |
| Git integration | Native: commits to a branch, opens GitHub PRs, webhooks both ways | GitHub app, PRs | GitHub integration, PRs |
| Formats | Android XML, JSON (i18next/ICU), XLIFF, gettext, ARB, Apple strings, Compose XML | Very broad | Broad |
| Translator UX | Good web editor, glossary, checks (placeholders, plurals), suggestions, review workflow | Best polish, strong in-context | Good |
| Privacy | We control data if self-hosted; no personal data in strings anyway | Third-party SaaS | Third-party SaaS |
| AGPL fit | Same ethos, nothing proprietary in the contribution path | Contributor must create an account on a proprietary service | same |
| Cost of ownership | Hosted libre: none. Self-host: one more container to maintain | none | none |

**Recommendation: Weblate**, on the hosted libre-projects service first, with the
option to self-host later (we already run Docker and Unraid). Reasons: it is free
software, so the translation channel of an AGPL project does not depend on a
proprietary vendor's OSS policy; it speaks Android XML and JSON natively with
placeholder and plural checks built in; it commits to a dedicated branch and opens
PRs, so the DCO and review flow stays in GitHub; and nothing personal ever enters
it because strings carry no user data (rule 2.6). Crowdin has the nicest UI, but
the gain does not outweigh a closed dependency we cannot self-host.

Integration shape: Weblate watches `i18n/src/**` only (the single source), pushes
to `weblate/i18n` and opens a PR; CI runs the lint and the generator; the PR
containing generated files is merged by a maintainer. The base language `en` is
read-only in Weblate; changes to English go through normal PRs. DCO: Weblate
commits are made with the translator's identity but are not Signed-off-by; the
simplest fix is a clause in CONTRIBUTING that submitting a translation through
Weblate is a contribution under the DCO and AGPL (decision 4 below).

## 4. Community process (text for CONTRIBUTING)

Proposed section "Translations" in `CONTRIBUTING.md` / `.it.md`:

1. Translate in Weblate (link), no Git needed. Developers can also edit
   `i18n/src/<lang>/*.json` directly and run `node scripts/i18n/lint.mjs`.
2. Keep placeholders (`{name}`, `#`) untouched; read the context note; do not
   translate product names, tool names, codes.
3. Add a language: request it in Weblate (or open an issue "language: xx"); a
   maintainer adds it to `i18n/config.json` as `draft`.
4. Review: every translation is reviewed by a second person (Weblate "review"
   workflow). Native speakers of the language are the reviewers; the maintainer
   only checks mechanics.
5. Publish threshold: a language is listed in the apps and the web picker at
   **90 percent of strings translated and reviewed**, and 100 percent of
   `errors`, `common`, onboarding and approval strings (the safety-relevant
   ones). Below that it stays hidden but builds in CI. Missing strings fall back
   to English.
6. Machine translation: allowed **as a draft only**, flagged "needs review" in
   Weblate; never published without a human review. Reasons: approval and error
   texts have safety impact, and an unreviewed wrong "deny/allow" sentence is a
   real bug. Use a local or libre engine; do not send any non-public data (not
   needed, strings are public).
7. Priority languages: IT, EN (done), then FR (backend already has it), ES, DE,
   PT, then others on demand (the RTL case, Arabic/Hebrew, needs a layout pass:
   separate decision, not a translation task).
8. Docs: `docs/**` keeps `X.md` (English) with optional `X.it.md`; other
   languages follow the same `X.<lang>.md` pattern, translated in Weblate as
   Markdown files, or by PR. English is authoritative; a translated doc carries
   a header with the English commit it was translated from.

## 5. Phased plan

Hours are focused engineering hours for one maintainer, excluding translation of
new languages by the community.

| Phase | Scope | Effort | Order notes |
|---|---|---|---|
| 0 | Decide Weblate, create `i18n/config.json`, schema, ADR | 6 h | after this PR is approved |
| 1 | Web and shared errors: import `en.json`/`it.json` into `i18n/src`, generator back to `locales/`, ICU plural in `js/i18n.js`, lint extension (placeholders, ICU, drift), CI job; move `error.*` to the shared `errors` domain, server keeps returning codes; convert remaining Italian literals in `js`, `chat.html`, `desktop-login.html` | 40 h | Biggest, lowest risk: the format is already JSON and lint exists |
| 2 | Android and iOS shared: dedupe the 270 repeated key names into shared keys, import 26 `strings.xml` files, generator to XML and `<plurals>`, keep ratchet, burn down part of the 674 baseline; iOS plist/shortcuts | 60 h | Android reaches the base for the shared keys only; the 674 literals continue to shrink with feature PRs |
| 3 | Backend: one `t()` helper over `i18n_data`, migrate the 5 `texts.py` dicts (~211 keys, with the existing French), per-user language, move the ~567 Italian inline lines (cards, push, notifications) incrementally, `ApiError` messages to English plus `error.<code>`, mem0-api details | 50 h | Do per module, most-visible first (push, approval, agenda cards) |
| 4 | Docs: translation workflow for Markdown, sync header, convert the ~70 Italian-prose English files to English plus `.it.md`, stale-check script | 25 h | Lowest urgency; can run in parallel with 3 |
| 5 | Weblate project, glossary, CONTRIBUTING, first outside language (FR is the natural pilot) | 14 h | After phase 1 and 2 generators work |

Total about 195 h. A cheaper path (phases 0, 1, 5 only: web plus Weblate) is
about 60 h and already opens the most visible surface to the community.

## 6. Risks

- **In-flight PRs touch the same strings.** The PR on precise ERI Chat errors adds
  new keys to `mem0-dashboard/locales/{en,it}.json` and to Android strings. The
  plan therefore never moves files first: phase 1 imports whatever is in main at
  that time with an idempotent importer (`import --from-locales`), so late
  arrivals are simply re-imported; until the generator is switched on, the
  existing files stay the edit point. After the switch, a CI check rejects direct
  edits to generated files with a clear message. Land that PR first; do not
  rebase it onto new keys.
- **Merge conflicts on big JSON files.** One file per domain and per language
  reduces them; sorted keys make diffs deterministic.
- **Generated files in review.** Keep them out of review noise with
  `linguist-generated` in `.gitattributes`.
- **Android XML escaping and `%1$s` ordering** is where translations silently
  break; generator tests with golden files cover it.
- **ICU adoption cost**: the web currently has no plural engine. Use
  `Intl.PluralRules` (no dependency) and restrict to `plural`, `select` and
  `{name}`; reject the rest in lint.
- **Weblate hosted terms** can change; because the source of truth is in git,
  leaving costs one config change.
- **Quality of safety texts** (approvals, errors): protected by the 100 percent
  rule and the human-review rule above.
- **Language per user on the backend** needs a settings field and migration of
  scheduled jobs that run without a request; default stays the env value.

## 7. Decisions to take

1. **Tool: Weblate (hosted libre first, self-host later).** Recommended over
   Crowdin because it is free software and keeps the contribution path free of
   proprietary dependencies. Alternative if the community wants the best UI:
   Crowdin.
2. **Source format: JSON with ICU MessageFormat plus translator context,
   generated and committed for web and Android.** Alternative XLIFF is heavier
   and no better for this stack. Recommended: JSON.
3. **Scope of the first step: phases 0, 1 and 5 (about 60 h), then Android,
   then backend.** Recommended, because it opens the web UI to translators
   quickly and the in-flight PRs conflict least there.
4. **Legal: translations submitted through Weblate count as contributions under
   the DCO and AGPL-3.0-only** (one sentence in CONTRIBUTING and the Weblate
   project description), instead of requiring Signed-off-by on each string.
   Recommended; confirm with the same reasoning as the existing licensing notes.
5. **Machine translation: drafts only, never published without human review,
   publish threshold 90 percent plus 100 percent of safety strings.**
   Recommended; the alternative (publish unreviewed MT for rare languages with a
   banner) is not recommended for an assistant that asks users to approve actions.
