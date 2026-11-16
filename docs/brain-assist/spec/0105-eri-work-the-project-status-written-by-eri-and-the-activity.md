## 105. ERI Work: the project status written by ERI and the activity timeline (2026-10-27, branch `feat/work-project-status`)

Two additions to «Panoramica» (§104.4), module `brain-assist/assist/work_status.py`. Same guards as the
project hub: the request runs in the work space, and a person who cannot read the project gets 404.

### 105.1 Project status

`GET /v1/app/spaces/{sid}/projects/{pid}/status` → `{available, text, generated_at, stale, refreshing,
error?}`; `POST …/status/refresh` regenerates now. The status is about 5 short lines in Italian (what changed,
what is blocked, what comes next). The base model writes it (`WORK_STATUS_MODEL`, else `CONDENSE_MODEL`, else
the default model) from the project's open tickets, recent ticket events, last commits, open PRs with CI and the
latest CI runs. It is stored per project in `work_status.sqlite` next to the chat history (`WORK_STATUS_STORE`).

- Refresh: a GET finds the status stale after `WORK_STATUS_TTL_S` (default 1 day) and starts one background
  generation per project (deduplicated). «Aggiorna» does nothing if the status is younger than
  `WORK_STATUS_MIN_REFRESH_S` (300 s).
- Degrades silently: if the LLM is unavailable, the previous text stays and the answer carries
  `error: llm_unavailable`, never a 5xx. Each input source can fail alone.
- Privacy: every reader of the project sees the stored text, so it is built only from data every reader sees
  (tickets, the forge through the space's connection). ERI Code sessions are left out: members without the code
  permission must not learn their titles. Work-space data only, never the person's own sources.

### 105.2 Activity timeline

`GET …/projects/{pid}/activity?before=<iso>&limit=30` → `{items, next, errors, partial}`, newest first. Each item is
`{kind, at, actor, actor_kind: person|agent, for?, title, ref, url}`. It merges the existing sources, with no new store:

- ticket events (`tickets/feed?latest=200`): `ticket_created`, `ticket_comment`, `ticket_status`, …;
- the forge summary (§104.2): `commit`, `pr_open`, `ci`;
- ERI Code sessions of the project (`code_session`, `actor_kind: agent`, `for`: the person), only with the code
  permission.

Each source fails alone (`errors.tickets|forge|code`). Pagination is by `before` (the `at` of the last item,
returned as `next`).

### 105.3 App

«Panoramica» opens with «Stato del progetto»: the text, «Scritto da ERI · <when>», and «Aggiorna». The
«Attività» card becomes the merged timeline (who: a person, or «ERI per <person>»; «Mostra altro» pages). A
later «Obiettivi» section goes between the status and the repository cards. The hub's `sections` stay open for
it.

Left out: approvals (their rows carry the space but not the project), and merged/closed PRs (the forge summary
reads only open PRs).

