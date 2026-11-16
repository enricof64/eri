## 76. Deep Research that resolves its subject, reads its sources and says when it found nothing (2026-10-15, branch `fix/deep-research-robustness`)

Field report (ERI Chat, `eri-high`). A vague message sent with the Deep Search
toggle («guarda un po' online che si dice», about a subject named only earlier in the
conversation and in the person's memory) failed after ~80 s with `research.empty` and
`steps=0`. The second attempt, which the model started itself with a rewritten topic that did
not name the subject either, «succeeded» on generic directory pages read only as snippets and
still produced a formatted report. Root causes and fixes, in `assist/research.py`,
`assist/research_brief.py`, `assist/tools/web.py`, `assist/bgtasks.py` (tests in
`tests/test_deep_research.py`):

### 76.1 Reasoning budget, fallbacks and observable failures

- **Cause.** `BG_MODEL` (`eri-high`) is a reasoning model with `reasoning_effort: xhigh`. The
  planner asked for 500 tokens and the report for 1400. Measured on 2026-10-15 with a
  fictional topic: the 500-token plan ended `finish_reason=length` with 2100 characters of
  reasoning and **empty content**. The planner then fell back to the raw goal, the
  conversation block included, cut at 300 characters, as the only search query. The report
  ran out of tokens the same way, hence `research.empty`. `steps=0` was misleading: the
  searches had run, but a failure never recorded its steps.
- **Budgets.** Plan 3000 tokens, report 6000. When the content is still empty (or the call
  fails), the stage is asked once more of `ASSIST_MODEL` (`settings().model_default`,
  ≤ 2500 tokens).
- **The planner always produces queries.** It accepts an array or `{"queries": [...]}` anywhere
  in the text. Without a usable answer it falls back to deterministic queries: the question
  without the conversation block, then each subject in quotes. The planner prompt asks every
  query to name the subject and to vary the kind of source.
- **Logs** (`brain-assist.research`, INFO/WARNING) carry stage, model, finish reason, token
  counts, result counts and failure classes. They never carry the topic, the queries, URLs or
  page text: `research <task> stage=plan attempt=0 model=… empty finish=length tokens=…`,
  `stage=search n=… results=… generic=… off_topic=… candidates=…`, `stage=read … reasons=…`,
  `stage=evidence …` and `outcome=…`.
- **The person reads a sentence, not a code.** A failed research tells the person what
  happened, in the conversation note and in the push («Ricerca non riuscita: …»), for example
  «Ho letto N pagine ma il modello non è riuscito a scrivere il rapporto…» or «La ricerca web
  non è disponibile…» (`research.search_down`). The `error` column keeps `code: message`.
  `steps` is saved on failure too.

### 76.2 The brief is resolved before any search

`deep_research` (the tool, and the Deep Search toggle that calls it) first runs
`research_brief.resolve`, one or two calls to `ASSIST_MODEL` (800 tokens, 20 s). The inputs
are the request, the last 6 messages of the session (≤ 600 characters each) and, when
allowed, up to 6 of the caller's memories (the memory fast lane, the same scope as
`ask_brain`). The output is JSON `{brief, entities, missing, question, cancel}`:

- **Resolved.** `brief` is a self-contained question that names its subjects. It becomes the
  task's `goal`. `entities` are stored in the new `bg_tasks.meta` column (JSON) and handed to
  the worker. The tool's answer contains `Cerco: «<brief>»`, and the model is told to show
  that line as is, so the person can correct it.
- **`missing`** names a fact the model lacks (e.g. «the person's employer»). The memory is
  searched for it once and the brief is asked again.
- **`question`.** When the subject is still unknown, **no task is queued**. The model asks
  that one question, and `Session.deep_pending` is set for 15 minutes. The next message (not
  a question-card answer) then runs as a Deep Search turn (`resumed`) with the same
  resolution. `cancel=true` (the person gave up or changed subject) drops it and the turn
  goes on normally.
- **No usable answer** from the resolver: the request itself is the brief (the old behaviour,
  without the appended conversation block).
- **Privacy and scope.** The memories read are the caller's only (`fast_lane`, the caller's
  personal scope). They are read only when the turn could call `ask_brain`: the space
  allows it, and the custom agent lists it (an agent-less tool call: plain ERI only). The
  prompt keeps personal details out of the brief, so only what identifies the public subject
  goes to the search engine.
- The `deep_research` parameter description now asks for a topic that names the subject; tool
  timeout 60 s (was 45).
- The Deep Search topic no longer appends the conversation block (§29.1); the brief replaces it.

