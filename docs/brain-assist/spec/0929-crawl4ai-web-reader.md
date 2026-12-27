## 929. Crawl4AI as a selectable web reader (2026-12-14, branch `feat/crawl4ai-reader`)

Deep research reads a page through a chain (§76.6): plain fetch, then a browser-grade reader, then the optional
`RESEARCH_READER_URL`. The browser-grade link was Firecrawl only. This section adds **Crawl4AI** as a second one, so a self-hoster
runs whichever they prefer. With no new variable set, nothing changes.

### 929.1 Contract

**Settings** (environment only; the token never appears in a repr):

| Variable | Meaning |
|---|---|
| `CRAWL4AI_URL` | Base URL of a Crawl4AI server. Empty = off. |
| `CRAWL4AI_API_TOKEN` | Optional. Sent as `Authorization: Bearer` on every call when set, never otherwise. |
| `WEB_READER` | `auto` (default, also for any unknown value), `firecrawl`, `crawl4ai`. |

**Selection** (`Settings.page_readers()`): `auto` = every configured reader, **Firecrawl first** (backwards compatible), Crawl4AI as the
next link, so a failure of one falls through to the other. `firecrawl` / `crawl4ai` = only that one, and only if its URL is set: forcing a
reader whose URL is empty leaves the chain without a browser-grade link, it does not silently use the other.

**Crawl4AI reader** (`research_read.crawl4ai`): `POST {CRAWL4AI_URL}/md` with `{"url": ..., "f": "raw"}` (full-page markdown, the default after a 52-page bake-off in which the pruned `fit` filter cut or emptied pages; `CRAWL4AI_FILTER=fit` selects the pruned one;
documented API of the Crawl4AI Docker server, coded against **0.9.x**, tested docs of 0.9.6; 0.9.0 made it authenticated by default and the body strictly declarative, `url` + `f` are within that), reading `markdown` from the response (`success: false` counts as no content). Same rules as
the Firecrawl reader, which now share one helper: 30 s timeout, two tries with backoff on 408/429/5xx and on timeout, no retry on other
4xx, content under `MIN_TEXT` is thin, the text goes through `relevant_sections(limit, terms)`. Reasons are `crawl4ai_<status>`,
`crawl4ai_thin`, `crawl4ai_timeout`, `crawl4ai_<ExceptionName>`; `read_chain` reports the reader name `crawl4ai`.

**Unchanged on purpose.**
- The URL guard: `research._read` checks the URL (public addresses only, §29) before any reader runs; the new reader sits behind it like Firecrawl.
- **Search**: Crawl4AI has no search endpoint and none is invented. The `/v1/search` fallback (§830.5) stays Firecrawl-only, whatever `WEB_READER` says.
- The readiness check of the `research` feature stays "a search provider is configured, or `FIRECRAWL_URL`". `CRAWL4AI_URL` alone does not turn research on, because with nothing to search the tool would be offered and always come back empty.

### 929.2 Tests and what is verified

`brain-assist/tests/test_research_crawl4ai.py` (mocked HTTP): success and request body, Bearer header present/absent, thin content,
`success:false`, 4xx without retry, 5xx retried then failing or recovering, timeout, `limit`, `auto` order with both reader and fall-through,
both failing (both reasons reported), each selector forcing its reader, forced reader without URL, unknown selector, neither/only
Firecrawl unchanged, token not in repr, private URL never reaches the reader. Not verified against a live Crawl4AI container: the endpoint and payload
follow its published Docker-server documentation.

**Complete off (follow-up):** `Settings.firecrawl_active()` = `FIRECRAWL_URL` set and `firecrawl` among `page_readers()`. The `/v1/search` fallback in `research._search_once` and the `research` readiness check use it, so `WEB_READER=crawl4ai` switches Firecrawl off everywhere while its URL stays configured.

**Block pages (follow-up):** a browser reader can answer 200 with an anti-bot interstitial ("Prove your humanity", "blocked by network security", "Just a moment"...). `research_read.blocked_page()` flags such SHORT results (up to 2,500 characters, so a long article that merely mentions a captcha is kept) and `_post_reader` returns `<reader>_blocked`, so the chain falls through instead of presenting the interstitial as a source. SPEC §930: when the archive does not return the comments, the rendered thread says so explicitly.

### 929.3 Paid scraping link and its daily budget (follow-up)

`assist/read_paid.py` adds one more link to `read_chain`, after the self-hosted readers and before the optional last-resort reader. It is the only link that sends a page address to an outside company, so it is off unless both `FIRECRAWL_API_KEY` and `SEARCH_FIRECRAWL_MONTHLY_CREDITS` (> 0) are set, and it fails closed: any doubt means no outside call and a named reason (`paid_off`, `paid_private_url`, `paid_budget`, then the reader's own `paid_<status>` / `paid_thin` / `paid_blocked`).

- **Budget.** The cycle starts on `SEARCH_FIRECRAWL_RENEWAL_DAY` (default 25; a day past the end of a short month means its last day). A day may spend `ceil(credits left at the start of the day / days until renewal)`; the "left at the start" figure is frozen at the first use of the day. A call is counted when it is sent (`SEARCH_FIRECRAWL_CREDITS_PER_READ`, default 1), whatever the answer. The check and the write of the counter are one locked step; if the counter file (`READ_PAID_STORE`) cannot be written the link stays off.
- **Private addresses never leave.** `public_host_ok` accepts only http(s) on port 80/443 without credentials, to a dotted public-looking name or a global IP (no single-label names, local suffixes, numeric spellings); `vet_dns` then requires every resolved address to be public (the guard of the direct fetch). A redirect target the provider reports (`metadata.sourceURL`) that is not public drops the answer.
- **Not verified live:** the provider's `/v1/scrape` request shape follows its public documentation; tests mock the HTTP layer.

Tests: `brain-assist/tests/test_read_paid.py`.
