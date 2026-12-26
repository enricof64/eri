# Updating or adding a tax pack

A pack is public law as data, so a change is reviewed like a legal text: by reading the source, not by trusting a diff.

## Each year

1. **Copy** the latest file of the country to `<new_tax_year>-v1.json` (a new income year starts at version 1). A correction to an existing year is the **next version** of the same year: copy it to `<year>-v<n+1>.json`. Never edit a published file.
2. In the copy, update `tax_year`, `version` and `as_of` (the day you read the sources).
3. For **every rule**, re-read the official source and update the values. Keep the `source` and the `confidence` honest:
   * read an official text yourself: `verified`;
   * read only an extract, a summary or a secondary site: `secondary` (it still needs a `source` URL);
   * remembered, derived or unsourced: `unverified`, with no `source` if you have none to cite;
   * not checked: `unknown`.
4. Anything that is law but **not in force yet** (adopted, not promulgated, challenged) gets `pending_law` with a note, and its `expected` date if one is published. When the law is final, publish the next version without it.
5. A calendar of a year not yet published is written from the pattern of the year before with `"estimated": true` on every event.
6. Anything the vocabulary cannot say goes to `gaps` with an explanation. **Do not approximate it with a different rule.** If the same gap keeps coming back, propose a new primitive in the loader (`rust/crates/eri-finance-engine/src/tax/`), with its test, in a separate pull request.
7. Update the country `README.md`: what is modelled, the review list (every rule that is not `verified`) and the gaps.
8. Open a pull request. CI checks the file against the schema (`tests/test_tax_packs.py`) and against the loader (`tests/tax_packs_shipped.rs`): identity and file name, sources cited, no listed source left unused, a confidence on every rule, every pack stating its gaps.

## A new country

Create `tax-packs/<CC>/` (two upper-case letters) with a `README.md` and the first `<year>-v1.json`. Start with the brackets, then the reliefs people actually use, and write the rest as `gaps`. Do not name a person or a private situation anywhere: write the law, not an example taxpayer. A country you do not want to contribute can always be used through a custom set in the application.

## What a pack never contains

A name, an address, an income, a residence, a choice of regime made by someone. Those are inputs. A pack that names a person is refused by the tests and by review.

## The tax agents' catalogues

Next to a country's pack, `tax-packs/agents/<CC>/<year>-v<n>.json` lists the expense categories a tax agent may **propose** as a deduction or a credit (format and rules in [agents/README.md](agents/README.md)). When you update a pack for a new year, update the catalogue in the same pull request: the entries point at the pack's relief rules, and `tests/test_tax_agent_packs.py` fails when an entry names a rule or a kind the pack no longer has. A catalogue is optional for a country; without one the tax area still estimates, it just proposes nothing.
