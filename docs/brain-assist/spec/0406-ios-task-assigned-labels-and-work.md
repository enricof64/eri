## 406. ERI Task on iOS: Assigned to me, labels as a view, the assignee, Work (2026-11-18, branch `feat/ios-task-parity-3`)

Third chunk of the iOS Task parity work (audit rows 3, 4, 8, 13, 28 of `docs/design/2026-11-16-ios-parity-task.md`, «Update 2026-11-18»).
Shared lists (the household) had no sign of who does what on the iPhone, and a label was only text.

### 406.1 Contract

- **Assigned to me** (`BoardView.Assigned`, `TaskBoard.rows`): the open tasks whose `assigned_to` is my user id (the one the sync
  stores as `META_ME`), by due date, with subtasks nested; the drawer lists it, with its count, only when some list is shared
  with somebody. Nothing is shown before the first sync (no «me»).
- **Labels as a view** (`BoardView.Label(name)`, case-insensitive): the drawer gets a LABELS group (one entry per label in use
  by an open task, with its count); the view is the open tasks carrying it. The view key is `label:<name>` (the remembered view).
- **Assignee.** The row of a task of a shared list shows the assignee's initials (lilac, in the meta line); the editor shows
  «Assigned to»: «Nobody» and the people of the list. It is saved with the rest (autosave) and synced as before (`assigned_to`
  is already in the wire format, SPEC §36.9); Today and Upcoming keep hiding what is assigned to somebody else.
- **Work: assigned to me** (`screens/WorkList.kt`, as Android's `WorkListScreen`): read from `GET /v1/tasks/work` when shown;
  the drawer entry appears only when the person turned it on in Settings (a switch, `PUT /v1/tasks/work/settings`) and the
  server has work spaces (`WorkTaskRules.inDrawer`). Read-only. A tap hands the `brain://work/…` link to the system (only a
  well-formed link, `WorkTaskRules.safeLink`), which opens ERI Brain if it is installed. Errors say what failed, the probable cause
  (VPN or connection) and the action.
- Strings en + it in `:core:tasks` resources. Android is untouched.

### 406.2 Tests and what is verified

`TaskBoardAssignedLabelTest` (Assigned is mine and open only, nothing without a «me», counts; the label view ignores case and
done tasks; view keys round-trip), the existing `TaskBoardTest`, `:app-tasks:testDebugUnitTest`, the two iOS compile tasks.
Not verified: the Work screen against a server that has work spaces, and that ERI Brain opens from the link (needs the phone and
the Brain app; ERI Brain must register the `brain` URL scheme).

### 406.3 Mac checklist

Phone, on a server with a shared list: (1) the drawer shows «Assigned to me» with a count; open it: only my open tasks; (2) edit a
task of the shared list, set «Assigned to» to the other person, go back: the row shows their initials, and on the other device
the task appears under their Assigned view after a sync; (3) the drawer LABELS group shows the labels in use; tap one; (4) Settings,
switch on «Show Work: assigned to me»: a Work entry appears in the drawer, the tickets list, a tap opens ERI Brain on the ticket;
off again: the entry goes away; (5) offline: the Work screen says what failed and what to do. Simulator (fixture): the fixture has
no shared list or server, so only the LABELS group can be seen there.
