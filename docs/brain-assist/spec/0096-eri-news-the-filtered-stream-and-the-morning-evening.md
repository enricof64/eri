## 96. ERI News: the filtered stream and the morning/evening newsletter, from FreshRSS (2026-10-25, branch `feat/news-24`)

Ticket #24. FreshRSS keeps collecting the feeds; ERI reads them, groups the same news told by several
sources, files each story under the person's sections with a 0-3 score and one line in Italian, and
twice a day writes a newsletter. The module is generic: the feeds, interests and sections are the
person's settings on the server, never code. Module `brain-assist/assist/news/`; tests
`brain-assist/tests/test_news.py`, `mem0-dashboard/tests/news.test.mjs`.

### 96.1 Source: the `freshrss` connector, Fever API

- New per-person connector `freshrss` (`packages/brain_core/connectors/freshrss.py`, consumer
  `brain-assist`, nothing ingested into the RAG): `url`, `user`, `api_password` (FreshRSS → Profile →
  API password; the API must be enabled in Administration → Authentication).
- brain-assist reads it from `GET /v1/internal/connections/freshrss` (service token, the person's row).
- Protocol: Fever (`POST <url>/api/fever.php?api&…`, form `api_key = md5("<user>:<api_password>")`):
  `feeds`, `items&since_id=`, `items&with_ids=`, `unread_item_ids`, `mark=item&as=read|unread&id=`.
- The URL is typed by a person: every call goes through `netguard` with the MCP allowlist
  (`MCP_ALLOWED_NETWORKS` / `MCP_ALLOWED_HOSTS` must admit a LAN FreshRSS), pinned address, no redirects.

### 96.2 Poll, duplicates, classification (`news-poll`)

- Per person with ERI News on and FreshRSS linked: new items since the cursor (first run: the latest
  page plus the newest unread, `NEWS_FIRST_RUN`=200), items older than `NEWS_MAX_AGE_H` (36) dropped,
  at most `NEWS_POLL_MAX` (500) per run.
- Read state from FreshRSS: an item missing from `unread_item_ids` is read here too; a story whose
  items are all read becomes `read`.
- Classification: the cheap model (`NEWS_MODEL`, default `JOBS_MODEL`, else the base model), in the
  background LLM lane, batches of `NEWS_BATCH` (20), no tools, oldest first. A run is bounded so it
  stays well under the host job timeout: at most `NEWS_POLL_MAX_ITEMS` (120; old name
  `NEWS_CLASSIFY_MAX`) items, and no new batch once `NEWS_POLL_BUDGET_S` (120) seconds have passed (§99.3);
  the rest waits for the next run (`pending` in the poll and `/v1/news/refresh` result). Per item: `section` (one of the person's, else `Altro`), `score` 0-3, `summary` (one line,
  Italian), `why` (why it matters to the person), `junk` (clickbait, advertising, sponsored). Context:
  the person's rules (filters in words, include/exclude topics), up to 8 memories about interests
  (`/v1/memories/search/`), the titles of the last 30 days' 👍 and 👎/«meno così». Articles, memories
  and judgements go in `wrap_untrusted` blocks. A batch the model does not answer stays unclassified
  and is retried at the next poll. The deep model is never used for single items.
- Duplicates: an item joins a story of the last `NEWS_DEDUP_HOURS` (48) when the canonical URL
  matches (no scheme, `www.`, fragment, `utm_*`/`fbclid`/…), or the title tokens' Jaccard ≥
  `NEWS_DEDUP_JACCARD` (0.6), or — only with `NEWS_EMBED_MODEL` set (e.g. the embedding alias on
  LiteLLM) — the title vectors' cosine ≥ `NEWS_DEDUP_COSINE` (0.86). The story takes the
  classification of its best item and lists every source.
- Storage `NEWS_STORE` (default `/data/news.sqlite`), kept `NEWS_KEEP_DAYS` (14).

### 96.3 Ranking and the stream

- `rank` = score + feedback weights of the last 30 days (per section and per feed: 👍 +1, 👎 -1,
  «meno così» -2, capped at ±4, a quarter point each) + the story's own judgement (👍 +0.5, 👎/meno -1).
- A story is `low` (kept, shown on request) when `junk`, when `rank < min_score`, or when its feed
  already has `per_source_cap` visible stories that day. Order: `priority_sections` first (their
  order), then rank, then newest.

### 96.4 The newsletter (`news-digest`)

- Editions per person: `morning` (default 08:30, `NEWS_MORNING_TIME`: «stanotte e cosa aspettarsi
  oggi») and `evening` (default 19:00, `NEWS_EVENING_TIME`: «com'è andata la giornata»). The cron runs
  every 15 minutes; an edition goes out when its time has passed today, it was not sent yet, and it is
  less than `NEWS_DIGEST_GRACE_H` (3) hours late (later = skipped, it would be stale).
- Candidates: visible, not hidden, not in a previous edition, seen since the previous edition (first
  one: `NEWS_DIGEST_WINDOW_H`, 14 h). A candidate similar to one of a previous edition of the last 4
  days is marked `continua`.
- Editing, not a ranking cut (`assist/news/edition.py`, since 2026-10-27: a ranking cut let one prolific
  feed scored 3 by the person's interests fill every slot — editions made of one team's news):
  - the same news told by several stories the poll did not merge (another language, another angle) is
    ONE item: title or summary token Jaccard >= `NEWS_EDITION_JACCARD` (0.35), or >= 2 shared capitalised
    names in the same section; the strongest story (rank, sources, newest) is the representative, up
    to 4 sources, every member marked as sent;
  - `edition.top_stories` (3) strongest items are the leads («Il punto»); each section gets
    `edition.quotas[section]` items (default `edition.section_quota`, 2; `Altro` 0), leads included;
    the main body is capped at `digest_max` (14, 3-30), weakest non-leads dropped first;
  - `edition.corner_sections` (`[Sport]`) never enter the main body: at most `edition.corner_max` (2)
    items scored >= `edition.corner_min_score` (3), opinion headlines (`Name: "…"`, a leading quote)
    out, the most covered first; heading = the subtopic they all share (§99.2), else the section.
  Fewer than `NEWS_DIGEST_MIN` (3) items: no edition, the slot counts as done (`niente di nuovo`).
- One call to `NEWS_DIGEST_MODEL` (default `JOBS_MODEL`, else the base model — not the deep model, whose
  reasoning spent the budget and left editions empty), background lane, no tools, data = ONLY the
  selected items (title, summary, 600-char excerpt, why, sources): Italian markdown, 400-700 words,
  `## Il punto` (2-3 lines on the leads), one `## <section>` per section with 2-4 one-line bullets
  (what happened; why it matters; `[Fonte](url)`), the corner last. A link that is not one of the
  items' sources becomes plain text. Model down or empty answer → the curated list itself (same
  headings, one bullet per item with summary and every source link).
- Spoken script (hook for a future audio bulletin, `edition.spoken_script`, off by default): a second
  call turns the written edition into a ~90-second TG-style text (no markdown, no URLs), stored in the
  message `meta.spoken_script` and returned as `spoken` by the preview. With `NEWS_SPOKEN_AUDIO=1` (off by default) the edition's message also carries `meta.spoken_audio = true`, and
  `GET /v1/news/spoken/{message_id}` renders the stored script as a WAV through the instance's TTS voice (the person's own
  news messages only; `404 news.audio_off` when the flag is off, `404 news.no_script` otherwise unknown). Nothing is stored: the audio
  is rendered on request. Attaching it to the notification is not done.
