# Weblate: hosted (hosted.weblate.org), libre project

Status: **configured on hosted Weblate; the owner requests the libre-hosting approval.** The project and its
components exist (see "Applied on hosted Weblate" below) and the repository is public under MPL-2.0. Decision and rationale:
[`docs/design/2026-11-18-centralized-i18n-community.md`](../docs/design/2026-11-18-centralized-i18n-community.md) §3 and §7.
The steps for the owner are in [`CHECKLIST.md`](CHECKLIST.md). Nothing in this folder talks to an external service
by itself.

No secret belongs in this folder. Tokens live in the owner's password manager
and are exported as environment variables only while running the example script.

## What Weblate will do

- Watch `i18n/src/**` (the single source), one **component per domain**
  (`web`, `errors`, later `common`, `shared-ui`, `android`, ...).
- Let translators work in the browser; English (`en`) is read-only there.
- Commit to a branch and open a **GitHub pull request**; a maintainer merges.
  Weblate never pushes to `main`.
- Run its quality checks and the review workflow.

## Step by step

1. **Project.** Request hosting for a libre project on hosted Weblate
   (`hosted.weblate.org`, "Libre hosting" request). Create the project `eri`
   (name "ERI", website the repository URL, source language English).
   Set "Translation license" to `MPL-2.0`; no contributor agreement is needed (see
   [`CONTRIBUTING.md`](../CONTRIBUTING.md) §Translations).
2. **Components**, one per domain, from [`components.example.json`](components.example.json)
   (UI: "Add new translation component", or API: see
   [`apply.example.sh`](apply.example.sh)). Per component:
   - repository `https://github.com/enricof64/eri.git`, branch `main`, VCS
     "GitHub" (pull requests), push branch `weblate/i18n`;
   - file mask `i18n/src/*/<domain>.json`, monolingual base file
     `i18n/src/en/<domain>.json`, file format "JSON file";
   - source language English, "Adding new translation": allowed (creates
     `i18n/src/<lang>/<domain>.json`);
   - licence `MPL-2.0`.
   The first component carries the repository; the others "share the same
   repository" (`repo` = `weblate://eri/web`) so Git is fetched once.
3. **Add-ons** (component or project level):
   - *Squash Git commits* by file/author (keeps each PR small and readable);
   - *Customize commit message*: template without personal data; the translator's
     name is the Git author;
   - *Update language files / Cleanup translation files* only if the output
     stays minimal: i18n files are flat maps with a stable order, check the diff
     of the first PR before keeping it enabled.
4. **GitHub to Weblate webhook.** In the repository settings add a webhook to
   `https://hosted.weblate.org/hooks/github/` (event: push) so a merged PR
   refreshes the strings. The reverse direction (Weblate to GitHub) is the PR
   creation in step 2, which needs the GitHub credentials described in
   Weblate's "GitHub pull requests" documentation, set by the owner in the
   Weblate settings (never committed).
5. **Quality checks.** Enable and make **enforced** (they block saving):
   *Unchanged translation* off (names like ERI stay equal), and on: *Placeholders*,
   *ICU MessageFormat syntax*, *ICU MessageFormat placeholders*, *Plurals*,
   *Mismatching `{...}` format strings*, *Trailing/starting space*. Add the
   `icu-message-format` translation flag to every component (flag field).
   Check names vary a little between Weblate versions: verify them against the
   Weblate documentation when activating.
6. **Review workflow.** Turn on "Translation review" (suggestions need a second
   person; the translator cannot approve their own string). Reviewers are native
   speakers of that language.
7. **Machine translation.** Allowed only as a *suggestion*: configure a libre or
   self-hosted engine (no paid vendor with the data, though the strings are
   public), and keep the automatic suggestion unaccepted: it must be marked
   "needs editing" and never be auto-approved.
8. **Glossary.** Create a project glossary with the product terms that stay
   untranslated: ERI, Brain, Chat, Note, Task, plus the safety vocabulary
   (approve, deny, grant) per language.
9. **Language status.** New languages are `draft` in `i18n/config.json`. A
   language is listed in the apps and the web picker at 90% translated *and
   reviewed*, and 100% of the safety strings (`errors`, onboarding, approvals).
   `scripts/i18n-check.mjs` already refuses a published language that lacks a
   string of a `safety` domain.

## Applied on hosted Weblate (2026-12-16)

