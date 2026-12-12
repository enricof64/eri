## 895. Automations screen: what else ERI runs for you (2026-12-12, branch `feat/automations-screen`)

Phase 8 of `docs/design/2026-12-11-unified-schedules-v2.md`, first step, client side only. The apps already had the
scheduled-tasks screen (SPEC §20: list, on/off switch, «run now», run history, create, edit, delete). It showed only
the tasks the person created, while the server also runs jobs for them that were invisible there. §876.1 added
`GET /v1/automations` with all of them; this section puts that list on the screen.

### 895.1 Behaviour (ERI Chat on Android and iOS, ERI Brain on iOS: one shared screen)

- Under the tasks the screen shows a section **«Also running for you»** with every job of `GET /v1/automations` whose
  `kind` is not `schedule` (the tasks above are already there and keep being edited there): the system jobs (morning
  briefing, ERI News, birthdays, the weekly self-review), routines and ERI Code schedules.
- Each card is read-only: name, cadence, next run or «paused», the last outcome, the channels the result reaches
  (notification, chat, WhatsApp, mail), «for the whole installation» for an install-wide job (an administrator only), where
  it is changed (`edit.where`: «changed in the settings», or «only by the administrator» for `operator`) and the
  warnings by their stable code (`time_after_last_tick` has its own sentence, any other code a generic one). The card is
  one element for a screen reader.
- The list never breaks the screen. A server that does not have the route, the switch `AUTOMATIONS_LIST_ENABLED` off
  (404 `automations.off`), an `all` token (403 `automations.forbidden`) or any other error leaves the section out
  and the tasks load as before. It is read again on every refresh.
- Nothing is sent to the server by this section: no switch, no edit, no run.

### 895.2 What is not here, and why

- **Cost per run.** The server stores the tokens of a run but `GET /v1/schedules/{id}/runs` does not return them, so there is
  nothing to show yet. Needs a server field (the crew cost-control phase); the card and the run row will take it then.
- **Delivery selector in the task form** (§876.2). The field is on the API; the form is a separate change.
- **Edit, run now and history for a system job or a routine.** §876 keeps them read-only (phases 4 and 5).
- **Web and desktop.** They have the same task screen, written separately in JavaScript
  (`mem0-dashboard/js/chat/automation-ui.js`, `automation.js`); the desktop app is a webview of it. It does not call
  `GET /v1/automations` yet, so the list is not there: a follow-up with the same section and the same rules as §895.1. ERI Brain on
  Android has no scheduled-tasks screen of its own.

### 895.3 Tests and what is verified

`AutomationsListTest` (the section keeps only the rows that are not tasks, a null list or an error leaves it empty and the
screen without an error, the server's shape is read and extra fields ignored). Verified by tests only; how the section looks on a
phone is not verified.