### 76.3 Source quality

- **Filtered before reading:** home pages (`/`, `/en/`), directory indexes (`…/index.htm`,
  the Glassdoor «Aziende e recensioni» page of the report), search and tag listings (`?q=`,
  `/search`, `/tag/`…), and, when the brief has entities, results whose title, snippet or URL
  do not name one (all of its words, or two of them; legal suffixes ignored).
- **Why pages were `read: false`.** Measured 2026-10-15: Firecrawl answered **408 after 20 s**
  for Glassdoor, Indeed, Reddit and even an ordinary review site, while the guarded plain
  reader read that site in under 1 s (Indeed: HTTP 403). Every unread page cost 20–35 s.
- **Readers now:** the guarded plain reader (`tools.web.fetch`, every hop vetted) first, with
  Reddit through `old.reddit.com`. Firecrawl is the fallback for pages that need JavaScript.
  Text under 300 characters (`MIN_TEXT`: a cookie wall, a login page, a JavaScript shell) is
  not «read». Sites that refuse automated reading (`SNIPPET_ONLY`: glassdoor, indeed,
  linkedin, facebook, instagram, tiktok, x/twitter) are not attempted: their snippet is kept
  and ordered last.
- **Search engines.** Measured 2026-10-15 on the instance: SearXNG answered HTTP 200 with
  **no results** to every query with quotes, `site:` or `OR`. After a few queries its only
  general engines were refusing requests: Google «Suspended: access denied», DuckDuckGo
  «CAPTCHA». The planner now writes plain words (no quotes, no operators). A query that finds
  nothing is retried once without quotes and operators (`relaxed`). An empty answer logs
  SearXNG's `unresponsive_engines` (engine names and reasons, never the query), and the
  no-evidence text says that the engines refused. Enabling more general engines in SearXNG
  (bing, brave, mojeek, startpage, qwant) is an operator choice, outside this code.
- **Coverage:** up to 4 candidates tried per query to get 2 pages read, 8 sources, 8 queries.
  When fewer than 2 pages were read after the planned and follow-up queries, a wider round
  searches `"<subject>" site:reddit.com`, `… forum` and `… news`.

### 76.4 No report without evidence

- The report is written **only from pages actually read**. They are the only evidence
  numbered `[n]`. Unread results are listed after the bibliography as «non letta (motivo),
  non usata». With a single page read, the report must say so. When the pages read do not
  answer the question, the model writes two or three sentences saying so, not a report with
  headings.
- **No page read** (or no relevant page at all): no model call, no «Rapporto». The task ends
  `done` with a plain text: «Non ho trovato fonti specifiche su X…», the queries tried, the
  counts (found, generic, off-topic), the relevant but unread pages with their reason, and a
  suggestion. The push title is «Nessuna fonte trovata: …».
- Both search backends down for every query → `failed`, `research.search_down`.
- **Insufficient evidence** (2026-10-25): a report that cites no page read is flagged
  `empty` like «no page read», and ends with «Fonti insufficienti: … Vuoi che riprovi…?».
- **Without the model** (planner timed out): the fallback queries are the question's content
  words (Italian/English fillers and stopwords removed: never the whole sentence) plus fixed
  variants («recensioni», «opinioni»); without named subjects a result must contain at least
  one content word of the question.
- **Photos**: when the turn has images, one short vision call lists the names, brands,
  products and readable text in them, added to the brief's request («Dalla foto: …»).

### 76.5 Live in the chat (2026-10-15, branch `feat/deep-research-live`)

Owner request: follow a Deep Research while it runs, like the research modes of other
assistants, instead of only receiving its report later. The research is still the persistent
background task of §29 and §76.1–76.4 (queue, restart recovery, budget, final push). When it
has a conversation it can write to, it is **also** a server-initiated chat turn in that
conversation (`assist/research_live.py`):

- **Turn.** `turns.TurnRun` with turn id `research-<task id>`, client `chat`, `user_text: ""`
  (no user bubble is invented on attach). `notify_detached` is off, because the task sends
  its own push. It is registered with `turn_started`. A client already showing the
  conversation receives the stream: its connection is attached when the turn starts.
- **Waits for the chat.** The turn that started the research is usually still writing its
  acknowledgement, so the live turn waits for the chat's running turn to end, at most 120 s.
  If the chat is still busy after that, the research runs without the live view (§76.4
  behaviour).
