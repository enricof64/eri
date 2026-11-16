## 100. ERI News: images from the article, served through the server (2026-10-26, branch `feat/news-og-images`)

Owner request on ticket #40: many feeds (e.g. a news agency's RSS) carry no image, and the widget, the app and the
dashboard showed grey placeholders. Modules: brain-assist `news/images.py` (new), `store.py`, `poll.py`,
`stream.py`, `routes.py`; dashboard `js/tabs/news.js`, `news-model.js` (`imageSrc`), `css/work.css`; Android
`core:model` (`NewsStory.imageUrl`), `core:network` (`SectionsApi.newsImage`), `androidApp` `news/NewsAndroid.kt`
(`NewsThumbs`).

### 100.1 Finding the image (`news-poll`)

- After classification, grouping and the cursor update, `news-poll` looks at the article page of the stories that
  have no image (neither from the feed nor found before): one item per story and run, the newest stories first,
  items fetched in the last 48 h, junk items skipped. At most `NEWS_IMAGE_MAX_PER_RUN` (40) pages per run and
  person, 4 at a time, no new fetch after `NEWS_IMAGE_BUDGET_S` (45) seconds. A failure here never costs the run its
  classification (`images: {tried, found}` in the result).
- The page: GET with a normal browser `User-Agent`, at most 3 redirects, 6 s for the whole fetch, at most 512 KB of
  HTML read. The image is the first absolute http(s) URL (relative ones resolved against the final page URL,
  `data:` refused) among `og:image` / `og:image:url` / `og:image:secure_url`, then `twitter:image`, then
  `<link rel="image_src">`, then the JSON-LD `image` (string, list, `ImageObject.url`/`contentUrl`, `@graph`).
- Every look is recorded on the item (`image_checked`, `image_tries`): a page without an image or a failed fetch is
  looked at again after 24 h, at most twice (three looks in all).

### 100.2 The image proxy: `GET /v1/news/image/{story_id}`

- Same auth as the other `/v1/news` routes; only the caller's own stories (another person's → 404). The image is
  the story's first item image by publication time — the same one `image` shows — whether it came from the feed or
  from the article.
- Fetched here, never by the clients: 6 s, 3 redirects, content type `image/jpeg|png|webp|gif|avif` (or none) AND
  magic bytes of one of those (SVG and anything else refused), at most 3 MB (a larger body is refused, not cut).
  With Pillow (already a dependency) an image wider than 800 px becomes an 800 px JPEG; an animated GIF passes
  unchanged; more than 40 Mpx is refused.
- Disk cache `NEWS_IMAGE_CACHE` (`/data/news-images`), keyed by the SHA-256 of the image URL: 7-day TTL
  (`NEWS_IMAGE_TTL_DAYS`), a hit refreshes the file's time, and at most every 10 minutes the least recently used
  files go until the total is under `NEWS_IMAGE_CACHE_MB` (300). A failed image is not fetched again for an hour
  (in memory).
- Response headers: `Cache-Control: private, max-age=86400`, `X-Content-Type-Options: nosniff`,
  `Content-Security-Policy: default-src 'none'; sandbox`, `Referrer-Policy: no-referrer`.
- `GET /v1/news/items` adds `image_url: "/v1/news/image/{id}"` (relative to brain-assist) to a story that has an
  image, `null` otherwise; `image` (the original URL) stays for older clients.

### 100.3 Safety and privacy

- Article and image URLs come from feeds, i.e. from third parties: every hop goes through `netguard` **without**
  the LAN allowlist (public addresses only, connection pinned to the vetted address, redirects re-vetted).
- No cookie is ever stored or sent (own HTTP client whose cookie policy refuses everything), no credentials; the
  only `Referer` is the article's origin (`https://host/`), on the image request.
- The log carries the story id, the host and the outcome (`found`, `none`, `blocked`, `timeout`, `http_404`,
  `not_an_image`, `too_large`, ...): no URL path, no title, no person.

### 100.4 Clients

- Dashboard: `<img src="/assist/v1/news/image/{id}" loading="lazy" referrerpolicy="no-referrer">` inside the
  placeholder (same-origin, allowed by the CSP); `imageSrc` accepts only that route; a failed image is removed and
  the placeholder stays.
- Android: `NewsThumbs` downloads `image_url` with the profile's token through `SectionsApi.newsImage(id)` (no
  direct connection to any third-party site any more) and keeps the square and wide crops on disk for the widget.

Tests: brain-assist `tests/test_news_images.py` (og/twitter/link/JSON-LD extraction, redirects, netguard refusal of
private addresses also after a redirect, no cookies, retry marking, run budget, `image_url`, proxy: another
person's story → 404, content type, magic bytes, size, cache hit, downscale, service token, cache cleanup);
dashboard `tests/news.test.mjs` (`imageSrc`); Android `NewsSectionsApiTest` (`imageUrl`, `newsImage`).

