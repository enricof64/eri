## 110. Whole-repository reads: `github_repo` (2026-10-28, branch `feat/github-repo-tool`)

ERI Chat read GitHub repositories through `read_url`, one guessed path at a time (404s, wasted steps). One
read-only tool now reads a repository the way a person browses it. Module: brain-assist `tools/github_repo.py`.

- `github_repo(action, repo, ref?, path?, paths?, query?, number?, state?)`. `repo` is `owner/name` or any
  repository URL: `github.com/o/n/tree|blob/<ref>/<path>`, `/commit/<sha>`, `/issues/<n>`, `/pull/<n>`,
  `raw.githubusercontent.com/o/n/<ref>/<path>`, `api.github.com/repos/o/n/...`, `git@github.com:o/n.git`, and
  Forgejo/Gitea `/<o>/<n>/src/(branch|tag|commit)/<ref>/<path>`. A ref with `/` is ambiguous in a URL: the
  first segment is taken as the ref (pass `ref` explicitly otherwise).
- Actions: `tree` (every file with its size in ONE call, git trees API `recursive=1`; optional folder prefix;
  when GitHub truncates a huge tree and a prefix is given, it lists `<ref>:<prefix>` instead; at most 800 lines),
  `read` (up to 10 paths per call, 10 000 chars per file, 24 000 per call; files over 200 KB or binary are
  skipped with a note; a missing path says to check `tree`), `search` (GitHub code search when a token is
  available; otherwise, or when code search refuses, a plain case-insensitive text search over the tree's text
  files within a budget of 150 files / 1.5 MB, saying how much was searched), `readme` (repository summary line
  + README), `issues` / `pulls` (latest 20 by update, or one item with `number`: body, PR branches and size,
  last 10 comments).
- Auth, resolved server side; the token never reaches the model, the result or the logs. Personal space: the
  person's «Connetti GitHub» token, else their GitHub connection saved in ERI Code (`code_connections`). Work
  space: the space's App installation, else the space's GitHub connection; a member's personal GitHub never
  feeds a work-space turn. Service tokens and shared conversations: unauthenticated. No token = the public API
  (60 requests/hour per IP); without a token file contents come from `raw.githubusercontent.com` (no API quota).
  Rate-limit and other errors are one line with the remaining quota and reset time.
- Forgejo/Gitea: a repository URL whose host is the one of a Forgejo connection saved in ERI Code (personal, or
  the work space's) is read through that connection's `/api/v1` (tree, raw files, issues, pulls; `search` is
  always the text search). Other hosts are refused. The connection's base URL was validated when it was saved.
- External content (`untrusted="GitHub"`), result cap 26 000 chars, 45 s per call, 12 s per HTTP request. Last in
  `CANONICAL` (the cached prefix changes once); NOT in `PUBLIC_TOOLS` (with a token it reads private repositories),
  so an unattended run that offers it loses `read_url`. In the hub's read-only built-ins. Status text
  «Leggo il repository…». `GITHUB_REPO_TOOL=0` unregisters it.
- `read_url` says to prefer `github_repo` for GitHub links, and its result (also on an HTTP error) for a
  github.com / raw / api repository URL ends with a one-line pointer to `github_repo`.
- The description tells the model: `tree` first, then `read` in batches; for whole-repository analysis or
  changes, offer to hand the work to ERI Code. The older `github_repos` / `github_issues` / `github_issue`
  (SPEC §89.6) are unchanged.

