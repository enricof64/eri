## 63. ERI Work, Phase 2: the «Codice» section of a project, read-only (2026-10-15, branch `feat/work-p2-code-section`)

Backend for the project page's «Codice» tab. Modules: brain-assist `code/forge_view.py` (new), `work_hub.py`.

- **What**: the project's **primary** repository (§52, never a mirror): `repo` (full name, default branch, private,
  archived, URL, open issues), `pulls` (open, ≤ 10: number, title, draft, author, URL, head/base), `ci` (latest runs, ≤ 10:
  name, status, conclusion, branch, event, URL; Forgejo/Gitea through `/actions/tasks`, `ci_available: false` when the
  server has no Actions), `branches` (≤ 20: name, sha, protected).
- **Through the space's forge connection** for the primary's host (`forges.space_rows`, a linked one reads its person's
  token at use time, §54.7), never a person's own. `reason: no_primary | no_connection` otherwise.
- **Read-only and rate-limit-safe**: GETs only, no redirects, the token never in the answer or the logs; a cache per
  (connection, repo) for `CODE_FORGE_VIEW_TTL_S` (120 s); ETags with `If-None-Match` (a `304` reuses the body); when
  `X-RateLimit-Remaining` falls below `CODE_FORGE_VIEW_MIN_REMAINING` (100), or on `429` / a secondary limit, no call until
  the reset (at most 1 h) and the last answer is served with `stale: true`; each part fails alone (`errors`:
  `rate_limited`, `code.forge_denied`, `code.forge_error`, `code.forge_unreachable`, `not_found`).
- **Where**: the hub's `code` section (§61.3) becomes `{available, eri_code, primary, sessions, forge}`, and
  `GET /v1/app/spaces/{sid}/projects/{pid}/code` returns it alone (for the tab). `forge` is shown to everyone who reads
  the project; ERI Code `sessions` only with the code permission there (§55.1).
- Tests: `tests/test_forge_view.py` (GitHub and Forgejo, no token in the answer, the primary's host only, cache, ETag
  `304`, rate-limit pause and stale answer, `429`, parts failing alone, no Actions, no connection, another space) and
  `test_work_hub.py` (the section and the route with a primary and a mirror).

Decision to review: pull requests, CI and branches of a project's repository are visible to every member who can read
the project, read with the space's connection, also without the ERI Code permission.

