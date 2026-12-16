## 948. Web reader hardening: labelled failures, byte-offset evidence, adaptive per-host politeness, DNS-pinning audit (2026-12-16, branch `docs/web-reader-hardening`)

**Design only, nothing implemented.** ERI reads the web from a home connection, for a person who trusts what it says. Four weaknesses
of the web tools (`web_search`, `read_url`, deep research and its reader chain, SPEC §29, §76, §929, §931) are closed by four independent
pieces: (1) every failure to read or search carries a **stable machine reason**, so the model reports the real cause and never an
invented one; (2) evidence quoted from a page carries **where in the page it came from**, so a citation can be re-opened and checked;
(3) the same host is not hammered: **adaptive per-host politeness**, a small persisted state, a global ceiling; (4) a **checklist audit
of the SSRF guard**, already done once on the code, with the findings recorded. The pieces ship as small PRs (§948.6), each useful alone.

Not done on purpose: no anti-bot or stealth browser, no fingerprint tricks, no captcha solving by default (a challenge is *reported*; a person may solve it in the live view, §948.9; an optional, off-by-default local-model attempt is §948.9.1),
no persistent page cache and no «changed since last read» (a later, separate spec: §948.7 only says what it could reuse), no new
search provider, no change to the ranking of results.

### 948.1 What exists today (read on `origin/main`, 2026-12-16)

- **Failures are free text, in three dialects.** `read_url` (`tools/web.py`) returns `Unable to read URL: <exception text>`, `URL responded
  HTTP 500.` or the 404 hint, and reports `err="url_bloccato"`, `http_<status>` or the exception class name to the step timeline
  (`report(err=…)`). The research reader chain (`research_read.read_chain`) returns `(text, why, reader)` with `why` such as
  `http_403`, `timeout`, `thin`, `pdf_empty`, `blocked_url`, `firecrawl_429`, `crawl4ai_blocked`, joined by `+`; `research._reason()` turns
  it into one Italian phrase for the person. `web_search` has `websearch.SearchError.kind` (`no_key`, `auth`, `rate_limited`, `quota`,
  `unavailable`) and `MESSAGES`. Nothing is shared between the three, and a body that was cut at `MAX_BYTES` (2 MB) is returned as if
  it were whole: **no `truncated` signal exists**.
- **Challenge pages** are detected only for the browser readers and only when short (`research_read.blocked_page`, ≤ 2500 characters,
  §929 follow-up); the direct reader (`direct`) does not run that test, so a 200 interstitial from a plain fetch is read as content when it
  is long enough (`MIN_TEXT` 300).
