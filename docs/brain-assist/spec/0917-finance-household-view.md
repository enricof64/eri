## 917. ERI Finance: the household view, server side (2026-12-13, branch `fin-household`)

Owner decisions of 2026-12-12 (design `docs/design/2026-12-finance-evolution.md` §15 D1 and D4, §4 «Privacy model per view»): a Finary-style
family view, **opt-in per person**; an adult **never sees the other's personal spending categories**. This section is the server half: the contract
addition (`Household`, optional, inside v1), the store, the routes and the forwarding. Read only for the data, nothing deployed, **off by default**.
The web screen is the next step.

### 917.1 Contract

- **Who is in a household** is operator configuration, like the account map: `"households": {"home": ["alice", "bob"]}` in the scope file
  (`FINANCE_SCOPES(_FILE)`, two people or more). A person cannot add themselves; a person in no household gets 404 and `capabilities.household = false`.
- **What is shared** is a `HouseholdShare` per person: their **totals** (assets, liabilities, financial assets, as of a date) and their **joint accounts** (id, name,
  kind, value, holders). Never an account of their own, a movement, a category or a merchant: the model has no field for them, so no screen can show them.
  Personal totals exclude the joint accounts (taken out of the person's own net worth), so a joint account is **counted once**, and only when **every
  holder in the household agreed**; otherwise it is listed with `counted=false, reason=not_all_holders_shared`. An inactive (dormant) joint account is left out.
- **Opt-in, off by default, revocable.** `PUT /app/view/v1/household/consent {"include": bool}` acts ONLY on the caller (identity from the signed header; the body is exactly
  `include`, anything else is 422). Turning it on starts from nothing and then publishes the caller's own figures; turning it off **deletes** them at once, so the next
  request of the other adult shows the member as not shared, with no figure (`None`, never a zero).
- **How the figures arrive.** Each person's figures come from THEIR OWN reads (their Wealthfolio connector or their native accounts): finance-agent never reads
  another person's portfolio. They are refreshed when that person opens the household screen or the Today screen, and only if they agreed; a refresh that fails leaves the
  previous figures, and a member's `as_of` / `stale_days` (warning from 7 days) say how old they are. The store is the native `finance` schema (table
  `household_share`): the household view needs `FINANCE_NATIVE_ENABLED` (the people can all stay on the wrapper: list nobody in `FINANCE_NATIVE_USERS`), else 404.
- **Reads/writes**: `GET /app/view/v1/household` → `Household` (`household_id`, `my_sharing`, `members[]`, `totals[]` in the three net-worth views with a `basis`
  that names who is included and who is not, `joint[]`); `PUT …/household/consent`. `GET /status` gains `capabilities.household`.
- **brain-assist** forwards `GET /v1/finance/view/household` like every other read and ONE write, `PUT /v1/finance/view/household/consent` (the person's own switch, no
  approval card: it moves no money and only concerns the caller). No other write is forwarded.

### 917.2 Tests and what is verified

`tests/test_household.py` (12 × 2 backends): off without the store or outside a household; nothing shared by default and a missing figure is not a zero; opening a screen
publishes nothing for somebody who did not agree; one person sharing, the joint account left out until both agree and then counted once, with the three totals;
the serialised answer never contains the other adult's account names, movement texts or merchants, and a member has only the fixed set of fields; revocation deletes
the figures and applies on the next request; the body cannot name another person; a dormant joint account; stale figures; a publish for a person who did not
consent is ignored. `brain-assist/tests/test_finance_view.py` (+4): the household path, the one write, the body shape, nothing else writable.
**Not verified**: a real two-person household on the real services (the first real call is the flag turned on); currency conversion (amounts are in the base currency as
the adapters give them). **Not done, on purpose**: the screen (web, then the apps), shared envelopes and the split rule (D5 is undecided), read-only family invites.
