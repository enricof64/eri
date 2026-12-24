# Tax agents' catalogues

For each country with a parameter pack, a **catalogue of the expense categories that may give a deduction or a credit**, written for a tax agent that **only proposes**. It is data, like the packs: public law, no person, no private situation. Everything is an estimate, not tax advice.

```
tax-packs/agents/
  schema/agent-pack-1.schema.json
  IT/ 2026-v1.json
  FR/ 2026-v1.json
```

* The file is `<tax_year>-v<version>.json` in the directory of its country, in the format [`eri.fiscale.agent-pack/1`](schema/agent-pack-1.schema.json), and it names the parameter pack (`pack`) whose rules it points at. A version is never edited: a correction is a new file.
* Text is **English**. Sources are listed with their URL and every entry names one (and may list others in `see_also`).
* **Entry.** `matches` are the expense tags that make it a candidate; `kind` is the `kind` a declared item gets if the person accepts (for an entry the engine can compute it is the base of the relief rule named in `modelled_by`); `citation` is the rule reference and says whether it was read on the official text (`verified`) or only recalled; `rate`, `ceiling`, `conditions`, `payment`, `evidence` (the checklist), `declaration_ref` and `timing` are for the person to read, not computed here; `confidence` is how sure the research was (`verified`, `secondary`, `unverified`, `unknown`, as in [CONTRIBUTING](../CONTRIBUTING.md)) and is never higher than the rule that computes it; `pending_law` marks what rests on a law not yet in force.
* **Not modelled.** An entry with `modelled_by: null` has no rule in the engine's vocabulary yet (see the `gaps` of the pack, named in `pack_gap` when one applies). It can still be proposed and, once confirmed, is **recorded for the declaration but counts for nothing in the estimate**, and the screen says so.
* **Pitfalls** are the things that look deductible and are not. A `general` one applies to every proposal.

## How a proposal works

The agent looks at an expense, picks its tags, and the finance agent returns the candidates (`POST /cashflow/tax/candidates`): each with the rule citation and its «as of» date, the conditions to check, the evidence present and missing, and the effect on the estimate. An agent card may then **propose** the item. **It counts for nothing until a person confirms it** on their own screen; nothing is added automatically and nothing is filed anywhere.

## Updating

As for the packs ([CONTRIBUTING](../CONTRIBUTING.md)): copy the latest file of the country to the new year at version 1, re-read every source, update the values, keep `confidence` and `citation.verified` honest, mark what is not yet law with `pending_law`, and update the lists below. CI checks the schema and that each entry agrees with its parameter pack (`tests/test_tax_agent_packs.py`).

## Review before relying on it

* **IT 2026-v1** (as of 2026-12-23): the catalogue rests on the rules of the 730/2026 return for expenses of 2025; for expenses of 2026 the deduction rules are **assumed unchanged (derived)** until the 730/2027 instructions are published. The article letters of the old TUIR were not re-read on the official text (`citation.verified: false`), and the new TUIR (D.Lgs. 117/2026, in force 2027-01-01) numbering is still to be mapped. Not sure: university fees, gifts for disasters, the public-transport pass (unknown); the gift deduction (secondary). Rests on a bill not yet law: the renovation rates for 2027 expenses, the political-party gift rate, the vet ceiling.
* **FR 2026-v1** (as of 2026-12-23): only the general gift (66%) has an article reference; the others point at the official source and form box. Rests on the 2027 finance law adopted but not promulgated: the adult-child support ceiling and the depreciation cap of furnished lets. Not sure: the compensatory allowance, dependants' housing and adult-child support (the rules behind them are `unverified` in the pack); the retirement-plan ceiling (secondary).
