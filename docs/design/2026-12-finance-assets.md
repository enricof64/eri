# Finance assets («Beni»): the non-financial estate and how it ties into all of ERI (2026-12-13)

Status: design only, nothing built. Companion of `2026-12-finance-evolution.md` (the cockpit design) and of SPEC §922 (the contract this design leads to).
All names, figures and addresses are invented (`alice`, `bob`, «a flat», «a mortgage»); no real property, bank or value appears here.

## 1. Why, and the principle

The owner's requirement: managing assets and wealth is important, and a home, a car, a watch or a piece of art is wealth just like an account. ERI already shows net worth
and has a household view (§900, §917), but «manually valued assets» are listed under `excludes` of the net-worth basis today (`view/adapters.py`), i.e. they are not
really managed. This design makes them first-class: a value with a date and a source, a share of ownership, a history, a debt attached, the money that moves
because of them, the documents that prove them and the project that decides about them.

Principle of ERI: **link everything together.** An asset is a node; accounts, liabilities, transactions, documents and projects are typed edges to it
(section 6). The agent, the screens and the Brain see the same graph.

Three rules carried over from the Finance design:

1. **Every number says where it comes from and how old it is** (§900 `basis`). An asset value always has a date and a source; an estimate is always labelled «estimate».
2. **A machine never changes a value the person typed without the person seeing it.** A provider's figure is stored beside the manual one as a *pending estimate*; accepting it is an approved write (§919 pattern).
3. **Privacy per owner first** (D4, §917): the scope of an asset wins over any link. Being a member of a project that mentions a house does not show its value.

## 2. Research: what other apps do (fetched 2026-12-13)

Finary is the reference competitor. Only patterns are used; no text or asset is copied.

### 2.1 Categories in Finary

From Finary's own help page listing what can be added ([list of available assets](https://help.finary.com/en/articles/6525213-list-of-available-assets-you-can-add-on-finary)):

| Finary category | Notes |
|---|---|
| Investment accounts (brokerage, life insurance, retirement plan, employee savings) | financial, covered by the existing accounts |
| Checking accounts, Savings accounts | financial |
| Loans (mortgage, consumer loan) | liabilities |
| **Real estate** (main residence, second home, rental property) | physical, can be linked to loans |
| SCPI (shares of French real-estate investment companies) | financial-like, a fund |
| Crypto (manual), Crypto exchange (synced), Crypto wallets (by address) | financial-like |
| Crowdlending | loans made to platforms |
| Startups and SMEs (unlisted shares) | private holdings |
| **Precious metals** (gold, silver, platinum, palladium; bars and coins) | physical |
| **Watches** | physical, valued by Finary |
| **Other assets** | catch-all; the examples are works of art, wine, cars and private equity; Finary does **not** value them, the person updates them by hand |