- **Citations.** The research report cites `[n]`; a deterministic pass drops hyperlinks that are not in the read set and unknown `[n]`
  (`research.run`, `cite.finalize`) and appends a bibliography. Nothing checks that a quoted phrase or a figure is in the page `[n]`.
  The report is written from `note` (the cheap model's extract, §76.7) when there is one, not from the page text.
  `read_url` already pages by **character** offset (`PAGE_CHARS` 3800, `[Characters a-b of N]` only when the page is longer than one
  piece). SPEC §927 (per-turn archive, ids `t<n>`) is design only and explicitly leaves research out of scope.
- **Politeness.** None. `grep` over `brain-assist/assist` finds no `robots` handling and no `Retry-After` for the web tools (only the Gmail
  client and ERI's own rate limiter read it). Research reads its picks with `asyncio.gather`; the only limiters are per-run: `DomainCap`
  (sources kept per registrable domain, `per_domain` 2–3), `read_per_query`, and `_post_reader` retrying a *reader's* 408/429/5xx twice with
  2 s backoff. `read_url` has `retries=1` on 5xx and network errors (§843.3). The direct fetch sends a Chrome-like `User-Agent`
  (`BROWSER_HEADERS`); `read_url` itself sends `Mozilla/5.0 (brain-assist)`.
- **SSRF.** `read_url` and the direct reader go through `web.fetch` → `netguard.vet(…, allowlist=False)` (`packages/brain_core/netguard.py`,
  re-exported by `assist/mcp_client/netguard.py`): resolve once, every address must pass `check_ip`, the connection goes to the vetted IP
  with `Host` and SNI kept (`Target.pinned()`), redirects are followed by hand and re-vetted (max 4), the body is streamed and cut,
  one deadline. Audit in §948.5.

### 948.2 Labelled failures

**Taxonomy** (`brain-assist/assist/web_failure.py`, new, no I/O). A `WebFailure` is `(code, retryable, retry_after_s, where, detail)`.
`code` is closed and stable (renaming one is a contract change):

| code | Meaning | Produced where |
|---|---|---|
| `ssrf_refused` | the address is not public, or the URL is malformed, has credentials or a scheme other than http(s) | `web._vet` (every hop), research `_read` pre-check |
| `dns_refused` | the name does not resolve (NXDOMAIN, no answer, resolver error) | `netguard.vet` («cannot resolve») |
| `timeout` | the deadline ran out (connect, read, whole fetch, a reader's 30 s) | `web.fetch`, `_post_reader`, `direct` |
| `blocked` | the site refuses us: 401/403, 451, or the site is in the snippet-only list | HTTP status; `snippet_only` |
| `captcha_challenge` | a 200 (or 403/503) whose body is an anti-bot or consent interstitial | extended `blocked_page` (also for `direct`) |
| `paywall` | an explicit signal only: HTTP 402, or a short result carrying a known subscription marker. Never guessed from missing text | status; short-result markers |
| `rate_limited` | 429, or 503 with `Retry-After`; also the search providers' `rate_limited`/`quota` | status; §948.4; `websearch` |
| `robots_disallowed` | `robots.txt` forbids the URL for ERI's agent (only where §948.4 enforces robots) | §948.4 |
| `too_large` | refused because it is over the limit (declared `Content-Length` or PDF bigger than the cap) and nothing was read | `fetch` |
| `truncated` | the content was read but cut (`MAX_BYTES`, reader `limit`, PDF page cap): the text is a **prefix** | `fetch`, `pdf_text`; **today silent** |
| `empty_content` | the page answered but has no readable text (`thin`, `pdf_empty`, `not_text`, a reader's `success: false`) | `direct`, readers |
| `not_found` | 404/410 | `read_url` (already has its text) |
| `redirect_loop` | more than `MAX_REDIRECTS` hops | `web.fetch` |
| `upstream_error` | 5xx, dropped connection, a reader that answered an error, anything else that is the remote side's or the reader's fault | status; `httpx.HTTPError`; reader 5xx |
| `stale_cache` | **reserved**, produced by nothing in this spec; the later cache spec (§948.7) will use it | — |
| `search_unavailable`, `search_no_key`, `search_auth` | the search service does not answer / is not configured / the key is refused (not retryable) | `websearch.SearchError` (`unavailable`, `no_key`, `auth`) |

`rate_limited` and the `quota` kind of the search providers share one code; the provider stays in `where` (`searxng`, `tavily`…).
`where` is a short tag of the link that failed: `fetch`, `direct`, `firecrawl`, `crawl4ai`, `reader`, `search:<provider>`, `robots`. `detail`
is a few words for the logs, never a body, a token, a full URL or a query. A chain that fails collects one failure per link; the **reported**
code is the most informative one by this fixed order: `ssrf_refused` > `robots_disallowed` > `paywall` > `captcha_challenge` > `blocked` >
`rate_limited` > `dns_refused` > `too_large` > `timeout` > `empty_content` > `upstream_error`. Rationale: a refusal we imposed or a site's
explicit refusal beats a symptom (a thin page after a challenge is a challenge).

**The model reads** (English, in the tool result, outside the untrusted block because it is ours):

```
[web_failure code=captcha_challenge retry=no where=firecrawl] The site answered with a verification page instead of the article.
Say exactly this to the user; do not guess another cause. Do not call read_url again on this URL: search for another source.
```

`retry=yes|no|later` and, for `rate_limited`, `retry_after=<s>`. Every code has one **fixed English sentence** (what the model reads) and one
**sentence per language in `user_texts.py`** (it, en, fr, keys `web_fail_<code>`, the §81 convention: `ASSIST_LANG`, then
`CHAT_HISTORY_LANG`, default `en`) for what the person sees. Rules put in the tool description and in the web part of the system prompt:

1. When a web tool returns `[web_failure …]`, the answer states **that reason in the person's words** and what was done next (another source,
   another query), and never offers a different cause. The reason `unknown` does not exist: an exception that matches nothing is
   `upstream_error`.
2. A cause that is not among the labels of this turn is not stated. «The site is down», «you are not allowed», «it needs a subscription»
   are claims; they need their code.
3. `truncated` means the answer is built from a prefix: say so, and use `offset` where the tool allows it.
4. A search that returned nothing is not a failure: «No results.» stays as it is (a failure is a service that did not answer).

Precedent for the rule: the specialist-consult tool once told the person «session expired» when the session was **busy** (SPEC §117 area):
two different states collapsed into one invented sentence. Here the state is a field of the tool result, not an inference of the model.

**Where it reaches the person.** (a) The tool result, as above. (b) The step on the turn timeline: `report(err=<code>)` replaces today's
free values (`url_bloccato`, `http_<n>`, exception class names; the old value moves to `detail`, ≤ 60 characters, as
`report(detail=…)` already allows); the apps show the `user_texts` sentence under the step. (c) Deep research: `research._reason()` and the
`why` strings of the readers are replaced by the codes; the bibliography line says «non letta (motivo)» with the **user_texts sentence** of the
chain's reported code, and `no_evidence` counts failures per code instead of the single `engines_blocked` number (kept as a log field).
(d) `toollog` and the trace record the code (never a body).

**Honesty check (shadow first).** `WEB_FAILURE_CHECK=off|shadow` (default `off`). At the end of a turn that had at least one `[web_failure]`, the answer
text is scanned for a **closed list of cause words** per code (`captcha`, `paywall`/`abbonamento`/`subscription`, `robots`, «down»/«non risponde», «bloccat»…);
a cause word of a code that is **not** among this turn's labels is logged as `web_failure_unlabelled_cause` (code and word, no text). It never
edits the answer. It is a metric to read before any enforcement is proposed, in the style of the no-invention check of SPEC §928.

**Corpus** (`brain-assist/tests/corpus/web_failures/`, invented hosts only, `*.example`): one JSON per case with the simulated upstream
(status, headers, a body of ≤ 2 KB, or an exception name) and the expected code and `retry`. At least 60 cases: 5 per code, including the
ambiguous ones that fix the order (a 200 whose short body says «Just a moment» → `captcha_challenge`; a 403 with that body → `captcha_challenge`, a plain
403 → `blocked`; a 200 with 120 characters of text → `empty_content`; a long article that *mentions* a captcha → no failure; a body cut at
`MAX_BYTES` → `truncated`; HTTP 503 with `Retry-After: 30` → `rate_limited`, without → `upstream_error`; a reader answering `success: false`
→ `empty_content`). The same corpus is replayed through `direct`, the readers (mocked `_post_reader`) and `read_url`, and must give the
same code on every path.

### 948.3 Byte-offset evidence

**Problem.** `[3]` points at a page, not at a place in it. A figure or a quotation in the report cannot be checked without re-reading the page,
and the cheap-model note between page and report can drift.

**Offset basis.** The text the reader returned (after extraction and `relevant_sections`, **before** the model's note), as one Python `str`.
Offsets are **half-open character offsets** `[start, end)` into it (the unit `read_url` already uses for `offset`); `start_b`/`end_b`
are the same range in UTF-8 bytes, computed, so a client that is not Python can slice the bytes. The text is the exact string that was archived, never
re-extracted: extraction is not guaranteed stable.

**Data shape** (one record per evidence excerpt; no model call to build it):

```json
{"id": "e7", "n": 3, "source": "s3", "url": "https://news.example/a/12",
 "text_sha": "9f2c41d07a1b", "len": 11874,
 "start": 4120, "end": 4388, "start_b": 4163, "end_b": 4431,
 "excerpt": "the first 240 characters of text[start:end] with newlines folded"}
```

`source` is the archived text's id: `s<n>` for a research source (its position in the read set), `t<n>` for a chat turn's tool result when SPEC §927
is on. `text_sha` is the first 12 hex digits of SHA-256 of the whole text. `url` is the one already in the bibliography.

**Where it appears.**
- `read_url`: the header line becomes `[n] <url>` and a new line **always**, not only when paged: `[Characters a-b of N · sha 9f2c41d07a1b]`.
  With §927 off, this is the whole mechanism: the person or the model can re-open with `offset=a`, and a different `sha` on a later read of the same
  URL says the page changed.
- Deep research: for each read source `research._bundle` adds `spans` (default 2, `WEB_EVIDENCE_SPANS`): the best passages of the text by the same
  term score `relevant_sections` already computes, each ≤ 240 characters, cut at a sentence or word boundary, with its range. The report prompt asks the
  model to **quote only from `spans` or from `text`** and to cite `[n]`. `run()` returns the records in `out["evidence"]` and stores them with the
  task (`meta.evidence`, records only: ≈ 400 bytes each, 8–60 per run). **The page text is not stored** (owner decision 2, §948.8).

**Verification** (`assist/web_evidence.py`, pure functions, no I/O). Normalisation for comparison: NFKC, whitespace collapsed, case folded,
typographic quotes and dashes mapped to ASCII.

1. *Record check* `verify(record, text)`: `sha(text) == text_sha`, `len(text) == len`, `norm(text[start:end])` starts with `norm(excerpt)`.
   Fails → the record is `stale` (the text is not the one it was made from).
2. *Quote check*: in every sentence of the report that carries `[n]`, each quoted span of at least 8 characters (between «», "" or “”) must be found in
   `norm(text_n)`. Found elsewhere than the recorded range: fine (the record range is updated). Not found: the claim is **flagged**.
3. *Figure check* (the digit-level twin of §928's `num_altered`): each figure in a sentence carrying `[n]` (a number of 3 or more digits,
   or with a currency, unit or percent sign; a date) must occur in `text_n` after normalising separators (`1 234,5` = `1234.5`). Not found: flagged.
   Figures written out in words, derived figures (a sum, a difference) and a claim with no quote and no figure are **not checked**: the check cannot
   say a claim is *supported*, only that a string it relies on exists in the page it cites. The report says this in one line when it flags.
4. A flagged claim keeps its sentence and gets a suffix in the person's language (`user_texts` `web_claim_unverified`: «⚠ not found in source [n]»),
   is counted in `out["flagged"]` and in the trace; in mode `strip` the sentence is removed and the count says how many.

`WEB_EVIDENCE=off|on` (default `off`; `on` adds the `sha` line and the `spans`), `WEB_EVIDENCE_CHECK=off|shadow|flag|strip` (default `off`;
`shadow` logs the counts of would-be flags with no change to any answer). **Cost:** `sha` and offsets are free; `spans` cost about 480 characters
per source in the prompt (≈ 120 tokens: 1 000 on a 8-source standard run, 3 600 on a 30-source deep one); the checks are string work on texts already
in memory, milliseconds; no extra model call. **Honest limit:** a model can still misread a true quote; the check protects against invented or altered strings, not
against misreading.

### 948.4 Adaptive per-host politeness

**Current behaviour and the gap** are in §948.1: no per-host spacing, no concurrency per host, no `Retry-After`, no `robots.txt`. A deep run that
reads 8 pages of one registrable domain in parallel is allowed (`per_domain` 2–3 limits how many are *kept*, not how fast they are *asked*); a
browser reader (Firecrawl, Crawl4AI) fetches from the **server's IP** on ERI's behalf, so the same home address pays for every site's
dislike. ERI runs on a home connection: the reputation of that one address is what lets `web_search` engines, readers and the person's own
browsing keep working. A site that answers 429 once will answer it again to the same address; asking harder is the wrong response.

**Module** `assist/web_polite.py` (in process, one instance). Every outbound page fetch of ERI's own tools passes `async with
polite.slot(host, urgency)` **before** it is made: `read_url`, `direct`, and the call to **each browser reader** (the host of the *target URL*,
not the reader's), so a chain that falls through from `direct` to Firecrawl pays the host's spacing once, not three times. Search providers are
not hosts in this sense (§948.4.5).

1. **Per host:** `WEB_HOST_CONCURRENCY` (default 2) in flight, and a minimum delay between two request *starts* `WEB_HOST_MIN_DELAY_S` (default 1.0 s,
   plus up to 30 % jitter). Host = lower-case `hostname`, `www.` stripped; the registrable domain is not used (a CDN's sub-hosts are independent).
2. **Backoff:** on 429, 503 or 403-with-`Retry-After`, the host is **cooling** until `now + wait`, `wait` = `Retry-After` (seconds or HTTP date) if
   present, else `base·2^strikes` (base 5 s). Capped at `WEB_HOST_COOLDOWN_MAX_S` (default 900 s; a larger `Retry-After` is honoured as the cap and
   logged). A strike is added per such answer; **two consecutive successes** remove one strike, and `min_delay` is multiplied by `1 + strikes` up to 8 s. A 403 without `Retry-After`
   adds a strike but no cooldown by itself (it is `blocked`, not a rate signal) unless it repeats three times in 10 minutes.
3. **Urgency.** `interactive` (a chat `read_url`) never sleeps more than `WEB_POLITE_WAIT_INTERACTIVE_S` (default 3 s): longer → fail at once with
   `rate_limited retry_after=<s>` so the model chooses another source. `background` (research, jobs) may wait up to 30 s, then skips the source
   (`rate_limited`); a research run reorders its picks so that sources of other hosts are read first while one host cools.
4. **Global ceiling:** `WEB_GLOBAL_CONCURRENCY` (default 6 page fetches in flight) and `WEB_GLOBAL_PER_MIN` (default 90 request starts per minute, a
   sliding window). Beyond them callers queue as above. The ceiling exists for the address, not for any site.
5. **Search is separate.** `web_search` is not delayed by host state. It keeps its own protections (§830.5 negative cache 60 s; §931 per-turn 3 fallback calls,
   monthly cap per provider, 60 s down). A politeness refusal **never counts** as a fallback call, and a `rate_limited` from SearXNG's engines stays a search
   failure (`engines_blocked`), not a host strike. The two interact in one direction: a search provider that returns many results from one host does not
   change the search caps; the host's spacing applies when those URLs are read.
6. **Persisted state** (`WEB_POLITE_STORE`, default `/data/web_polite.json`, mode 0600 via `datadir.secure`, atomic write as `websearch._count_call`
   does): only hosts **with a strike or a cooldown**, `{host: {strikes, cool_until, last_status, updated}}`, at most 500 entries, entries older than 24 h dropped.
   Successes and URLs/paths are never stored (it would be a browsing history); hostnames of hosts that pushed back are all that is kept. An unwritable store logs
   once and the state stays in memory (as the §931 counter). The state is **shared by all users**: it is about the server's address.
7. **robots.txt.** Today ERI does not read it (§948.1). Single pages a person asks for are user-directed fetches, but deep research reads dozens of
   pages unattended, which is crawler-like. `WEB_ROBOTS=off|shadow|research|all` (default `off`): `shadow` fetches and parses `robots.txt` (through the same
   guard and politeness, once per host per 24 h, 64 KB cap, 5 s timeout, any failure = allowed, 4xx = allowed, 5xx = treat as a short cooldown, not as
   a block) and **logs** what it would have refused with no change; `research` enforces it for research/background reads only; `all` also for `read_url`.
   Semantics: the most specific `User-agent` group for ERI's token (`eri`) else `*`, longest matching `Allow`/`Disallow` wins, `Crawl-delay` is honoured as
   `min_delay` up to 30 s. The check runs **before any reader is called**, so Firecrawl/Crawl4AI never fetch what `robots.txt` forbids for ERI. A refusal is
   `robots_disallowed`, and the bibliography says so. Owner decision 1 (§948.8) sets the default.

`WEB_POLITE=off|shadow|on` (default `off`; `shadow` computes waits and logs «would wait N s / would refuse» without delaying anything). Off = today's
behaviour byte for byte. Metrics (log fields, then the trace): waits, cooldowns by host, refusals, global-ceiling hits.

### 948.5 DNS-pinning audit of the SSRF guard

Method: reading `packages/brain_core/netguard.py` (`parse`, `vet`, `check_ip`, `Target.pinned`), `assist/tools/web.py` (`_vet`, `_fetch_once`,
`fetch`), `assist/http.py` and `assist/research.py::_read`. Existing tests: `brain-assist/tests/test_harness_security.py`
(`test_read_url_pins…`, `…revets_every_redirect`, `…redirect_limit`, body cap). The checklist is the work item; findings are recorded below it.
**No code is changed by this section.**

**Checklist** (each line: function, question, test to add when absent; tests use `netguard.RESOLVER` and a mock transport, never the network):

| # | Where | Question | Result of the reading | Test |
|---|---|---|---|---|
| 1 | `netguard.vet` + `Target.pinned` + `web._fetch_once` | Is the address checked the address connected to? | **Yes for `read_url` and the direct reader**: the request URL is rewritten to `Target.ip`, `Host` and `sni_hostname` carry the name; no second resolution | exists (resolver called once); add: a resolver that answers public then private on the second call, assert one call and no private connect |
| 2 | `vet` | Every resolved address checked, not only the first? | Yes (`for ip in ips`); the connection uses `ips[0]` only | exists for `[public, private]` (`mixed.example`); add `[private, public]` and three addresses |
| 3 | `web.fetch` | Redirects re-vetted, headers not leaked to other hosts, scheme limited? | Yes: each hop `_vet`, extra headers only when the hop host equals the first, `parse` allows http/https only | exists (re-vet); add: `Location: file:///…`, a protocol-relative `Location` to a private host, https→http, a relative `Location` |
| 4 | `check_ip` | IPv4-mapped, NAT64, loopback, link-local, RFC 1918, CGNAT, Tailscale, metadata | mapped and NAT64 unwrapped; `is_global` is False for CGNAT, IPv4 link-local, ULA, IPv6 link-local; metadata set explicit | add a table test over the ranges incl. a mapped CGNAT address, a NAT64 address wrapping a private one, a Tailscale ULA address, and the Alibaba metadata address |
| 5 | `parse` + `urlsplit` | Parsing differentials | `@` in netloc refused (covers `http://a.example\@10.0.0.1/`); the connection target is the **IP the resolver returned**, never a second parse of the host, so `2130706433`, `0x7f.1`, `127.1`, trailing dot, mixed case all reach `getaddrinfo` and are judged by the address it returns | add: those forms, a `[::1]` host, a zone id `%eth0`, an IDN host, a port `0`/`65536`, a URL of 2049 characters, a tab/newline inside the URL |
| 6 | `http.client()` | Environment proxies, HTTP/2 coalescing, connection reuse | `follow_redirects=False`; `trust_env` is left at the httpx default (**an `HTTP(S)_PROXY` variable would send the pinned request to the proxy**); the pool is keyed by the IP in the URL | add: with `HTTPS_PROXY` set the client is not used / `trust_env=False` (finding F5) |
| 7 | `research._read` → `read_chain` → `firecrawl`/`crawl4ai`/`fallback_reader` | Does the guard cover the browser readers? | **No pinning possible**: see F1 | add: a test that documents the gap and, after the fix, the final URL passed |
| 8 | `vet` | Is the resolution inside the deadline? | No: `asyncio.to_thread(RESOLVER…)` is outside the `wait_for` of `fetch` | add: a resolver that sleeps; assert `timeout` within the budget (F4) |

**Findings** (from the code as read; none was run against a live network):

- **F1 — browser readers resolve and redirect on their own (real gap, not closable by pinning).** `research._read` vets the URL once, then
  `read_chain` hands the **original URL** to Firecrawl, Crawl4AI and `RESEARCH_READER_URL`. Each resolves the name again (a rebinding window of any length)
  and follows redirects with its own logic; the comment in `research._read` says they «must refuse private destinations themselves (SPEC §29)», which is
  a requirement on a third party that nothing in ERI verifies. *Minimal fix, two layers:* (a) code: `direct` runs first and already follows redirects under the
  guard; pass the **final vetted URL** (`Fetched.url`) to the readers when `direct` got a final URL, and re-vet it just before each reader call; (b) deploy:
  the readers' containers must have **no route** to RFC 1918, the Docker bridge/overlay networks, loopback of the host and the metadata address (an egress
  rule or an egress proxy, the pattern of SPEC §157's `browser-egress`), documented in `docs/deploy/`. (b) is what closes rebinding; (a) shrinks the window.
- **F2 — IPv6 classification depends on the Python version.** `check_ip` relies on `ipaddress.is_global`, whose tables differ between releases. In the dev
  shell (Python 3.11) `::7f00:1` (IPv4-compatible) and `fec0::1` (deprecated site-local) are reported **global**; `2002:7f00:1::` (6to4 of 127.0.0.1)
  and `2001:0:7f00:1::` (Teredo) are non-global in that version but embed an IPv4. Production runs 3.14, **not checked here**; the first test of the
  PR runs the table of check 4 on 3.14. *Minimal fix:* an explicit deny list in `check_ip` that does not depend on the interpreter: `::/96`, `fec0::/10`,
  `2002::/16` and `2001::/32` (extract the embedded IPv4 and judge it too), `64:ff9b:1::/48`, plus the existing metadata set.
- **F3 — only the first address is used.** `Target.ip = ips[0]`: if it is unreachable (an IPv6 with no route) the fetch fails although another address works.
  An availability issue, not a security one (the extra addresses are vetted too). *Fix proposal:* try the vetted addresses in order within the deadline; label
  a total failure `upstream_error`. Not urgent.
- **F4 — DNS is outside the deadline.** A resolver that hangs holds the call past `TIMEOUT_S` (the thread cannot be cancelled). *Fix:* wrap `vet` in the same
  `asyncio.wait_for` budget; the abandoned thread finishes by itself.
- **F5 — pooled connections are keyed by IP, and `trust_env` is on.** Two host names on one IP can share a pooled TLS connection whose certificate was
  validated for the first name; and a proxy variable in the container would route pinned requests to the proxy. Neither reaches a private address
  (the IP is vetted) and both depend on the deployment. *Fix:* a dedicated client for pinned fetches with `trust_env=False` and `keepalive_expiry=0` (or a
  pool key that includes the SNI name). Verify with the test of check 6 before changing anything.
- No gap found in: resolve-then-reconnect for the direct path (check 1), redirect re-validation (3), the userinfo/`@` rule and the IP-literal differentials (5),
  mapped and NAT64 handling and CGNAT/Tailscale (4, for the ranges tested on 3.11).

### 948.6 Slices, dependencies, flags

| PR | Content | Depends on | Flag / default |
|---|---|---|---|
| **W1** | `web_failure.py` (taxonomy, sentences en/it/fr in `user_texts`), `read_url`/`web_search` return `[web_failure …]`, `report(err=code)`, `truncated` signal, `direct` runs `blocked_page`; the corpus and its tests; tool-description rule | — | **none** (labels change text, not behaviour); `WEB_FAILURE_CHECK=off` |
| **W2** | Research chain: `why` strings → codes, `_reason()` and `no_evidence` use the user_texts sentences, ordering of the reported code | W1 | none |
| **W3** | SSRF: the checklist tests (check 1–8) and F2/F4 fixes first; F1(a) next; F3/F5 only if their tests show a problem; deploy note for F1(b) | — (independent) | none for tests/F2/F4; F1(a) none (a safer URL) |
| **W4** | Evidence: `sha` line in `read_url`, `spans` in the research bundle, `out["evidence"]`, `web_evidence.py` verify + check | W1 (flagged claims use the labels) | `WEB_EVIDENCE=off`, `WEB_EVIDENCE_CHECK=off` |
| **W5** | `web_polite.py` in process (per-host, backoff, global ceiling), `shadow` first; wired into `read_url`, `direct` and the readers | W1 (`rate_limited`) | `WEB_POLITE=off` |
| **W6** | Persisted state and `robots.txt` (`shadow` → `research`) | W5 | `WEB_ROBOTS=off`, store default path |
| **W7a** | Captcha handoff (§948.9): marker detection, state machine, one push, resume, background stop and retry | W1, W5 (strikes), SPEC §157 | `WEB_HANDOFF=off|on` (default `off`: only the label is returned) |
| **W7b** | Model-attempt fallback (§948.9.1): the four `chat_prefs` keys with bounds, the web settings section and strings, `waiting`/`model_attempt` states, local-model attempt, strikes | W7a, W5 | `WEB_HANDOFF_MODEL_ATTEMPT=off` AND the person's `captcha_assist=false`; app screens after the web one |

Each PR is useful alone: W1 stops invented causes; W3 closes real holes and adds tests whatever else happens; W4 gives a re-openable citation; W5 protects
the address. Rollout order after W1: W3, W2, W4 (shadow), W5 (shadow), W6, W7a, W7b. Flags that change behaviour are off by default and have a `shadow` step that logs and
changes nothing; labelled failures have no flag because they replace free text with the same information plus a code. Every flag off = the bytes of today
except W1's labels.

### 948.7 Tests and what is verified (expected)

Offline, normal CI, no model, no network, invented hosts (`*.example`, documentation address ranges): W1 the corpus of §948.2 on all three paths; every code has a
`user_texts` sentence in it/en/fr (a test over the table, as the other `texts` modules); the model-facing line parses back into `(code, retry, retry_after)`;
`report(err)` carries only codes; the timeline detail ≤ 60 characters; no body/token/URL in the log line (canary strings). W2 `research._reason` is gone or delegates; a
mixed chain (`direct` thin + `crawl4ai_blocked`) reports `captcha_challenge`; `no_evidence` counts per code. W3 the table of §948.5. W4 offsets: ranges in
characters and bytes agree on text with accents, emoji and CRLF; `sha` changes when the text changes; record check; quote found / not found / found elsewhere;
figure found with a different separator / not found / derived figure not checked; flagged sentence suffix in each language; `strip` mode; `out["evidence"]` ≤ the size cap;
a property test: for random text and random ranges `verify` accepts exactly the unmodified ones. W5 per-host concurrency and minimum delay with a fake clock, `Retry-After`
in seconds and as a date, the cap, decay after two successes, interactive refusal at once vs background wait, the global ceiling, an unwritable store, a corrupt store file, no
URL in the store, politeness refusal does not count as a §931 fallback call. W6 robots parse cases (group choice, longest match, `Allow` beating `Disallow` when longer, empty
file, 404, 5xx, huge file, a `Sitemap:` line ignored), `Crawl-delay`.

Not verified by this section: production behaviour on Python 3.14 for F2; whether the deployed readers can reach private networks (F1); how often real sites answer 429 to this
address (W5's `shadow` measures it); the real size of `spans` in tokens; any model's behaviour with the new failure lines.

**Later, separate spec (not here):** a persistent page cache with a content hash and «changed since last read» would reuse the `sha` of §948.3 and the reserved `stale_cache`
code, and would need its own privacy section (a cache of what people read is a browsing history). Nothing in this spec stores page text.

### 948.8 Owner decisions (2026-12-16: all three recommended defaults accepted)

1. **robots.txt:** `shadow` first (W6), then enforced for **research and background reads only**; `read_url` stays unrestricted (a person asked for that page). Default after the shadow period: `WEB_ROBOTS=research`.
2. **Research page text is not kept** for later re-opening: only the evidence records and the hash (§948.3). Re-opening re-reads the URL and the `sha` tells if the page changed. Keeping text is the cache spec's decision.
3. **ERI identifies itself** in the `User-Agent` of the fetches it makes itself (`ERI/<version> (+<contact URL>)`), behind `WEB_USER_AGENT`, once W6 reads `robots.txt` (the token `eri` must match what is sent). The browser readers keep their own header. The captcha fallback of §948.9 does not change this: it never hides who ERI is.

### 948.9 Captcha handoff (a person solves it, ERI never does)

Owner decision 2026-12-16, extending §948.2. The code `captcha_challenge` covers a reCAPTCHA, hCaptcha or Turnstile widget, and a «verify you are human»
or «just a moment» interstitial, from the plain reader, the browser readers and the browser agent (SPEC §157, live view and takeover §157.6, saved logins
SPEC §232). It is **detected by markers** (a widget script or iframe host, a form field name, the interstitial phrases of `blocked_page`, a short body), never guessed from a
missing text. ERI does **not** solve it by default: no third-party solver service, no stealth or anti-detection mode; the only exception is the person's own, off-by-default opt-in of §948.9.1 (the local model, a few tries). Two paths:

**Person present** (a chat turn, the person has the app or web open, a browser-agent session exists or can be opened). The tool result is
`[web_failure code=captcha_challenge retry=handoff]`; the harness then runs the handoff:

| State | Meaning | Leaves when |
|---|---|---|
| `detected` | marker seen on host H in session S | at once → `asked` |
| `asked` | ONE push sent: «open the live view and solve it, then hand back» | the person takes over → `held`; the model fallback is **off** (§948.9.1): `HANDOFF_ASK_TTL_S` (default 600) → `expired`; fallback **on** → `waiting` |
| `waiting(T)` | only with the model fallback (§948.9.1): ERI waits `T` minutes (the person's setting) for the person | the person takes over → `held` (the person always wins); `T` runs out and attempts > 0 → `model_attempt(1)`; attempts = 0 → `expired` |
| `model_attempt(n)` | ERI tries the challenge itself with the local vision model, `n` of the person's `attempts` | marker gone on the re-read → `solved`; still there and `n` < attempts → `model_attempt(n+1)`; `n` = attempts → `expired`; the person takes over meanwhile → `held`, the attempt is dropped |
| `held` | `control {holder: user}` is active, the model's steps are refused (§157.6) | the person hands back → `resuming`; `HANDOFF_HOLD_MAX_S` (default 900) → `expired` (control returns to the agent, session kept) |
| `resuming` | hand-back received; the page is read again once, and the challenge marker must be gone | page clean → `solved`; marker still there → `asked` once more (at most `HANDOFF_MAX_ASKS`, default 2), then `expired` |
| `solved` | the login/clearance cookies stay in the browser session; the host's challenge counter is reset (§948.4) | terminal |
| `expired` | nobody did it in time | terminal: the step is labelled `captcha_challenge` and the answer says so; the turn goes on with other sources |

Rules. (1) **One push per request**, deduplicated by `(user, host, session)` with `notify(..., dedupe_key=...)` and a cooldown `HANDOFF_COOLDOWN_S` (default 1800)
after an `asked` that ended `expired`: the same host does not ask again inside it, the labelled failure is returned directly. (2) The push text keys in `user_texts.py`
(it, en, fr): `web_handoff_ask` («{host} is asking to prove you are human. Open the live view, solve it, then hand back.»), `web_handoff_held`,
`web_handoff_back` («Thanks, continuing»), `web_handoff_expired`; the push carries the session id and the host, never a URL path or query. (3) The turn **waits** for the hand-back
inside the step budget as an ordinary long step (progress line on the timeline), cancellable by the person; a cancelled turn leaves `held` as it is and control returns to the agent after
`HANDOFF_HOLD_MAX_S`. (4) The clearance **lives in the saved session**: after a solve the cookies of the site are kept the way §157.6/§232 keep a login, so the challenge normally does not return for days;
nothing new is stored by this spec, and a challenge that returns is simply a new request that obeys the cooldown. (5) The browser readers (Firecrawl, Crawl4AI) cannot be handed
over: a challenge from them is `captcha_challenge` with `retry=later`, and only the browser agent (`browser_open` on the same URL) offers the handoff, as a hint in the tool result.

**Nobody present** (a background job, a scheduled task, deep research running unattended, no open client): **stop**. No push, no waiting. The source is recorded as unread with the
reason `captcha_challenge` (bibliography, `no_evidence` count), the host enters a **challenge cooldown** and the task may retry later: `retry=later` with the §948.4 backoff,
first retry after `HANDOFF_BG_RETRY_S` (default 3600), doubling to a 24 h ceiling, at most 3 tries per task, then the labelled reason stays. A recurring job that keeps meeting the same
host is reported once in its summary, not every run.

**Interplay with politeness (§948.4).** A `captcha_challenge` is a strong rate signal: it adds **two strikes** and a cooldown of at least `HANDOFF_COOLDOWN_S` to the host, whoever the
reader was; while cooling, every reader (direct, browser readers, the agent's navigation) is refused for that host with the same code and `retry_after`. A `solved` handoff clears the strikes. The persisted state of §948.4.6
holds challenged hosts like any other struck host (hostname and times only).

**Tests** (offline, fake sessions, invented hosts): a fixture page per marker family (each widget, the interstitial phrases, a long article that only *mentions* a captcha → no failure,
a short empty shell → `empty_content`); the state machine with a fake clock: `detected → asked → held → resuming → solved`, ask expiry, hold expiry, still-challenged after hand-back (second ask then
`expired`), cancel while `held`; the takeover round-trip against a fake browser-agent API (`control {user}` then `{agent}`, steps refused while held, a re-read note queued on hand-back, the second read
clean); exactly one `notify` per request and none inside the cooldown (dedupe key and count asserted); the push text from `user_texts` in each language with no URL path; nobody-present path sends no push, records
the reason and schedules the retry with backoff and the cap of 3; politeness: two strikes and cooldown applied, readers refused while cooling, cleared on `solved`; no code path calls a model with page
images or posts to a solver (a test that the handoff module imports no model client and makes no outbound call but the browser-agent API and `notify`).

#### 948.9.1 Optional model-attempt fallback (off by default, the person's own switch)

Owner decision 2026-12-16, an **amendment** to the «no automatic solving» rule above: after ERI has asked the person and nobody answered, ERI **may** try the challenge itself, with the
owner's **local** vision model, a limited number of times. It is off twice over: the server flag `WEB_HANDOFF_MODEL_ATTEMPT=off|on` (default `off`, operator) **and** the person's own switch
(default off). Either one off = the behaviour of §948.9 without it.

**What it can and cannot do, said plainly (the same text goes in the settings help).** It can only work on **simple** challenges: distorted text, a plain question, an arithmetic
or a «click the word» prompt. Image-grid and behavioural challenges (reCAPTCHA v2/v3, hCaptcha, Turnstile, risk scoring of the browser itself) are **expected to fail**, and a failed
try costs host reputation. It may **breach a site's terms of use**; the person turns it on at **their own responsibility**, and the first activation shows this in a confirmation.

**Limits (hard rules).** (1) Only the **owner's local model** (the vision-capable local route of the operator's LiteLLM); a cloud or BYOK model, even if the person selected one for chat, is refused for this
purpose, and the refusal is a labelled `captcha_challenge` with `where=model_refused`. (2) No third-party solver service, no outbound call but the browser-agent API and the local model; no stealth
or anti-detection mode (§948.1 «not done»). (3) The screenshot of the challenge goes only to that local model and is not stored, logged or put in history. (4) Never in a background job or a
turn with nobody present (§948.9: those stop at once); the fallback needs a request that **asked a person**. (5) Optionally restricted to a per-person list of sites.

**Per-person settings** (stored with the chat preferences, `chat_prefs.py`: the same JSON file, GET returns every field, PUT accepts any subset, §37.3; bounds are enforced by the server
and a value out of range is a 422, never silently clamped):

| Key | Type, default | Bounds / meaning |
|---|---|---|
| `captcha_assist` | bool, `false` | the person's switch for the whole fallback |
| `captcha_wait_min` | int, `5` | minutes ERI waits after the push before trying (`T`), 1 to 60 |
| `captcha_attempts` | int, `2` | model attempts per request, 0 to 3; **0 = never attempt** (the switch on with 0 attempts behaves as off) |
| `captcha_sites` | list of host names, `[]` | up to 20 lower-case hosts (`www.` stripped, no paths); empty = every site, not empty = only these hosts and their subdomains |

The operator's flag is read as `settings().web_handoff_model_attempt`; the effective rule is `flag and captcha_assist and captcha_attempts > 0 and host allowed`. The values are
**edited in the web settings** (web first: the apps show the same values and may also send a PUT, per the settings rule) in the section of the browser/web tools.

**User strings** (`user_texts.py`, it/en/fr): `captcha_assist_label`, `captcha_assist_help` (the honest paragraph above), `captcha_assist_confirm` (first activation: terms of use and responsibility),
`captcha_wait_label` («Wait {n} minutes for me before ERI tries»), `captcha_attempts_label`, `captcha_sites_label`, `captcha_sites_help`, `captcha_off_flag` (shown when the operator flag is off: the switch is
disabled with this text), and for the push/timeline `web_handoff_waiting` («ERI waits {n} minutes for you, then it will try»), `web_handoff_trying` («ERI is trying the verification itself, attempt {n} of {m}»), `web_handoff_gave_up`
(«ERI could not solve it; open the live view if you want to»). The `web_handoff_ask` text of §948.9 says, when the fallback is on for this person, how long ERI will wait.

**Attempt.** ERI takes control (`control {holder: agent}` is the default holder; a person who takes over cancels it), reads the screen, asks the local model for the answer or the single action, performs it
in the live session through the browser agent's normal steps, then re-reads the page once and tests for the marker. One model call per attempt, with the §157 step limits. Every attempt writes one log line with
**counts only** (`web_handoff_attempt host_hash n outcome`) and a trace counter; never the image, the answer or the URL. **Each failed attempt adds one strike** to the host (§948.4, on top of the two of the
detection), and the host cooldown of §948.9 applies as soon as the last attempt fails, so the home address is protected: attempts are spaced by at least the host's current `min_delay` and never run while the host is
cooling. After the last failed attempt the state is `expired` and the request goes to the «nobody present» backoff of §948.9.

**Tests** (offline; fake clock, fake local model, fake browser-agent session, invented hosts): the whole path `asked → waiting(T) → model_attempt(1) → model_attempt(2) → expired` with the clock moved by `T`;
success on attempt 1 (`solved`, strikes cleared) and on attempt 2; a person taking over during `waiting` and during `model_attempt` (the attempt is dropped, no further model call); settings bounds (wait 0, 61, a string;
attempts -1, 4; sites 21 entries, a host with a path or an uppercase letter, a duplicate) → 422 and the stored value unchanged; **attempts = 0** → no model call, `waiting` ends in `expired`; the switch off, the flag off,
the host not in the list → each behaves as §948.9 without the fallback (`expired` at `HANDOFF_ASK_TTL_S`); a cloud or BYOK model route configured as the vision model → refused with `where=model_refused`, no call;
a background request → no attempt, no push; strikes: +1 per failed attempt, cooldown after the last, attempts never run while the host cools; the log line carries no image, answer or URL (canary strings); the
handoff module makes no outbound call but the browser-agent API, `notify` and the local model client; the strings exist in it/en/fr; GET/PUT of the four keys round-trips and old clients that omit them are unaffected.

**Not done on purpose, restated:** no third-party solver service, no model solving except the optional, off-by-default local-model attempt of §948.9.1, no stealth or fingerprint mode, no page cache. An optional **stealth-per-site mode** and the **persistent page cache** are
separate later specs, each with its own privacy and legal section.
