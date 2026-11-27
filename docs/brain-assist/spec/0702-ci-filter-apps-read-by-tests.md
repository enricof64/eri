## 702. CI path filter: apps/ is skipped except the files a test reads (2026-11-27, branch `chore/ci-filter-apps`)

Lint and the Python suite (about 8 minutes) used to run on every PR that touched
`apps/brain-ios` or `apps/eri-desktop`, although nothing in them is executed by
those jobs. At the same time a test that DOES read an `apps/` file as text could be
skipped, because `apps/brain-android` was excluded wholesale.

### 702.1 Contract

- `checks.yml`, step `codice`: `apps/brain-android`, `apps/brain-ios` and
  `apps/eri-desktop` are excluded (nothing under them is imported, linted or run by
  ruff, i18n-lint, ui-lint, the dashboard tests or the Python suites; checked by
  grep on 2026-11-27).
- New step `letti`: the files inside those folders that a test reads as text. If one
  changes, lint and tests run. Today: `TierRouter.kt` (`test_routing_help_sync.py`),
  `NoteTitles.kt` (`note-format.test.mjs`), `pill.rs` (`chat-quick.test.mjs`). A test
  that starts reading another file under `apps/` adds it to that list.
- `esegui` = (`codice` or `letti` changed) and not (both promotable on main). Merging a
  PR reuses its green run only if both path sets are identical to the PR head.
- Safe on failure: an unknown event or an unreadable diff still means «run everything».

### 702.2 Tests and what is verified

- `note-format.test.mjs` pointed at `app-notes/src/main/kotlin/.../NoteTitles.kt`, a
  path that no longer exists; its `catch { return }` (meant for the image build, which
  has no `apps/`) turned the three source assertions into a silent no-op. Path fixed to
  `core/notes/src/commonMain/...`; the assertions hold on the current source.
- Workflow parses as YAML; both dashboard node suites pass.
