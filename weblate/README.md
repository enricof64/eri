# Weblate: ready, but not active

Status: **prepared, inactive.** Nothing here talks to an external service. The
repository is private today; Weblate is switched on only when it becomes public
under AGPL-3.0-only. Decision and rationale:
[`docs/design/2026-11-18-centralized-i18n-community.md`](../docs/design/2026-11-18-centralized-i18n-community.md) §3 and §7.
The steps for the owner are in [`CHECKLIST.md`](CHECKLIST.md).

No secret belongs in this folder. Tokens live in the owner's password manager
and are exported as environment variables only while running the example script.

## What Weblate will do

- Watch `i18n/src/**` (the single source), one **component per domain**
  (`web`, `errors`, later `common`, `shared-ui`, `android`, ...).
- Let translators work in the browser; English (`en`) is read-only there.
- Commit to a branch and open a **GitHub pull request**; a maintainer merges.
  Weblate never pushes to `main`.
- Run its quality checks and the review workflow.

## Step by step (when the repository is public)

1. **Project.** Request hosting for a libre project on hosted Weblate
   (`hosted.weblate.org`, "Libre hosting" request). Create the project `eri`
   (name "ERI", website the repository URL, source language English).
   Set "Translation license" to `AGPL-3.0-only`, and "Contributor agreement"
   to the text in [`CONTRIBUTING.md`](../CONTRIBUTING.md) §Translations.
2. **Components**, one per domain, from [`components.example.json`](components.example.json)
   (UI: "Add new translation component", or API: see
   [`apply.example.sh`](apply.example.sh)). Per component:
   - repository `https://github.com/enricof64/eri.git`, branch `main`, VCS
     "GitHub" (pull requests), push branch `weblate/i18n`;
   - file mask `i18n/src/*/<domain>.json`, monolingual base file
     `i18n/src/en/<domain>.json`, file format "JSON file";
   - source language English, "Adding new translation": allowed (creates
     `i18n/src/<lang>/<domain>.json`);
   - licence `AGPL-3.0-only`.
   The first component carries the repository; the others "share the same
   repository" (`repo` = `weblate://eri/web`) so Git is fetched once.
3. **Add-ons** (component or project level):
   - *Squash Git commits* by file/author (keeps each PR small and readable);
   - *Customize commit message*: template without personal data; the translator's
     name is the Git author, which is what the DCO clause refers to;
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

## Known open items before activating

- **Context notes.** `i18n/src` entries can be `{text, context}`; Weblate's plain
  "JSON file" format only reads plain strings. Either keep strings plain and
  paste translator notes in Weblate's "Explanation" field per key, or add a tiny
  export step. Decide on the first component.
- **Generated catalogs.** After phase 1 the web locales are generated from
  `i18n/src`: the Weblate PR must also carry the regenerated
  `mem0-dashboard/locales/<lang>.json`. Options: a workflow that regenerates and
  pushes to the PR branch, or the maintainer runs `node scripts/i18n-generate.mjs`.
  Until then, the web catalogs are still edited by hand.
- **DCO check.** Weblate commits carry the translator as author with no
  `Signed-off-by`. `.github/scripts/dco-check.py` would fail them. The
  CONTRIBUTING clause makes a Weblate submission a contribution under the DCO
  and AGPL; the owner has to decide how the check treats the Weblate PR (for
  example a documented exemption for the Weblate account). Not changed here.
- **First language.** French (pilot): see the preparation list in
  [`CHECKLIST.md`](CHECKLIST.md).
