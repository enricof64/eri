## 490. `eri` 0.3.0: one question for the advisor, one cost figure, and the release (2026-11-24, branch `feat/cli-0.3.0`)

Closes §480/§481 for the terminal and releases them as `@enricof64/eri` **0.3.0** (the server still publishes 0.2.0).

### 490.1 One question, not two

With the advisor off, pi-advisor's crash offer (§203: «the executor is struggling, ask the advisor?») asked a confirmation, and the first
consultation of the session then asked the paid consent of §480.1 again. They are the same decision. pi-advisor (vendored, already
carrying ERI changes) now emits two events on Pi's extension bus: `advisor:crash-offer` (an object `{title, message, reason, provider,
model}` a listener may rewrite before the dialog is shown) and `advisor:crash-accepted`. `installAdvisorConsent` listens: the offer is
shown with the consent text (the context leaves this computer, every consultation is paid, plus the server's price per million tokens
when the model list has one), and a «yes» marks the session as consented, so the first `advisor` call does not ask again. A «no», or a
new session, behaves as before. No listener (ERI Code's runner) = unchanged behaviour. No fork of Pi.

### 490.2 One cost figure

Pi's footer draws a `$` total computed as tokens × the model's price, blind to cache discounts, which can differ from the server's ledger
shown in the status segment (§480.2). When the CLI has a server (the ledger segment exists) the models are registered with price 0, so
Pi's total is 0 and is not drawn: **the ledger is the authority**. Without a server the prices are kept. The prices stay in the model
list (they feed the consent text above).

### 490.3 Release

Version 0.3.0 for `cli`, `core` and the lockfile; `npm run pack` makes `enricof64-eri-0.3.0.tgz` and `latest.json`; the publishing steps
are in `docs/operate/publish-eri-cli.md`. Not in 0.3.0: the Brain (memories, documents) inside the CLI.
