# ERI Finance read contract, v1

The neutral, versioned contract the finance screens (web, Android, iOS, the advisor sheet) read. SPEC §900.

| File | What |
|---|---|
| `schema.json` | JSON Schema of every response, generated from `finance_agent/view/contract.py` (`python3 -m finance_agent.view.contract > schema.json`). A test fails when it is stale. |
| `golden_vectors.json` | Test vectors with INVENTED numbers for the arithmetic (returns, allocation, period starts, goal test, monthly flows, Sankey). Python reads it today; Kotlin `commonTest` and the web tests read the same file, so no implementation can drift. Tolerance 1e-6. |
| `golden_vectors_portfolio_view.json` | Hand-worked vectors for the portfolio read model of the native mode (SPEC 942 slice P4): movers per instrument and classification precedence. Invented numbers; the engine's own vectors are `golden_vectors_portfolio.json`. |

Rules: fractions are ratios (0.052 = 5.2 %); amounts are in `meta.currency`; a flow lands at the END of its day; every total carries a `basis`
(what it includes and excludes, from where, as of when); `meta.capabilities` says what the provider can supply and a screen hides the rest.

Changing the contract: add optional fields inside v1; anything breaking goes to a new `finance-read-v2` folder.

Two adapters answer this contract: Wealthfolio (wrapper, SPEC §900) and ERI's own store (native, SPEC §904, `docs/operate/finance-native.md`); `meta.provider` says which and `meta.capabilities` what it can supply.