- Delivery: an assistant message (`meta.kind = news_digest`, `edition`, `date`) in the person's «ERI
  News» conversation (`channel` `news`, `channel_key` `news:digest`, created on first use, id kept in
  the prefs), then ONE notification (`category` `briefing`, `source` `job:news`, body = «Il punto», `deep_link` `brain://chat/<id>`). Undelivered → kept in `news_pending`
  (`JOBS_STATE`) and retried by the next runs without rewriting or re-posting.
- Job outcome as §7.4 (`status`, `delivered`, `detail`, per `<user>:<edition>`). Body: `dry_run`,
  `users`, `mode` = `scheduled` | `now` (+ `edition`). E-mail delivery: not yet.

### 96.5 `/v1/news` — the caller's own news

The person's token only (service token → `403 news.person_only`; in a work space it is still the
person's news). No `user_id` parameter.

| Route | Contract |
|---|---|
| `GET /v1/news/status` | `{linked, enabled, last_poll, last_error, counts: {stories, visible, unread}}` |
| `GET /v1/news/items?include_low=&include_hidden=&section=&limit=` | `{sections, priority_sections, stories: [{id, title, url, summary, why, section, score, rank, published, sources: [{feed, url, item_id}], state: new\|read\|hidden, feedback: up\|down\|less\|null, priority, low, image, topic}], subtopics, low_count, hidden_count}` (last 48 h; `image` = the first http(s) `<img>` of the story's items, else null) |
| `POST /v1/news/items/{id}/feedback` | `{action: read\|unread\|hide\|unhide\|up\|down\|less\|clear}` → `{story, freshrss_synced?}`; read/unread also mark every item of the story in FreshRSS (best effort); up/down/less are stored and teach the filter; another person's story → 404 |
| `GET` / `PUT /v1/news/prefs` | `{enabled, sections, priority_sections, filters (≤ 2000), include_topics, exclude_topics, min_score 0-3 (2), per_source_cap 1-50 (8), digest_max 3-30 (14), edition: {top_stories 0-6 (3), section_quota 0-6 (2), quotas {section: 0-6}, corner_sections ([Sport]), corner_max 0-4 (2), corner_min_score 0-3 (3), spoken_script (false)} (§96.4; PUT merges, unknown key → 422 `news.edition`), editions: [{key: morning\|evening, time, enabled}], subtopics: {section: [topic]} (§99.2), default_sections, conversation_id}`; PUT is partial, 422 `news.<field>` on a bad value |
| `GET /v1/news/image/{id}` | the story's image through the server (§100): image bytes, `Cache-Control: private, max-age=86400`; 404 `news.no_image` for a story that is not the caller's, has no image, or whose image cannot be fetched |
| `POST /v1/news/refresh` | poll now → `{new, classified, pending, read_synced, images: {tried, found}}`; 409 `news.not_linked`, 502 `news.freshrss`, 429 within a minute |
| `POST /v1/news/digest` | `{edition, send}`: `send:false` = preview `{title, text, llm, stories}` (nothing posted, sent or marked); `send:true` = deliver now (429 within a minute); 409 `news.empty` |

The prefs live in block `news` of `NOTIFY_PREFS_STORE`. Default sections are neutral (`Mondo, Italia,
Economia, Tecnologia, Scienza, Sport, Cultura`); ERI News is off until the person turns it on.

### 96.6 Surfaces and installation

- Dashboard: section **News** (personal shell, after Task): stories grouped by section with sources,
  time, the «why» line, 👍/👎/«meno così»/hide/read; toggles for discarded and hidden stories; the
  settings panel; newsletter preview and «send now».
- Android: the newsletter already arrives in ERI Chat with its notification; a native News tab and
  widget are a follow-up.
- Host cron (owner, like the briefing; `run-job.sh` next to the internal token):
  `7 * * * * hc-run "ERI News poll" bash <dir>/run-job.sh news-poll` (hourly since 2026-10-26, §99.3) and
  `*/15 * * * * hc-run "ERI News digest" bash <dir>/run-job.sh news-digest`.
- Auto-linking a new chat for a person who reaches the whole space would need the number of the space's
  projects in the space context; today the clients ask «A quale progetto?».

