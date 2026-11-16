## 267. ERI Task on iOS, wave 2: looking like the Android app (2026-11-16, branch `feat/ios-wave2-task-1`)

Goal: the iOS ERI Task (`:core:tasks` screens) looks and behaves like the Android app. This section is the running list of
what changed in wave 2; later PRs of the wave add their lines here.

### 267.1 PR 1: cards, plan, sheet

- Done view: the header counted open tasks, so «Completed» said «0 tasks» while listing two. It now counts what it lists.
- Rows are grouped cards (as `TaskRowItem` on Android): list dot, due (time, or the day in lists/Inbox/search), «yesterday» /
  «N d ago» in rose, sub-step count, labels, repeat, «not synced». Headers are mono overlines («LATE», «TODAY», «WEDNESDAY 18»).
- Today subtitle uses the long date from resources (`weekdays_long`, `months_long`: English and Italian) and the gradient bar.
- In Today and Upcoming a subtask is nested under its parent when the parent is in the same group (`TaskBoard.nest`).
- «Today's plan» card (`PlanController` keeps the same store keys as Android: `plan.today`, `plan.hidden`); the planner and the
  «Break into steps» splitter come from `TasksEnv` (the server API in the app, canned invented data in the dev fixture).
- The detail sheet is a `ModalBottomSheet` over the list; the pencil and every chip open the full editor.
- Delete shows a snackbar with Undo. Complete/snooze Undo comes with the swipe actions (PR 2).
- Strings follow Android (en/it): «Completed», «Late», «N d ago». The Android apostrophe escape `\'` is not understood by
  Compose resources (it printed the backslash): the shared strings no longer use it.

### 267.2 Tests and what is verified

`TaskBoardTest` (nesting), `ListAccentsTest` (pinned dot colours, same hash on JVM and Native). Simulator screenshots of Today,
Completed and the sheet match the Android reference images. Not done on purpose: voice dictation (the orb only focuses the
field), exact alarms, widget, push.