Set up through the REST API on `hosted.weblate.org`, project `eri` (still a
trial: the libre-hosting request is the owner's). Payloads are in
[`components.example.json`](components.example.json).

**Components (95 + glossary).** All share the repository of `web`
(`weblate://eri/web`), so Git is fetched once. `web` and `errors` sit at the
project root; the 93 app components live in **categories** created through
`POST /api/categories/` and filled with `PATCH {"category": <url>}`:
`Android/<app>`, `Compose shared UI/<module>`, `iOS/<app>` (for example
`Compose shared UI/Chat UI/chat live`). Moving a component does not change its
slug (`and-*`, `cmp-*`, `ios-*`), only its URL path
(`/projects/eri/compose-shared-ui/chat-ui/<slug>/`). A category cannot be called
`web`: the slug clashes with the component.

| Group | Count | Format | Source (base) file |
|-------|-------|--------|--------------------|
| `web`, `errors` | 2 | JSON (flat, ICU) | `i18n/src/en/*.json` |
| Android apps (`app-*`, `androidApp`, `core/push`, `core/onboarding` androidMain) | 17 | Android String Resource | `values/<file>.xml` (English) |
| Compose shared UI (`core/*/commonMain/composeResources`) | 68 | Compose Multiplatform Resource | `values/<file>.xml` (English) |
| iOS (`apps/brain-ios/**`) | 8 | iOS strings | `en.lproj/<file>.strings` |

One component per file, because those formats map one file to one language.
Languages in the repo today: `it` everywhere, `fr` only for `app-messaggi` and
`core/push`.

Settings common to every component: push through the GitHub app with pull
requests on (not auto-merge), PR label `translations`, translation flag
`icu-message-format`, licence `MPL-2.0`, new languages allowed, edit base file
off. JSON: 2-space indent, keys not sorted, UNIX newlines.

**Left out on purpose.** `docs/**/*.md`; tests and fixtures
(`brain-assist/tests/golden_prompts*`, `integrations/**/tests/**`);
`brain-assist/assist/onboarding/assets/*.txt` (LLM prompts, not UI);
`scripts/voice/cue-phrases` (decision for the owner); `colors.xml`,
`themes.xml`, `drawables.xml` and resource files with no strings;
`Localizable.xcstrings` of the desktop writing tools (the format is not
available in Weblate's API). The iOS `InfoPlist.strings` **are** included: they
hold the camera, microphone and local-network permission prompts the user sees.

**Project settings.** Review workflow on (suggestions need a second person).
Enforced checks: placeholders, plurals, ICU MessageFormat and its syntax,
leading and trailing space, and the Java, C, Objective-C and `{...}` format
checks. *Unchanged translation* off (`ignore-same`). Add-on *Squash Git
commits* per author on `web` (the repository owner). Commit messages use the
project templates, which carry no personal data (the translator is the Git
author). Machine translation: nothing configured. Glossary: ERI, Brain, Chat,
Note, Task (kept as is) and Approve, Deny, Grant (safety vocabulary, per
language). The project is open: not locked.

**New languages.** Weblate decides the file name of a new language from the
component's *Language code style* and the template. Both are set explicitly:
*Template for new translations* is empty (Weblate's recommendation for these
formats: a new language starts as an empty file and fills up as strings are
translated, instead of shipping a copy of the English text), and the style is
`android` for Android and Compose (`values-fr`, `values-pt-rBR`) and `bcp` for
iOS and the JSON domains (`fr.lproj`, `pt-BR.lproj`, `i18n/src/pt-BR/web.json`).
Two things Weblate cannot know: a new language must also be added to
`i18n/config.json` as `draft` (its status decides where the language is
published), and a Weblate-created iOS `<lang>.lproj` folder may still need to be
registered in the Xcode project by the maintainer.

**Glossary.** Italian is filled: ERI, Brain, Chat, Note, Task unchanged;
Approve = Approva, Deny = Nega, Grant = Concedi. Each new language needs its own
row for Approve, Deny and Grant.

**Not in Weblate: `scripts/voice/cue-phrases/*.json`.** They look like per-language
text but are not translation units: the `id` of every phrase is language
specific (`guten_morgen`, `buongiorno`) and becomes a file name, so the files
share no keys and Weblate would see five unrelated sources; the arrays of objects
are not what its JSON format edits, and a flat re-serialisation would drop the
`when` day-part tags. A new language is a copy of one file (documented in
`docs/operate/voices.md`).

**Manual steps for the owner.**

- Request libre hosting for the project (the only thing that is not an API call).
- The *Push branch* (`weblate/i18n`) is managed by the GitHub app integration:
  the API refuses to set it and leaves the field empty. Leave it as it is. The
  first real Weblate pull request shows the branch name Weblate uses; note it
  here if it differs.
- Install the GitHub webhook (step 4) if the GitHub app does not already deliver
  push events.
- On a Weblate pull request that touches `i18n/src/*/web.json` the maintainer runs
  `node scripts/i18n-generate.mjs` and pushes the regenerated
  `eri-brain-dashboard/locales/<lang>.json`: the CI check `i18n central source`
  requires the generated locales to match.
- Weblate checks cannot see alerts through the API; open the project page once
  after the first sync and read the *Alerts* tab of a couple of components.
- Per language, when it starts: Approve/Deny/Grant in the glossary, the language
  in `i18n/config.json`, a reviewer.

## Known open items before activating

- **Context notes.** `i18n/src` entries can be `{text, context}`; Weblate's plain
  "JSON file" format only reads plain strings. Either keep strings plain and
  paste translator notes in Weblate's "Explanation" field per key, or add a tiny
  export step. Decide on the first component.
- **Generated catalogs.** The web locales are generated from `i18n/src`
  (phase 1, done). A Weblate PR only touches `i18n/src`; CI fails with the fix
  until the maintainer runs `node scripts/i18n-generate.mjs` and pushes the
  regenerated `eri-brain-dashboard/locales/<lang>.json` to the PR branch.
- **Sign-off.** Weblate commits carry the translator as author with no
  `Signed-off-by`; since the move to MPL-2.0 no sign-off is required, so the
  Weblate PR needs no exemption. The CONTRIBUTING clause makes a Weblate
  submission a contribution under MPL-2.0.
- **First language.** French (pilot): see the preparation list in
  [`CHECKLIST.md`](CHECKLIST.md).
