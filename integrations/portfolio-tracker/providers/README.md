# Wealthfolio price providers for ERI Finance

Wealthfolio 3.13 has no working free price source for euro government bonds: the built-in `BOERSE_FRANKFURT` history
endpoint answers an empty object for them, and Yahoo skips bonds. These two **custom providers** read the latest price from
the Börse Frankfurt `price_information` JSON, looked up by ISIN. They are what the `imposta_fonte_prezzo` tool binds an
instrument to, so nobody types prices by hand.

| Code | Price delivered | Use for |
|------|-----------------|---------|
| `bf-isin` | as quoted (bonds in % of nominal, funds in currency) | funds and ETFs that Yahoo does not cover |
| `bf-isin-frac` | quoted price x 0.01 (a fraction of nominal) | **bonds**, with the ERI Finance convention below |

## Why bonds must use `bf-isin-frac`

Wealthfolio values a position as `quantity x latest quote`, with no division by 100. ERI Finance records a bond as
`quantity = nominal in EUR` and `unitPrice = price% / 100` (SPEC §871). A quote of 99.4 (percent) on a nominal of 40,000 would
value the bond at 3,976,000 instead of 39,760: 100 times too high. `bf-isin-frac` delivers 0.994, so the product is right.
`imposta_fonte_prezzo` picks the right one (`fonte: auto`) and warns loudly when the resulting figure looks off by 100.

## Install

```
WEALTHFOLIO_PASSWORD_FILE=/path/to/secret python3 install_providers.py --url http://wealthfolio:8088          # dry run
WEALTHFOLIO_PASSWORD_FILE=/path/to/secret python3 install_providers.py --url http://wealthfolio:8088 --apply
```

The script creates what is missing through `POST /api/v1/custom-providers` and never overwrites an existing provider. The
password is read from the environment, not from the command line. Equivalent by hand: Wealthfolio, Settings, Market data,
Custom providers, import the two JSON files.

## Terms of use and limits

`api.boerse-frankfurt.de` is an **undocumented website API**: no key, no published terms for programmatic use, and it can change or
disappear without notice. Use it for **personal use only**, with a handful of requests a day (one sync per instrument per day is
what this does). If it stops answering, `imposta_fonte_prezzo` reports that no quote arrived and the instrument can go back to
manual prices (`fonte: manuale`, then `aggiorna_prezzo_manuale`).

Only "latest" mode: the history grows by one quote per sync day, there is no backfill. Frankfurt fund quotes can lag the official
NAV by a day. These definitions deliberately cover only this one source: no Financial Times or Borsa Italiana scraping, whose
terms restrict it.
