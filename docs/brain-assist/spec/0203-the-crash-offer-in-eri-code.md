## 203. The crash offer in ERI Code (2026-11-15, branch `feat/crash-detector-wiring`)

§198's crash detector was inert in ERI Code: code-runner loaded pi-advisor only when the session had an advisor, and
answered any dialog it did not know (`unknown_dialog`) by cancelling it. Now the offer reaches the person's phone and web card.

Flow: executor streak of failures (advisor off) → extension `input` dialog titled `eri.advisor-offer` (`engine.ADVISOR_OFFER_TITLE`,
placeholder `{reason}`) → runner event `advisor_offer` → `_advisor_offer`: an ordinary **approval** of tool `advisor_crash`
(`approval_pending`: `reason` = the crash, `args` = the consent text; push, rate limit and «denied again» guard as any approval;
the wait counts as paused time) → brain-assist `_ask_phone` picks the model and creates the card → on yes `execute_approved`
(`action: advisor`) runs the same `set_advisor` as the advisor menu (usable API model of THIS person, `paid_models.ensure_budget`
→ the session becomes paid, `POST /sessions/{id}/advisor` on the runner) and answers the runner → the runner answers the
extension `{"answer": "yes"|"no"|"none"}` (reply from the extension to the model: steer) and, on yes, starts the NEXT run by
itself when this one ends (`sess.meta["advisor_resume"]`, a `[harness]` prompt «call advisor, stage recovery»).

- **Why from the next run, not live.** The tool allowlist (`--tools`), `models.json` and the egress token's model list are fixed per run.
  Pre-authorising a paid model in the token before consent would let the sandbox call it without anybody saying yes, so it is not done.
- **Always loaded, free when off.** `-e /opt/eri/pi-advisor/index.ts` is in every run; with the advisor off `advisor` is NOT in `--tools`, and
  the runner writes `advisor.json` `{enabled:false, crashOffer:<title>, crashOfferTimeoutS: approval timeout + 20}`. Checked against a real Pi
  (RPC mode, stub model server, both the explicit allowlist and the additive `+name` full-access form): system prompt and tool list
  byte-identical with and without the extension (no extra prompt tokens).
  `crashOffer` unset (the local CLI) keeps Pi's own `confirm`. `execute` also refuses while the advisor is off.
- **Model and choice.** `service.advisor_offer_model` proposes ONE model, named on the card: the one already picked for the session's
  advisor, else the first API model of the person that is usable (`paid`, enabled, `code`, `may_use`, `available`) and within budget.
  The person may choose another: picking a model in the existing Advisor menu while the offer waits **is the yes**
  (`Manager.set_advisor` resolves the pending offer; a later tap on the card does not override that model). None usable → no card, the
  runner is answered `no_advisor_model: …` and the extension tells the model there is no advisor model (generic steer).
- **Consent.** The card says the conversation context (messages, tool output, file excerpts) LEAVES the server for the named model, paid,
  from the next message. No answer within the approval life = no. A budget used up between the card and the tap, or a model that stopped
  being usable, answers the runner «no» (`advisor not turned on: …`) and nothing is enabled.
- **Web.** The Code screen's approval card (`approvalHtml`) has its own title and consent text for `advisor_crash` (`tab.chat.code.approval.advisor_crash*`,
  it/en). No new route (the approval and advisor routes already exist: nginx allowlist unchanged). **Android** needs the same card: the
  `approval_pending` event with `tool == "advisor_crash"` (a plain tool card shows the English consent in `args` today) plus localised
  title/consent.
- Tests: code-runner `test_advisor.py` (command/config, dialog → event, the whole flow yes/no/none/already on), brain-assist
  `test_code_advisor.py` (card, yes, no, budget, no model, second person), `advisor-signals.test.mjs`, dashboard `code.test.mjs`.

