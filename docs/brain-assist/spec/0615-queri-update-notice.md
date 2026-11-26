## 615. Queri update notice (2026-11-26, branch `feat/queri-update-notice`)

The `eri` CLI says in one line, at the start of an interactive session, when a newer eri is published. Not done on purpose: no automatic install, nothing in `-p`/pipes.

### 615.1 Contract

- Source: `ERI_UPDATE_URL`, else `{server}/app/eri/latest.json` (same file and parser as `eri update`). No source (not logged in) = silent.
- At most one request per 24 h, cached in `<agentDir>/update-check.json` (0600); timeout 2 s; async after the prompt is up. An unreachable server keeps the previous answer and is asked again after 24 h.
- Silent in headless/pipe runs, CI, child agents (`ERI_SUBAGENT_DEPTH`), `--offline`/`PI_OFFLINE`, `ERI_NO_UPDATE_CHECK=1`. Shown via the TUI notification, never on stdout.

### 615.2 Tests and what is verified

`cli/test/update-notice.test.ts` with a fake fetch: message, URL, cache window, failure handling, corrupt cache, the off switches.
