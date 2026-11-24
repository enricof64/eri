## 495. The `eri` CLI's sessions in the Android and iOS apps: QuERI rows and a read-only viewer (2026-11-24, branch `feat/apps-cli-sessions`)

§251/§253 mirror the sessions of the `eri` CLI on the server, read only; §481 marks them on the web with QuERI and «ERI CLI · machine».
The apps did not ask for them. Now ERI Code's list in ERI Chat shows them and opens a viewer.

### 495.1 The list

`CodeApi.sessions(includeCli = true)` sends `GET /v1/code/sessions?include=cli` (the Android `CodeSource` and the shared `CodeBackend` both).
`CodeSession` gains `origin`, `read_only`, `machine`, `project` (all with defaults: an older server sends none, and a row without them is
an ordinary session); `CodeSession.isCli` is `origin == "cli"` or an id starting `cli-`. The rows are ordered with the others by `updated`
(newest first, `CodeRules.ordered`), not in a separate section, as on the web.

A cli row (`CliSessionRow`, shared) shows QuERI, the title, the chip «Terminale» / «Terminal», «ERI CLI · machine» (without the machine
when the server did not say), the folder and the age. QuERI is **one** copy: `QueriPixels` and `QueriMascot` moved from `:app-chat` to
`:core:chatui` (`commonMain`, same packages), so Android's welcome banner and the shared list draw the same cells.

### 495.2 The viewer

`CodeController.openCli` (iOS and the shared panel) and the same few lines in Android's `CodeViewModel` read
`GET /v1/code/cli/sessions/{id}/events?after=<last seq>&limit=200`, page after page while a page is full (at most 50 pages), merged by
`seq` (`CodeCli.merge`: ordered, a repeated seq kept once). The cli id never reaches a Code session route (`openSession("cli-…")` goes to the
viewer; the server answers 404/409 `code.read_only` to those routes anyway). The transcript (`CliTranscript`, shared) shows the banner
«Sessione del terminale, sola lettura» / «Terminal session, read only» and one row per event, the kinds the web knows: `message`
(user / assistant), `tool_call` (tool + arguments, cut at 2000), `tool_result` (tool + text, rose when `ok:false`), `model`; any other kind is a
neutral «evento: kind» row, never dropped and never a crash. There is no composer, no approval, no abort/resume/mode/model/finish.

New events: a poll every 10 s **only while the viewer is on screen and the app is in front** (Android `LifecycleStartEffect`, iOS
`rememberAppInFront`); nothing runs in the background. The first fetch has no battery cost beyond one request.

### 495.3 Delete

«Cancella dal server» / «Delete from the server» (as on the web) asks for a confirmation (`CliDeleteDialog`), then
`DELETE /v1/code/cli/sessions/{id}`; the row leaves the list. The terminal's own copy is untouched (the dialog says so). A failure keeps the
page and shows the usual error notice.

### 495.4 Tests and what is not verified

`CodeCliTest` (`:core:model`: parsing a cli row and an older row, events with an unknown kind, a null body, merge/cursor/paging, the text cut) and
`CodeCliControllerTest` (`:core:chatui`: listed newest-first with the others, opening reads every page after the last seq and never touches
the session routes, paging, retry and 404, delete and its failure, detach). Strings in `code_cli_strings.xml`, `values` and `values-it`.

Not verified: no JDK or Mac on the server, so everything is compiled by the CI (Android) and the manual `ios-build` workflow (iOS); never run on a
phone or simulator, so the look of the QuERI row, the scroll-to-end of a long transcript and a real mirrored session against the live
server were not seen.
