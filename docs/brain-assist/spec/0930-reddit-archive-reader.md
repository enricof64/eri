## 930. Optional Reddit reader through the Arctic Shift archive (2026-12-14, branch `feat/reddit-archive-addon`)

Reddit blocks every browser-grade reader (Firecrawl, Crawl4AI), and its public JSON and RSS routes are closed or being wound down; the
official API needs an approved application. Deep research therefore reads no Reddit thread. This section adds an **optional,
off-by-default** reader link that gets a thread from **Arctic Shift**, a public, unofficial archive of Reddit data. With the variables
unset, nothing changes and nothing is sent anywhere.

### 930.1 Contract

**Settings** (environment only):

| Variable | Meaning |
|---|---|
| `REDDIT_ARCHIVE` | `off` (default; also for any unknown value) or `arctic_shift`. Only the exact value `arctic_shift` turns it on. |
| `ARCTIC_SHIFT_URL` | Base URL of the archive API. Empty = the official public instance, `https://arctic-shift.photon-reddit.com`; set it to use a mirror or a self-hosted copy. Only read when the add-on is on. |

**Privacy, stated plainly.** Enabling the add-on sends the **Reddit post id** of every thread the assistant reads to a **third-party
service run by someone else** (the archive operator sees the id, the request time and the client address of the server). Nothing is sent
when it is off. The archive is **unofficial**: no uptime or performance guarantee (its own documentation says so), it may rate-limit or
disappear, and the **legal standing of such archives is grey** (the data is redistributed outside Reddit's terms). The operator decides
whether to enable it; ERI never enables it by itself.

**Reader** (`research_reddit.read_reddit`, called first by `research_read.read_chain`):
- Only when the add-on is on **and** the URL is a Reddit thread: host `reddit.com` or its `www.`/`old.`/`np.`/`new.`/`m.`/`i.` variants with
  `/comments/<id>/...` (also under `/r/<sub>/`), or `redd.it/<id>`. `reddit.com.example.org`, query-string tricks and other hosts never match.
  The short `/r/<sub>/s/<code>` links are not resolved (that would be one more lookup); they fall through.
- Two plain GETs to the archive's documented read API, one after the other, never in parallel, under a process-wide semaphore of 2:
  `GET /api/posts/ids?ids=<id>&fields=...` and `GET /api/comments/tree?link_id=t3_<id>&limit=500`. Descriptive `User-Agent` naming the
  project and its public repository, no personal data. A 429 is honoured through `X-RateLimit-Reset` (one retry, only if the wait is
  at most 10 s). 408/5xx/timeout and the archive's own 422 "Timeout" answer get one retry after a short backoff; other 4xx do not.
- **No OAuth, no cookies, no logged-in session, no evasion of Reddit's blocks.** Nothing here talks to Reddit.
- Output: compact markdown, `reader` name **`reddit_archive`**. First line: a quoted notice that this is an **unofficial archive snapshot**,
  not Reddit, with its capture date (`retrieved_on`) and the warning that scores, counts and recent comments may be stale or missing.
  Then title, `r/<sub> · u/<author> · date · score`, the self text, and the comments in tree order, one line each, indented by depth, with
  author and score. `[deleted]`/`[removed]`/empty comments are skipped (their replies stay, at their own depth); collapsed `more` nodes are
  skipped. The text goes through `relevant_sections(limit, terms)` like every other reader, and the notice is in the kept head.
- The tree response is parsed tolerantly (nested `replies`, Reddit-style `{kind, data}` wrappers, or a flat list rebuilt from `parent_id`).
- **Failure never blocks**: any failure (disabled, not a thread, 4xx/5xx, timeout, bad JSON, post not found, nothing but removed content)
  returns no text and the chain goes on with `direct`, the browser readers and `RESEARCH_READER_URL`, as without the add-on. The reason is
  reported as `reddit_archive_<status>`, `reddit_archive_timeout`, `reddit_archive_not_found`, `reddit_archive_empty` or
  `reddit_archive_<ExceptionName>`. If only the comments request fails, the post alone is returned.
- Order with the add-on on, for a Reddit thread: `reddit_archive` → `direct` → Firecrawl/Crawl4AI → `RESEARCH_READER_URL`. Other URLs: unchanged.

**Unchanged on purpose.**
- The URL guard: `research._read` checks the Reddit URL (public addresses only, §29) **before** the chain runs. The archive base URL is operator
  configuration, like `FIRECRAWL_URL`; it is meant to be an external public service or a mirror you trust.
- **Search**: the archive also offers `/api/posts/search` (keywords only with a `subreddit` or `author` filter, slow, prone to timeouts). It is
  **not** wired in: no new tool, no new route. Finding threads stays with the configured web search.
- Reddit itself is never contacted by this add-on, and `old_reddit()` rewriting for the direct reader is untouched.

### 930.2 Tests and what is verified

`brain-assist/tests/test_research_reddit.py` (mocked HTTP): off by default and only the exact value enables, default and overridden base URL,
URL parsing for every host variant and id (and the look-alike hosts that must not match), rendering (header notice, nesting, deleted/removed
skipped, one line per comment, flat and Reddit-style trees), nothing called when disabled or for non-thread / non-Reddit URLs, `limit` and `terms`,
4xx/5xx/timeout/bad JSON falling through to the next reader, retry rules, the post alone when comments fail, not-found and removed-only threads,
chain order, the SSRF guard first, and the `reader` name reported by `research._read`.

**Verified against the documentation only.** Endpoint names, parameters (`ids`, `fields`, `link_id`, `limit`), the 429 headers and the base URL
come from the archive's published API documentation (`api/README.md` in its repository, read on 2026-12-14). A live read-only check of the real
response shape was attempted twice against the public instance and both calls answered HTTP 422 `{"data":null,"error":"Timeout. Maybe slow down a
bit"}` with an `x-ratelimit-reset` header (the service was overloaded at that moment), so the success shape of `/api/posts/ids` and
`/api/comments/tree` is **not** verified live; that is why the tree parser accepts several shapes and the failure path is well covered.
