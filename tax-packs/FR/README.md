# France

Parameter packs for personal income tax (the scale, the family quotient, the decote, social levies on property and investment income, furnished and unfurnished rental regimes, donations, home-employment and childcare credits, the declaration calendar).

**`tax_year` is the year the income is earned** (`2025` = income earned in 2025, declared in spring 2026). The files are `<tax_year>-v<version>.json`; a correction is a new version, an old file is never edited.

The `2026` pack rests on the finance bill adopted on 2026-12-18 and **not promulgated** at the as-of date: its rules carry `pending_law` where they depend on it, and the estimate must show them as «at risk» until a new version confirms the final law.

Sources are official where possible (the public-service portal, the tax simulator, the National Assembly's adopted text). Every rule names its source in the file and says how sure it is (`verified`, `secondary`, `unverified`, `unknown`; see the [overview](../README.md)).

## What is modelled

The income tax scale per part and the household tables for a couple and for a single person (parts by number of members); the decote (as a linear taper of the gross tax, per situation); the 10% allowance for professional expenses (to its maximum); social levies on property, furnished-rental and capital income, and the flat tax on capital income (a regime); the regimes for unfurnished (micro-foncier / real) and furnished rentals (micro-BIC / real) with the threshold that selects them; donations (the 75% band with its dated ceiling and the overflow into the 66% band, five-year carry-forward recorded); political donations; the home-employment and childcare credits inside the overall 10000 euro cap on tax advantages; the compensatory allowance, dependants' housing and adult-child support; the declaration calendar by zone.

## What is not modelled

Each pack lists its **gaps** (`gaps` in the file); the estimate prints them as «not modelled»: the finer family-quotient cases (lone parent first child, complementary reductions, shared custody), the minimum of the 10% allowance and actual costs, the percentage ceiling on donations, per-child and income-linked credit details, the retirement-savings deduction, rental deficit rules, capital gains and the wealth tax. Salary social levies are taken from the payslip, not computed.

## Review before relying on it

### 2025-v1.json (as of 2026-12-23)

Every rule that is not `verified`, with the reason it needs a human:

| rule | confidence | note |
|---|---|---|
| `decote_single` | secondary | read from a secondary or partial source, or derived |
| `decote_couple` | secondary | read from a secondary or partial source, or derived |
| `furnished_rental_social_levy` | secondary | read from a secondary or partial source, or derived |
| `capital_income_flat_tax` | unverified | no source recorded in the research draft |
| `micro_foncier` | unverified | no source recorded in the research draft |
| `reel_foncier` | unverified | no source recorded in the research draft |
| `pick_foncier` | unverified | no source recorded in the research draft |
| `compensatory_allowance` | unverified | no source recorded in the research draft |
| `dependant_housing` | unverified | no source recorded in the research draft |
| `adult_child_support` | unverified | no source recorded in the research draft |
| `tax_calendar` | secondary | read from a secondary or partial source, or derived |

Gaps: `zones`, `household_details`, `employment_allowance_minimum`, `payroll_social_levies`, `donation_income_cap`, `home_employment_details`, `flat_amount_credits`, `overseas_extra_cap`, `rental_details`, `capital_gains_wealth`, `advance_payments`.

### 2026-v1.json (as of 2026-12-23)

Every rule that is not `verified`, with the reason it needs a human:

| rule | confidence | note |
|---|---|---|
| `ir_brackets` | verified | pending law: Adopted by the National Assembly on 2026-12-18 by the use of article 49.3; not promulgated at the as-of date: the Constitutional Council decision is pending. |
| `household_parts_couple` | verified | pending law: Adopted by the National Assembly on 2026-12-18 by the use of article 49.3; not promulgated at the as-of date: the Constitutional Council decision is pending. |
| `household_parts_single` | verified | pending law: Adopted by the National Assembly on 2026-12-18 by the use of article 49.3; not promulgated at the as-of date: the Constitutional Council decision is pending. |
| `decote_single` | secondary | pending law: Adopted by the National Assembly on 2026-12-18 by the use of article 49.3; not promulgated at the as-of date: the Constitutional Council decision is pending. read from a secondary or partial source, or derived |
| `decote_couple` | secondary | pending law: Adopted by the National Assembly on 2026-12-18 by the use of article 49.3; not promulgated at the as-of date: the Constitutional Council decision is pending. read from a secondary or partial source, or derived |
| `employment_expenses_allowance` | secondary | read from a secondary or partial source, or derived |
| `capital_income_flat_tax` | unverified | no source recorded in the research draft |
| `micro_foncier` | unverified | no source recorded in the research draft |
| `reel_foncier` | unverified | no source recorded in the research draft |
| `pick_foncier` | unverified | no source recorded in the research draft |
| `compensatory_allowance` | unverified | no source recorded in the research draft |
| `dependant_housing` | unverified | no source recorded in the research draft |
| `adult_child_support` | unverified | no source recorded in the research draft |
| `tax_calendar` | unverified | pending law: The official calendar for income year 2026 is not published: every date is shifted from the 2026 pattern by the same weekday, and estimated. |

Gaps: `zones`, `household_details`, `employment_allowance_minimum`, `payroll_social_levies`, `donation_income_cap`, `home_employment_details`, `flat_amount_credits`, `overseas_extra_cap`, `rental_details`, `capital_gains_wealth`, `advance_payments`, `law_2027_pending`, `commuting_exemption`.
