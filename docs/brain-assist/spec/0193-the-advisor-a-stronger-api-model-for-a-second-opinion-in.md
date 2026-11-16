## 193. The advisor: a stronger API model for a second opinion — in ERI Code, and inside ERI Chat (2026-11-14, branch `feat/code-advisor`)

Owner request: Pi already has an advisor tool (pi-advisor), so ERI Code can have it per session, switched on and off at will
with an API model picked by the person; and ERI Chat can ask another API model for a second opinion without changing its own.

### 193.1 ERI Code: Pi's advisor tool, per session

- **What it is.** [pi-advisor](https://github.com/RimuruW/pi-advisor) 0.3.0 (MIT) is vendored unchanged in
  `code-sandbox/pi-advisor/` and copied into the sandbox image (`/opt/eri/pi-advisor`; `VENDORED.md`, `THIRD_PARTY_NOTICES.md`).
  It registers an `advisor` tool: the executor consults a stronger model with a curated transcript, stage detection
  (initial / recovery / final-check) and gets a verdict plus numbered action items.
- **Per session, on or off, any time.** `POST /v1/code/sessions/{id}/advisor {enabled, model?}` (owner or driver of the
  session). The model is an API model of the person's (paid, for Code, available): `422 code.advisor_model` for a local,
  unknown or another person's model, `402 code.budget_exceeded` before anything runs. Off keeps the model chosen. The session
  becomes a paid one (`paid=1`). `GET` rows carry `advisor {enabled, model, label}`. It applies from the NEXT message: the engine
  starts once per run (a run in flight is untouched). Off by default; nothing is consulted unless the person turned it on.
- **Runner.** `POST /sessions/{sid}/advisor` stores `meta.advisor {enabled, model, spec, max_uses}`. At each run the advisor
  model is one more model of THAT run only: in the egress token (`models` claim) and in Pi's `models.json`, with `advisor.json`
  (provider `eri`, so a consultation passes the same egress proxy and LiteLLM as the executor — never a key of the sandbox),
  `-e /opt/eri/pi-advisor/index.ts`, and `advisor` in the `--tools` allowlist (found by the end-to-end smoke test: without
  the name there, Pi never offers the tool). `advisor.json` of an «off» run is removed. The session's own model list is untouched.
  Policy: the tool only reads the transcript and never asks (`policy.py`, `policy.ts`).
- **Cost.** pi-advisor reports `details.usage {inputTokens, outputTokens, model}`; the runner counts it as that model's
  `usage_by_model` (not the executor's totals: budgets and context are not the advisor's), and brain-assist records the paid spend
  from it like any paid model (`record_paid`), with the session's cost. A refused consultation (`max_uses_exceeded`) costs nothing.
- **Clients.** Web: an «Advisor» select next to the model chips (off / the person's API models; a paid confirmation).
  Android (ERI Chat's Code): an advisor chip with the same menu and the paid confirmation.
- Tests: `code-runner/tests/test_advisor.py`, `brain-assist/tests/test_code_advisor.py`, `CodeApiTest.setAdvisorPosts…`.

### 193.2 ERI Chat: «Secondo parere»

- `POST /v1/history/conversations/{id}/second-opinion {model, question?}`: ONE call to an API model of the person's about the
  last turns of the active branch; the answer is appended to the conversation as an assistant message
  `**Secondo parere · <model name>**` (`meta.kind=second_opinion`, model, cost), so the assistant sees it afterwards like any
  message. The conversation's own model is untouched. `422 advisor.model` (local / unknown / another person's), `402` budget
  used up, `409 advisor.empty` (nothing yet), `409 history.read_only`, `404` for a conversation the person cannot read (nothing
  is asked of the model). The cost is the conversation's paid usage (`source=second_opinion`, `ref=<conversation>`).
- Nothing is sent until the person asks. Web: a «Secondo parere» select next to the composer's model chips (a paid
  confirmation first); Android: a section «Chiedi un secondo parere» in the composer's model menu (the paid-turn dialog).
- Tests: `brain-assist/tests/test_second_opinion.py`, `HistoryApiTest.secondOpinionPosts…`.