- **Stream** (existing events, §23):
  - the brief as a `text` step («Cerco: …»);
  - every query as a `web_search` tool step, `running`, then `ok` with
    `results` = the sources it kept;
  - every page as a `read_url` tool step: `ok` when read, `error` with the reason («il sito
    blocca la lettura automatica», «accesso negato dal sito»…);
  - `status` for the phase and the running count: «Pianifico le ricerche…», «Cerco: …»,
    «Leggo le fonti · 2 lette su 3», «Scrivo il rapporto (2 pagine lette)…»;
  - then the report as `text_delta` / `text_done`, and `done` with `message_id`,
    `conversation_id`, `sources` and `timings.mode = deep_research`.
- **Stored.** The report (or the no-evidence text, or why it failed) is the
  `background_task` message as before. It now also keeps the timeline in `meta.steps` (the
  message API's `steps`); no step is left `running`.
- **Reopen.** The app closed or the chat left: the research goes on. `GET
  …/conversations/{id}/turn` answers `streaming` with the research's turn id, and `attach`
  replays the steps and the status (§16.8).
- **Stop («Ferma»).** The chat's `cancel` reaches the research when the connection is attached
  to it, and also when it only shows the conversation (`research_live.cancel_from`: same
  person, same conversation, matching `turn_id` when given). The task ends `failed` with
  `error: "cancelled"` and **no push**. The chat note says «Ricerca fermata su tua richiesta.»
  and the turn status is `error/cancelled`. Another person's cancel does nothing.
- **A new message** in the same chat does not stop the research: the research detaches from
  that connection, then lands in the chat, with its push, when it ends.
- `RESEARCH_LIVE=0` turns the live view off.

**Clients** (small, local changes; to rebase onto the web redesign `feat/web-work-shell` and
the Android Lavoro shell):

- Web chat (`js/chat/stream.js` `adoptsResearchTurn`, three lines in `js/tabs/chat.js`
  `onSocketMessage`): a `turn_started` of a `research-…` turn for the conversation on screen,
  with no turn of ours running, becomes the current turn. Steps, status, report and Stop then
  work as for an ordinary answer. Reopening already worked through `resumeIfRunning`.
- ERI Chat Android (`ConversationReducer.onServer`, `ServerMessage.TurnStarted`): the same
  rule, through the existing `attached` path.

### 76.6 Research v2: rounds, layers, authority, reader chain, answer-first report (2026-10-25, branch `fix/research-v2-29`)

v1 measured (2026-10-25, one real research): 3 queries, 8 sources, 4 pages read; half the reads failed on
HTTP 403 or Firecrawl 408 with no other reader; the queries were anchored on product names, so the results were
brand pages and reviews; the report judged («the evidence does not fully answer…») instead of answering. v2 keeps
§76.1–§76.5 and changes the shape of the research. Limits come from `RESEARCH_PRESET` (deep|standard, default
deep) plus individual `RESEARCH_*` overrides (`assist/research_limits.py`).

**Layered plan** (`assist/research_plan.py`). The planner (research model) returns a JSON object with four layers:
`general` (the theme in Italian, no brand names), `general_en` (the same in English, for international sources),
`sub` (2–5 sub-questions an analyst would ask, 1–2 queries each) and `entity` (queries naming the subjects; a subject
of the brief missing there is added). The layers are interleaved breadth-first up to `queries_per_round`. A plain
JSON array still works (all `general`); no usable answer → a deterministic plan from the topic's keywords.
The subject filter of §76.3 now applies only to queries that name a subject (`names_entity`): a general query is
not held to the subject's name — that is what anchored v1 on brand pages.

**Rounds.** After each round with pages read (except the last) the research model reads the notes of the pages
read and the queries done, and returns `{"answered", "gaps", "queries"}`. The next round runs the new queries; it
stops when answered, without new queries, at `rounds`, at `max_sources`/`max_queries`, or when the time budget minus
a reserve (min(300 s, 25%) for the notes and the report) is spent. If fewer than `min_read` pages were read, the
wider round of §76.3 (forums, Reddit, news) still runs. The last gaps known go to the report.

**Limits table (presets and env overrides):**

| Limit | Standard | Deep | Env var | Notes |
|---|---|---|---|---|
| Rounds | 2 | 3 | `RESEARCH_ROUNDS` | Up to N re-plans from gaps |
| Queries/round | 3 | 8 | `RESEARCH_QUERIES_PER_ROUND` | New queries in each round |
| Max queries | 8 | 24 | `RESEARCH_MAX_QUERIES` | Total queries of the research |
| Max sources | 8 | 30 | `RESEARCH_MAX_SOURCES` | Sources kept (read or snippet) |
| Read/query | 2 | 4 | `RESEARCH_READ_PER_QUERY` | Pages actually read per query |
| Try/query | 4 | 8 | `RESEARCH_TRY_PER_QUERY` | Candidates tried to get reads |
| Page chars | 4000 | 12000 | `RESEARCH_PAGE_CHARS` | Characters kept per page |
| Search results | 8 | 20 | `RESEARCH_SEARCH_RESULTS` | Results per search engine query |
| Per-domain | 3 | 2 | `RESEARCH_PER_DOMAIN` | Sources from same registrable domain |
| Extract | no | yes | `RESEARCH_EXTRACT` | Cheap-model notes on long pages |
| Budget | 600s | 1200s | `RESEARCH_BUDGET_S` | Wall-clock budget |
| Report chars | 3000 | 6000 | `RESEARCH_REPORT_CHARS` | Length cap of report |

All fields clamp to safe ranges (`RESEARCH_ROUNDS` 1–6, `RESEARCH_BUDGET_S` 60–3600 s, etc.); unknown presets
default to deep. Empty `RESEARCH_EXTRACT_MODEL` uses the instance's default model (for cheap-model notes only;
plan, gaps and report stay on the research model).

