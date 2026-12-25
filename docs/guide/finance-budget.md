# ERI Finance: Budget and cash

*Finance is experimental. Figures are estimates built from your own bookings; do not rely on them for decisions that matter and
keep your own records. ERI never moves money: everything here is a plan on screen.*

The **Budget and cash** zone answers two questions: *how do I split this month?* and *will I have the cash when the big expense
arrives?* It has two tabs. Every number below is invented.

## This month

**Spendable this month** is what is left of your expected income after the costs you already know about: recurring bills,
the monthly amount you put aside for reserves, savings goals and the minimum payment on debts, and your share of the household
account. It is a plan, so it does not change when you buy a coffee. Next to it, **Available until payday** is the cash view: it
also reflects today's balance and what you already spent, and it is what the daily allowance uses. The screen says why the two
differ.

Example: Alice expects 2,400 this month. Rent, subscriptions and insurance take 1,300, reserves 150 and a savings goal 200.
Her spendable month is 750.

### The Allocation

The **Allocation** is where you split that 750 across your flexible envelopes (dining out, gifts, clothes...). It is the only
place that sets a month's targets.

- **Already taken out by your recurring costs** (the lines with a lock) come from your own recurring items, reserves, goals and
  debts. They are not envelopes: you cannot take money from them and you do not edit them here.
- **Free margin, by envelope** is the rest. The title shows the free margin and how much you assigned. You may leave part of it
  unassigned.
- If your targets add up to more than the free margin, a banner says so and **nothing changes by itself**. Choose **Reduce in
  proportion** (it shows the result first and never goes below what you already spent) or **Edit by hand**.
- **Use the suggested split** fills the fields with the median of your last three full months per envelope, scaled down to fit.
  It saves nothing until you press **Save the allocation**.
- Only the current month can be edited. The classic Budget view keeps the definitions of the envelopes (categories, rollover)
  and shows the month's amounts read only.

### Regularity

Recurring costs are listed as regular, drifting, late or missing, so a price rise or a forgotten payment shows up.

## Cash and year

- **Projected cash** for 30, 60 and 90 days with a band of likely and pessimistic outcomes, the lowest day and what is coming.
- **Reserves** for costs that come once a year or irregularly (car insurance, a roof repair). A reserve is an earmark in
  ERI's books, not a bank transfer: you move the money yourself. Each reserve shows its due date, planned amount, earmarked so
  far, what to set aside at the next payday, and whether you are **on track**, **behind** or **ahead**. A reserve exists only
  after you accept it from the suggestions; ERI never creates one for you.
- **The year ahead**: big planned expenses by month for the next 12 months, so heavy months show early.
- **Monthly report**: money in, bills, spending and what you kept, month by month, the best month, and where the money went by
  envelope. A month in progress is shown but never counts as the best. Transfers between your own accounts are not income or
  spending.

## Alerts

**Trend alerts** are off until you turn them on (*Warn me about the cash trend*). If, keeping your recent trend, your cash would
not reach a big expense, ERI tells you early, with the numbers and what would change it: set aside more, spend less per day, or
the date. They repeat only when the situation worsens, and they respect **quiet hours** (nothing is sent in them, but the screen
still shows the alert). The "remember this reserve" nudge uses the same alerts and the same daily cap. ERI states what the
numbers show; it never advises what to buy or sell.

## When a number looks wrong

The free margin is missing when ERI cannot work it out (no income schedule yet): the Allocation then compares nothing and you can
still set targets. Check that your income and recurring items are confirmed, and that each account has its role (income,
spending, household, savings). Operator notes: [finance-plan.md](../operate/finance-plan.md); design:
[cash flow](../dev/eri-finance-cashflow.md).
