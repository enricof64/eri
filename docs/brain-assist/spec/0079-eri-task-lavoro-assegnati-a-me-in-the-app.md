## 79. ERI Task: «Lavoro: assegnati a me» in the app (2026-10-15, branch `feat/eri-task-work-list`)

The app side of §71.2. Module: Android `app-tasks` (`data/WorkTasks.kt`, `data/TasksApi.kt`, `ui/WorkListScreen.kt`,
`ui/TaskScreens.kt`, `ui/TasksHome.kt`, `ui/SettingsScreen.kt`).

- ERI Task has **no space switcher**. The read-only list «Lavoro: assegnati a me» sits next to the personal lists in the
  drawer (lilac dot, count) — only when the person turned it on (`PUT /v1/tasks/work/settings {enabled}`, a switch in
  Impostazioni, off by default) and the server answered with `available: true`.
- It is read from `GET /v1/tasks/work` when the app comes forward online; nothing is stored on the phone, synced into a
  personal list, edited or completed from here. Rows: title, «KEY · project · space», due (red when `due_soon`), due
  first.
- A tap opens the ticket in the ERI Brain app (§77) through its `deep_link`, with an explicit package; only a
  well-formed `brain://work/…/tickets/tk_…` link leaves the app.
- Tests: `app-tasks` `WorkListTest` (off by default and hidden until the server answers, due-first order and the row's
  meta, only work-ticket links leave the app).

