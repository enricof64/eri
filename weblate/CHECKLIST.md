# Weblate activation checklist (for the owner)

The repository is public and the owner chose hosted Weblate (libre hosting). Tick in order.

## Before requesting hosting

- [x] Phase 1 of the i18n plan is done: `i18n/src` is the edit point and CI checks
      the generated web catalogs. A Weblate PR needs one extra commit from the
      maintainer: `node scripts/i18n-generate.mjs`.
- [ ] `node scripts/i18n-check.mjs` is green and `i18n/baseline.json` has not grown.
- [ ] `CONTRIBUTING.md` §Translations is in `main` (it carries the
      MPL-2.0 sentence translators agree to).

## Weblate account and project

- [ ] Request libre hosting at hosted.weblate.org (the one step left to the owner).
- [x] Project `eri` (MPL-2.0, no contributor agreement, source English).
- [x] Components: `web`, `errors` and 93 app components in categories
      (Android, Compose shared UI, iOS), via the REST API.
- [x] Add-ons, enforced checks and review workflow (see `weblate/README.md`).
- [ ] Invite one reviewer per language.
- [ ] Machine translation: suggestions only, never auto-accepted (none configured).
- [x] Glossary: ERI, Brain, Chat, Note, Task, Approve/Deny/Grant (Italian filled).

## GitHub side

- [ ] Give Weblate the credentials it needs to open pull requests (per Weblate's
      GitHub documentation). Store them in Weblate only.
- [ ] Add the push webhook to `https://hosted.weblate.org/hooks/github/` if the
      GitHub app does not deliver push events already.
- [ ] Push branch: managed by the GitHub app integration, leave it empty; the
      first real Weblate PR shows the branch name.
- [ ] Decide context notes (plain strings + Explanation field, or export step).

## First run

- [ ] Open one test PR from Weblate (change one `it` string); check that the diff
      is minimal, CI is green and the commit message has no personal data.
- [ ] On a PR that touches `i18n/src/*/web.json`, run
      `node scripts/i18n-generate.mjs` and push the regenerated locales: the CI
      check `i18n central source` fails otherwise.
- [ ] Merge it, confirm the webhook refreshes Weblate.
- [ ] Open the *Alerts* tab of a few components (not readable through the API).

## French pilot (preparation list, no mass translation yet)

- [ ] A native French reviewer who agrees to the contribution terms.
- [ ] `fr` added to `i18n/config.json` as `draft`.
- [ ] Glossary entries in French for the product and safety terms.
- [ ] The backend already has FR texts (brain-assist `texts.py`): inventory them
      to seed the glossary and the first suggestions (needs human review).
- [ ] Target: `web` and `errors` at 90% reviewed, `errors` at 100%, then flip
      `fr` to `published`.
