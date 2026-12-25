# finance-match-golden

The cases that hold the Rust matching cores (`rust/crates/eri-finance-match`) to the Python they
port (the `finance_agent` package: `cashflow`, `plan/merchants`,
`plan/transfers`, `plan/subscriptions`, `plan/cashflow_annual`, `plan/rules`). The model is `shared/netguard-golden`.

```
python3 shared/finance-match-golden/gen.py          # rewrite cases.jsonl
python3 shared/finance-match-golden/gen.py --check  # exit 1 when the file is stale
```

`cases.jsonl` is generated from the Python, so the expectations are observed, never typed. Everything
is invented (card noise, weekends, fees, price steps, trials).

| Kind | What it holds | Compared |
|---|---|---|
| `merchant` | `fold`, `merchant`, `mkey`, `normalise` of noisy descriptions | byte for byte (stored rules carry these keys) |
| `transfers` | accounts, transactions, the resolved pairs, ties and tiers | ids, kind, fee; scores to a thousandth |
| `subs` | transactions and `today`, the streams and events | key, cadence, dates, tier, `sid`; confidence to a thousandth; cents within one |
| `rules` | rule trees and movements, category, source and rule id | exact |
| `pay_period` | income credits (month-end clamp, weekend shift, holiday, 14-day cycle, irregular, two incomes, late payday, decoys), the streams and the period | exact (confidence in basis points) |
| `account_roles` | accounts, movements and streams, the role suggestions with reasons and (CF1b) the `roles[]` tags of each account | exact |
| `subs_drift` | a request in `annual_mode: drift` (three real recurring costs among decoys, a short history, a narrow band, a January date, a monthly item with a yearly fee, a falling price, one item per regularity class) and the `annual` block | exact (the spec-named floats within a thousandth) |

| `own_pairs` | transfers between the person's own accounts (CF1b): a lone pair, two candidates, a 2x2 set, the window, the exclusions (same account, pending, already a transfer, real spend, another currency, linked, rejected), the pool class and the sweep kind from the roles | exact |
| `expected_match` | expected occurrences against booked payments (CF3): paid, changed, early, review, suggested, duplicate, late, missing (monthly and annual), skipped, manual paid (live, expired, superseded), a tie, an assignment where greedy fails, confirmed and refused movements, an income occurrence, an anonymous standing order, the internal-transfer decoys, the grace parameter | exact |
| `cf_forecast` | the DETERMINISTIC line of the cash forecast (CF6, `paths: 0`; held by `cargo test -p eri-finance-engine --test cashflow`, not by the match crate): a hand-checkable month, a probability at one half, a window straddling today, month-end clamping and a two-month repeat, a weekday-class history with an empty class, pools with a standing and a neutral transfer, two pools of the same kind joined by a top-up (`split_personal`), the lowest day inside the period, the first day under the buffer, and the requests both sides must refuse (`expect: {error: true}`) | exact, every field |
| `fx_transfers` | a debit in the base currency against a credit in another one at 1%, 2% and 4% off: weekdays, a Friday, a Saturday, a Sunday, Friday to Monday (the weekend tolerance is a Saturday or Sunday inside the range) | exact (pairs, kind, FX cost) |
| `reserve_plan` | the reserve plan (CF4): the schedule by largest remainder, funded and fully funded reserves, catch-up, past due, no payday, months left, the runway parameter, irregular buckets under, at and one cent over the cap, drop order with ties, no figure, a zero cap | exact |
| `cf_goal_eta` / `cf_debt_payoff` | the goal ETA and the debt payoff of the cash-flow appendix (CF13, held by `cargo test -p eri-finance-engine --test appendix`): a hand-checkable zero-rate plan and its what-ifs, a rate, a target already reached or never reached, paydays in the past or repeated or today, a target date with and without a rate; the three reference debts (snowball, avalanche, custom, no rolling), a minimum below the interest, a zero balance, equal rates, a short horizon, a capped schedule, and the requests both sides must refuse | exact, every field |

Who runs it:

| Side | Test |
|---|---|
| Python (the file is not stale) | `test_finance_match_golden.py` next to the finance agent tests |
| Rust | `cargo test -p eri-finance-match --test golden`; the `cf_forecast` cases: `cargo test -p eri-finance-engine --test cashflow`; the appendix cases: `--test appendix` |

Whoever changes a rule in the Python regenerates this file, and the Rust test then fails until the crate
agrees. Known differences are listed in `docs/dev/eri-finance-match.md` ("Held to Python"); each has an explicit
test on both sides (`divergences.rs`, `test_finance_match_divergences.py`). Note the golden covers the shared behaviour: ties at an exact 0.05 gap are avoided
by the fixtures (Python sums floats, Rust sums thousandths).
