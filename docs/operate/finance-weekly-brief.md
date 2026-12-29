# The weekly portfolio brief (`finance-weekly`)

Once a week (Sunday evening by default) ERI writes a short, plain-language summary of a person's portfolio and puts it in two places: a **page in the Brain**
(a searchable document, `finance-week-<year>-W<week>`) and **one short notification**. It is off by default.

It reads the portfolio through the **finance view contract** (`/app/view/v1/*`, the one the screens use), so it works the same whether the server's portfolio source
is the native one or a legacy wrapper, and it needs no access of its own to any outside portfolio service. It replaces the host script `scripts/wealth-snapshot.py --weekly`
for portfolio figures (that script's spending digest is a different feature and is not touched).

## What the page says

Top: **three lines** (net worth and the week's change, how many news items matter, the first risk). Then the details:

| Section | Where it comes from |
|---|---|
| Performance: week, last 30 days, year to date; money added in the period | the finance view (`net-worth`) |
| What moved the week: best and worst positions, by value | `movers` |
| How it is spread: class, currency, region | `allocation` |
| Liquidity: bank and savings accounts against the account total | `accounts` |
| Coupons and dividends of the last 30 days | the investment accounts' dividends and interest movements |
| Bond maturities | **not available**: the contract carries no maturity or coupon yet, so the page says so instead of guessing |
| Risks to look at | **computed by code** with visible thresholds: one position too large, too much outside the base currency or in one region, low liquidity, a sharp weekly fall, stale or missing prices |
| News of the week | web search per position (name and symbol only) plus a couple of general market queries; one model call ranks them by impact (high/medium/low) and direction, and says why |
| Month summary | added to the first brief of each month (the last 30 days) |
| What I do not know | every section that could not be read |

**Facts and guesses are kept apart.** Figures and risks are computed from your data. In the news section the *fact* is what the source says (with its link and the day it was read;
the publication day is not invented: it says «see the source»), while the *assessment* is labelled as the model's hypothesis. Nothing tells you to buy or sell: a filter removes
such wording and the page uses «da valutare» with a reason. It is information, not advice.

## Privacy

* The only text that leaves the server is a search query made of an instrument's **name and symbol** (plus the general market queries). No amount, weight, account or person is in a query.
* The model sees the instrument names and the search snippets, **never an amount or a weight**; the code attaches weights afterwards.
* The job is registered as a **private** background job (`finance_brief` in Settings > Models > Background jobs): a cloud model is refused unless the owner explicitly allows it for private jobs.
  The default is the local batch model.
* The notification holds percentages and counts only, never an amount (it can be read on a lock screen).
* The page is stored for the person's own user id only.

## Turning it on

1. The finance view must work (`FINANCE_VIEW_ENABLED`, `FINANCE_VIEW_BASE`, the finance service registered) and a web search provider should be configured (without one the page still goes out, with the figures and a line saying the news could not be searched).
2. Set `FINANCE_WEEKLY_BRIEF=1` on brain-assist (variables: `docs/operate/env/assist-security-and-stores.md`).
3. Add one line to the host crontab, next to the other brain-assist jobs. The job decides itself whether it is due, so the line may be frequent:

```
*/15 18-23 * * 0,1 bash /path/to/cron-job.sh finance-weekly >/dev/null 2>&1
```

   (`cron-job.sh` is the same wrapper the briefing uses: `POST /v1/internal/jobs/finance-weekly` with the internal token.)
4. Try it first without sending anything: `POST /v1/internal/jobs/finance-weekly` with `{"dry_run": true, "force": true}` returns the page text and the notification and stores nothing.

## Behaviour to know

* **Idempotent.** One brief per ISO week (state file: week and month keys only). A second run in the same week does nothing; a notification that nobody received is retried on the next tick without rewriting the page.
* **Due window.** From `FINANCE_WEEKLY_BRIEF_AT` on `FINANCE_WEEKLY_BRIEF_DAY` for `FINANCE_WEEKLY_BRIEF_GRACE_H` hours; a server that was off in that window skips the week.
* **Failure is visible.** If the net worth cannot be read the job ends with status `error` (the usual job alarm), not silence. A failing news search or model call only shortens the page.
* **Mail.** This job has no mail delivery of its own (the notification and the Brain page only); a mail copy would need its own channel and is not part of this job.

## Retiring the legacy host job

`wealth-snapshot.py --weekly` (cron `wealth-brain.cron`) reads the legacy wrapper and stops working when that service is switched off. Once the brief is on and you are happy
with it, disable the weekly line of that cron. Past `wealth-week-*` documents stay in the Brain; new pages use the prefix `finance-week-`.
