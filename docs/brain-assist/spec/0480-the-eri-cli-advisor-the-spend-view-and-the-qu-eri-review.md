## 480. The `eri` CLI gets ERI Code's advisor and a view of its spend (2026-11-24, branch `feat/cli-advisor-spend`)

First of two steps that make the CLI «QuERI» and not «Pi with a good approval policy» (design
`docs/design/2026-11-16-eri-cli-sync-remote-and-integration.md` §5; the second step is §481). It closes items 1, 3 (the part that costs
little), 5 and 12 of the review. The usage tap of item 1 was already built (§371, §373: the relay meters every paid call); what was
missing was the **view** of it in the terminal and the **advisor**, which is one more consumer of that same tap.

### 480.1 The advisor (item 5)

The same vendored `pi-advisor` ERI Code loads in its sandbox (§193, `code-sandbox/pi-advisor/`, unchanged): the executor consults a
stronger API model (`advisor` tool) and the person controls it with Pi-advisor's `/advisor` command (`on [eri/<model>]`, `off`, `status`,
`config`).

- **Relay** (`brain-assist/assist/code/local_llm.py`). `GET /v1/code/llm/v1/models` lists each model with `roles` (`executor`, `advisor`),
  `paid`, `vision` and, for an API model whose key is in USD, `cost` (`{input, output, cacheRead, cacheWrite}` per million tokens, as the
  server holds it; a EUR key shows none rather than a wrong sign). An **advisor** is an executor of the relay that also passes ERI Code's
  advisor rule (`service._advisor_usable`: paid, enabled, for Code, the person's to use, available): the set of models the relay answers
  is **unchanged**, nobody gains access to anything, and the advisor of the CLI is a subset of what the web's advisor menu offers (a
  paid model whose only Code role is planner is not offered here). The egress token and the 402 checks are the existing ones.
- **Metering.** A consultation is an ordinary chat call of a paid model through the relay: checked against the budget before it (402),
  recorded after it with `source=cli`, on the person's own share of a shared key (§200). Nothing is counted in the CLI.
- **Configuration.** pi-advisor reads `advisor.json` in the agent dir (`~/.eri/agent`). Before Pi starts the CLI seeds it (`provider: "eri"`,
  the first advisor model, **off**) or repairs it when it names a model this login no longer offers (another provider, a removed key); the
  person's other keys and a still-valid choice are kept. No advisor model offered (or `ERI_NO_ADVISOR=1`) = the extension is not loaded and
  `/advisor` says why. The extension is loaded with Pi's `-e`; the tarball carries it (`node_modules/@enricof64/eri-pi/advisor/`, MIT
  licence included) and `THIRD_PARTY_NOTICES.md` already names it.
- **Consent.** Nothing is consulted before the person turned it on (`/advisor on`; the crash offer of §203 asks first, as in ERI Code). The
  first consultation of a session asks once more in the web's words (every consultation is paid, the context leaves this computer); a
  refusal blocks that call with a reason the model reads. Without a terminal (`-p`) an `advisor.json` with `enabled: true` is the person's
  consent. Policy: `tool === "advisor"` is allowed (it only reads the transcript), as in the runner.
- **Activity line.** Unchanged and identical to the web's: `Eseguo advisor · 4.1 s` (the generic «running {tool}» wording).

### 480.2 Spend and connection in the status line (items 1 and 3)

`GET /v1/code/llm/v1/budget` → `{paid, providers: [{id, label, currency, today, month, used, limit}], summary}` from the same ledger and caps
that make the relay answer 402: `today`/`month` are the person's spend; `used`/`limit` the binding cap (the key's monthly budget, or the
person's share of a shared key when that is the closer one); `summary` the provider closest to its cap (currencies are never added).
`paid: false, summary: null` without an API model. The cap is **monthly** (that is what the server has); a daily figure is spend, not a cap.
The CLI shows `● eri.example.org · oggi 0,42 · mese 3,10/5,00 USD` (`⚠` from 80 %; `○` unreachable; `✗ … eri login` rejected token; just
`● host` for a server without paid models or without the route). It refreshes at the start of a session and after a run, at most every 10 s,
never from a timer, never in print/JSON/RPC mode. `/doctor` and `eri doctor` add the advisor list, the configured advisor and a `spend` line
(`✗` when the cap is used up). The sync segment (`sync ●/○/◌/✗`) was already there. **The authority is the ledger**: the segment shows the
server's figures and the client keeps no counter or price table of its own. One caveat, checked in Pi 1.3.0's footer: because the model
entry now carries the server's USD price, Pi shows its own running `$` estimate (tokens × that price) beside the context figure. It is
an estimate that ignores prompt-cache discounts and the estimates of `cli_estimated` calls, so it can differ from the ledger segment;
the segment is the one to trust. (A model with no price, or a EUR key, shows no Pi `$` at all.) §93.3's «same entries as the runner»
now holds for the local models only: a paid model also carries the `· API` tag and its price.

### 480.3 The picker (item 12)

A paid model shows `· API` after its name in `/model`; an advisor-only model is never the starting model (`pickModel`).

### 480.4 Tests and what is not verified

`brain-assist/tests/test_code_cli_advisor.py` (roles, price, EUR, advisor-only model answered and metered, foreign model refused, budget empty/
ledger/shared share/isolation/token). `eri-pi`: `core/test/advisor.test.ts`, `core/test/budget.test.ts`, `cli/test/advisor.e2e.test.ts` (the built
`eri` against a fake relay: seed, repair, and a real executor → `advisor` tool → API model → executor round trip; also run once from the
packed tarball installed in a clean prefix). Not verified: a real paid provider through the relay for a consultation, and any of it on a
real terminal (the consent dialog and the status line were exercised only through a fake Pi API).
Known: with the advisor off, pi-advisor's own crash offer asks a confirm and the consent then asks again on the first consultation (two
prompts for one decision). Pi may also ask to trust a `-e` extension on a real terminal: not seen. Not done: the auto-advisor router (`docs/design/code-auto-advisor.md`), a per-person daily cap (the server has none).
