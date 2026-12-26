# Italy

Parameter packs for personal income tax (IRPEF and local surcharges, rental flat tax, the 19% and other deductions, the payment calendar).

**`tax_year` is the year the income is earned** (`2026` = income earned in 2026, declared in 2027). The files are `<tax_year>-v<version>.json`; a correction is a new version, an old file is never edited.

Sources are official where possible: the tax agency's form instructions and circulars, the lower house's dossiers on the budget law, the finance ministry's local-tax pages. Every rule names its source in the file and says how sure it is (`verified`, `secondary`, `unverified`, `unknown`; see the [overview](../README.md)).

## What is modelled

Income tax brackets; the flat tax on rents (standard, agreed-rent contracts, short lets on a second unit) and the ordinary-regime flat abatement; the flat tax on crypto-asset gains (a regime); three municipal surcharges as examples (flat rate with an exemption threshold that works as a cliff); deductions from the taxable base (mandatory and supplementary pension contributions); 19% to 35% reductions of the tax (health, mortgage interest, funeral, school, agent fees, student rent, insurance, veterinary, donations); the payment and declaration calendar, estimated.

## What is not modelled

Each pack lists its **gaps** (`gaps` in the file); the estimate prints them as «not modelled». The main ones for Italy: the employee work deduction and the payroll wedge relief (piecewise formulas), dependants, the high-income limits, tiered regional surcharges, building bonuses (ten instalments), tenant deductions, foreign assets. A gap is a rule the current vocabulary cannot say; it is never silently dropped, and never guessed.

## Review before relying on it

### 2026-v1.json (as of 2026-12-23)

Every rule that is not `verified`, with the reason it needs a human:

| rule | confidence | note |
|---|---|---|
| `rental_ordinary` | unverified | no source recorded in the research draft |
| `rental_cedolare_secca` | secondary | read from a secondary or partial source, or derived |
| `rental_cedolare_concordato` | secondary | read from a secondary or partial source, or derived |
| `municipal_surcharge` | secondary | read from a secondary or partial source, or derived |
| `relief_transit_pass` | unknown | not applied by the estimate until confirmed |
| `tax_calendar` | secondary | pending law: The dates for income year 2026 are inferred from the 2026 calendar (secondary sources); the official 2027 calendar is not published. read from a secondary or partial source, or derived |

Gaps: `employee_work_deduction`, `payroll_wedge_relief`, `family_dependants`, `high_income_recapture`, `regional_surcharge`, `municipal_surcharge_coverage`, `employee_substitute_taxes`, `building_bonuses`, `tenant_deductions`, `deduction_details`, `foreign_assets`, `severance_pay`, `social_contributions`, `law_2027_pending`, `code_renumbering`, `declaration_without_730`, `refund_timing`.
