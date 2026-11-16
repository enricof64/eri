## 99. ERI News: every section in the chips, sub-topics inside a section, hourly poll (2026-10-26, branch `feat/news-chips-subtopics`)

Owner requests on ticket #40. Modules: brain-assist `news/prefs.py`, `rank.py`, `store.py`, `stream.py`,
`poll.py`, `routes.py`; dashboard `js/tabs/news.js`, `news-model.js`; Android `core:model` (`News.kt`),
`core:network` (`SectionsApi.newsSetSubtopics`), `androidApp` `news/` (`NewsFeed.kt`, `NewsDesign.kt`,
`NewsWidget.kt`, `NewsSectionPickerActivity.kt`) and `ui/sections/NewsScreen.kt`.

### 99.1 Section chips

- The chips are «Per te» + **every configured section** (`priority_sections` first, then `sections`, distinct
  ignoring case), then any section a story carries that is not configured (e.g. `Altro`). Before, the widget showed
  only the sections that fitted on one line among those having stories (often «Per te» and «Mondo»).
- App and dashboard: one horizontally scrollable row (unchanged mechanism).
- Widget (Glance has no horizontal scroll): the chips **wrap over at most two lines** inside the widget's list
  (they scroll away with the stories). When they do not fit, the last slot is **«Altre ▾»**, which opens a small
  picker (`NewsSectionPickerActivity`) with «Per te» and every section; the chosen one becomes the widget's filter.
  A selected section that would be hidden is always kept visible just before «Altre ▾». The layout is the pure
  `NewsDesign.chipRows` (estimated chip width `28 + 7.2 × characters` dp, at most 5 chips per row: a Glance `Row`
  takes 10 children).

### 99.2 Sub-topics inside a section

- Prefs `subtopics: {section: [topic, …]}` (e.g. `{"Sport": ["Team A"]}`): any section, at most 10 topics of at
  most 60 characters each; PUT replaces the whole map (`{}` clears); a key that is not one of the sections
  (case-insensitive; rewritten to the section's spelling) → `422 news.subtopics`. A section removed later drops
  its sub-topics. Nothing is hard-coded.
- Classification: when sub-topics exist the cheap model's system prompt gets one more line listing them per
  section and asks for `"topic"` (exact topic of the item's OWN section, else `null`); without sub-topics the
  prompt is byte-identical to before. `parse_answer` keeps a topic only if it belongs to the chosen section
  (spelling normalised to the prefs). Items and stories store `topic` (SQLite columns added by migration); a
  story takes the topic of its best item.
- Stream: every story has `topic` (null when not, or no longer, configured); `/v1/news/items` returns
  `subtopics`. With `section=`, that section's stories are grouped by topic in the configured order first,
  then the rest; each group keeps the rank order. «Per te» is unchanged.
- Clients: in a section view with sub-topics the stories of each topic come under a sub-heading with its name
  (the featured story included), then «Altro in <Sezione>». Editing: dashboard News settings («Argomenti nelle
  sezioni», one line per section: `Sport: Squadra A, Squadra B`); app News screen, chip «Argomenti…» while a
  section is selected (comma-separated list for that section).

### 99.3 Ordering and the hourly poll

- Order is unchanged: priority sections (their order) → rank (score 0-3 + feedback weights) → newest; window
  48 h. Sub-topic grouping only applies inside a single-section view.
- The host cron runs `news-poll` every hour at minute 7. With ~15-30 new items per hour the defaults become
  `NEWS_POLL_MAX_ITEMS` = 120 (6 batches of 20) and `NEWS_POLL_BUDGET_S` = 120: one run absorbs 4-8 hours of
  inflow (a backlog drains in a few runs), and 120 s plus the batch in flight stay under the 240 s
  `--max-time` of `run-job.sh`.

### 99.4 Tests

brain-assist `tests/test_news.py` (prefs validation of `subtopics`, `parse_answer` with topic, prompt with and
without sub-topics, `group_topics`, stream grouping and ordering, migration, defaults); dashboard
`tests/news.test.mjs` (`parseSubtopics`, `topicGroups`, `chipSections`, form round trip); Android
`NewsFeedTest` (`filterChoices`, `topicGroups`, `saveSubtopics`), `NewsDesignTest` (`chipRows`, `topicLabels`,
`page` under a filter), `NewsSectionsApiTest` (`newsSetSubtopics`).

