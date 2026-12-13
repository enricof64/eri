## 918. ERI Finance on the web: the Household screen and the advisor's context (2026-12-13, branch `fin-hh-web`)

The web client of the household view (§917, owner decisions D1/D4 of 2026-12-12), on the same read contract. Read-only data; the one write is the person's own
sharing switch. Nothing is turned on by this change: the tab appears only when the server declares `capabilities.household` (a household is set up and the
native store is on).

### 918.1 Contract

- **A fourth section, «Household»**, next to Today, Portfolio and Budget, shown only when `status.capabilities.household === true`. One read (`household`).
- **The switch comes first.** «Share with my household» (off by default) explains what is shared (totals only) and what never is (accounts, spending,
  categories); a button turns it on or off through `PUT household/consent {include}`, and the screen draws the `Household` the server answers with. Turning it off
  says the figures are deleted.
- **The totals** (total, net, financial) of what is shared carry the usual **basis**: who is included, who is left out, from where, as of when. With nobody
  sharing there is a sentence, never a zero. Each **person** is a row: «Not shared», «Waiting for figures» (sharing is on, nothing published yet), or their net
  total with its date and a «N days old» chip from 7 days. **Joint accounts** are listed once, «Counted once» or «Not counted: not everyone shares».
- **What the screen cannot show**: the `Household` model has no field for another adult's accounts, movements, categories or merchants, and a test asserts
  the response keys. Names from the data are escaped.
- **The advisor knows the screen.** The page tells the dock which screen is open (`setDockPage`: «Finance · Budget 2026-12», «Finance · Household»…), so
  «explain this» needs no context typed into the question; ERI consults the Finance specialist as for any finance question. The question text is unchanged.
- English and Italian strings (`finance.hh.*`, `finance.nav.household`). The demo (`?finance-demo=1` on localhost) has a household with one adult already sharing.

### 918.2 Tests and what is verified

`finance-household` (path allow-list and the one write, the tab only when declared, nobody sharing, both sharing with the joint account counted once, the forbidden
keys, escaping, stale and waiting, Italian, the PUT with exactly one boolean, the context announced), `finance-demo` (the response validates against `schema.json`),
`finance-i18n`. The whole web suite and both linters pass. **Not verified**: a real browser and a real two-person household. **Not done, on purpose**: the apps
(Kotlin core and screens), shared envelopes and the split rule (D5 undecided), invitations to a read-only family view.
