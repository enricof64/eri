# Finance writes for one person at a time (`FINANCE_WRITES_USERS`)

Linking a bank, importing a statement and the other finance writes are off until `FINANCE_WRITES_ENABLED` (with `FINANCE_VIEW_ENABLED`) is set on brain-assist. Without the
switch, `POST /v1/finance/view/link/start` answers `404 finance.writes_disabled`. The switch alone is global: it opens the writes for every person.

To onboard one person (say Luna) without opening the writes for the others, add an allow list on brain-assist:

```
FINANCE_WRITES_ENABLED=1
FINANCE_WRITES_USERS=luna
```

* `FINANCE_WRITES_USERS` is a comma-separated list of person ids (case-insensitive). Unset or empty keeps the old meaning: everybody.
* The list only narrows the switch. With `FINANCE_WRITES_ENABLED` off, nobody can write, listed or not.
* Someone who is not on the list gets the same `404 finance.writes_disabled` on every write route and on the consent-address route, and an already-approved card of theirs is refused at execution.
* The setting is read at request time from the process environment, so it changes with a restart of brain-assist (recreate the container after editing the compose file).
* Add the next person by appending the id, for example `luna,nova`; remove the line to return to "everybody".

What else a person needs before the first link: her phone registered as an approver (the writes are phone cards), the bank's redirect address reachable from her phone, and
a call policy set for the new connection before the next scheduled sync (a new connection starts with the default policy). Keep `FINANCE_SHARES_ENABLED` off until joint accounts are agreed.
