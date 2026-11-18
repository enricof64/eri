# Weblate activation checklist (for the owner)

Do this only when the repository becomes public. Until then everything in
`weblate/` is dormant. Tick in order.

## Before publishing the repository

- [ ] Phase 1 of the i18n plan is done (generator is the edit point for the web
      catalogs), or you accept hand-merging the regenerated catalogs.
- [ ] `node scripts/i18n-check.mjs` is green and `i18n/baseline.json` has not grown.
- [ ] `CONTRIBUTING.md` §Translations is in `main` (it carries the DCO and
      AGPL-3.0-only sentence translators agree to).

## Weblate account and project

- [ ] Request libre hosting at hosted.weblate.org (or decide to self-host).
- [ ] Create the project `eri`; licence `AGPL-3.0-only`; contributor agreement text
      copied from CONTRIBUTING §Translations; source language English.
- [ ] Create the components `web` and `errors` (UI, or
      `weblate/apply.example.sh` with `WEBLATE_TOKEN` in your shell only).
- [ ] Enable the add-ons and enforced checks listed in `weblate/README.md`.
- [ ] Turn on the review workflow; invite one reviewer per language.
- [ ] Machine translation: suggestions only, never auto-accepted.
- [ ] Glossary: ERI, Brain, Chat, Note, Task, approve/deny vocabulary.

## GitHub side

- [ ] Give Weblate the credentials it needs to open pull requests (per Weblate's
      GitHub documentation). Store them in Weblate only.
- [ ] Add the push webhook to `https://hosted.weblate.org/hooks/github/`.
- [ ] Decide how the DCO check treats the Weblate PR (see README, open items).
- [ ] Decide context notes (plain strings + Explanation field, or export step).

## First run

- [ ] Open one test PR from Weblate (change one `it` string); check that the diff
      is minimal, CI is green and the commit message has no personal data.
- [ ] Merge it, confirm the webhook refreshes Weblate.

## French pilot (preparation list, no mass translation yet)

- [ ] A native French reviewer who agrees to the contribution terms.
- [ ] `fr` added to `i18n/config.json` as `draft`.
- [ ] Glossary entries in French for the product and safety terms.
- [ ] The backend already has FR texts (brain-assist `texts.py`): inventory them
      to seed the glossary and the first suggestions (needs human review).
- [ ] Target: `web` and `errors` at 90% reviewed, `errors` at 100%, then flip
      `fr` to `published`.
