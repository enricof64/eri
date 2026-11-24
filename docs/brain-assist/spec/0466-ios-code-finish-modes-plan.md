## 466. ERI Code on iOS: keep / discard / PR, the code modes and the plan review (2026-11-24, branch `feat/ios-code-parity`)

### Problem

ERI Code on iOS (SPEC 297, shared `CodeController`) showed the changes read-only («Keep, discard and the pull request are done from ERI Code on the web or on Android»), the branch label was fixed, and a session could not be put in Plan / Auto mode. Android's `CodeViewModel` has all of this.

### Decision

Same server calls as Android (`CodeApi`, already shared), in the shared `CodeController` and screens (`core/chatui`, no Android API).

- **Keep / Discard / PR / Publish** (Changes tab): `POST /v1/code/sessions/{id}/finish` with `keep`, `discard`, `pr` or `publish`; every action behind a confirmation dialog (`Discard`: «This cannot be undone»). The forge action is `pr` for a branch session, `publish` for a new project; the forge connection comes from `GET /v1/code/capabilities` (a picker when there are several). The PR / publish answers `approval_pending`: the approval card appears (key `pr` / `publish`, unlocked with Face ID / passcode like every Code approval), the session is polled until it is decided. Notices: kept, discarded, «approve the push on the phone».
- **Modes** (composer chip «Mode: …»): Classic, Plan, Semi-auto, Full-auto via `POST …/code-mode`. A looser mode asks to confirm; Full-auto never switches at once, it waits for the phone's approval (`full_auto` approval card); a project without OpenSpec answers 422 `code.openspec_consent` and the app asks before creating `openspec/`.
- **Plan review** (a card on the Activity tab in Plan mode): state, change / revision, progress, the tasks; when proposed: Approve, Request changes (feedback required) and Reject (confirmation) via `POST …/plan/review`. The OpenSpec documents (proposal, design, specs) are not shown on iOS.
- Strings: `code_finish_strings.xml` (en + it), the same words as Android.

### Not on iOS yet

New project / clone (SPEC 112), the terminal activity bar, the budget / cost bar, the plan documents, host access and «revoke internet», code maps.

### Tests

`CodeControllerTest` (commonTest): keep / discard, PR waiting for the phone and cleared by `finished`, publish naming, finish only when idle, Full-auto approval pending, OpenSpec consent, plan review (feedback required).

### Not verified

Compiled by CI only; nothing was run on a device or simulator.