«Collectibles» is not a named category: it falls under Other assets. Kubera, by contrast, markets «if you can own it, it gets a row» and lists real estate, vehicles,
art, watches, domains, precious metals and loans ([Kubera](https://www.kubera.com/net-worth-tracker), secondary reviews: [Finder](https://finder.com/kubera-review));
its help centre says that a home, vehicles, art and jewellery are *not investable assets*, which is a reporting split (investable versus not), not a support limit
([Kubera help](https://help.kubera.com/article/47-investable-assets)). Wealthfolio's native MCP creates alternative assets with an upper-case `kind` enum
(`PROPERTY`, `VEHICLE`, `LIABILITY`, …) and an initial value and value date; later values arrive through its quote-import pair
(`integrations/portfolio-tracker/docs/NATIVE_MCP.md`, tools `prepare_alternative_asset` / `commit_alternative_asset`).

### 2.2 How Finary ties a property to its loan

From the help articles ([link a loan to a property](https://intercom.help/finaryhq/fr/articles/6510884-lier-un-emprunt-a-un-bien-immobilier), [rental property](https://intercom.help/finaryhq/fr/articles/6521619-ajouter-un-bien-locatif)):

- The link is made at creation of either side or later, from the property's settings or from the loan's settings.
- **One loan can be split across several properties**, the amount divided between them.
- The person also enters the **down payment** (the part of the purchase price the loan does not finance).
- **Net holding** is computed on the *remaining principal only* (no interest, no insurance) and uses ownership percentages of both property and loan:
  (purchase value × property share − remaining principal × loan share) ÷ purchase value. Note: it is based on the **purchase** value, not on a current estimate.
- A **rental property** is a category choice; the person gives the rental type, the rent, monthly charges and annual fees. Finary displays monthly gross cash flow
  (rent minus loan payments minus annual fees spread monthly), gross yield ((rent minus monthly charges) × 12 ÷ purchase price including fees), an IRR, a DSCR
  (rent versus loan payment) when a loan is linked, and passive income. The article names no tenant or lease-date fields.
- Estimates: Finary says it values a property with a third-party valuation engine (PriceHubble, using notarial transaction data and machine learning) and refreshes it
  at least weekly; a person adjusts the property's characteristics (a renovation) rather than typing a value ([Finary product note](https://finary.com/fr/actualites-produit/estimer-mon-bien-immobilier)).
- User reports show the weak points: a mortgage not offered by the bank connection, and no support for split ownership (bare ownership / usufruct) ([community](https://community.finary.com/t/comment-connecter-un-pret-immobilier-a-finary/40449), [community](https://community.finary.com/t/mettre-de-limmobilier-lie-a-une-donation-nue-propriete/15254)).

### 2.3 What we take and what we change

| Finary | ERI |
|---|---|
| Net holding on purchase value | **Equity on the latest valuation** (value minus residual principal), AND the purchase-based view for the gain; both labelled in `basis` |
| One loan on several properties | Yes: a link with an `allocation` percentage; the percentages of one liability add up to at most 100 |
| Down payment field | Optional `purchase.down_payment`; used for the cash-on-cash base |
| Automatic estimate hides the manual one | Never: a pending estimate waits for approval |
| Rental metrics on the property page | Same family, but computed from **real transactions** when the person links them (section 7), compared with the expected rent |
| No tenant or dates | Optional tenant name, lease start and end |
| Vendor-locked valuation | Neutral `ValuationProvider` interface; nothing hard-coded (section 8) |

## 3. Categories

A closed list in the contract (`AssetCategory`), plus `other`; the list can only grow by optional additions (v1 rule). Financial holdings (accounts, funds, shares, crypto)
are **not** assets in this sense: they stay accounts and holdings (§900). A person who wants a coin collection or a wine cellar uses the physical categories.

| Category key | Examples (invented) | Useful optional fields (`attributes`) |
|---|---|---|
| `real_estate` | a flat, a house, a plot, a parking space | `subtype` (`residence_primary`, `residence_secondary`, `rental`, `land`, `other`), address text, area, purchase date and price |
| `vehicle` | a car, a motorbike, a boat | make, model, year, mileage, plate hash never stored |
| `watch` | a wristwatch | brand, model, reference, year, box and papers flag |
| `precious_metal` | bars, coins | metal, weight, fineness, quantity |
| `art` | a painting, a sculpture | artist, year, medium, certificate |
| `collection` | coins, stamps, cards, wine, books, instruments | collection kind, item count |
| `jewellery` | rings, necklaces | material, carats |
| `business` | a stake in a private company | percentage, entity |
| `other` | anything else | free label |

Liquidity and investments are covered elsewhere. Liabilities are modelled as accounts with `kind='loan'` (section 5), not as assets, but are shown next to them.

## 4. The asset model

An **asset** (a «bene») has:

- `id` (stable), `scope` (`person:<id>` or `joint:<group>`), `name`, `category`, `currency`, `status` (`held`, `sold`, `archived`), `acquired_on`, `disposed_on`, `notes`.
- **Ownership** `owners[] = {person, share_percent}`; the sum is at most 100 (the rest is held by people outside ERI: «50% mine, 50% a relative»). Joint scope requires owners who are in the household.
- **Valuations**: an append-only history of `{date, amount, currency, source, kind, note}`; `source` is one of `manual`, `purchase`, `appraisal`, `provider:<id>`, `import:<id>`, and `kind` is `declared` or `estimate`. The **current value** is the latest *accepted* valuation. A **pending estimate** is a valuation row with `accepted=false`; it shows as a suggestion with a one-tap approve or ignore.
- The `value` shown is the person's share: `amount × my_share_percent / 100`; the full value is available (`value_total`) for the asset page.
- **Purchase** block (optional): price, date, fees, down payment.
- **Residence/rental** block for `real_estate` (section 7).
- `attributes` (per category, free keys, ignored by old clients).

Staleness: each category has a default review interval (real estate 12 months, vehicles 6, watches and art 12, metals 1 (they are priced by weight), other 12); an older value is flagged `stale` and appears as an «attention» card, never silently summed without its date (same rule as a frozen account).

## 5. Liabilities: mortgage and the property

A liability is a `finance.account` with `kind='loan'` (the model allows it already, §904) plus a **terms** row: `principal_initial`, `principal_residual` (with its date), `rate_annual` and `rate_kind` (fixed, variable), `instalment` and `instalment_every` (month), `maturity_date`, `next_due`, `source` (`manual`, `bank`, `wealthfolio`). Where the bank feed or Wealthfolio gives the residual capital, it is read; otherwise typed. Wealthfolio 3.10+ holds loan amortisation schedules (`loans` capability, §900), so the wrapper reads residual principal from there; where it cannot, the manual terms stand in and are labelled.

Derived numbers (all in `basis` notes):

| Metric | Formula | Notes |
|---|---|---|
| Debt on an asset | Σ over links of `principal_residual × allocation_percent` | principal only, like Finary: no interest, no insurance |
| **Equity** (net value of the asset) | `value (my share) − debt on it × loan share` | on the latest valuation; if the asset is older than its review interval the figure carries the age |
| **LTV** | debt ÷ value | shown as a percentage; a bar with a configurable warning level, no advice wording |
| Gain since purchase | `value − purchase price` | optional, only if purchase price is set |
| Months to payoff | from the terms (closed form) | an assumption, labelled |

A liability can be unlinked (consumer loan), linked to one asset (mortgage on a flat), or split across several (`allocation_percent` per link). A residual-principal update dates the figure; an older one than the next instalment date is flagged.

## 6. Link graph (typed links)

One neutral table of edges so nothing needs a column per kind:

| Link | From → to | Rules |
|---|---|---|
| `asset ↔ liability` | asset → account(kind loan) | `allocation_percent`; both must be in scopes the person sees |
| `asset ↔ account` | asset → account | a **dedicated account** (rent received, condominium paid); transactions of that account are associated by default (section 7) |
| `asset ↔ document` | asset → document ref | `paperless:<id>` or the RAG `doc_id`, with a `role` (`deed`, `insurance`, `invoice`, `lease`, `certificate`, `tax`, `other`) |
| `asset ↔ project` | asset → project id | a Brain project (`pr_<ulid>`) decides about it; many-to-many |
| `transaction ↔ asset` | transaction → asset | `category` of the asset cost or income (section 7), with `origin` (`manual`, `rule`, `account_default`) and a `confirmed` flag |
| `invoice document ↔ transaction` | document ↔ transaction | reconciliation (section 9) |

**Where each side lives.** Assets, liabilities, links and the finance side of transactions live in the `finance` schema. Projects live in mem0-api (`brain_project_links`, `LINK_KINDS` in `brain_core/scopes/spaces.py`). The two are different roles and schemas, so **there is no cross-schema foreign key**: the project side stores a link of a new kind `finance_asset` (value = the asset id); the finance side stores the project id; both are validated at read time and a dangling link is shown as «unavailable» and offered for cleanup. Adding `finance_asset` to the project link kinds is one small additive change to the registry.

**Visibility, the part that must not leak.** Project membership never grants sight of an asset's value. Linking an asset to a project makes the project show the asset's *name and category* to its members; the **value, the debt and the transactions** are returned only to people who can read the asset by its own scope (owner, joint holder). A project page for a person who cannot see the asset says «A linked asset you cannot see». The Brain (`ask_brain`, the Finance agent) resolves through the same check: the identity of the caller decides, not the project.

## 7. Residence versus income property, transactions and real profitability

### 7.1 Residence or rental

`real_estate.subtype` is `residence_primary`, `residence_secondary`, `rental`, `land` or `other`. For `rental`:

- `rent_expected_monthly` (indicative), `lease_start`, `lease_end`, `tenant` (free text, optional, never required, never sent in a notification), `rent_account` (optional dedicated account), `deposit` (optional).
- Annual recurring costs the person expects (property tax, insurance, condominium) as optional `expected_costs[]` for the comparison.

### 7.2 Associating transactions

Each outflow or inflow may be associated with an asset and a **cost/income kind**: income `rent`; cost `condominium`, `property_tax`, `insurance`, `maintenance`, `utilities`, `mortgage_interest`, `mortgage_principal` (a transfer, not a cost), `agency_fee`, `other`.

- **Dedicated account**: if the asset has `asset ↔ account` links, the transactions of that account are associated **by default** (`origin=account_default`). The person can change or remove any single one.
- **Rules**, configurable, per asset: by account, by counterparty or description pattern (a normalised substring, never a regular expression the user types without a limit), by amount range. A rule *proposes*; the person confirms in a batch («12 movements look like condominium for the flat: confirm»). Until confirmed, the association is `confirmed=false` and is **excluded from the profitability numbers** (shown separately as «unconfirmed»).
- **Never silent on another adult's data.** A rule only runs over accounts the caller can already read (their own, or joint ones both holders see). It cannot associate a movement from the other adult's personal account; a joint asset owned by both adults may associate movements of a *joint* account only. Associations never copy a description or merchant into a place the other adult can read (the household sees totals only, §917/§920).
- Storage is a link row (section 10), not a column on `finance.transaction`, so transactions of the wrapper's bank feed and of native import alike can be linked, and removing an asset removes only links.

### 7.3 Effective profitability (year and period)

From confirmed, associated transactions over a period `[from, to]`, in the asset's currency (conversion at the booking date, labelled):

| Metric | Formula |
|---|---|
| Rent received | Σ `rent` income |
| Operating costs | Σ cost kinds except `mortgage_principal` (interest is shown separately) |
| **Net operating income (NOI)** | rent received − operating costs |
| **Gross yield (effective)** | rent received ÷ reference value × 100 (reference: current value, or purchase price: the person picks; both shown) |
| **Net yield (effective)** | NOI ÷ reference value × 100 |
| **Cash-on-cash on equity** | (NOI − mortgage interest − mortgage principal paid) ÷ average equity over the period, or ÷ down payment if the person chose that base |
| **Versus expected** | effective rent ÷ (`rent_expected_monthly` × months in period) − 1; vacancy months noted when no `rent` income appears while a lease is active |
| Costs by category | the kinds above, as a table and a bar |

The screen says «based on N confirmed movements, M unconfirmed ignored». A period without enough data says so instead of showing zero. A year-end summary (period = calendar year) is a read of the same function. All of it is arithmetic: CPU only. This is information, not a tax computation: «to be verified with a tax advisor» stays as in the Finance disclaimer.

## 8. Value updates and valuation providers

**Now: manual only.** The person types a value, a date (default today) and an optional note; the source is `manual`. In wrapper mode a write to Wealthfolio's alternative asset goes through the approval card (`commit_alternative_asset`, later values through the quote-import pair); the sidecar (section 10) keeps the history the provider cannot.

**Architecture: a neutral `ValuationProvider`**, the same shape as the bank-feed `BankFeedProvider` (§904, §910):

```
class ValuationProvider:
    id; categories: set[AssetCategory]; needs: list[CredentialField]   # what the installer must supply
    def valuate(asset: AssetRef, *, as_of) -> Estimate | None          # one asset, no side effect
    def health() -> ProviderHealth
Estimate = {amount, currency, as_of, confidence?, range?(low, high), method, source_label, url?}
```

Rules:

- **No provider is hard-coded or shipped enabled.** A registry (like the bank-feed one) lists those the installer configured, with their own credentials as **host files or secret-store references** (`FINANCE_VALUATION_<ID>_KEY(_FILE)`), exactly like the bank-feed credentials: never in the repository, a log, a push or the database.
- The installer chooses which provider serves which category; a person can turn estimates off for an asset.
- A provider **sees only what the person typed as the asset's descriptive attributes** (make, model, year, area, an address string if the person chose to put one) and only when that asset has estimates on; nothing about balances, owners or other assets. The outbound call is audited (provider, asset id, never the response body in logs).
- **An estimate is always labelled «estimate»** with its date, method and range, and is stored as a pending valuation. It becomes the current value only through an **approved write** (the §919 pattern: `finance_write` approval card, frozen arguments, the agent cannot confirm its own write); a person may also set «accept estimates from this provider automatically for this asset», which is an explicit, revocable setting, and the history still shows `source=provider:<id>, kind=estimate`. A manual value newer than the estimate always wins in the display.
- Providers can fail, rate-limit or change terms: `health()` feeds the existing `data_health` ledger; a failing provider never blocks the screen.
- **Free sources as optional adapters**: open data adapters (for example a per-zone price table) follow the same interface; they give a **range per zone**, not an appraisal, and say so.

**Known providers by category (neutral examples; terms, prices, coverage and licences were NOT verified for this document):**

| Category | Examples that exist (not verified, not endorsed) |
|---|---|
| Real estate (Italy) | the national observatory's per-zone quotation table published by the revenue agency (OMI), as open data (check its licence and update schedule) |
| Real estate (other) | commercial automated valuation APIs; terms and pricing to be checked per vendor |
| Watches | a watch-market price index service with an API (for example WatchCharts) |
| Vehicles | used-car valuation services (for example Autouncle; Eurotax/Autovista in the trade) |
| Precious metals | spot price × weight × fineness, from any spot-price source; computed, no appraisal |
| Art, collections | no general service; appraisals are manual with a certificate document |

None of them is a dependency; each is an adapter file an installer may write or enable with their own account.

## 9. Documents, invoices and reconciliation

Existing tools: the owner mail intake files a forwarded document in Paperless (`docs/operate/mail-intake.md`, SPEC §858) and an order is proposed to Wealthfolio behind an approval; Brain search covers the documents (`search_documents`).

What the Beni add:

1. **Link a document to an asset** with a role. Entry points: from the asset page («Attach a document», searching Paperless by title), from the agent («attach this invoice to the flat»), and from mail intake: when the person's forwarding mail names an asset (subject or first line), the filed document is *proposed* for linking, never linked silently.
2. **Invoice ↔ payment reconciliation.** A document may carry an extracted `{date, amount, currency, counterparty}` (from Paperless's own metadata fields or the existing document text). A reconciliation view lists unmatched documents and unmatched cost transactions of the asset; a match is **proposed** when amount equals within a tolerance and the dates are within a window (default 30 days) and the counterparty text overlaps; the person confirms, which creates the `invoice document ↔ transaction` link. The result: «invoice paid on 2026-03-02, 3 days after the date» or «unpaid invoice» on the asset page. Amounts of documents are read, never edited; Paperless stays the system of record for the file.
3. **What is missing and proposed:** (a) a read-only Paperless lookup by id returning title, dates and tags (the document tools exist; a thin `document_ref` resolver in the finance service is the new part); (b) optional Paperless custom fields `amount`, `due_date` filled by the existing extraction path, so reconciliation is not guessing from text; (c) a mail-intake hint (asset name in the subject). Nothing here reads attachments directly: the sandbox rule stays (the agent never opens an attachment).
4. Documents are linked by reference. Their content is not copied into the finance schema.

## 10. Where it lives: native, wrapper, and the contract

```
screens ─► read contract v1 ─► adapter ─┬─ wrapper: Wealthfolio (alternative assets + loans) + ERI sidecar
                                        └─ native : finance schema
```

- **Native mode**: everything in the `finance` schema (new tables, SPEC §922.2).
- **Wrapper mode**: Wealthfolio supplies what it has: the alternative asset (`PROPERTY`, `VEHICLE`, …; name, currency, current value, value date and the quote history) and loans with schedules. Fields it lacks (ownership shares, category beyond its `kind`, rental data, links, documents, project, pending estimates, review interval) live in an **ERI sidecar** keyed by `(provider, provider_asset_id)`; the contract exposes the merged asset identically in both modes. Writes to Wealthfolio go through the approval card; the sidecar write is ERI's own. What changes in §900: the net-worth `basis` stops saying «manually valued assets» under `excludes` for a person who has them, and lists them under `includes` (with the stale ones named).
- **Capability flags**: `assets`, `asset_valuations`, `liabilities`, `rental_profitability`, `asset_documents`, `valuation_providers`. A screen hides what is missing with a one-line hint.
- **Contract change** (v1, additive): new optional types `Asset`, `AssetValuation`, `Liability`, `AssetLink`, `AssetProfitability`; new optional routes under `/app/view/v1/assets`; new optional fields on existing totals (`components[].kind` gains `asset`). Old clients ignore them; `schema.json` is regenerated at implementation from the pydantic models (not in this PR).

## 11. Household view

Follows §917 and D4 exactly:

- An asset's **share per owner** is the unit. A person's share enters *their own* totals if they opted in («include my assets in the household total»).
- **Joint (co-owned) asset** (owners alice 50%, bob 50%): counted **once** in the household, as the sum of the shares of the owners **who agreed**; the shares of an owner who did not agree are shown as «not shared» and are not guessed. (This is the rule recommended in decision 1 below; the stricter alternative is «counted only when every owner agreed», as for joint accounts.)
- The household shares **names, category and share-weighted value** of co-owned assets only; never the other adult's personal assets' details, valuation notes, documents or linked transactions. A personal asset of one adult contributes only to that person's total, in the total, with no line item unless that person chooses to list it.
- The linked liability follows the asset: the same consent and share rules apply, so the household's net does not count the asset without its debt.
- Profitability and transactions are never shared: the household sees only value and debt.

## 12. Screens (web and Kotlin core)

| Screen | Content |
|---|---|
| **Assets list** | grouped by category; per row: name, my share, value with its date and a `stale` or `estimate` chip, equity if a liability is linked; a total with its `basis` line; an «Add asset» action |
| **Asset page** | header (value, source, date, share), a value history chart with period chips and markers for manual versus estimate; **Debt** (linked liabilities, residual principal, instalment, maturity, LTV, equity); **Income** (rental only: expected vs effective, yields, costs by category, period selector, year summary); **Transactions** (associated movements, unconfirmed ones highlighted, rule suggestions); **Documents** (by role, invoice matching state); **Project** (linked projects); a pending-estimate banner with Approve / Ignore |
| **Add / edit** | category, name, currency, owners and shares, value + date + note, optional purchase, optional rental block; a liability picker or «new liability»; always a manual form first |
| **Reconciliation** | unmatched invoices and payments with proposed pairs |
| **Household** | the shared assets block in the existing household screen (section 11) |

i18n keys (`en` value here; `it` translations go in the catalogues): `assets.title` «Assets»; `assets.add` «Add an asset»; `assets.category.real_estate` «Real estate»; `.vehicle` «Vehicle»; `.watch` «Watch»; `.precious_metal` «Precious metal»; `.art` «Art»; `.collection` «Collection»; `.jewellery` «Jewellery»; `.business` «Business stake»; `.other` «Other»; `assets.value.as_of` «Value as of {date}»; `assets.value.source.manual` «Entered by you»; `assets.value.estimate` «Estimate»; `assets.value.stale` «Not updated since {date}»; `assets.share` «Your share: {percent}%»; `assets.debt` «Debt»; `assets.equity` «Equity»; `assets.ltv` «Loan to value»; `assets.rental.expected` «Expected rent»; `assets.rental.effective` «Rent received»; `assets.yield.gross` «Gross yield»; `assets.yield.net` «Net yield»; `assets.cash_on_cash` «Cash-on-cash»; `assets.tx.unconfirmed` «{n} movements to confirm»; `assets.docs.invoice_unpaid` «Unpaid invoice»; `assets.docs.invoice_paid` «Paid on {date}»; `assets.estimate.approve` «Use this estimate»; `assets.estimate.ignore` «Ignore»; `assets.private_hidden` «A linked asset you cannot see».

## 13. Agent tools

Read tools return compact text under 4000 characters, with the `basis` line. Names (snake_case, final at implementation): `assets_list`, `asset_detail`, `asset_profitability`, `asset_documents`, `liabilities_list`. Writes, each ONE call with an approval card, frozen arguments, never confirmed by the agent: `asset_create`, `asset_set_value` (the «update the value with approval» tool), `asset_link_transaction` (one or a batch with the person's wording), `asset_link_document`, `asset_link_liability`, `asset_accept_estimate`. Also read-only for the Brain: `ask_brain` includes assets the caller may see, and a project page lists its linked assets by the visibility rule of section 6.

## 14. Privacy, logs, notifications

- Values, debts and valuations are sensitive: **never in a push notification, a log line, an error message or a telemetry event** (a push may say «An asset needs a value update», never the name of a work of art or a figure); attention cards on a lock screen carry no amount, as for the rest of Finance.
- Opt-in rules of §917 apply to anything that crosses people.
- Valuation providers get descriptive attributes only (section 8).
- Test fixtures are invented; a test asserts that no endpoint returns another person's asset, that a project member without asset access receives name and category only, and that a pending estimate never changes a current value.
- Erasure removes a person's assets, links and valuations by scope; a sold asset is archived, not deleted, so history stays.

## 15. Alternatives considered and rejected

| Alternative | Why not |
|---|---|
| Put assets in a column of `finance.account` (an «asset account») | An asset has ownership shares, valuation history with provenance and links; an account has movements. Mixing them breaks the bank-feed model. Liabilities do reuse `account(kind='loan')` because they really are balances with movements |
| A generic «custom field» bag only | No type, no staleness, no household rules, no profitability |
| Wealthfolio only (wrapper) | It lacks ownership shares, rental data, links, documents; it also exists once per person, so co-owned assets cannot live there |
| Foreign key from project links to `finance.asset` | Different schemas and roles; a leak path; read-time validation chosen |
| Automatic value from a provider replacing the manual one | Violates rule 2; a wrong estimate silently moves net worth |
| Net holding on purchase value (Finary) | Misleading after years of appreciation; we show both |
| Hard-coding a provider | Breaks the open-source rule that an installer brings their own account |
| Auto-associating transactions silently | Wrong profitability numbers and a privacy risk; confirmation is required |
| One document table per asset | Duplicates Paperless; links by reference instead |

## 16. Decisions for the owner

1. **Co-owned asset in the household total**: count each *consenting* owner's share (recommended: no data is lost when one adult has not opted in) or count the asset only when *every* owner agreed (the joint-account rule, stricter, but a flat could vanish from the household).
2. **Equity basis**: latest valuation (recommended) with purchase-based gain shown beside it, or Finary's purchase-based net holding as the headline.
3. **Estimates**: always a pending suggestion that needs approval (recommended default), with the explicit per-asset «accept automatically» switch available, or no auto-accept switch at all in v1.

## 17. Implementation phases

Small PRs, in order; «not included» is explicit. Each needs the contract schema regenerated, tests and CI green.

| # | Scope | Not included |
|---|---|---|
| 1 | Model, `finance.asset`, `asset_valuation`, ownership, native store, manual value, API (`/app/view/v1/assets`), web list and asset page, net-worth basis includes assets | liabilities, rental, transactions, documents, providers, apps |
| 2 | Liability terms (`account kind=loan`), asset↔liability links, debt, equity, LTV; wrapper reads loans from Wealthfolio | profitability |
| 3 | Residence vs rental block, expected rent, lease dates, tenant | transaction association |
| 4 | Transaction links, dedicated-account default, rules with confirmation, effective profitability (period and year), costs by category | invoices |
| 5 | Document links, `document_ref` resolver, invoice ↔ payment reconciliation, mail-intake hint | OCR of new fields |
| 6 | Project link kind `finance_asset`, project page block, `ask_brain` coverage with the visibility rule | project budget |
| 7 | Wealthfolio adapter for alternative assets with the ERI sidecar; household shares of assets | other providers |
| 8 | `ValuationProvider` registry, pending estimates, approve flow, one open-data adapter as reference | any commercial provider shipped |
| 9 | Kotlin core and app screens (list, page, add) with en+it strings | desktop-specific work |

Not included anywhere in this plan: automatic valuation without approval, tax computation, inheritance or beneficiary packs, shared access for non-household viewers.
