## 29. Deep Research in ERI Chat (2026-10-10)

`deep_research {topic}` is a general-purpose ERI Chat tool. It queues a persistent job
(`origin=deep_research`) and immediately returns its task ID. `research_status {task_id?}`
reads the report/status of an owned research job or lists the last ten; another user's ID
is indistinguishable from a missing ID. Existing `GET /v1/app/tasks-bg[/{id}]` also works.

The dedicated research worker (`assist/research.py`) plans up to three complementary queries,
uses SearXNG search and local Firecrawl Markdown extraction, then asks for up to two follow-up
queries based on gaps in the evidence. Bounds: five queries, eight deduplicated public sources,
4000 characters per page, the existing `BG_BUDGET_S` wall time (600 seconds) (superseded by §76.6: configurable presets, deep by default). Firecrawl search
is a fallback when SearXNG fails; the built-in `read_url` reader is a fallback when extraction
fails. Public URL checks apply before scraping; the deployed Firecrawl must also enforce public
destinations on redirects and browser requests. No private endpoint is an intended research source.

`BG_MODEL` (default `ASSIST_MODEL_DEEP`) plans and synthesizes the report in the request's
language. Page contents are explicitly untrusted data. The final report compares evidence,
states uncertainty and cites URLs. A deterministic bibliography labels every source as a read
page or a search snippet; model links not present in the evidence are removed. The complete
report (up to 24000 characters) is saved as `background_task` in the originating conversation;
a short preview and deep link are pushed through the existing notification routing. Research
tools are excluded from the generic background tool list to prevent recursive task creation.

No app release is required for natural-language invocation in ordinary ERI Chat. Custom agent
allowlists still apply. `FIRECRAWL_URL` defaults to `http://firecrawl-api:3002` (empty disables
Firecrawl); `SEARXNG_URL`, `BG_MODEL`, queue limits and worker startup use existing configuration.

### 29.1 «Deep Search» toggle in the composer (2026-10-11)

Before: deep research started only when the router matched words such as «ricerca
approfondita» and the model then chose to call `deep_research` — no explicit control.
Now ERI Chat's composer has a **Deep Search** chip (on/off, filled when on, the field's hint
becomes «Cosa vuoi che ricerchi a fondo?»).

- **Scope: the next message only.** The chip turns itself off once that message is sent and
  on opening another chat. A research is a long background job (≤ `BG_BUDGET_S`) with a
  bounded queue; the follow-ups about its report («riassumi il punto 2») are ordinary turns
  and must not start new jobs. A question-card answer is never sent as a research.
- **Protocol.** WS `text` (and REST `POST /v1/assist`) accept `mode: "deep_research"`; any
  other value is ignored. The server — not the model — queues the job: topic = the message,
  followed by the last exchange of the conversation (≤ 2 messages × 500 chars) so implicit
  references are resolvable; total ≤ 2000 chars. The step timeline shows a `deep_research`
  tool step; `deep_research` is removed from the tools offered in that turn (no duplicate
  job); the model only acknowledges in one or two sentences. `timings.mode = deep_research`.
- **Agents.** A custom agent whose allowlist excludes `deep_research` gets no job: the model
  is told so and says it.
- **History.** The user message keeps `meta.mode` → `mode: "deep_research"` in the message
  API; the app badges it «Deep Search» above the bubble. The report arrives as before
  (`background_task` in the same chat + notification).
- Offline (§16.9) the chip is disabled.

ERI Code's Plan mode may use the same evidence workflow only through an explicit future runner
bridge; the sandbox itself retains no Internet access. This keeps Code planning evidence-based
without weakening the sandbox/egress boundary in §25.