**Source quality** (`assist/research_domains.py`, no I/O). Candidates (after the §76.3 filters) are sorted
readable-first, then by an authority score of the domain: scientific literature and standards 90 (80 for some
publishers), public bodies (`.gov`, `.gov.xx`, `.gouv.fr`, `.int`, EU/UN agencies) 85, universities 80, reference
works 65–70, major news 60, other `.org` 58, generic 50, forums 45, blogs 40, social 30, e-commerce and marketing
(shop names, `shop`/`store` labels, product/cart paths) 15. At most `per_domain` sources per registrable domain
(`example.co.uk` style suffixes handled). The evidence carries the tier (`scientifica`, `istituzionale`, …).

**Reader chain** (`assist/research_read.py`). 1) the guarded direct fetch (`tools/web.fetch`, every hop vetted)
with a normal browser User-Agent (the old `Mozilla/5.0 (brain-assist)` got 403s), main content from the longest
`<article>`/`<main>`/`role=main` region, PDFs through `pypdf`; 2) Firecrawl, retried with backoff on 408, 429,
5xx and timeouts; 3) optionally `RESEARCH_READER_URL`, a URL template with `{url}`, off by default because it
sends the page URL to another service. Direct stays first: measured 2026-10-15, Firecrawl timed out on pages the
plain reader got in under a second. Pages longer than `page_chars` keep their opening and the paragraphs that
contain the question's words (relevant sections, marked `[…]`), not the first N characters.

**Notes on the cheap model.** A read page of at least `extract_min_chars` is condensed by
`RESEARCH_EXTRACT_MODEL` (empty = the instance's default model, e.g. a no-thinking model) into a bulleted note of at
most `note_chars` (`NIENTE` = nothing useful). The gap analysis and the report read the notes: 30 whole pages
would not fit. The plan, the gaps and the report stay on the research model.

**Answer-first report** (`assist/research_report.py`). Sections: `## In breve` (the direct answer: what to do,
what to avoid, when to ask a professional if pertinent), `## Dettagli` (per sub-question, cited [n]), `## Conoscenza
generale` (consolidated knowledge NOT from the sources, declared as such, no [n]), `## Punti incerti`, and
`## Cosa manca` when evidence is weak or gaps remain (with a retry offer). «Judge» sentences («le prove non
rispondono…», «fonti insufficienti») are removed. A report with no surviving [n] is still `empty` + `insufficient`
(§76.4 title «Fonti insufficienti»), but its text lists what is missing and offers to retry, never a bare verdict.

**Live progress.** A `round` event: the status reads «Giro 2/3 · 14 fonti lette», and searches/reads carry the
same prefix; the final push is unchanged (§76.5). Budget `research_budget = max(BG_BUDGET_S, RESEARCH_BUDGET_S + 120)`
(§26.9 background worker lane); stale_after follows it. Cost/latency: deep preset up to ~24 searches, ~30 page reads,
~30 cheap-model note calls, 2–3 research-model gap calls + plan + report; typically 5–15 minutes.

**Tests.** `tests/test_research_limits.py` (presets, clamping, env overrides), `test_research_domains.py` (authority tiers, per-domain cap),
`test_research_read.py` (reader chain, extraction, notes), `test_research_plan.py` (layered plan, interleaving, fallback),
`test_research_report.py` (sections, citations, insufficient flags), `test_research_v2.py` (integration: rounds, gaps, stop conditions).

