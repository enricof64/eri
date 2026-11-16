## 127. The «Nuovo progetto» form knows where the project goes (2026-10-29, branch `feat/spaces-form`)

**Problem.** The ERI Chat sheet opened without a space and loaded only the personal forge connections
(`CodeViewModel.openNewProject` → `connections(null)`); the web form preselected «Personale». With §126 the
server already creates the project in the projects space; the forms now say so and load what that space
can use.

**Both forms (web chat `js/chat/new-project.js`, Android ERI Chat `CodeViewModel` / `CodeScreens`).**

- They start on the projects space (`GET /v1/code/projects/space`, §126) unless the caller names one (the
  Spazi settings still open it on their space), and always send an explicit `space_id`.
- «Dove: <spazio>» (web: «Spazio del progetto») appears only with two or more spaces (§95.10); choosing
  another space reloads its connections and clears the chosen one.
- In a work space the connections are the space's (own + linked, §54.7). A personal connection with no
  space connection of the same provider and login is shown as «<connessione> non è collegata a <spazio>»
  with «Collega a <spazio>»: on the web it links it (`POST /v1/code/connections/{cid}/spaces`, a link, never
  a token copy); in the app, where linking is web-only (`code.web_only`), it opens Impostazioni → Spazi on
  the web. `422 code.connection_not_linked` shows the same hint.
- «Apri la prima sessione» is offered in every space (the server opens it in the project's space, §126).
- At the end the sheet stays open on a result card: the space, the folder (`folder_path`, else `folder`)
  with «Copia», «Apri in ERI Work» when `project_url` is set (a dashboard path; the web accepts only
  same-origin paths) and «Apri sessione» when a session was opened. Closing it refreshes the lists as before.

**Settings (web-first).** Impostazioni → Chat gets «Spazio dei nuovi progetti»: Automatico (where your
projects are) / Personale / each work space, stored as `projects_space` (§126). Shown only to a person
with a work space. The app reads the result through the server's default; it has no copy of the setting.

Code: `mem0-dashboard/js/chat/new-project.js` (`spaceChoices`, `unlinkedConnections`, `doneView`),
`js/tabs/sistema.js`, `js/tabs/chat-prefs-model.js` (`projectsSpaceChoices`), Android `core/model`
`Code.kt` (`NewProjectSpace`, result fields), `NewProjectForm.kt` (`unlinkedConnections`, `showSpaceRow`),
`core/network` `CodeApi.projectsSpace`, `app-chat` `CodeViewModel.kt`, `CodeScreens.kt`. Tests:
`mem0-dashboard/tests/new-project.test.mjs`, `tests/chat-prefs-model.test.mjs`, Android `NewProjectFormTest`,
`CodeApiTest`, `CodeViewModelTest`.

