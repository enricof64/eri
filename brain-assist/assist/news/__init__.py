# SPDX-License-Identifier: AGPL-3.0-only
"""ERI News (SPEC §96): a filtered stream of the person's FreshRSS feeds and a
curated morning/evening newsletter.

- `fever.py`   — FreshRSS client (Fever API), per-person credentials from the
                 `freshrss` connector, every request through `netguard`;
- `store.py`   — SQLite (`NEWS_STORE`): items, stories (duplicates grouped),
                 feedback, the poll cursor;
- `prefs.py`   — the person's settings (filters in words, sections, editions);
- `rank.py`    — duplicate detection, the cheap-model classification, the
                 feedback weights and the ranking;
- `poll.py`    — the `news-poll` job: read, group, classify;
- `images.py`  — the article's image when the feed has none, and the proxy
                 that serves every image to the clients (SPEC §100);
- `digest.py`  — the `news-digest` job: the newsletter, posted in «ERI News»
                 and announced by one push notification;
- `routes.py`  — `/v1/news` for the dashboard and the apps (the caller only).

Nothing personal lives in the code: feeds, interests and sections are the
person's settings, stored on the server.
"""
