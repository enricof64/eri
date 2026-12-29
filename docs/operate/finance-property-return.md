# ERI Finance: costs and return of a property

Spec: SPEC 922.13 (`docs/brain-assist/spec/0922-finance-assets.md`). Needs the assets store (`FINANCE_ASSETS_ENABLED`). Nothing is a new switch and no existing number changes: the
section is an additional read, `GET /app/view/v1/assets/{id}/return`, drawn on the property's page of the web app and of the Android and iOS apps (read only there).

All names and figures below are invented.

## What you enter, and where

| What | How | Notes |
|---|---|---|
| Purchase price, date, down payment | the asset's purchase block | the date (or `acquired_on`) starts the holding period |
| Notary, agency, furniture, renovation, taxes, other | purchase lines, on the web page of the property | leave the amount empty for a cost that exists but is not priced yet (the furniture): it shows as **to add** and the total says it is incomplete. A cost that does not exist (no agency) is simply not added |
| Condominium, utilities, insurance, taxes, maintenance | link the bank movements to the property (cost kind), a rule by account, text or **bank category**, or a dated line | a dated line is one amount, or a series (every month, quarter or year, until a date) |
| Rent, short-term platform income | linked movements, or dated lines | keep the older short-term period and the later fixed rent as separate lines or links: all history is kept |
| The loan | link the loan to the property | interest comes from linked movements or dated `mortgage_interest` lines |

Do not enter the same cost twice (once linked from the bank, once as a dated line): they are added together. `fees` in the purchase block is the old single lump; use lines instead.

## The costs a property takes depend on its use

| Use | Cost kinds (typed lines, links and rules) | Purchase lines |
|---|---|---|
| Own use (main or second home, garage) | condominium (ordinary), condominium (extraordinary), works (improvements and repairs, one dated entry each), loan interest | notary, agency, renovation, taxes, other. **No** furniture; bills and insurance are the owner's own costs and are refused |
| Let out (furnished or not) | all of the above plus furniture and fit-out, utilities, insurance, property tax, maintenance, other costs of the activity | all, furniture included |

A property with no declared use keeps accepting every kind of link it accepted before (nothing already linked changes); typed lines then follow the own-use list.

## A garage or parking space

A garage is its own asset (use: *Garage or parking space*) with its own ownership shares, its own purchase breakdown and its own costs. Point it at the flat it belongs to with the attribute `appurtenance_of` set to the flat's asset id.
Ownership shares per person (for example 67.97% and 32.03%) are supported on any asset: each person's value, debt share and net worth use their own share.

## What the section shows

1. **What it cost**: the total and each line. An unpriced line says *to add*.
2. **Running costs**: per month and per year over the last twelve months, by kind. Kinds with no record at all (property tax, insurance, condominium) are named: until you add them the net figures are an upper bound.
3. **Income** since the purchase, split by fixed rent and short-term.
4. **Return**: gross and net yield per year on the acquisition cost, net after loan interest (with a loan), cash-on-cash, how much of the cash you put in is back, and the payback month when reached.
5. **Year by year**: the last years, a part-year is marked.

A figure that cannot be computed is a dash, never zero. Typical reasons: no purchase price, no purchase date, a loan with no interest recorded for a year, a loan with no down payment (the cash you put in is unknown).

## How the figures are defined

- Cost basis is the total acquisition cost.
- Gross yield is income divided by the basis; net yield is income minus operating costs, divided by the basis. Over the whole holding both are an **average per year** (the total divided by the years held).
  A single year's yield is not scaled up: a part-year is flagged instead.
- Operating costs never include the loan. Interest is shown on its own; principal repaid is a transfer, not a cost.
- Cash invested is the acquisition total, or with a loan the down payment plus the acquisition costs other than the price.
- Cash-on-cash is the average yearly cash left after operating costs, interest and principal, divided by the cash invested.
- Payback is the first month in which the cumulative cash left reaches the cash invested. Before that, the section shows the progress and, only if the pace is positive, a projection that assumes the current average pace continues.
- No tax is computed. Verify with a tax advisor.

## Schema and rollback

One additive table, `finance.asset_line`, in `schema_assets.sql` (idempotent); `schema_assets_rollback.sql` drops it first. The acquisition lines live inside the existing `purchase` JSON, so they need no
change. Rolling back removes only the typed lines; the purchase lines stay in the asset until the asset is edited.

## Not verified on a device

The Compose section and the web page were checked by unit tests and compilation only; they have not been looked at on a phone or a screen reader.
