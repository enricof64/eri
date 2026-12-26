# Tax parameter packs

Versioned sets of tax parameters, one directory per country, shipped as **data**. They are generic law: brackets, rates, allowances, reliefs, regimes, calendars, with their sources. Nothing in a pack describes a person, a residence or a choice; those are inputs to an estimate, never part of a pack.

ERI Fiscale (an estimate of the income tax, with the reserve to set aside and a comparison of the tax already withheld against the tax due) reads a pack through the loader in [`eri-finance-engine`](../rust/crates/eri-finance-engine/src/tax/mod.rs). **Everything it produces is an estimate, not tax advice.** The design is in [`docs/dev/eri-finance-cashflow.md`](../docs/dev/eri-finance-cashflow.md), sections 27 and 28.

```
tax-packs/
  IT/ README.md  2026-v1.json
  FR/ README.md  2025-v1.json  2026-v1.json
  agents/        the tax agents' catalogues (see agents/README.md): what a tax agent may PROPOSE
```

* The file is `<tax_year>-v<version>.json` and lives in the directory of its two-letter `country`.
* **`tax_year` is the year the income is earned**, in every country.
* A version is **never edited**: a correction is a new file with the next version number. An estimate keeps the version it used.
* The format is [`eri.fiscale.pack/1`](../rust/crates/eri-finance-engine/schemas/tax-pack-1.schema.json). The Rust loader is the authority (it refuses ascending-bracket mistakes, unknown rule kinds, broken references); the schema is the shape, kept equal to the loader by a test.
* Money is integer cents, rates are basis points (1 bp = 0.01%). Nothing is rounded in a pack.

## How sure is each rule

Every rule carries a `confidence`:

| value | meaning |
|---|---|
| `verified` | read in an official text (law, agency instruction, official simulator) |
| `secondary` | read in an official source only in part (a search extract), or in a secondary source, or derived from an official source of the year before |
| `unverified` | recorded by the research without a source we can cite; needs a human before anyone relies on it |
| `unknown` | not checked at all; the estimate **does not apply** it and says so |

`verified` means the research read an official text; it is not a promise that a person has reviewed it. A pack is reviewed by a person before it is committed (section 27.8), and each README lists what the review must look at.

A rule that rests on a law adopted but not yet in force, or challenged, carries `pending_law`: the estimate shows its result as «at risk».

## What a pack does not say

A rule of the law the vocabulary cannot express is **not hard-coded and not guessed**: it is listed under `gaps` with an explanation, and the estimate prints it as «not modelled». When the vocabulary grows the rule is added in a new version.

## Names the packs use

A rule's `base` is a name. The estimate resolves it like this:

* `taxable_income`: the personal income pool after the regimes and the deductions from the base. `reference_income`: the same pool before the deductions, plus income taxed separately. `gross_tax`: the tax of the bracket schedule, before reductions. These are computed.
* The `kind` of an income (`employment`, `rental_unfurnished`, `rental_furnished`, `capital_income`, `crypto_gains`...): its net amount after its regime.
* The `kind` of a declared item (`health_expenses`, `donations`, `mortgage_interest`...): the sum of the confirmed items of that kind.

The `regime` of an income names one of the pack's regimes (`cedolare_secca`, `micro_bic`, `pfu`...). A flat-tax regime takes the income out of the personal pool and taxes it at its own rate; an income with no regime goes to the pool (after the pack's threshold, where a regime selection exists).

A household `situation` (`single`, `couple`) picks the household table and the decote. Residence zones and municipality codes pick calendar windows and local surcharges.

## How a relief reads

`rate_bp` applies to the **eligible base**: the amount spent or paid, after the `floor_cents` (a franchise: the first part of the base that gives nothing) and up to the `ceiling_cents` (a ceiling **on the base**, not on the benefit; a ceiling that is the largest benefit is written as that amount divided by the rate). A `group` has an aggregate ceiling on the **benefits** of its members. What is above a ceiling goes to `overflow_to`, if there is one. A ceiling that changes on a date is a list of periods, read at the date each expense was paid.

## Your own values

A pack can be adjusted without touching the shipped file: a person's **custom set** (same format, `origin: custom`, labelled «custom, unverified») overrides or replaces it for that person, and serves any country with no shipped pack. A country with no pack is never guessed: the estimate falls back to the custom mode.

## Updating a pack

See [CONTRIBUTING.md](CONTRIBUTING.md).
